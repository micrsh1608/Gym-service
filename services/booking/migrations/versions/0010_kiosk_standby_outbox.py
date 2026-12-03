"""Add Kiosk access_mode (ENTRY/EXIT/BIDIRECTIONAL), standby RELEASED_UNCLAIMED state, and booking transactional outbox."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0010_kiosk_standby_outbox"
down_revision = "0009_restrictions_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. GF209: Kiosk access_mode (backfill existing GYM devices to BIDIRECTIONAL before check constraint).
    op.add_column("kiosk_devices", sa.Column("access_mode", sa.String(16), nullable=True))
    op.execute(sa.text("UPDATE kiosk_devices SET access_mode = 'BIDIRECTIONAL' WHERE scope = 'GYM'"))
    op.create_check_constraint(
        "ck_kiosk_devices_access_mode",
        "kiosk_devices",
        "(scope = 'GYM' AND access_mode IN ('ENTRY', 'EXIT', 'BIDIRECTIONAL')) OR "
        "(scope = 'CLASS' AND access_mode IS NULL)",
    )

    # 2. GF206: Standby presence + RELEASED_UNCLAIMED booking status & unified counted-booking predicate.
    op.add_column("class_waitlist_entries", sa.Column("standby_checked_in_at", sa.DateTime(timezone=True), nullable=True))

    op.drop_constraint("ck_bookings_status", "bookings", type_="check")
    op.alter_column(
        "bookings",
        "status",
        existing_type=sa.String(9),
        type_=sa.String(20),
        existing_nullable=False,
    )
    op.add_column("bookings", sa.Column("released_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("bookings", sa.Column("release_reason", sa.String(500), nullable=True))
    op.create_check_constraint(
        "ck_bookings_status",
        "bookings",
        "status IN ('BOOKED', 'CANCELLED', 'ATTENDED', 'NO_SHOW', 'RELEASED_UNCLAIMED')",
    )
    op.create_check_constraint(
        "ck_bookings_released_at",
        "bookings",
        "(status = 'RELEASED_UNCLAIMED') = (released_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_bookings_release_reason",
        "bookings",
        "release_reason IS NULL OR status = 'RELEASED_UNCLAIMED'",
    )
    op.drop_index("uq_bookings_active", table_name="bookings")
    op.create_index(
        "uq_bookings_active",
        "bookings",
        ["class_id", "member_id"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('CANCELLED', 'RELEASED_UNCLAIMED')"),
    )

    # 3. GF207/GF208: Booking local transactional outbox for RabbitMQ notification events.
    op.create_table(
        "booking_outbox_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("dedup_key", sa.String(160), nullable=False),
        sa.Column("correlation_id", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_error", sa.String(200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("dedup_key", name="uq_booking_outbox_dedup_key"),
    )
    op.create_index(
        "ix_booking_outbox_pending",
        "booking_outbox_events",
        ["published_at", "next_attempt_at", "created_at"],
    )


def downgrade() -> None:
    raise RuntimeError("Downgrade would drop kiosk access modes, standby releases, and outbox history. Restore a verified backup.")
