"""Create payment orders, attempts, and the transactional outbox."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_payment_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payment_orders",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("plan_id", sa.Uuid(), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("provider", sa.String(8), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("correlation_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("subscription_id", name="uq_payment_orders_subscription"),
        sa.UniqueConstraint("idempotency_key", name="uq_payment_orders_idempotency"),
        sa.CheckConstraint("amount_vnd > 0 AND amount_vnd <= 9999999999", name="ck_payment_orders_amount"),
        sa.CheckConstraint("currency = 'VND'", name="ck_payment_orders_currency"),
        sa.CheckConstraint("provider IN ('VNPAY', 'MOCK')", name="ck_payment_orders_provider"),
        sa.CheckConstraint("status IN ('PENDING', 'PAID', 'FAILED')", name="ck_payment_orders_status"),
        sa.CheckConstraint("(status = 'PAID') = (paid_at IS NOT NULL)", name="ck_payment_orders_paid_at"),
    )
    op.create_index("ix_payment_orders_member_created", "payment_orders", ["member_id", "created_at", "id"])

    op.create_table(
        "payment_attempts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("payment_order_id", sa.Uuid(), sa.ForeignKey("payment_orders.id"), nullable=False),
        sa.Column("txn_ref", sa.String(100), nullable=False),
        sa.Column("provider", sa.String(8), nullable=False),
        sa.Column("provider_transaction_no", sa.String(100)),
        sa.Column("provider_response_code", sa.String(2)),
        sa.Column("provider_transaction_status", sa.String(2)),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("checkout_url", sa.String(2048), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("payment_order_id", name="uq_payment_attempts_order"),
        sa.UniqueConstraint("txn_ref", name="uq_payment_attempts_txn_ref"),
        sa.UniqueConstraint("provider", "provider_transaction_no", name="uq_payment_attempts_provider_transaction"),
        sa.CheckConstraint("provider IN ('VNPAY', 'MOCK')", name="ck_payment_attempts_provider"),
        sa.CheckConstraint("status IN ('PENDING', 'PAID', 'FAILED')", name="ck_payment_attempts_status"),
        sa.CheckConstraint("expires_at > created_at", name="ck_payment_attempts_expiry"),
    )

    op.create_table(
        "outbox_events",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("payment_order_id", sa.Uuid(), sa.ForeignKey("payment_orders.id"), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("payment_order_id", "event_type", name="uq_outbox_events_order_type"),
        sa.CheckConstraint("attempts >= 0", name="ck_outbox_events_attempts"),
    )
    op.create_index("ix_outbox_events_due", "outbox_events", ["published_at", "next_retry_at", "created_at"])


def downgrade() -> None:
    op.drop_table("outbox_events")
    op.drop_table("payment_attempts")
    op.drop_table("payment_orders")
