"""Create the class, booking, and attendance tables."""

import sqlalchemy as sa
from alembic import op

revision = "0001_booking"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gym_classes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("instructor", sa.String(120), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(9), nullable=False),
        sa.CheckConstraint("capacity > 0", name="ck_classes_capacity"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_classes_time_range"),
        sa.CheckConstraint("status IN ('SCHEDULED', 'CANCELLED')", name="ck_classes_status"),
    )
    op.create_index("ix_classes_status_start", "gym_classes", ["status", "starts_at", "id"])
    op.create_table(
        "bookings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("class_id", sa.Uuid(), sa.ForeignKey("gym_classes.id"), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(9), nullable=False),
        sa.Column("booked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('BOOKED', 'CANCELLED')", name="ck_bookings_status"),
        sa.CheckConstraint(
            "(status = 'BOOKED' AND cancelled_at IS NULL) OR "
            "(status = 'CANCELLED' AND cancelled_at IS NOT NULL)",
            name="ck_bookings_cancelled_at",
        ),
    )
    op.create_index(
        "uq_bookings_active",
        "bookings",
        ["class_id", "member_id"],
        unique=True,
        postgresql_where=sa.text("status = 'BOOKED'"),
    )
    op.create_index("ix_bookings_class_time", "bookings", ["class_id", "booked_at", "id"])
    op.create_index("ix_bookings_member_time", "bookings", ["member_id", "booked_at", "id"])
    op.create_table(
        "attendance_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("staff_id", sa.Uuid(), nullable=False),
        sa.Column("checked_in_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("local_date", sa.Date(), nullable=False),
        sa.UniqueConstraint("member_id", "local_date", name="uq_attendance_member_date"),
    )
    op.create_index("ix_attendance_member_time", "attendance_records", ["member_id", "checked_in_at", "id"])
    op.create_index("ix_attendance_date", "attendance_records", ["local_date", "checked_in_at", "id"])


def downgrade() -> None:
    op.drop_table("attendance_records")
    op.drop_table("bookings")
    op.drop_table("gym_classes")
