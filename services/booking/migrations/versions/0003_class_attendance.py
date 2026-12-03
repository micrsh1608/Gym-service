"""Record class attendance and retain existing booking history."""

import sqlalchemy as sa
from alembic import op


revision = "0003_class_attendance"
down_revision = "0002_trainers_and_class_schedule"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("bookings", sa.Column("attended_at", sa.DateTime(timezone=True)))
    op.add_column("bookings", sa.Column("marked_by", sa.Uuid()))
    op.add_column("bookings", sa.Column("marked_at", sa.DateTime(timezone=True)))
    op.add_column("bookings", sa.Column("cancellation_reason", sa.String(500)))
    op.drop_constraint("ck_bookings_status", "bookings", type_="check")
    op.drop_constraint("ck_bookings_cancelled_at", "bookings", type_="check")
    op.create_check_constraint(
        "ck_bookings_status", "bookings", "status IN ('BOOKED', 'CANCELLED', 'ATTENDED', 'NO_SHOW')",
    )
    op.create_check_constraint(
        "ck_bookings_cancelled_at", "bookings", "(status = 'CANCELLED') = (cancelled_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_bookings_attendance_mark", "bookings",
        "(status IN ('ATTENDED', 'NO_SHOW')) = (marked_at IS NOT NULL) AND (marked_at IS NULL) = (marked_by IS NULL)",
    )
    op.create_check_constraint(
        "ck_bookings_attended_at", "bookings", "(status = 'ATTENDED') = (attended_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_bookings_cancel_reason", "bookings", "cancellation_reason IS NULL OR status = 'CANCELLED'",
    )
    op.drop_index("uq_bookings_active", table_name="bookings")
    op.create_index(
        "uq_bookings_active", "bookings", ["class_id", "member_id"], unique=True,
        postgresql_where=sa.text("status <> 'CANCELLED'"),
    )


def downgrade() -> None:
    op.drop_index("uq_bookings_active", table_name="bookings")
    op.create_index(
        "uq_bookings_active", "bookings", ["class_id", "member_id"], unique=True,
        postgresql_where=sa.text("status = 'BOOKED'"),
    )
    op.drop_constraint("ck_bookings_cancel_reason", "bookings", type_="check")
    op.drop_constraint("ck_bookings_attended_at", "bookings", type_="check")
    op.drop_constraint("ck_bookings_attendance_mark", "bookings", type_="check")
    op.drop_constraint("ck_bookings_cancelled_at", "bookings", type_="check")
    op.drop_constraint("ck_bookings_status", "bookings", type_="check")
    op.create_check_constraint("ck_bookings_status", "bookings", "status IN ('BOOKED', 'CANCELLED')")
    op.create_check_constraint(
        "ck_bookings_cancelled_at", "bookings",
        "(status = 'BOOKED' AND cancelled_at IS NULL) OR (status = 'CANCELLED' AND cancelled_at IS NOT NULL)",
    )
    op.drop_column("bookings", "cancellation_reason")
    op.drop_column("bookings", "marked_at")
    op.drop_column("bookings", "marked_by")
    op.drop_column("bookings", "attended_at")
