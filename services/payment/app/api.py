from ipaddress import ip_address
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .audit import record_audit
from .auth import Actor, require_current_actor, require_member, require_membership_service
from .callbacks import confirm_vnpay, order_for_callback
from .db import as_utc, utcnow
from .errors import ApiError, correlation_id
from .gateways import CallbackError, VNPayGateway
from .models import PaymentAttempt, PaymentOrder, SepayAttemptDetail
from .orders import (
    available_methods, create_order, effective_order_status, finalize_order, finalize_payment,
    flag_review, locked_attempt, order_view, owned_order, start_checkout,
)
from .schemas import CheckoutRequest, CheckoutView, MockResult, OrderCreate, OrderList, OrderView, Provider
from .sepay import handle_sepay_webhook, render_vietqr_svg

router = APIRouter()
IPN_MESSAGES = {
    "00": "Confirm Success",
    "01": "Order not found",
    "02": "Order already confirmed",
    "04": "Invalid amount",
    "97": "Invalid signature",
    "99": "Unable to confirm transaction",
}


def database_session(request: Request):
    with request.app.state.session_factory() as session:
        yield session


Database = Annotated[Session, Depends(database_session)]
Member = Annotated[UUID, Depends(require_member)]
CurrentActor = Annotated[Actor, Depends(require_current_actor)]


def read_idempotency_key(keys: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None) -> UUID:
    if keys is None:
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "The Idempotency-Key header is required.")
    try:
        if len(keys) != 1:
            raise ValueError("expected one idempotency key")
        return UUID(keys[0])
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", "Idempotency-Key must contain one UUID.") from exc


IdempotencyKey = Annotated[UUID, Depends(read_idempotency_key)]


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "payment"}


@router.get("/ready")
def ready(session: Database) -> dict[str, str]:
    session.execute(text("SELECT 1"))
    session.execute(select(PaymentOrder.id).limit(1))
    return {"status": "ready", "service": "payment"}


@router.post(
    "/internal/payment-orders",
    status_code=201,
    response_model=OrderView,
    dependencies=[Depends(require_membership_service)],
)
def order_create(
    snapshot: OrderCreate,
    request: Request,
    response: Response,
    session: Database,
    key: IdempotencyKey,
) -> OrderView:
    with session.begin():
        order, created = create_order(session, snapshot, key, correlation_id(request), request.app.state.settings)
        current_status = order.status if created else session.scalar(
            select(effective_order_status()).where(PaymentOrder.id == order.id)
        ) or order.status
    response.status_code = 201 if created else 200
    return order_view(order, current_status)


@router.get("/internal/payment-orders/by-subscription/{subscription_id}", dependencies=[Depends(require_membership_service)])
def order_by_subscription(subscription_id: UUID, session: Database) -> OrderView:
    row = session.execute(select(PaymentOrder, effective_order_status()).where(
        PaymentOrder.subscription_id == subscription_id,
    )).one_or_none()
    if row is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment order not found.")
    return order_view(*row)


@router.get("/api/payments/methods")
def payment_methods(request: Request) -> dict[str, list[Provider]]:
    return {"methods": available_methods(request.app.state.settings)}


@router.get("/api/payments/me")
def order_list(
    session: Database,
    member_id: Member,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderList:
    condition = PaymentOrder.member_id == member_id
    total = session.scalar(select(func.count()).select_from(PaymentOrder).where(condition))
    query = (
        select(PaymentOrder, effective_order_status())
        .where(condition)
        .order_by(PaymentOrder.created_at.desc(), PaymentOrder.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return OrderList(
        items=[order_view(order, status) for order, status in session.execute(query)],
        limit=limit,
        offset=offset,
        total=total or 0,
    )


@router.post("/api/payments/sepay/webhook")
async def sepay_webhook(request: Request, session: Database) -> dict[str, bool]:
    raw_body = await request.body()
    return handle_sepay_webhook(
        session,
        raw_body=raw_body,
        timestamp_header=request.headers.get("X-SePay-Timestamp"),
        signature_header=request.headers.get("X-SePay-Signature"),
        settings=request.app.state.settings,
    )


@router.get("/api/payments/vnpay/return", response_class=RedirectResponse, status_code=303)
def vnpay_return(request: Request, session: Database) -> RedirectResponse:
    settings = request.app.state.settings
    try:
        callback = VNPayGateway(settings).verify_callback(request.query_params.multi_items())
        order = order_for_callback(session, callback)
    except CallbackError as exc:
        raise ApiError(400, "INVALID_PAYMENT_RETURN", "Invalid payment return data.") from exc
    url = f"{settings.app_web_base_url.rstrip('/')}/payments/{order.id}/result"
    return RedirectResponse(url, status_code=303)


@router.get("/api/payments/vnpay/ipn")
def vnpay_ipn(request: Request, session: Database) -> dict[str, str]:
    try:
        callback = VNPayGateway(request.app.state.settings).verify_callback(request.query_params.multi_items())
        code = confirm_vnpay(session, callback)
    except CallbackError as exc:
        code = exc.response_code
    except SQLAlchemyError:
        code = "99"
    return {"RspCode": code, "Message": IPN_MESSAGES[code]}


@router.get("/api/payments/{id}")
def order_detail(id: UUID, session: Database, member_id: Member) -> OrderView:
    row = session.execute(select(PaymentOrder, effective_order_status()).where(
        PaymentOrder.id == id, PaymentOrder.member_id == member_id,
    )).one_or_none()
    if row is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment order not found.")
    return order_view(*row)


@router.get("/api/payments/{id}/sepay/qr")
def sepay_qr_image(id: UUID, session: Database, actor: CurrentActor) -> Response:
    query = select(PaymentOrder).where(PaymentOrder.id == id, PaymentOrder.provider == "SEPAY")
    if actor.role == "MEMBER":
        query = query.where(PaymentOrder.member_id == actor.id)
    elif actor.role != "ADMIN":
        raise ApiError(403, "FORBIDDEN", "Only the member or administrator can view this QR code.")
    order = session.scalar(query)
    if order is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "SePay payment order not found.")
    detail = session.scalar(
        select(SepayAttemptDetail)
        .join(PaymentAttempt, PaymentAttempt.id == SepayAttemptDetail.payment_attempt_id)
        .where(
            SepayAttemptDetail.payment_order_id == order.id,
            PaymentAttempt.status == "PENDING",
        )
        .order_by(SepayAttemptDetail.created_at.desc())
        .limit(1)
    )
    if detail is None or as_utc(detail.expires_at) <= utcnow():
        raise ApiError(409, "PAYMENT_REVIEW_REQUIRED", "No active SePay QR attempt is available.")
    svg = render_vietqr_svg(
        bank_code=detail.bank_code,
        bank_account=detail.bank_account,
        amount_vnd=detail.amount_vnd,
        payment_code=detail.payment_code,
    )
    return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@router.post("/api/payments/{id}/checkout", response_model=CheckoutView, response_model_exclude_none=True)
@router.post("/api/payments/{id}/retry", response_model=CheckoutView, response_model_exclude_none=True)
def order_checkout(
    id: UUID, request: Request, session: Database, member_id: Member, body: CheckoutRequest | None = None
) -> CheckoutView:
    host = request.client.host if request.client else ""
    try:
        ip = str(ip_address(host))
    except ValueError:
        ip = "127.0.0.1"
    with session.begin():
        order = owned_order(session, id, member_id, lock=True)
        view = start_checkout(session, order, request.app.state.settings, ip)
    if view is None:
        raise ApiError(409, "PAYMENT_REVIEW_REQUIRED", "The payment must be reconciled before another attempt.")
    return view


@router.post("/api/payments/{id}/cancel")
def cancel_payment(id: UUID, request: Request, session: Database, actor: CurrentActor) -> OrderView:
    with session.begin():
        query = select(PaymentOrder).where(PaymentOrder.id == id)
        if actor.role == "MEMBER":
            query = query.where(PaymentOrder.member_id == actor.id)
        elif actor.role == "STAFF":
            query = query.where(PaymentOrder.provider == "CASH")
        order = session.scalar(query.with_for_update())
        if order is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment order not found.")
        if order.status == "CANCELLED":
            return OrderView.model_validate(order)
        if order.status in {"PAID", "FAILED"}:
            raise ApiError(409, "PAYMENT_NOT_CANCELLABLE", "A finalized order cannot be cancelled.")
        attempt = locked_attempt(session, order.id)
        if attempt is not None and as_utc(attempt.expires_at) <= utcnow() and order.status == "PENDING":
            flag_review(order, attempt, attempt.review_reason or "ATTEMPT_EXPIRED")
        if order.status == "PENDING" and attempt is None:
            finalize_order(session, order, "CANCELLED", utcnow(), "CANCELLED_ON_REQUEST")
            record_audit(
                session,
                actor_id=actor.id,
                actor_role=actor.role,
                action="ORDER_CANCELLED",
                resource_type="PAYMENT_ORDER",
                resource_id=order.id,
                correlation_id=correlation_id(request),
                reason="CANCELLED_ON_REQUEST",
                before_state={"status": "PENDING", "provider": order.provider},
                after_state={"status": "CANCELLED", "provider": order.provider},
            )
            return OrderView.model_validate(order)
    raise ApiError(409, "PAYMENT_REVIEW_REQUIRED", "Cancel only after confirming the order received no funds.")


def require_mock(request: Request) -> None:
    if not request.app.state.settings.mock_enabled:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment route not found.")


@router.post("/api/payments/{id}/mock/confirm", dependencies=[Depends(require_mock)])
def mock_confirm(id: UUID, body: MockResult, session: Database, member_id: Member) -> OrderView:
    with session.begin():
        order = owned_order(session, id, member_id, lock=True)
        if order.provider != "MOCK":
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Mock payment order not found.")
        if order.status in {"PAID", "FAILED", "CANCELLED"}:
            return OrderView.model_validate(order)
        attempt = locked_attempt(session, order.id)
        if attempt is None:
            raise ApiError(409, "PAYMENT_NOT_CHECKOUTABLE", "Begin checkout before confirming a mock payment.")
        if as_utc(attempt.expires_at) <= utcnow():
            flag_review(order, attempt, attempt.review_reason or "ATTEMPT_EXPIRED")
        else:
            if body.outcome == "TIMEOUT":
                flag_review(order, attempt, "MOCK_TIMEOUT")
            else:
                attempt.review_reason = None
                finalize_payment(session, order, attempt, "PAID" if body.outcome == "SUCCESS" else "FAILED")
            return OrderView.model_validate(order)
    raise ApiError(409, "PAYMENT_REVIEW_REQUIRED", "The checkout has expired.")
