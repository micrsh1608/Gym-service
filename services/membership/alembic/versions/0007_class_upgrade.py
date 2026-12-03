"""Add upgrade_target_subscription_id to support immediate +50,000 VND class access upgrades."""

import sqlalchemy as sa
from alembic import op


revision = "0007_class_upgrade"
down_revision = "0006_sepay_method"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("subscriptions") as subscriptions:
        subscriptions.add_column(sa.Column("upgrade_target_subscription_id", sa.Uuid(), nullable=True))
        subscriptions.create_foreign_key(
            "fk_subscriptions_upgrade_target",
            "subscriptions",
            ["upgrade_target_subscription_id"],
            ["id"],
        )
        subscriptions.create_index("ix_subscriptions_upgrade_target", ["upgrade_target_subscription_id"])


def downgrade() -> None:
    with op.batch_alter_table("subscriptions") as subscriptions:
        subscriptions.drop_index("ix_subscriptions_upgrade_target")
        subscriptions.drop_constraint("fk_subscriptions_upgrade_target", type_="foreignkey")
        subscriptions.drop_column("upgrade_target_subscription_id")
