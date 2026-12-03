from datetime import UTC, date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    JSON,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    func,
    insert,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine.default import DefaultExecutionContext
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


MAX_AMOUNT_VND = 9_999_999_999
MAX_DURATION_DAYS = 3650
MAX_BOOKING_ADVANCE_DAYS = 365
MAX_FUTURE_BOOKINGS = 100


def default_plan_advance_days(context: DefaultExecutionContext) -> int:
    return 7 if context.get_current_parameters().get("allows_group_classes", True) else 0


def default_plan_max_future(context: DefaultExecutionContext) -> int:
    return 3 if context.get_current_parameters().get("allows_group_classes", True) else 0


def default_plan_allows_waitlist(context: DefaultExecutionContext) -> bool:
    return bool(context.get_current_parameters().get("allows_group_classes", True))


def default_sub_advance_days(context: DefaultExecutionContext) -> int | None:
    return 7 if context.get_current_parameters().get("allows_classes_snapshot", True) else 0


def default_sub_max_future(context: DefaultExecutionContext) -> int | None:
    return 3 if context.get_current_parameters().get("allows_classes_snapshot", True) else 0


def default_sub_allows_waitlist(context: DefaultExecutionContext) -> bool:
    return bool(context.get_current_parameters().get("allows_classes_snapshot", True))


def default_sub_fulfillment_status(context: DefaultExecutionContext) -> str:
    return "FULFILLED" if context.get_current_parameters().get("payment_status", "PENDING_PAYMENT") == "PAID" else "PENDING"


def utc_now() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class Base(DeclarativeBase):
    pass


member_code_numbers = Table(
    "member_code_numbers",
    Base.metadata,
    Column(
        "number",
        BigInteger().with_variant(Integer(), "sqlite"),
        Identity(maxvalue=999_999_999_999_999_999),
        primary_key=True,
    ),
    sqlite_autoincrement=True,
)


def allocate_member_code(context: DefaultExecutionContext) -> str | None:
    if context.get_current_parameters().get("role", "MEMBER") != "MEMBER":
        return None
    number = context.connection.execute(
        insert(member_code_numbers).returning(member_code_numbers.c.number)
    ).scalar_one()
    return f"GF{number:06d}"


def purchase_creator(context: DefaultExecutionContext) -> UUID:
    return context.get_current_parameters()["member_id"]


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),
        CheckConstraint("role in ('ADMIN', 'STAFF', 'MEMBER')", name="ck_users_role"),
        UniqueConstraint("member_code", name="uq_users_member_code"),
        CheckConstraint("role <> 'MEMBER' or member_code is not null", name="ck_users_member_code"),
        CheckConstraint("token_version >= 1", name="ck_users_token_version"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(12), default="MEMBER")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    avatar_object_key: Mapped[str | None] = mapped_column(String(400))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    member_code: Mapped[str | None] = mapped_column(String(20), default=allocate_member_code)
    phone: Mapped[str | None] = mapped_column(String(20))
    date_of_birth: Mapped[date | None] = mapped_column(Date())
    token_version: Mapped[int] = mapped_column(Integer(), default=1, server_default=text("1"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    must_change_password: Mapped[bool] = mapped_column(Boolean(), default=False, server_default=false())
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    email_verification_required: Mapped[bool] = mapped_column(Boolean(), default=False, server_default=false())
    email_notifications_enabled: Mapped[bool] = mapped_column(Boolean(), default=True, server_default=true())


class AuthIdentity(Base):
    __tablename__ = "auth_identities"
    __table_args__ = (
        CheckConstraint("provider in ('google')", name="ck_auth_identities_provider"),
        UniqueConstraint("provider", "subject", name="uq_auth_identities_provider_subject"),
        UniqueConstraint("user_id", "provider", name="uq_auth_identities_user_provider"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(32))
    subject: Mapped[str] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(254))
    hosted_domain: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class AuthActionToken(Base):
    __tablename__ = "auth_action_tokens"
    __table_args__ = (
        CheckConstraint("purpose in ('EMAIL_VERIFY', 'PASSWORD_RESET')", name="ck_auth_action_tokens_purpose"),
        UniqueConstraint("token_hash", name="uq_auth_action_tokens_hash"),
        Index("ix_auth_action_tokens_user_purpose", "user_id", "purpose"),
        Index("ix_auth_action_tokens_expires", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    purpose: Mapped[str] = mapped_column(String(32))
    token_hash: Mapped[str] = mapped_column(String(64))
    target_email: Mapped[str | None] = mapped_column(String(254))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        Index("ix_auth_sessions_user", "user_id", "revoked_at"),
        Index("ix_auth_sessions_family", "family_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    family_id: Mapped[UUID] = mapped_column(Uuid, default=uuid4)
    user_agent: Mapped[str | None] = mapped_column(String(255))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revocation_reason: Mapped[str | None] = mapped_column(String(64))


class AuthRefreshToken(Base):
    __tablename__ = "auth_refresh_tokens"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_auth_refresh_tokens_hash"),
        Index("ix_auth_refresh_tokens_session", "session_id"),
        Index("ix_auth_refresh_tokens_family", "family_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(ForeignKey("auth_sessions.id", ondelete="CASCADE"))
    family_id: Mapped[UUID] = mapped_column(Uuid)
    parent_id: Mapped[UUID | None] = mapped_column(ForeignKey("auth_refresh_tokens.id", ondelete="SET NULL"))
    token_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GoogleAuthChallenge(Base):
    __tablename__ = "google_auth_challenges"
    __table_args__ = (
        UniqueConstraint("nonce_hash", name="uq_google_challenges_nonce"),
        UniqueConstraint("cookie_hash", name="uq_google_challenges_cookie"),
        Index("ix_google_challenges_expires", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    nonce_hash: Mapped[str] = mapped_column(String(64))
    cookie_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Plan(Base):
    __tablename__ = "membership_plans"
    __table_args__ = (
        CheckConstraint(f"amount_vnd between 1 and {MAX_AMOUNT_VND}", name="ck_plans_amount"),
        CheckConstraint(
            f"duration_days between 1 and {MAX_DURATION_DAYS}", name="ck_plans_duration"
        ),
        CheckConstraint("not allows_group_classes or allows_gym", name="ck_plans_benefits"),
        CheckConstraint("not is_active or allows_gym", name="ck_plans_active_benefits"),
        CheckConstraint(
            f"(not allows_group_classes and booking_advance_days = 0 and max_future_bookings = 0 and not allows_waitlist) or "
            f"(allows_group_classes and booking_advance_days between 1 and {MAX_BOOKING_ADVANCE_DAYS} "
            f"and max_future_bookings between 1 and {MAX_FUTURE_BOOKINGS})",
            name="ck_plans_class_entitlements",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120))
    amount_vnd: Mapped[int] = mapped_column(BigInteger)
    duration_days: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    description: Mapped[str] = mapped_column(Text(), default="", server_default=text("''"))
    allows_gym: Mapped[bool] = mapped_column(Boolean(), default=True, server_default=true())
    allows_group_classes: Mapped[bool] = mapped_column(Boolean(), default=True, server_default=true())
    booking_advance_days: Mapped[int] = mapped_column(
        Integer(), default=default_plan_advance_days, server_default=text("0")
    )
    max_future_bookings: Mapped[int] = mapped_column(
        Integer(), default=default_plan_max_future, server_default=text("0")
    )
    allows_waitlist: Mapped[bool] = mapped_column(
        Boolean(), default=default_plan_allows_waitlist, server_default=false()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), onupdate=utc_now,
    )


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("member_id", "idempotency_key", name="uq_subscriptions_member_key"),
        CheckConstraint(f"amount_vnd between 1 and {MAX_AMOUNT_VND}", name="ck_subscriptions_amount"),
        CheckConstraint(f"duration_days between 1 and {MAX_DURATION_DAYS}", name="ck_subscriptions_duration"),
        CheckConstraint("currency = 'VND'", name="ck_subscriptions_currency"),
        CheckConstraint("payment_method in ('LEGACY', 'CASH', 'VNPAY', 'MOCK', 'SEPAY')", name="ck_subscriptions_method"),
        CheckConstraint("not allows_classes_snapshot or allows_gym_snapshot", name="ck_subscriptions_benefits"),
        CheckConstraint(
            f"(not allows_classes_snapshot and booking_advance_days_snapshot = 0 "
            f"and max_future_bookings_snapshot = 0 and not allows_waitlist_snapshot) or "
            f"(allows_classes_snapshot and (booking_advance_days_snapshot is null or booking_advance_days_snapshot between 1 and {MAX_BOOKING_ADVANCE_DAYS}) "
            f"and (max_future_bookings_snapshot is null or max_future_bookings_snapshot between 1 and {MAX_FUTURE_BOOKINGS}))",
            name="ck_subscriptions_class_entitlements",
        ),
        CheckConstraint(
            "fulfillment_status in ('PENDING', 'FULFILLED', 'REQUIRES_REVIEW', 'RESOLVED')",
            name="ck_subscriptions_fulfillment_status",
        ),
        CheckConstraint(
            "(fulfillment_status = 'RESOLVED' and fulfillment_resolved_at is not null "
            "and fulfillment_resolved_by is not null and fulfillment_resolution_note is not null) or "
            "(fulfillment_status <> 'RESOLVED' and fulfillment_resolved_at is null "
            "and fulfillment_resolved_by is null and fulfillment_resolution_note is null)",
            name="ck_subscriptions_fulfillment_resolution",
        ),
        CheckConstraint(
            "(payment_status in ('PENDING_PAYMENT', 'PAYMENT_FAILED', 'CANCELLED') "
            "and starts_at is null and ends_at is null) or "
            "(payment_status = 'PAID' and fulfillment_status = 'FULFILLED' "
            "and starts_at is not null and ends_at is not null and starts_at < ends_at) or "
            "(payment_status = 'PAID' and fulfillment_status in ('REQUIRES_REVIEW', 'RESOLVED') "
            "and starts_at is null and ends_at is null)",
            name="ck_subscriptions_status_window",
        ),
        CheckConstraint(
            "(payment_status = 'CANCELLED' and cancelled_at is not null) or "
            "(payment_status <> 'CANCELLED' and cancelled_at is null)",
            name="ck_subscriptions_cancellation_time",
        ),
        Index("ix_subscriptions_member_dates", "member_id", "starts_at", "ends_at"),
        Index("ix_subscriptions_upgrade_target", "upgrade_target_subscription_id"),
        Index("ix_subscriptions_fulfillment_status", "fulfillment_status", "created_at"),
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
    payment_method: Mapped[str] = mapped_column(String(12), default="LEGACY", server_default=text("'LEGACY'"))
    allows_gym_snapshot: Mapped[bool] = mapped_column(Boolean(), default=True, server_default=true())
    allows_classes_snapshot: Mapped[bool] = mapped_column(Boolean(), default=True, server_default=true())
    booking_advance_days_snapshot: Mapped[int | None] = mapped_column(
        Integer(), default=default_sub_advance_days, nullable=True
    )
    max_future_bookings_snapshot: Mapped[int | None] = mapped_column(
        Integer(), default=default_sub_max_future, nullable=True
    )
    allows_waitlist_snapshot: Mapped[bool] = mapped_column(
        Boolean(), default=default_sub_allows_waitlist, server_default=false()
    )
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id", name="fk_subscriptions_created_by"), default=purchase_creator)
    upgrade_target_subscription_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("subscriptions.id", name="fk_subscriptions_upgrade_target"), nullable=True
    )
    fulfillment_status: Mapped[str] = mapped_column(
        String(20), default=default_sub_fulfillment_status, server_default=text("'PENDING'")
    )
    fulfillment_reason: Mapped[str | None] = mapped_column(String(160))
    fulfillment_resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fulfillment_resolved_by: Mapped[UUID | None] = mapped_column(Uuid)
    fulfillment_resolution_note: Mapped[str | None] = mapped_column(String(500))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_reason: Mapped[str | None] = mapped_column(String(160))


class ProcessedEvent(Base):
    __tablename__ = "processed_events"
    __table_args__ = (
        CheckConstraint(
            "event_type in ('payment.succeeded', 'payment.failed', 'payment.cancelled')",
            name="ck_processed_events_type",
        ),
    )

    event_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    subscription_id: Mapped[UUID] = mapped_column(ForeignKey("subscriptions.id"))
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    event_type: Mapped[str] = mapped_column(String(30), default="payment.succeeded", server_default=text("'payment.succeeded'"))


class LoginRateLimit(Base):
    __tablename__ = "login_rate_limits"
    __table_args__ = (
        CheckConstraint("scope in ('ACCOUNT_IP', 'IP', 'ACTION_EMAIL', 'ACTION_IP')", name="ck_login_rate_limits_scope"),
        CheckConstraint("attempts >= 0", name="ck_login_rate_limits_attempts"),
        Index("ix_login_rate_limits_blocked", "blocked_until"),
    )

    bucket_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    scope: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer(), default=0)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class MembershipAuditLog(Base):
    __tablename__ = "membership_audit_logs"
    __table_args__ = (
        Index("ix_membership_audit_created", "created_at", "id"),
        Index("ix_membership_audit_resource", "resource_type", "resource_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    actor_id: Mapped[UUID | None] = mapped_column(Uuid)
    actor_role: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(64))
    resource_type: Mapped[str] = mapped_column(String(40))
    resource_id: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(500))
    before_state: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    after_state: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    correlation_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("dedup_key", name="uq_notifications_dedup_key"),
        Index("ix_notifications_member_created", "member_id", "created_at", "id"),
        Index("ix_notifications_member_unread", "member_id", "read_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    member_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", name="fk_notifications_member_id", ondelete="CASCADE"))
    notification_type: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text())
    action_route: Mapped[str | None] = mapped_column(String(200))
    dedup_key: Mapped[str] = mapped_column(String(160))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class NotificationDelivery(Base):
    __tablename__ = "notification_deliveries"
    __table_args__ = (
        CheckConstraint("channel in ('IN_APP', 'EMAIL')", name="ck_notification_deliveries_channel"),
        CheckConstraint("status in ('PENDING', 'SENT', 'SKIPPED', 'FAILED')", name="ck_notification_deliveries_status"),
        CheckConstraint("attempts >= 0", name="ck_notification_deliveries_attempts"),
        UniqueConstraint("notification_id", "channel", name="uq_delivery_notification_channel"),
        Index("ix_deliveries_pending", "channel", "status", "next_retry_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    notification_id: Mapped[UUID] = mapped_column(
        ForeignKey("notifications.id", name="fk_deliveries_notification_id", ondelete="CASCADE")
    )
    channel: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(24), default="PENDING", server_default=text("'PENDING'"))
    attempts: Mapped[int] = mapped_column(Integer(), default=0, server_default=text("0"))
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class MemberPolicyConsent(Base):
    __tablename__ = "member_policy_consents"
    __table_args__ = (
        CheckConstraint(
            "source in ('REGISTER', 'GOOGLE_REGISTER', 'PURCHASE_PROMPT', 'POLICY_PAGE')",
            name="ck_policy_consents_source",
        ),
        UniqueConstraint("member_id", "policy_version", name="uq_policy_consent_member_version"),
        Index("ix_policy_consent_member", "member_id", "accepted_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    member_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", name="fk_policy_consents_member_id", ondelete="CASCADE"))
    policy_version: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(32))
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
