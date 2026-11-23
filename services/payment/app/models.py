from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, JSON, String, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class PaymentOrder(Base):
    __tablename__ = "payment_orders"
    __table_args__ = (
        UniqueConstraint("subscription_id", name="uq_payment_orders_subscription"),
        UniqueConstraint("idempotency_key", name="uq_payment_orders_idempotency"),
        CheckConstraint("amount_vnd > 0 AND amount_vnd <= 9999999999", name="ck_payment_orders_amount"),
        CheckConstraint("currency = 'VND'", name="ck_payment_orders_currency"),
        CheckConstraint("provider IN ('VNPAY', 'MOCK')", name="ck_payment_orders_provider"),
        CheckConstraint("status IN ('PENDING', 'PAID', 'FAILED')", name="ck_payment_orders_status"),
        CheckConstraint("(status = 'PAID') = (paid_at IS NOT NULL)", name="ck_payment_orders_paid_at"),
        Index("ix_payment_orders_member_created", "member_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    subscription_id: Mapped[UUID] = mapped_column(Uuid)
    member_id: Mapped[UUID] = mapped_column(Uuid)
    plan_id: Mapped[UUID] = mapped_column(Uuid)
    amount_vnd: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    provider: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(8), default="PENDING")
    idempotency_key: Mapped[UUID] = mapped_column(Uuid)
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    correlation_id: Mapped[UUID] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PaymentAttempt(Base):
    __tablename__ = "payment_attempts"
    __table_args__ = (
        UniqueConstraint("payment_order_id", name="uq_payment_attempts_order"),
        UniqueConstraint("txn_ref", name="uq_payment_attempts_txn_ref"),
        UniqueConstraint("provider", "provider_transaction_no", name="uq_payment_attempts_provider_transaction"),
        CheckConstraint("provider IN ('VNPAY', 'MOCK')", name="ck_payment_attempts_provider"),
        CheckConstraint("status IN ('PENDING', 'PAID', 'FAILED')", name="ck_payment_attempts_status"),
        CheckConstraint("expires_at > created_at", name="ck_payment_attempts_expiry"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    payment_order_id: Mapped[UUID] = mapped_column(ForeignKey("payment_orders.id"))
    txn_ref: Mapped[str] = mapped_column(String(100))
    provider: Mapped[str] = mapped_column(String(8))
    provider_transaction_no: Mapped[str | None] = mapped_column(String(100))
    provider_response_code: Mapped[str | None] = mapped_column(String(2))
    provider_transaction_status: Mapped[str | None] = mapped_column(String(2))
    last_callback_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_callback_transaction_no: Mapped[str | None] = mapped_column(String(100))
    review_reason: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(8), default="PENDING")
    checkout_url: Mapped[str] = mapped_column(String(2048))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("payment_order_id", "event_type", name="uq_outbox_events_order_type"),
        CheckConstraint("attempts >= 0", name="ck_outbox_events_attempts"),
        Index("ix_outbox_events_due", "published_at", "next_retry_at", "created_at"),
    )

    event_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    payment_order_id: Mapped[UUID] = mapped_column(ForeignKey("payment_orders.id"))
    event_type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    attempts: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_retry_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
