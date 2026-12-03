"""Distinguish historical check-ins from gym sessions with real checkout times."""

import sqlalchemy as sa
from alembic import op


revision = "0004_gym_attendance_sessions"
down_revision = "0003_class_attendance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("attendance_records", sa.Column("checked_out_at", sa.DateTime(timezone=True)))
    op.add_column("attendance_records", sa.Column("check_out_staff_id", sa.Uuid()))
    op.add_column(
        "attendance_records", sa.Column("legacy_record", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.alter_column("attendance_records", "legacy_record", existing_type=sa.Boolean(), server_default=sa.false())
    op.create_check_constraint(
        "ck_attendance_chronology", "attendance_records", "checked_out_at IS NULL OR checked_out_at >= checked_in_at",
    )
    op.create_check_constraint(
        "ck_attendance_checkout_actor", "attendance_records",
        "(checked_out_at IS NULL) = (check_out_staff_id IS NULL) AND (NOT legacy_record OR checked_out_at IS NULL)",
    )
    op.drop_constraint("uq_attendance_member_date", "attendance_records", type_="unique")
    op.create_index(
        "uq_attendance_open_member", "attendance_records", ["member_id"], unique=True,
        postgresql_where=sa.text("checked_out_at IS NULL AND legacy_record = FALSE"),
    )


def downgrade() -> None:
    op.create_unique_constraint("uq_attendance_member_date", "attendance_records", ["member_id", "local_date"])
    op.drop_index("uq_attendance_open_member", table_name="attendance_records")
    op.drop_constraint("ck_attendance_checkout_actor", "attendance_records", type_="check")
    op.drop_constraint("ck_attendance_chronology", "attendance_records", type_="check")
    op.drop_column("attendance_records", "legacy_record")
    op.drop_column("attendance_records", "check_out_staff_id")
    op.drop_column("attendance_records", "checked_out_at")
