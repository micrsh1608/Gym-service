"""Add plan class booking entitlements, subscription entitlement snapshots, and add-on fulfillment review states."""

import sqlalchemy as sa
from alembic import op


revision = "0008_entitlements_addon_review"
down_revision = "0007_class_upgrade"
branch_labels = None
depends_on = None


NEW_STATUS_WINDOW = (
    "(payment_status in ('PENDING_PAYMENT', 'PAYMENT_FAILED', 'CANCELLED') "
    "and starts_at is null and ends_at is null) or "
    "(payment_status = 'PAID' and fulfillment_status = 'FULFILLED' "
    "and starts_at is not null and ends_at is not null and starts_at < ends_at) or "
    "(payment_status = 'PAID' and fulfillment_status in ('REQUIRES_REVIEW', 'RESOLVED') "
    "and starts_at is null and ends_at is null)"
)


def upgrade() -> None:
    # 1. Plan class entitlements (nullable first, explicit backfill, then NOT NULL + constraints).
    op.add_column("membership_plans", sa.Column("booking_advance_days", sa.Integer(), nullable=True))
    op.add_column("membership_plans", sa.Column("max_future_bookings", sa.Integer(), nullable=True))
    op.add_column("membership_plans", sa.Column("allows_waitlist", sa.Boolean(), nullable=True))

    op.execute(
        sa.text(
            "UPDATE membership_plans "
            "SET booking_advance_days = 0, max_future_bookings = 0, allows_waitlist = false "
            "WHERE allows_group_classes = false"
        )
    )
    op.execute(
        sa.text(
            "UPDATE membership_plans "
            "SET booking_advance_days = 14, max_future_bookings = 5, allows_waitlist = true "
            "WHERE allows_group_classes = true AND lower(name) LIKE '%premium%'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE membership_plans "
            "SET booking_advance_days = 7, max_future_bookings = 3, allows_waitlist = true "
            "WHERE allows_group_classes = true AND booking_advance_days IS NULL"
        )
    )

    with op.batch_alter_table("membership_plans") as plans:
        plans.alter_column(
            "booking_advance_days",
            existing_type=sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        )
        plans.alter_column(
            "max_future_bookings",
            existing_type=sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        )
        plans.alter_column(
            "allows_waitlist",
            existing_type=sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        )
        plans.create_check_constraint(
            "ck_plans_class_entitlements",
            "(not allows_group_classes and booking_advance_days = 0 and max_future_bookings = 0 and not allows_waitlist) or "
            "(allows_group_classes and booking_advance_days between 1 and 365 and max_future_bookings between 1 and 100)",
        )

    # 2. Subscription entitlement snapshots + fulfillment review fields.
    # Already-sold class subscriptions keep NULL advance/cap snapshots (legacy unbounded) so we never
    # retroactively shrink rights on existing paid contracts.
    op.add_column("subscriptions", sa.Column("booking_advance_days_snapshot", sa.Integer(), nullable=True))
    op.add_column("subscriptions", sa.Column("max_future_bookings_snapshot", sa.Integer(), nullable=True))
    op.add_column("subscriptions", sa.Column("allows_waitlist_snapshot", sa.Boolean(), nullable=True))
    op.add_column("subscriptions", sa.Column("fulfillment_status", sa.String(20), nullable=True))
    op.add_column("subscriptions", sa.Column("fulfillment_reason", sa.String(160), nullable=True))
    op.add_column("subscriptions", sa.Column("fulfillment_resolved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("subscriptions", sa.Column("fulfillment_resolved_by", sa.Uuid(), nullable=True))
    op.add_column("subscriptions", sa.Column("fulfillment_resolution_note", sa.String(500), nullable=True))

    op.execute(
        sa.text(
            "UPDATE subscriptions "
            "SET booking_advance_days_snapshot = 0, max_future_bookings_snapshot = 0, allows_waitlist_snapshot = false "
            "WHERE allows_classes_snapshot = false"
        )
    )
    op.execute(
        sa.text(
            "UPDATE subscriptions "
            "SET booking_advance_days_snapshot = NULL, max_future_bookings_snapshot = NULL, allows_waitlist_snapshot = true "
            "WHERE allows_classes_snapshot = true"
        )
    )
    op.execute(
        sa.text(
            "UPDATE subscriptions SET fulfillment_status = 'FULFILLED' WHERE payment_status = 'PAID'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE subscriptions SET fulfillment_status = 'PENDING' WHERE payment_status <> 'PAID'"
        )
    )

    with op.batch_alter_table("subscriptions") as subs:
        subs.alter_column(
            "allows_waitlist_snapshot",
            existing_type=sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        )
        subs.alter_column(
            "fulfillment_status",
            existing_type=sa.String(20),
            nullable=False,
            server_default=sa.text("'PENDING'"),
        )
        subs.create_check_constraint(
            "ck_subscriptions_class_entitlements",
            "(not allows_classes_snapshot and booking_advance_days_snapshot = 0 "
            "and max_future_bookings_snapshot = 0 and not allows_waitlist_snapshot) or "
            "(allows_classes_snapshot and (booking_advance_days_snapshot is null or booking_advance_days_snapshot between 1 and 365) "
            "and (max_future_bookings_snapshot is null or max_future_bookings_snapshot between 1 and 100))",
        )
        subs.create_check_constraint(
            "ck_subscriptions_fulfillment_status",
            "fulfillment_status in ('PENDING', 'FULFILLED', 'REQUIRES_REVIEW', 'RESOLVED')",
        )
        subs.create_check_constraint(
            "ck_subscriptions_fulfillment_resolution",
            "(fulfillment_status = 'RESOLVED' and fulfillment_resolved_at is not null "
            "and fulfillment_resolved_by is not null and fulfillment_resolution_note is not null) or "
            "(fulfillment_status <> 'RESOLVED' and fulfillment_resolved_at is null "
            "and fulfillment_resolved_by is null and fulfillment_resolution_note is null)",
        )
        subs.drop_constraint("ck_subscriptions_status_window", type_="check")
        subs.create_check_constraint("ck_subscriptions_status_window", NEW_STATUS_WINDOW)
        subs.create_index("ix_subscriptions_fulfillment_status", ["fulfillment_status", "created_at"])


def downgrade() -> None:
    raise RuntimeError("Downgrade would drop plan entitlements and fulfillment review history. Restore a verified backup.")
