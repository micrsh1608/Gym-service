"""Create membership tables."""

import sqlalchemy as sa
from alembic import op


revision = "0001_membership"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.String(254), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("role", sa.String(12), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("avatar_object_key", sa.String(400)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),
        sa.CheckConstraint("role in ('ADMIN', 'STAFF', 'MEMBER')", name="ck_users_role"),
    )
    op.create_table(
        "membership_plans",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("duration_days", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.CheckConstraint("amount_vnd between 1 and 9999999999", name="ck_plans_amount"),
        sa.CheckConstraint("duration_days between 1 and 3650", name="ck_plans_duration"),
    )
    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("member_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("plan_id", sa.Uuid(), sa.ForeignKey("membership_plans.id"), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("plan_name_snapshot", sa.String(120), nullable=False),
        sa.Column("amount_vnd", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("duration_days", sa.Integer(), nullable=False),
        sa.Column("payment_status", sa.String(20), nullable=False),
        sa.Column("payment_order_id", sa.Uuid(), unique=True),
        sa.Column("starts_at", sa.DateTime(timezone=True)),
        sa.Column("ends_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("member_id", "idempotency_key", name="uq_subscriptions_member_key"),
        sa.CheckConstraint("amount_vnd between 1 and 9999999999", name="ck_subscriptions_amount"),
        sa.CheckConstraint("duration_days between 1 and 3650", name="ck_subscriptions_duration"),
        sa.CheckConstraint("currency = 'VND'", name="ck_subscriptions_currency"),
        sa.CheckConstraint(
            "(payment_status = 'PENDING_PAYMENT' and starts_at is null and ends_at is null) or "
            "(payment_status = 'PAID' and starts_at is not null and ends_at is not null and starts_at < ends_at)",
            name="ck_subscriptions_status_window",
        ),
    )
    op.create_index("ix_subscriptions_member_dates", "subscriptions", ["member_id", "starts_at", "ends_at"])
    op.create_table(
        "processed_events",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("subscription_id", sa.Uuid(), sa.ForeignKey("subscriptions.id"), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("processed_events")
    op.drop_index("ix_subscriptions_member_dates", table_name="subscriptions")
    op.drop_table("subscriptions")
    op.drop_table("membership_plans")
    op.drop_table("users")
