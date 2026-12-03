"""Allow SEPAY payment method in subscriptions while keeping legacy CASH/VNPAY/MOCK history intact."""

from alembic import op


revision = "0006_sepay_method"
down_revision = "0005_auth_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("subscriptions") as subscriptions:
        subscriptions.drop_constraint("ck_subscriptions_method", type_="check")
        subscriptions.create_check_constraint(
            "ck_subscriptions_method",
            "payment_method in ('LEGACY', 'CASH', 'VNPAY', 'MOCK', 'SEPAY')",
        )


def downgrade() -> None:
    with op.batch_alter_table("subscriptions") as subscriptions:
        subscriptions.drop_constraint("ck_subscriptions_method", type_="check")
        subscriptions.create_check_constraint(
            "ck_subscriptions_method",
            "payment_method in ('LEGACY', 'CASH', 'VNPAY', 'MOCK')",
        )
