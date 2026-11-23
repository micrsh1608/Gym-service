from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


MAX_AMOUNT_VND = 9_999_999_999
MAX_DURATION_DAYS = 3650


def utc_now() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),
        CheckConstraint("role in ('ADMIN', 'STAFF', 'MEMBER')", name="ck_users_role"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(12), default="MEMBER")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    avatar_object_key: Mapped[str | None] = mapped_column(String(400))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Plan(Base):
    __tablename__ = "membership_plans"
    __table_args__ = (
        CheckConstraint(f"amount_vnd between 1 and {MAX_AMOUNT_VND}", name="ck_plans_amount"),
        CheckConstraint(
            f"duration_days between 1 and {MAX_DURATION_DAYS}", name="ck_plans_duration"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120))
    amount_vnd: Mapped[int] = mapped_column(BigInteger)
    duration_days: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("member_id", "idempotency_key", name="uq_subscriptions_member_key"),
        CheckConstraint(f"amount_vnd between 1 and {MAX_AMOUNT_VND}", name="ck_subscriptions_amount"),
        CheckConstraint(f"duration_days between 1 and {MAX_DURATION_DAYS}", name="ck_subscriptions_duration"),
        CheckConstraint("currency = 'VND'", name="ck_subscriptions_currency"),
        CheckConstraint(
            "(payment_status = 'PENDING_PAYMENT' and starts_at is null and ends_at is null) or "
            "(payment_status = 'PAID' and starts_at is not null and ends_at is not null and starts_at < ends_at)",
            name="ck_subscriptions_status_window",
        ),
        Index("ix_subscriptions_member_dates", "member_id", "starts_at", "ends_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    member_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    plan_id: Mapped[UUID] = mapped_column(ForeignKey("membership_plans.id"))
    idempotency_key: Mapped[UUID] = mapped_column(Uuid)
    plan_name_snapshot: Mapped[str] = mapped_column(String(120))
    amount_vnd: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3), default="VND")
    duration_days: Mapped[int] = mapped_column(Integer)
    payment_status: Mapped[str] = mapped_column(String(20), default="PENDING_PAYMENT")
    payment_order_id: Mapped[UUID | None] = mapped_column(Uuid, unique=True)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ProcessedEvent(Base):
    __tablename__ = "processed_events"

    event_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"))
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
