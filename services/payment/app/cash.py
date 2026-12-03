import hashlib
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .api import CurrentActor, Database, IdempotencyKey
from .audit import record_audit
from .auth import Actor, require_cashier
from .db import utcnow
from .errors import ApiError, correlation_id
from .models import CashReceipt, PaymentAttempt, PaymentOrder
from .orders import finalize_order
from .schemas import CashConfirmation, OrderList, OrderView, ReceiptView

router = APIRouter(prefix="/api/payments")
Cashier = Annotated[Actor, Depends(require_cashier)]


def receipt_view(session: Session, order: PaymentOrder) -> ReceiptView:
    if order.status != "PAID" or order.paid_at is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment receipt not found.")

    details = {}
    if order.provider == "CASH":
        receipt = session.scalar(select(CashReceipt).where(CashReceipt.payment_order_id == order.id))
        if receipt is None:
            raise ApiError(503, "PAYMENT_UNAVAILABLE", "The receipt is unavailable.")
        details = {
            "id": receipt.id,
            "receipt_no": receipt.receipt_no,
            "received_by": receipt.received_by,
            "note": receipt.note,
        }
    else:
        attempt = session.scalar(select(PaymentAttempt).where(
            PaymentAttempt.payment_order_id == order.id, PaymentAttempt.status == "PAID",
        ))
        if attempt is not None:
            details = {"id": attempt.id, "provider_transaction_no": attempt.provider_transaction_no}
    return ReceiptView(
        payment_order_id=order.id,
        subscription_id=order.subscription_id,
        member_id=order.member_id,
        amount_vnd=order.amount_vnd,
        currency=order.currency,
        provider=order.provider,
        paid_at=order.paid_at,
        **details,
    )


@router.get("/cash/pending")
def pending_cash_orders(
    session: Database,
    _actor: Cashier,
    member_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderList:
    conditions = [PaymentOrder.provider == "CASH", PaymentOrder.status == "PENDING"]
    if member_id is not None:
        conditions.append(PaymentOrder.member_id == member_id)
    total = session.scalar(select(func.count()).select_from(PaymentOrder).where(*conditions))
    orders = session.scalars(
        select(PaymentOrder).where(*conditions).order_by(PaymentOrder.created_at.desc(), PaymentOrder.id.desc())
        .offset(offset).limit(limit)
    )
    return OrderList(items=[OrderView.model_validate(order) for order in orders], limit=limit, offset=offset, total=total or 0)


def confirm_cash(
    session: Session,
    order_id: UUID,
    actor_id: UUID,
    key: UUID,
    body: CashConfirmation,
    *,
    cash_enabled: bool,
    actor_role: str = "STAFF",
    request_correlation_id: UUID | None = None,
) -> tuple[ReceiptView, bool]:
    order = session.scalar(select(PaymentOrder).where(
        PaymentOrder.id == order_id, PaymentOrder.provider == "CASH",
    ).with_for_update())
    if order is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Cash payment order not found.")
    fingerprint = hashlib.sha256(f"{order_id}:{actor_id}:{body.model_dump_json()}".encode()).hexdigest()
    conflict = ApiError(409, "IDEMPOTENCY_CONFLICT", "The receipt key was already used for a different confirmation.")
    replay_query = select(CashReceipt).where(CashReceipt.idempotency_key == key)
    existing = session.scalar(replay_query)
    if existing is not None:
        if existing.request_fingerprint != fingerprint:
            raise conflict
        return receipt_view(session, order), False
    if not cash_enabled:
        raise ApiError(503, "PAYMENT_METHOD_UNAVAILABLE", "Cash confirmation is not available.")
    if order.status != "PENDING":
        raise ApiError(409, "PAYMENT_NOT_CONFIRMABLE", "This order is no longer pending.")
    if body.received_amount_vnd != order.amount_vnd:
        raise ApiError(409, "PAYMENT_AMOUNT_MISMATCH", "Received cash must equal the order amount.")

    now = utcnow()
    receipt_no = f"GF-{uuid4().hex.upper()}"
    try:
        with session.begin_nested():
            session.add(CashReceipt(
                payment_order_id=order.id,
                receipt_no=receipt_no,
                amount_vnd=order.amount_vnd,
                received_by=actor_id,
                received_at=now,
                note=body.note,
                idempotency_key=key,
                request_fingerprint=fingerprint,
            ))
            session.flush()
    except IntegrityError:
        if session.scalar(replay_query) is not None:
            raise conflict
        raise
    finalize_order(session, order, "PAID", now)
    record_audit(
        session,
        actor_id=actor_id,
        actor_role=actor_role,
        action="CASH_CONFIRMED",
        resource_type="PAYMENT_ORDER",
        resource_id=order.id,
        correlation_id=request_correlation_id or order.correlation_id,
        reason=body.note,
        before_state={"status": "PENDING"},
        after_state={"status": "PAID", "receipt_no": receipt_no, "amount_vnd": order.amount_vnd},
    )
    return receipt_view(session, order), True


@router.post("/{id}/cash/confirm", status_code=201)
def cash_confirmation(
    id: UUID,
    request: Request,
    response: Response,
    body: CashConfirmation,
    session: Database,
    actor: Cashier,
    key: IdempotencyKey,
) -> ReceiptView:
    with session.begin():
        receipt, created = confirm_cash(
            session,
            id,
            actor.id,
            key,
            body,
            cash_enabled=request.app.state.settings.payment_cash_enabled,
            actor_role=actor.role,
            request_correlation_id=correlation_id(request),
        )
    response.status_code = 201 if created else 200
    return receipt


@router.get("/{id}/receipt")
def payment_receipt(id: UUID, session: Database, actor: CurrentActor) -> ReceiptView:
    query = select(PaymentOrder).where(PaymentOrder.id == id)
    if actor.role == "MEMBER":
        query = query.where(PaymentOrder.member_id == actor.id)
    elif actor.role == "STAFF":
        query = query.where(PaymentOrder.provider == "CASH")
    order = session.scalar(query)
    if order is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment receipt not found.")
    return receipt_view(session, order)
