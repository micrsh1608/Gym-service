"""Add plan entitlements, purchase snapshots, and terminal event support."""

import sqlalchemy as sa
from alembic import op


revision = "0003_plan_benefits_and_purchase"
down_revision = "0002_member_profile_and_auth"
branch_labels = None
depends_on = None


LEGACY_STATUS_WINDOW = (
    "(payment_status = 'PENDING_PAYMENT' and starts_at is null and ends_at is null) or "
    "(payment_status = 'PAID' and starts_at is not null and ends_at is not null and starts_at < ends_at)"
)
STATUS_WINDOW = (
    "(payment_status in ('PENDING_PAYMENT', 'PAYMENT_FAILED', 'CANCELLED') "
    "and starts_at is null and ends_at is null) or "
    "(payment_status = 'PAID' and starts_at is not null and ends_at is not null and starts_at < ends_at)"
)


def upgrade() -> None:
    # RC1 allowed every active entitlement to be used for both gym and classes.
    with op.batch_alter_table("membership_plans") as plans:
        plans.add_column(sa.Column("description", sa.Text(), server_default=sa.text("''"), nullable=False))
        plans.add_column(sa.Column("allows_gym", sa.Boolean(), server_default=sa.true(), nullable=False))
        plans.add_column(sa.Column("allows_group_classes", sa.Boolean(), server_default=sa.true(), nullable=False))
        plans.add_column(sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
        plans.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
        plans.create_check_constraint("ck_plans_benefits", "not allows_group_classes or allows_gym")

    op.add_column("subscriptions", sa.Column("created_by", sa.Uuid()))
    op.execute(sa.text("UPDATE subscriptions SET created_by = member_id"))
    with op.batch_alter_table("subscriptions") as purchases:
        # The payment database owns the true historical provider.
        purchases.add_column(sa.Column("payment_method", sa.String(12), server_default=sa.text("'LEGACY'"), nullable=False))
        purchases.add_column(sa.Column("allows_gym_snapshot", sa.Boolean(), server_default=sa.true(), nullable=False))
        purchases.add_column(sa.Column("allows_classes_snapshot", sa.Boolean(), server_default=sa.true(), nullable=False))
        purchases.add_column(sa.Column("cancelled_at", sa.DateTime(timezone=True)))
        purchases.add_column(sa.Column("failure_reason", sa.String(160)))
        purchases.alter_column("created_by", existing_type=sa.Uuid(), nullable=False)
        purchases.create_foreign_key("fk_subscriptions_created_by", "users", ["created_by"], ["id"])
        purchases.create_check_constraint("ck_subscriptions_method", "payment_method in ('LEGACY', 'CASH', 'VNPAY', 'MOCK')")
        purchases.create_check_constraint("ck_subscriptions_benefits", "not allows_classes_snapshot or allows_gym_snapshot")
        purchases.drop_constraint("ck_subscriptions_status_window", type_="check")
        purchases.create_check_constraint("ck_subscriptions_status_window", STATUS_WINDOW)
        purchases.create_check_constraint(
            "ck_subscriptions_cancellation_time",
            "(payment_status = 'CANCELLED' and cancelled_at is not null) or "
            "(payment_status <> 'CANCELLED' and cancelled_at is null)",
        )

    with op.batch_alter_table("processed_events") as events:
        events.add_column(sa.Column("event_type", sa.String(30), server_default=sa.text("'payment.succeeded'"), nullable=False))
        events.create_check_constraint(
            "ck_processed_events_type", "event_type in ('payment.succeeded', 'payment.failed', 'payment.cancelled')",
        )


def downgrade() -> None:
    with op.batch_alter_table("processed_events") as events:
        events.drop_constraint("ck_processed_events_type", type_="check")
        events.drop_column("event_type")

    with op.batch_alter_table("subscriptions") as purchases:
        purchases.drop_constraint("ck_subscriptions_cancellation_time", type_="check")
        purchases.drop_constraint("ck_subscriptions_benefits", type_="check")
        purchases.drop_constraint("ck_subscriptions_method", type_="check")
        purchases.drop_constraint("ck_subscriptions_status_window", type_="check")
        purchases.create_check_constraint("ck_subscriptions_status_window", LEGACY_STATUS_WINDOW)
        purchases.drop_constraint("fk_subscriptions_created_by", type_="foreignkey")
        for name in ("failure_reason", "cancelled_at", "allows_classes_snapshot", "allows_gym_snapshot", "payment_method", "created_by"):
            purchases.drop_column(name)

    with op.batch_alter_table("membership_plans") as plans:
        plans.drop_constraint("ck_plans_benefits", type_="check")
        for name in ("updated_at", "created_at", "allows_group_classes", "allows_gym", "description"):
            plans.drop_column(name)
