"""Add administrative gym session closure, training rooms, and booking audit logs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0006_sessions_rooms_audit"
down_revision = "0005_require_class_trainer"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("attendance_records", sa.Column("closed_at", sa.DateTime(timezone=True)))
    op.add_column("attendance_records", sa.Column("closure_kind", sa.String(24)))
    op.add_column("attendance_records", sa.Column("closed_by", sa.Uuid()))
    op.add_column("attendance_records", sa.Column("closure_reason", sa.String(500)))

    op.execute(sa.text("""
        UPDATE attendance_records
        SET closed_at = checked_out_at,
            closure_kind = 'NORMAL',
            closed_by = check_out_staff_id
        WHERE checked_out_at IS NOT NULL AND legacy_record = FALSE
    """))

    op.drop_constraint("ck_attendance_checkout_actor", "attendance_records", type_="check")
    op.drop_index("uq_attendance_open_member", table_name="attendance_records")
    op.create_check_constraint(
        "ck_attendance_closure_state",
        "attendance_records",
        "(legacy_record = TRUE AND checked_out_at IS NULL AND closed_at IS NULL AND closure_kind IS NULL "
        "AND check_out_staff_id IS NULL AND closed_by IS NULL AND closure_reason IS NULL) OR "
        "(legacy_record = FALSE AND closure_kind IS NULL AND checked_out_at IS NULL AND closed_at IS NULL "
        "AND check_out_staff_id IS NULL AND closed_by IS NULL AND closure_reason IS NULL) OR "
        "(legacy_record = FALSE AND closure_kind = 'NORMAL' AND checked_out_at IS NOT NULL "
        "AND closed_at IS NOT NULL AND check_out_staff_id IS NOT NULL AND closed_by IS NOT NULL) OR "
        "(legacy_record = FALSE AND closure_kind = 'ADMIN_KNOWN_TIME' AND checked_out_at IS NOT NULL "
        "AND closed_at IS NOT NULL AND closed_by IS NOT NULL AND closure_reason IS NOT NULL) OR "
        "(legacy_record = FALSE AND closure_kind = 'ADMIN_UNKNOWN_TIME' AND checked_out_at IS NULL "
        "AND closed_at IS NOT NULL AND closed_by IS NOT NULL AND closure_reason IS NOT NULL)",
    )
    op.create_index(
        "uq_attendance_open_member",
        "attendance_records",
        ["member_id"],
        unique=True,
        postgresql_where=sa.text("checked_out_at IS NULL AND closed_at IS NULL AND legacy_record = FALSE"),
    )

    op.create_table(
        "training_rooms",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("name", name="uq_training_rooms_name"),
        sa.CheckConstraint("capacity > 0", name="ck_training_rooms_capacity"),
    )
    op.create_index("ix_training_rooms_active_name", "training_rooms", ["is_active", "name", "id"])

    # Historical classes remain room_id=NULL rather than fabricating room assignments across potentially overlapping legacy rows.
    op.add_column("gym_classes", sa.Column("room_id", sa.Uuid()))
    op.create_foreign_key("fk_classes_room_id", "gym_classes", "training_rooms", ["room_id"], ["id"])
    op.create_index("ix_classes_room_status_start", "gym_classes", ["room_id", "status", "starts_at"])

    op.create_table(
        "booking_audit_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("actor_id", sa.Uuid()),
        sa.Column("actor_role", sa.String(16), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("resource_type", sa.String(40), nullable=False),
        sa.Column("resource_id", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(500)),
        sa.Column("before_state", sa.JSON().with_variant(JSONB(), "postgresql")),
        sa.Column("after_state", sa.JSON().with_variant(JSONB(), "postgresql")),
        sa.Column("correlation_id", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_booking_audit_created", "booking_audit_logs", ["created_at", "id"])
    op.create_index("ix_booking_audit_resource", "booking_audit_logs", ["resource_type", "resource_id"])


def downgrade() -> None:
    op.drop_index("ix_booking_audit_resource", table_name="booking_audit_logs")
    op.drop_index("ix_booking_audit_created", table_name="booking_audit_logs")
    op.drop_table("booking_audit_logs")
    op.drop_index("ix_classes_room_status_start", table_name="gym_classes")
    op.drop_constraint("fk_classes_room_id", "gym_classes", type_="foreignkey")
    op.drop_column("gym_classes", "room_id")
    op.drop_index("ix_training_rooms_active_name", table_name="training_rooms")
    op.drop_table("training_rooms")
    op.drop_index("uq_attendance_open_member", table_name="attendance_records")
    op.drop_constraint("ck_attendance_closure_state", "attendance_records", type_="check")
    op.create_check_constraint(
        "ck_attendance_checkout_actor",
        "attendance_records",
        "(checked_out_at IS NULL) = (check_out_staff_id IS NULL) AND (NOT legacy_record OR checked_out_at IS NULL)",
    )
    op.create_index(
        "uq_attendance_open_member",
        "attendance_records",
        ["member_id"],
        unique=True,
        postgresql_where=sa.text("checked_out_at IS NULL AND legacy_record = FALSE"),
    )
    op.drop_column("attendance_records", "closure_reason")
    op.drop_column("attendance_records", "closed_by")
    op.drop_column("attendance_records", "closure_kind")
    op.drop_column("attendance_records", "closed_at")
