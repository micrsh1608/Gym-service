"""Add SePay VietQR provider support, attempt details, and normalized transaction observations."""

import sqlalchemy as sa
from alembic import op


revision = "0006_sepay"
down_revision = "0005_querydr_review_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("payment_orders") as orders:
        orders.drop_constraint("ck_payment_orders_provider", type_="check")
        orders.create_check_constraint(
            "ck_payment_orders_provider",
            "provider IN ('VNPAY', 'CASH', 'MOCK', 'SEPAY')",
        )

    with op.batch_alter_table("payment_attempts") as attempts:
        attempts.drop_constraint("ck_payment_attempts_provider", type_="check")
        attempts.create_check_constraint(
            "ck_payment_attempts_provider",
            "provider IN ('VNPAY', 'MOCK', 'SEPAY')",
        )

    with op.batch_alter_table("payment_review_records") as review:
        review.drop_constraint("ck_payment_review_records_source", type_="check")
        review.create_check_constraint(
            "ck_payment_review_records_source",
            "source IN ('IPN', 'QUERYDR', 'SYSTEM', 'SEPAY_WEBHOOK', 'SEPAY_API')",
        )

    op.create_table(
        "sepay_attempt_details",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "payment_attempt_id",
            sa.Uuid(),
            sa.ForeignKey("payment_attempts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "payment_order_id",
            sa.Uuid(),
            sa.ForeignKey("payment_orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("payment_code", sa.String(32), nullable=False),
        sa.Column("bank_code", sa.String(32), nullable=False),
        sa.Column("bank_account", sa.String(64), nullable=False),
        sa.Column("account_holder", sa.String(120), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False, server_default=sa.text("'test'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("payment_attempt_id", name="uq_sepay_attempt_details_attempt"),
        sa.UniqueConstraint("payment_code", name="uq_sepay_attempt_details_code"),
        sa.CheckConstraint("amount_vnd > 0 AND amount_vnd <= 9999999999", name="ck_sepay_attempt_amount"),
        sa.CheckConstraint("mode IN ('test', 'live')", name="ck_sepay_attempt_mode"),
        sa.CheckConstraint("expires_at > created_at", name="ck_sepay_attempt_expiry"),
    )
    op.create_index("ix_sepay_attempt_details_order", "sepay_attempt_details", ["payment_order_id"])

    op.create_table(
        "sepay_transaction_observations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("source_tx_id", sa.String(128), nullable=False),
        sa.Column("payment_order_id", sa.Uuid(), sa.ForeignKey("payment_orders.id"), nullable=True),
        sa.Column("payment_attempt_id", sa.Uuid(), sa.ForeignKey("payment_attempts.id"), nullable=True),
        sa.Column("bank_code", sa.String(64), nullable=True),
        sa.Column("account_number", sa.String(64), nullable=True),
        sa.Column("transfer_type", sa.String(16), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("payment_code", sa.String(64), nullable=True),
        sa.Column("reference_code", sa.String(128), nullable=True),
        sa.Column("content_summary", sa.String(255), nullable=True),
        sa.Column("transaction_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("canonical_match_key", sa.String(64), nullable=True),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("reason", sa.String(64), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source", "source_tx_id", name="uq_sepay_obs_source_tx"),
        sa.CheckConstraint("source IN ('WEBHOOK', 'API_V2')", name="ck_sepay_obs_source"),
        sa.CheckConstraint("amount_vnd >= 0 AND amount_vnd <= 9999999999", name="ck_sepay_obs_amount"),
    )
    op.create_index("ix_sepay_obs_order", "sepay_transaction_observations", ["payment_order_id", "observed_at"])
    op.create_index("ix_sepay_obs_code", "sepay_transaction_observations", ["payment_code"])
    op.create_index("ix_sepay_obs_canonical", "sepay_transaction_observations", ["canonical_match_key"])


def downgrade() -> None:
    raise RuntimeError("Downgrade would remove SePay payment records and evidence. Restore a verified backup.")
