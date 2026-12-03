from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, JSON, String, UniqueConstraint, Uuid, text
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
        CheckConstraint("provider IN ('VNPAY', 'CASH', 'MOCK', 'SEPAY')", name="ck_payment_orders_provider"),
        CheckConstraint("status IN ('PENDING', 'REVIEW', 'PAID', 'FAILED', 'CANCELLED')", name="ck_payment_orders_status"),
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
    status: Mapped[str] = mapped_column(String(9), default="PENDING")
    idempotency_key: Mapped[UUID] = mapped_column(Uuid)
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    correlation_id: Mapped[UUID] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PaymentAttempt(Base):
    __tablename__ = "payment_attempts"
    __table_args__ = (
        UniqueConstraint("txn_ref", name="uq_payment_attempts_txn_ref"),
        UniqueConstraint("provider", "provider_transaction_no", name="uq_payment_attempts_provider_transaction"),
        CheckConstraint("provider IN ('VNPAY', 'MOCK', 'SEPAY')", name="ck_payment_attempts_provider"),
        CheckConstraint("status IN ('PENDING', 'REVIEW', 'PAID', 'FAILED')", name="ck_payment_attempts_status"),
        CheckConstraint("expires_at > created_at", name="ck_payment_attempts_expiry"),
        Index("ix_payment_attempts_order_created", "payment_order_id", "created_at", "id"),
        Index(
            "uq_payment_attempts_active_order",
            "payment_order_id",
            unique=True,
            postgresql_where=text("status IN ('PENDING', 'REVIEW')"),
            sqlite_where=text("status IN ('PENDING', 'REVIEW')"),
        ),
        Index(
            "uq_payment_attempts_paid_order",
            "payment_order_id",
            unique=True,
            postgresql_where=text("status = 'PAID'"),
            sqlite_where=text("status = 'PAID'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    payment_order_id: Mapped[UUID] = mapped_column(ForeignKey("payment_orders.id"))
    txn_ref: Mapped[str] = mapped_column(String(100))
    provider: Mapped[str] = mapped_column(String(8))
    provider_transaction_no: Mapped[str | None] = mapped_column(String(100))
    provider_response_code: Mapped[str | None] = mapped_column(String(2))
    provider_transaction_status: Mapped[str | None] = mapped_column(String(2))
    provider_transaction_date: Mapped[str | None] = mapped_column(String(14))
    last_callback_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_callback_transaction_no: Mapped[str | None] = mapped_column(String(100))
    last_reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_reconcile_outcome: Mapped[str | None] = mapped_column(String(32))
    last_reconcile_request_id: Mapped[str | None] = mapped_column(String(32))
    review_reason: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(8), default="PENDING")
    checkout_url: Mapped[str] = mapped_column(String(2048))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SepayAttemptDetail(Base):
    __tablename__ = "sepay_attempt_details"
    __table_args__ = (
        UniqueConstraint("payment_attempt_id", name="uq_sepay_attempt_details_attempt"),
        UniqueConstraint("payment_code", name="uq_sepay_attempt_details_code"),
        CheckConstraint("amount_vnd > 0 AND amount_vnd <= 9999999999", name="ck_sepay_attempt_amount"),
        CheckConstraint("mode IN ('test', 'live')", name="ck_sepay_attempt_mode"),
        CheckConstraint("expires_at > created_at", name="ck_sepay_attempt_expiry"),
        Index("ix_sepay_attempt_details_order", "payment_order_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    payment_attempt_id: Mapped[UUID] = mapped_column(ForeignKey("payment_attempts.id", ondelete="CASCADE"))
    payment_order_id: Mapped[UUID] = mapped_column(ForeignKey("payment_orders.id", ondelete="CASCADE"))
    payment_code: Mapped[str] = mapped_column(String(32))
    bank_code: Mapped[str] = mapped_column(String(32))
    bank_account: Mapped[str] = mapped_column(String(64))
    account_holder: Mapped[str] = mapped_column(String(120))
    amount_vnd: Mapped[int] = mapped_column(BigInteger)
    mode: Mapped[str] = mapped_column(String(16), default="test", server_default=text("'test'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SepayTransactionObservation(Base):
    __tablename__ = "sepay_transaction_observations"
    __table_args__ = (
        UniqueConstraint("source", "source_tx_id", name="uq_sepay_obs_source_tx"),
        CheckConstraint("source IN ('WEBHOOK', 'API_V2')", name="ck_sepay_obs_source"),
        CheckConstraint("amount_vnd >= 0 AND amount_vnd <= 9999999999", name="ck_sepay_obs_amount"),
        Index("ix_sepay_obs_order", "payment_order_id", "observed_at"),
        Index("ix_sepay_obs_code", "payment_code"),
        Index("ix_sepay_obs_canonical", "canonical_match_key"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    source: Mapped[str] = mapped_column(String(16))
    source_tx_id: Mapped[str] = mapped_column(String(128))
    payment_order_id: Mapped[UUID | None] = mapped_column(ForeignKey("payment_orders.id"))
    payment_attempt_id: Mapped[UUID | None] = mapped_column(ForeignKey("payment_attempts.id"))
    bank_code: Mapped[str | None] = mapped_column(String(64))
    account_number: Mapped[str | None] = mapped_column(String(64))
    transfer_type: Mapped[str] = mapped_column(String(16))
    amount_vnd: Mapped[int] = mapped_column(BigInteger)
    payment_code: Mapped[str | None] = mapped_column(String(64))
    reference_code: Mapped[str | None] = mapped_column(String(128))
    content_summary: Mapped[str | None] = mapped_column(String(255))
    transaction_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    canonical_match_key: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(String(64))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CashReceipt(Base):
    __tablename__ = "cash_receipts"
    __table_args__ = (
        UniqueConstraint("payment_order_id", name="uq_cash_receipts_order"),
        UniqueConstraint("receipt_no", name="uq_cash_receipts_number"),
        UniqueConstraint("idempotency_key", name="uq_cash_receipts_idempotency"),
        CheckConstraint("amount_vnd > 0 AND amount_vnd <= 9999999999", name="ck_cash_receipts_amount"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    payment_order_id: Mapped[UUID] = mapped_column(ForeignKey("payment_orders.id"))
    receipt_no: Mapped[str] = mapped_column(String(40))
    amount_vnd: Mapped[int] = mapped_column(BigInteger)
    received_by: Mapped[UUID] = mapped_column(Uuid)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(String(500))
    idempotency_key: Mapped[UUID] = mapped_column(Uuid)
    request_fingerprint: Mapped[str] = mapped_column(String(64))


class PaymentReviewRecord(Base):
    __tablename__ = "payment_review_records"
    __table_args__ = (
        UniqueConstraint("payment_attempt_id", "evidence_fingerprint", name="uq_payment_review_records_evidence"),
        CheckConstraint("amount_vnd > 0 AND amount_vnd <= 9999999999", name="ck_payment_review_records_amount"),
        CheckConstraint(
            "source IN ('IPN', 'QUERYDR', 'SYSTEM', 'SEPAY_WEBHOOK', 'SEPAY_API')",
            name="ck_payment_review_records_source",
        ),
        CheckConstraint(
            "resolution_status IN ('UNRESOLVED', 'ACKNOWLEDGED', 'RESOLVED_WITH_EVIDENCE')",
            name="ck_payment_review_records_resolution_status",
        ),
        CheckConstraint(
            "(resolution_status = 'UNRESOLVED' AND resolved_at IS NULL AND resolved_by IS NULL "
            "AND resolution_note IS NULL AND resolution_evidence_ref IS NULL) OR "
            "(resolution_status = 'ACKNOWLEDGED' AND resolved_at IS NOT NULL AND resolved_by IS NOT NULL "
            "AND resolution_note IS NOT NULL) OR "
            "(resolution_status = 'RESOLVED_WITH_EVIDENCE' AND resolved_at IS NOT NULL AND resolved_by IS NOT NULL "
            "AND resolution_note IS NOT NULL AND resolution_evidence_ref IS NOT NULL)",
            name="ck_payment_review_records_resolution_fields",
        ),
        Index("ix_payment_review_records_order_observed", "payment_order_id", "observed_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    payment_order_id: Mapped[UUID] = mapped_column(ForeignKey("payment_orders.id"))
    payment_attempt_id: Mapped[UUID] = mapped_column(ForeignKey("payment_attempts.id"))
    source: Mapped[str] = mapped_column(String(16), default="IPN", server_default=text("'IPN'"))
    reason: Mapped[str] = mapped_column(String(40))
    provider_transaction_no: Mapped[str | None] = mapped_column(String(100))
    amount_vnd: Mapped[int] = mapped_column(BigInteger)
    provider_response_code: Mapped[str] = mapped_column(String(2))
    provider_transaction_status: Mapped[str] = mapped_column(String(2))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    evidence_fingerprint: Mapped[str] = mapped_column(String(64))
    resolution_status: Mapped[str] = mapped_column(
        String(24), default="UNRESOLVED", server_default=text("'UNRESOLVED'")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[UUID | None] = mapped_column(Uuid)
    resolution_note: Mapped[str | None] = mapped_column(String(500))
    resolution_evidence_ref: Mapped[str | None] = mapped_column(String(120))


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


class PaymentAuditLog(Base):
    __tablename__ = "payment_audit_logs"
    __table_args__ = (
        Index("ix_payment_audit_created", "created_at", "id"),
        Index("ix_payment_audit_resource", "resource_type", "resource_id"),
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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
