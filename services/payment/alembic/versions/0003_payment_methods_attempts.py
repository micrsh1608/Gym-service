"""Allow cash orders, explicit review and safe checkout attempts."""

import sqlalchemy as sa
from alembic import op

revision = "0003_payment_methods_attempts"
down_revision = "0002_payment_review_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("payment_orders") as batch:
        batch.drop_constraint("ck_payment_orders_provider", type_="check")
        batch.drop_constraint("ck_payment_orders_status", type_="check")
        batch.alter_column("status", existing_type=sa.String(8), type_=sa.String(9), existing_nullable=False)
        batch.create_check_constraint("ck_payment_orders_provider", "provider IN ('VNPAY', 'CASH', 'MOCK')")
        batch.create_check_constraint(
            "ck_payment_orders_status", "status IN ('PENDING', 'REVIEW', 'PAID', 'FAILED', 'CANCELLED')"
        )

    with op.batch_alter_table("payment_attempts") as batch:
        batch.drop_constraint("uq_payment_attempts_order", type_="unique")
        batch.drop_constraint("ck_payment_attempts_status", type_="check")
        batch.create_check_constraint("ck_payment_attempts_status", "status IN ('PENDING', 'REVIEW', 'PAID', 'FAILED')")

    active = sa.text("status IN ('PENDING', 'REVIEW')")
    paid = sa.text("status = 'PAID'")
    op.create_index(
        "uq_payment_attempts_active_order", "payment_attempts", ["payment_order_id"],
        unique=True, postgresql_where=active, sqlite_where=active,
    )
    op.create_index(
        "uq_payment_attempts_paid_order", "payment_attempts", ["payment_order_id"],
        unique=True, postgresql_where=paid, sqlite_where=paid,
    )
    op.create_index("ix_payment_attempts_order_created", "payment_attempts", ["payment_order_id", "created_at", "id"])

    # RC1 recorded the reason for verified unresolved callbacks without a REVIEW state.
    op.execute(
        "UPDATE payment_attempts SET status = 'REVIEW' "
        "WHERE status = 'PENDING' AND provider = 'VNPAY' AND review_reason IS NOT NULL"
    )
    op.execute(
        "UPDATE payment_orders SET status = 'REVIEW' WHERE status = 'PENDING' AND provider = 'VNPAY' "
        "AND id IN (SELECT payment_order_id FROM payment_attempts WHERE status = 'REVIEW')"
    )


def downgrade() -> None:
    raise RuntimeError("This payment history cannot be safely represented in RC1. Restore a verified pre-upgrade backup.")
