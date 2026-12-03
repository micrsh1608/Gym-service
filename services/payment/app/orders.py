import hashlib
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import case, exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import Settings
from .db import as_utc, utcnow
from .errors import ApiError
from .gateways import GatewayUnavailable, MockPaymentGateway, VNPayGateway, format_vnpay_timestamp
from .models import OutboxEvent, PaymentAttempt, PaymentOrder, SepayAttemptDetail
from .schemas import CheckoutView, OrderCreate, OrderView, Provider, Snapshot

PAYMENT_SUCCEEDED = "payment.succeeded"
PAYMENT_FAILED = "payment.failed"
PAYMENT_CANCELLED = "payment.cancelled"
PAYMENT_EVENTS = (PAYMENT_SUCCEEDED, PAYMENT_FAILED, PAYMENT_CANCELLED)
ACTIVE_ATTEMPT_STATUSES = ("PENDING", "REVIEW")


def available_methods(settings: Settings) -> list[Provider]:
    methods: list[Provider] = []
    if settings.payment_cash_enabled:
        methods.append("CASH")
    if settings.sepay_checkout_configured:
        methods.append("SEPAY")
    try:
        VNPayGateway(settings).require_checkout_configuration()
    except GatewayUnavailable:
        pass
    else:
        methods.append("VNPAY")
    if settings.mock_enabled:
        methods.append("MOCK")
    return methods


def replay_order(order: PaymentOrder, request: OrderCreate, legacy_fingerprint: str) -> PaymentOrder:
    snapshot = Snapshot.model_validate(order)
    if snapshot.model_dump() != request.model_dump(exclude={"provider"}):
        raise ApiError(409, "IDEMPOTENCY_CONFLICT", "The key was already used for another order snapshot.")
    if request.provider is None:
        if order.request_fingerprint != legacy_fingerprint:
            raise ApiError(422, "PAYMENT_METHOD_REQUIRED", "A payment method is required.")
    elif request.provider != order.provider:
        raise ApiError(409, "IDEMPOTENCY_CONFLICT", "The key was already used for another payment method.")
    return order


def create_order(
    session: Session, request: OrderCreate, idempotency_key: UUID, correlation_id: UUID, settings: Settings
) -> tuple[PaymentOrder, bool]:
    snapshot = Snapshot.model_validate(request.model_dump(exclude={"provider"}))
    legacy_fingerprint = hashlib.sha256(snapshot.model_dump_json().encode()).hexdigest()
    replay_query = select(PaymentOrder).where(PaymentOrder.idempotency_key == idempotency_key)
    existing = session.scalar(replay_query)
    if existing is not None:
        return replay_order(existing, request, legacy_fingerprint), False
    if request.provider is None:
        raise ApiError(422, "PAYMENT_METHOD_REQUIRED", "A payment method is required for a new order.")
    if request.provider not in available_methods(settings):
        raise ApiError(503, "PAYMENT_METHOD_UNAVAILABLE", "This payment method is not available.")

    try:
        with session.begin_nested():
            order = PaymentOrder(
                **request.model_dump(),
                idempotency_key=idempotency_key,
                request_fingerprint=hashlib.sha256(request.model_dump_json().encode()).hexdigest(),
                correlation_id=correlation_id,
                created_at=utcnow(),
            )
            session.add(order)
            session.flush()
        return order, True
    except IntegrityError:
        existing = session.scalar(replay_query)
        if existing is not None:
            return replay_order(existing, request, legacy_fingerprint), False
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
    query = select(PaymentAttempt).where(
        PaymentAttempt.payment_order_id == order_id, PaymentAttempt.status.in_(ACTIVE_ATTEMPT_STATUSES)
    ).with_for_update()
    return session.scalar(query)


def effective_order_status():
    expired = exists().where(
        PaymentAttempt.payment_order_id == PaymentOrder.id,
        PaymentAttempt.status == "PENDING",
        PaymentAttempt.expires_at <= utcnow(),
    )
    return case(((PaymentOrder.status == "PENDING") & expired, "REVIEW"), else_=PaymentOrder.status)


def order_view(order: PaymentOrder, status: str) -> OrderView:
    return OrderView.model_validate(order).model_copy(update={"status": status})


def flag_review(order: PaymentOrder, attempt: PaymentAttempt | None, reason: str) -> None:
    order.status = "REVIEW"
    if attempt is not None:
        attempt.status = "REVIEW"
        attempt.review_reason = reason[:40]


def _allocate_sepay_attempt(
    session: Session,
    order: PaymentOrder,
    settings: Settings,
    now: datetime,
    expires_at: datetime,
) -> tuple[PaymentAttempt, SepayAttemptDetail]:
    from .sepay import generate_payment_code

    checkout_url = f"/payments/{order.id}/checkout"
    for _ in range(8):
        code = generate_payment_code(settings.sepay_payment_prefix)
        try:
            with session.begin_nested():
                attempt = PaymentAttempt(
                    payment_order_id=order.id,
                    provider="SEPAY",
                    txn_ref=code,
                    checkout_url=checkout_url,
                    created_at=now,
                    expires_at=expires_at,
                )
                session.add(attempt)
                session.flush()
                detail = SepayAttemptDetail(
                    payment_attempt_id=attempt.id,
                    payment_order_id=order.id,
                    payment_code=code,
                    bank_code=settings.sepay_bank_code,
                    bank_account=settings.sepay_bank_account,
                    account_holder=settings.sepay_account_holder,
                    amount_vnd=order.amount_vnd,
                    mode=settings.sepay_mode,
                    created_at=now,
                    expires_at=expires_at,
                )
                session.add(detail)
                session.flush()
                return attempt, detail
        except IntegrityError:
            continue
    raise ApiError(503, "PAYMENT_UNAVAILABLE", "Could not allocate a unique SePay payment code.")


def start_checkout(session: Session, order: PaymentOrder, settings: Settings, ip: str) -> CheckoutView | None:
    if order.status == "REVIEW":
        return None
    if order.status != "PENDING":
        raise ApiError(409, "PAYMENT_NOT_CHECKOUTABLE", "A finalized payment cannot be checked out.")
    if order.provider == "CASH":
        raise ApiError(409, "PAYMENT_NOT_CHECKOUTABLE", "Cash orders are paid at the counter.")
    now = utcnow()
    attempt = locked_attempt(session, order.id)
    if attempt and (attempt.status == "REVIEW" or as_utc(attempt.expires_at) <= now):
        flag_review(order, attempt, attempt.review_reason or "ATTEMPT_EXPIRED")
        return None
    if order.provider not in available_methods(settings):
        raise ApiError(503, "PAYMENT_UNAVAILABLE", "The checkout provider is unavailable.")

    sepay_detail: SepayAttemptDetail | None = None
    if attempt is None:
        expires_at = now + timedelta(minutes=15)
        if order.provider == "SEPAY":
            attempt, sepay_detail = _allocate_sepay_attempt(session, order, settings, now, expires_at)
        else:
            txn_ref = uuid4().hex
            provider_tx_date: str | None = None
            try:
                if order.provider == "VNPAY":
                    provider_tx_date = format_vnpay_timestamp(now)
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
                provider_transaction_date=provider_tx_date,
                checkout_url=checkout_url,
                created_at=now,
                expires_at=expires_at,
            )
            session.add(attempt)
    elif order.provider == "SEPAY":
        sepay_detail = session.scalar(
            select(SepayAttemptDetail).where(SepayAttemptDetail.payment_attempt_id == attempt.id)
        )

    if order.provider == "SEPAY" and sepay_detail is not None:
        return CheckoutView(
            payment_order_id=order.id,
            provider="SEPAY",
            checkout_url=attempt.checkout_url,
            expires_at=attempt.expires_at,
            payment_code=sepay_detail.payment_code,
            amount_vnd=sepay_detail.amount_vnd,
            bank_code=sepay_detail.bank_code,
            bank_account=sepay_detail.bank_account,
            account_holder=sepay_detail.account_holder,
            qr_image_url=f"/api/payments/{order.id}/sepay/qr",
            mode=sepay_detail.mode,
        )

    return CheckoutView(
        payment_order_id=order.id,
        provider=order.provider,
        checkout_url=attempt.checkout_url,
        expires_at=attempt.expires_at,
    )


def finalize_payment(
    session: Session, order: PaymentOrder, attempt: PaymentAttempt, outcome: str, *, terminal_failure: bool = True
) -> None:
    now = utcnow()
    attempt.status = outcome
    attempt.confirmed_at = now
    if outcome == "PAID":
        finalize_order(session, order, "PAID", now)
    elif terminal_failure:
        finalize_order(session, order, "FAILED", now, "PAYMENT_DECLINED")
    else:
        order.status = "PENDING"


def finalize_order(session: Session, order: PaymentOrder, outcome: str, now: datetime, reason: str | None = None) -> None:
    event_type, timestamp_field = {
        "PAID": (PAYMENT_SUCCEEDED, "paid_at"),
        "FAILED": (PAYMENT_FAILED, "failed_at"),
        "CANCELLED": (PAYMENT_CANCELLED, "cancelled_at"),
    }[outcome]
    order.status = outcome
    if outcome == "PAID":
        order.paid_at = now
    event_id = uuid4()
    data = {
        **Snapshot.model_validate(order).model_dump(mode="json"),
        "payment_order_id": str(order.id),
        "provider": order.provider,
        timestamp_field: now.isoformat(),
    }
    if reason is not None:
        data["reason"] = reason
    session.add(
        OutboxEvent(
            event_id=event_id,
            payment_order_id=order.id,
            event_type=event_type,
            payload={
                "event_id": str(event_id),
                "event_type": event_type,
                "schema_version": 1,
                "occurred_at": now.isoformat(),
                "correlation_id": str(order.correlation_id),
                "data": data,
            },
            created_at=now,
            next_retry_at=now,
        )
    )
