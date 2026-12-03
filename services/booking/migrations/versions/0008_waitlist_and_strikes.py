"""Add class waitlist entries, timed booking holds, and booking strikes."""

import sqlalchemy as sa
from alembic import op


revision = "0008_waitlist_and_strikes"
down_revision = "0007_kiosk_and_access"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "class_waitlist_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "class_id",
            sa.Uuid(),
            sa.ForeignKey("gym_classes.id", name="fk_waitlist_class_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'WAITING'")),
        sa.Column("enqueued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("offered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('WAITING', 'OFFERED', 'ACCEPTED', 'EXPIRED', 'WITHDRAWN', 'CANCELLED')",
            name="ck_waitlist_status",
        ),
    )
    op.create_index(
        "uq_waitlist_active_class_member",
        "class_waitlist_entries",
        ["class_id", "member_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('WAITING', 'OFFERED')"),
    )
    op.create_index(
        "ix_waitlist_fifo",
        "class_waitlist_entries",
        ["class_id", "status", "enqueued_at", "id"],
    )
    op.create_index(
        "ix_waitlist_member_status",
        "class_waitlist_entries",
        ["member_id", "status"],
    )

    op.create_table(
        "booking_holds",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "class_id",
            sa.Uuid(),
            sa.ForeignKey("gym_classes.id", name="fk_holds_class_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "waitlist_entry_id",
            sa.Uuid(),
            sa.ForeignKey("class_waitlist_entries.id", name="fk_holds_waitlist_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "booking_id",
            sa.Uuid(),
            sa.ForeignKey("bookings.id", name="fk_holds_booking_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.CheckConstraint("status IN ('ACTIVE', 'ACCEPTED', 'EXPIRED', 'CANCELLED')", name="ck_holds_status"),
        sa.CheckConstraint("expires_at >= created_at", name="ck_holds_window"),
    )
    op.create_index(
        "uq_holds_active_waitlist",
        "booking_holds",
        ["waitlist_entry_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index(
        "uq_holds_active_class_member",
        "booking_holds",
        ["class_id", "member_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index("ix_holds_class_status_expires", "booking_holds", ["class_id", "status", "expires_at"])
    op.create_index("ix_holds_status_expires", "booking_holds", ["status", "expires_at"])

    op.create_table(
        "booking_strikes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "booking_id",
            sa.Uuid(),
            sa.ForeignKey("bookings.id", name="fk_strikes_booking_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("strike_type", sa.String(24), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_by", sa.Uuid(), nullable=True),
        sa.Column("reversal_reason", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("strike_type IN ('LATE_CANCELLATION', 'NO_SHOW')", name="ck_booking_strikes_type"),
        sa.CheckConstraint("expires_at > occurred_at", name="ck_booking_strikes_window"),
        sa.CheckConstraint(
            "(is_active = TRUE AND reversed_at IS NULL) OR (is_active = FALSE AND reversed_at IS NOT NULL)",
            name="ck_booking_strikes_reversal_state",
        ),
        sa.UniqueConstraint("booking_id", "strike_type", name="uq_booking_strikes_booking_type"),
    )
    op.create_index("ix_booking_strikes_member_active", "booking_strikes", ["member_id", "is_active", "expires_at"])


def downgrade() -> None:
    raise RuntimeError("Downgrade would drop waitlist, hold, and strike records. Restore a verified backup.")
