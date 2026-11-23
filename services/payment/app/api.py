from ipaddress import ip_address
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from .auth import require_member, require_membership_service
from .db import as_utc, utcnow
from .errors import ApiError, correlation_id
from .gateways import Callback, CallbackError, VNPayGateway
from .models import PaymentAttempt, PaymentOrder
from .orders import create_order, finalize_payment, locked_attempt, owned_order, start_checkout
from .schemas import CheckoutRequest, CheckoutView, MockResult, OrderList, OrderView, Snapshot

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
    snapshot: Snapshot,
    request: Request,
    response: Response,
    session: Database,
    key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> OrderView:
    if key is None:
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "The Idempotency-Key header is required.")
    try:
        idempotency_key = UUID(key)
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", "Idempotency-Key must be a UUID.") from exc
    with session.begin():
        order, created = create_order(
            session, snapshot, idempotency_key, correlation_id(request), request.app.state.settings
        )
    response.status_code = 201 if created else 200
    return OrderView.model_validate(order)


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
        select(PaymentOrder)
        .where(condition)
        .order_by(PaymentOrder.created_at.desc(), PaymentOrder.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return OrderList(
        items=[OrderView.model_validate(order) for order in session.scalars(query)],
        limit=limit,
        offset=offset,
        total=total or 0,
    )


def order_for_callback(session: Session, callback: Callback, *, lock: bool = False) -> PaymentOrder:
    order_id = session.scalar(
        select(PaymentAttempt.payment_order_id).where(
            PaymentAttempt.txn_ref == callback.txn_ref, PaymentAttempt.provider == "VNPAY"
        )
    )
    if order_id is None:
        raise CallbackError("01")
    query = select(PaymentOrder).where(PaymentOrder.id == order_id, PaymentOrder.provider == "VNPAY")
    order = session.scalar(query.with_for_update() if lock else query)
    if order is None:
        raise CallbackError("01")
    if callback.amount_scaled != order.amount_vnd * 100:
        raise CallbackError("04")
    return order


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


def confirm_vnpay(session: Session, callback: Callback) -> str:
    with session.begin():
        order = order_for_callback(session, callback, lock=True)
        attempt = locked_attempt(session, order.id)
        if not attempt or attempt.txn_ref != callback.txn_ref:
            raise CallbackError("01")
        if order.status != "PENDING":
            return "02"

        attempt.last_callback_at = utcnow()
        attempt.last_callback_transaction_no = callback.transaction_no
        attempt.provider_response_code = callback.response_code
        attempt.provider_transaction_status = callback.transaction_status
        outcome = callback.outcome
        if callback.transaction_no and attempt.provider_transaction_no not in {None, callback.transaction_no}:
            attempt.review_reason = "TRANSACTION_NUMBER_MISMATCH"
            return "99"
        if outcome == "PENDING":
            attempt.review_reason = "UNCONFIRMED_PROVIDER_STATUS"
            return "99"
        if callback.transaction_no and not reserve_provider_transaction(session, attempt, callback.transaction_no):
            attempt.review_reason = "TRANSACTION_ALREADY_RECORDED"
            return "99"

        attempt.review_reason = None
        finalize_payment(session, order, attempt, outcome)
        return "00"


def reserve_provider_transaction(session: Session, attempt: PaymentAttempt, transaction_no: str) -> bool:
    try:
        with session.begin_nested():
            attempt.provider_transaction_no = transaction_no
            session.flush()
    except IntegrityError:
        existing = session.scalar(
            select(PaymentAttempt.id).where(
                PaymentAttempt.provider == attempt.provider,
                PaymentAttempt.provider_transaction_no == transaction_no,
                PaymentAttempt.id != attempt.id,
            )
        )
        if existing is None:
            raise
        return False
    return True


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
    return OrderView.model_validate(owned_order(session, id, member_id))


@router.post("/api/payments/{id}/checkout")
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
        return start_checkout(session, order, request.app.state.settings, ip)


def require_mock(request: Request) -> None:
    if not request.app.state.settings.mock_enabled:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment route not found.")


@router.post("/api/payments/{id}/mock/confirm", dependencies=[Depends(require_mock)])
def mock_confirm(id: UUID, body: MockResult, session: Database, member_id: Member) -> OrderView:
    with session.begin():
        order = owned_order(session, id, member_id, lock=True)
        if order.provider != "MOCK":
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Mock payment order not found.")
        attempt = locked_attempt(session, order.id)
        if attempt is None:
            raise ApiError(409, "PAYMENT_NOT_CHECKOUTABLE", "Begin checkout before confirming a mock payment.")
        if order.status != "PENDING":
            return OrderView.model_validate(order)
        if as_utc(attempt.expires_at) <= utcnow():
            raise ApiError(409, "PAYMENT_REVIEW_REQUIRED", "The prior checkout expired and requires review.")
        if body.outcome != "TIMEOUT":
            finalize_payment(session, order, attempt, "PAID" if body.outcome == "SUCCESS" else "FAILED")
        return OrderView.model_validate(order)
