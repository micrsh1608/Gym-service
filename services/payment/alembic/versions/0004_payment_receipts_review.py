"""Add cash receipts and deduplicated verified callback evidence."""

import sqlalchemy as sa
from alembic import op

revision = "0004_payment_receipts_review"
down_revision = "0003_payment_methods_attempts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cash_receipts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("payment_order_id", sa.Uuid(), sa.ForeignKey("payment_orders.id"), nullable=False),
        sa.Column("receipt_no", sa.String(40), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("received_by", sa.Uuid(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.String(500)),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.UniqueConstraint("payment_order_id", name="uq_cash_receipts_order"),
        sa.UniqueConstraint("receipt_no", name="uq_cash_receipts_number"),
        sa.UniqueConstraint("idempotency_key", name="uq_cash_receipts_idempotency"),
        sa.CheckConstraint("amount_vnd > 0 AND amount_vnd <= 9999999999", name="ck_cash_receipts_amount"),
    )
    op.create_table(
        "payment_review_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("payment_order_id", sa.Uuid(), sa.ForeignKey("payment_orders.id"), nullable=False),
        sa.Column("payment_attempt_id", sa.Uuid(), sa.ForeignKey("payment_attempts.id"), nullable=False),
        sa.Column("reason", sa.String(40), nullable=False),
        sa.Column("provider_transaction_no", sa.String(100)),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("provider_response_code", sa.String(2), nullable=False),
        sa.Column("provider_transaction_status", sa.String(2), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("evidence_fingerprint", sa.String(64), nullable=False),
        sa.UniqueConstraint("payment_attempt_id", "evidence_fingerprint", name="uq_payment_review_records_evidence"),
        sa.CheckConstraint("amount_vnd > 0 AND amount_vnd <= 9999999999", name="ck_payment_review_records_amount"),
    )
    op.create_index(
        "ix_payment_review_records_order_observed", "payment_review_records", ["payment_order_id", "observed_at", "id"]
    )


def downgrade() -> None:
    raise RuntimeError("Downgrade would remove receipt and review history. Restore a verified pre-upgrade backup.")
