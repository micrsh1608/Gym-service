import hashlib
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import Settings
from .db import as_utc, utcnow
from .errors import ApiError
from .gateways import GatewayUnavailable, MockPaymentGateway, VNPayGateway
from .models import OutboxEvent, PaymentAttempt, PaymentOrder
from .schemas import CheckoutView, Snapshot

PAYMENT_SUCCEEDED = "payment.succeeded"


def create_order(
    session: Session, snapshot: Snapshot, idempotency_key: UUID, correlation_id: UUID, settings: Settings
) -> tuple[PaymentOrder, bool]:
    fingerprint = hashlib.sha256(snapshot.model_dump_json().encode()).hexdigest()
    try:
        with session.begin_nested():
            if settings.payment_provider == "MOCK" and not settings.mock_enabled:
                raise ApiError(503, "PAYMENT_UNAVAILABLE", "Mock payments require development or test mode.")
            order = PaymentOrder(
                **snapshot.model_dump(),
                provider=settings.payment_provider,
                idempotency_key=idempotency_key,
                request_fingerprint=fingerprint,
                correlation_id=correlation_id,
                created_at=utcnow(),
            )
            session.add(order)
            session.flush()
        return order, True
    except IntegrityError:
        existing = session.scalar(select(PaymentOrder).where(PaymentOrder.idempotency_key == idempotency_key))
        if existing:
            if existing.request_fingerprint != fingerprint:
                raise ApiError(409, "IDEMPOTENCY_CONFLICT", "The same key was already used for another snapshot.")
            return existing, False
        existing_order_id = session.scalar(
            select(PaymentOrder.id).where(PaymentOrder.subscription_id == snapshot.subscription_id)
        )
        if existing_order_id:
            raise ApiError(409, "ORDER_ALREADY_EXISTS", "The subscription already has an order.")
        raise


def owned_order(session: Session, order_id: UUID, member_id: UUID, *, lock: bool = False) -> PaymentOrder:
    query = select(PaymentOrder).where(PaymentOrder.id == order_id, PaymentOrder.member_id == member_id)
    order = session.scalar(query.with_for_update() if lock else query)
    if not order:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment order not found.")
    return order


def locked_attempt(session: Session, order_id: UUID) -> PaymentAttempt | None:
    query = select(PaymentAttempt).where(PaymentAttempt.payment_order_id == order_id).with_for_update()
    return session.scalar(query)


def start_checkout(session: Session, order: PaymentOrder, settings: Settings, ip: str) -> CheckoutView:
    if order.status != "PENDING":
        raise ApiError(409, "PAYMENT_NOT_CHECKOUTABLE", "A finalized payment cannot be checked out.")
    if order.provider == "MOCK" and not settings.mock_enabled:
        raise ApiError(503, "PAYMENT_UNAVAILABLE", "Mock checkout is disabled.")

    now = utcnow()
    attempt = locked_attempt(session, order.id)
    if attempt and as_utc(attempt.expires_at) <= now:
        raise ApiError(409, "PAYMENT_REVIEW_REQUIRED", "The previous checkout expired and requires review.")
    if attempt is None:
        txn_ref = uuid4().hex
        expires_at = now + timedelta(minutes=15)
        try:
            if order.provider == "VNPAY":
                checkout_url = VNPayGateway(settings).checkout_url(
                    order.id, txn_ref, order.amount_vnd, now, expires_at, ip
                )
            else:
                checkout_url = MockPaymentGateway(settings).checkout_url(order.id)
        except GatewayUnavailable as exc:
            raise ApiError(503, "PAYMENT_UNAVAILABLE", "The payment provider is unavailable.") from exc
        attempt = PaymentAttempt(
            payment_order_id=order.id,
            provider=order.provider,
            txn_ref=txn_ref,
            checkout_url=checkout_url,
            created_at=now,
            expires_at=expires_at,
        )
        session.add(attempt)

    return CheckoutView(
        payment_order_id=order.id,
        provider=order.provider,
        checkout_url=attempt.checkout_url,
        expires_at=attempt.expires_at,
    )


def finalize_payment(session: Session, order: PaymentOrder, attempt: PaymentAttempt, outcome: str) -> None:
    now = utcnow()
    order.status = outcome
    attempt.status = outcome
    attempt.confirmed_at = now
    if outcome == "PAID":
        order.paid_at = now
        event_id = uuid4()
        payload = {
            "event_id": str(event_id),
            "event_type": PAYMENT_SUCCEEDED,
            "schema_version": 1,
            "occurred_at": now.isoformat(),
            "correlation_id": str(order.correlation_id),
            "data": {
                **Snapshot.model_validate(order).model_dump(mode="json"),
                "payment_order_id": str(order.id),
                "provider": order.provider,
                "paid_at": now.isoformat(),
            },
        }
        session.add(
            OutboxEvent(
                event_id=event_id,
                payment_order_id=order.id,
                event_type=PAYMENT_SUCCEEDED,
                payload=payload,
                created_at=now,
                next_retry_at=now,
            )
        )
