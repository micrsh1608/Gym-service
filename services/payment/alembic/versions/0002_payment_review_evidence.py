"""Retain verified callback details for reconciliation."""

import sqlalchemy as sa
from alembic import op

revision = "0002_payment_review_evidence"
down_revision = "0001_payment_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payment_attempts", sa.Column("last_callback_at", sa.DateTime(timezone=True)))
    op.add_column("payment_attempts", sa.Column("last_callback_transaction_no", sa.String(100)))
    op.add_column("payment_attempts", sa.Column("review_reason", sa.String(40)))


def downgrade() -> None:
    op.drop_column("payment_attempts", "review_reason")
    op.drop_column("payment_attempts", "last_callback_transaction_no")
    op.drop_column("payment_attempts", "last_callback_at")
