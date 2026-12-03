"""Add Kiosk devices, activation codes, idempotent scan ledger, consumed QR JTIs, and actor source constraints."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0007_kiosk_and_access"
down_revision = "0006_sessions_rooms_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "kiosk_devices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column(
            "assigned_class_id",
            sa.Uuid(),
            sa.ForeignKey("gym_classes.id", name="fk_kiosk_devices_class_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("credential_hash", sa.String(64), nullable=True),
        sa.Column("credential_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("scope IN ('GYM', 'CLASS')", name="ck_kiosk_devices_scope"),
        sa.CheckConstraint("status IN ('PENDING', 'ACTIVE', 'REVOKED')", name="ck_kiosk_devices_status"),
        sa.UniqueConstraint("credential_hash", name="uq_kiosk_devices_credential_hash"),
    )
    op.create_index("ix_kiosk_devices_scope_status", "kiosk_devices", ["scope", "status"])

    op.create_table(
        "kiosk_activation_codes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "device_id",
            sa.Uuid(),
            sa.ForeignKey("kiosk_devices.id", name="fk_kiosk_activation_device_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("code_hash", name="uq_kiosk_activation_codes_hash"),
    )
    op.create_index("ix_kiosk_activation_device", "kiosk_activation_codes", ["device_id"])

    op.create_table(
        "kiosk_scan_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "device_id",
            sa.Uuid(),
            sa.ForeignKey("kiosk_devices.id", name="fk_kiosk_scan_device_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=False),
        sa.Column("response_body", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("device_id", "idempotency_key", name="uq_kiosk_scan_device_key"),
    )
    op.create_index("ix_kiosk_scan_expires", "kiosk_scan_requests", ["expires_at"])

    op.create_table(
        "consumed_qr_jtis",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("issuer", sa.String(64), nullable=False),
        sa.Column("jti", sa.String(64), nullable=False),
        sa.Column(
            "device_id",
            sa.Uuid(),
            sa.ForeignKey("kiosk_devices.id", name="fk_consumed_qr_device_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("purpose", sa.String(24), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("issuer", "jti", name="uq_consumed_qr_issuer_jti"),
    )
    op.create_index("ix_consumed_qr_expires", "consumed_qr_jtis", ["expires_at"])

    # Extend attendance_records for Kiosk check-in/check-out while preserving all legacy/staff records.
    op.alter_column("attendance_records", "staff_id", existing_type=sa.Uuid(), nullable=True)
    op.add_column(
        "attendance_records",
        sa.Column("check_in_source", sa.String(16), nullable=False, server_default=sa.text("'STAFF'")),
    )
    op.add_column("attendance_records", sa.Column("check_in_device_id", sa.Uuid(), nullable=True))
    op.add_column("attendance_records", sa.Column("check_out_source", sa.String(16), nullable=True))
    op.add_column("attendance_records", sa.Column("check_out_device_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_attendance_checkin_device_id",
        "attendance_records",
        "kiosk_devices",
        ["check_in_device_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_attendance_checkout_device_id",
        "attendance_records",
        "kiosk_devices",
        ["check_out_device_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # Backfill existing attendance rows before adding check constraints.
    op.execute(sa.text("UPDATE attendance_records SET check_in_source = 'LEGACY' WHERE legacy_record = TRUE"))
    op.execute(
        sa.text(
            "UPDATE attendance_records SET check_out_source = 'STAFF' "
            "WHERE legacy_record = FALSE AND closed_at IS NOT NULL"
        )
    )

    op.drop_constraint("ck_attendance_closure_state", "attendance_records", type_="check")
    op.create_check_constraint(
        "ck_attendance_checkin_source",
        "attendance_records",
        "check_in_source IN ('STAFF', 'KIOSK', 'LEGACY')",
    )
    op.create_check_constraint(
        "ck_attendance_checkout_source",
        "attendance_records",
        "check_out_source IS NULL OR check_out_source IN ('STAFF', 'KIOSK', 'SYSTEM')",
    )
    op.create_check_constraint(
        "ck_attendance_checkin_actor",
        "attendance_records",
        "(check_in_source = 'KIOSK' AND check_in_device_id IS NOT NULL AND staff_id IS NULL) OR "
        "(check_in_source IN ('STAFF', 'LEGACY') AND staff_id IS NOT NULL AND check_in_device_id IS NULL)",
    )
    op.create_check_constraint(
        "ck_attendance_closure_state",
        "attendance_records",
        "(legacy_record = TRUE AND check_in_source = 'LEGACY' AND checked_out_at IS NULL AND closed_at IS NULL "
        "AND closure_kind IS NULL AND check_out_staff_id IS NULL AND closed_by IS NULL "
        "AND check_out_source IS NULL AND check_out_device_id IS NULL AND closure_reason IS NULL) OR "
        "(legacy_record = FALSE AND closure_kind IS NULL AND checked_out_at IS NULL AND closed_at IS NULL "
        "AND check_out_staff_id IS NULL AND closed_by IS NULL "
        "AND check_out_source IS NULL AND check_out_device_id IS NULL AND closure_reason IS NULL) OR "
        "(legacy_record = FALSE AND closure_kind = 'NORMAL' AND checked_out_at IS NOT NULL AND closed_at IS NOT NULL "
        "AND ((check_out_source = 'STAFF' AND check_out_staff_id IS NOT NULL AND closed_by IS NOT NULL AND check_out_device_id IS NULL) OR "
        "(check_out_source = 'KIOSK' AND check_out_device_id IS NOT NULL AND check_out_staff_id IS NULL AND closed_by IS NULL))) OR "
        "(legacy_record = FALSE AND closure_kind = 'ADMIN_KNOWN_TIME' AND checked_out_at IS NOT NULL "
        "AND closed_at IS NOT NULL AND closed_by IS NOT NULL AND check_out_source = 'STAFF' "
        "AND check_out_device_id IS NULL AND closure_reason IS NOT NULL) OR "
        "(legacy_record = FALSE AND closure_kind = 'ADMIN_UNKNOWN_TIME' AND checked_out_at IS NULL "
        "AND closed_at IS NOT NULL AND closed_by IS NOT NULL AND check_out_source = 'STAFF' "
        "AND check_out_device_id IS NULL AND closure_reason IS NOT NULL)",
    )

    # Extend bookings for Kiosk class attendance marking.
    op.add_column("bookings", sa.Column("attendance_source", sa.String(16), nullable=True))
    op.add_column("bookings", sa.Column("attendance_device_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_bookings_attendance_device_id",
        "bookings",
        "kiosk_devices",
        ["attendance_device_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute(
        sa.text(
            "UPDATE bookings SET attendance_source = 'STAFF' "
            "WHERE status IN ('ATTENDED', 'NO_SHOW') AND marked_at IS NOT NULL"
        )
    )
    op.drop_constraint("ck_bookings_attendance_mark", "bookings", type_="check")
    op.create_check_constraint(
        "ck_bookings_attendance_source",
        "bookings",
        "attendance_source IS NULL OR attendance_source IN ('STAFF', 'KIOSK', 'SYSTEM')",
    )
    op.create_check_constraint(
        "ck_bookings_attendance_mark",
        "bookings",
        "((status NOT IN ('ATTENDED', 'NO_SHOW')) AND marked_at IS NULL AND marked_by IS NULL "
        "AND attendance_source IS NULL AND attendance_device_id IS NULL) OR "
        "((status IN ('ATTENDED', 'NO_SHOW')) AND marked_at IS NOT NULL AND ("
        "(attendance_source = 'STAFF' AND marked_by IS NOT NULL AND attendance_device_id IS NULL) OR "
        "(attendance_source = 'KIOSK' AND attendance_device_id IS NOT NULL AND marked_by IS NULL) OR "
        "(attendance_source = 'SYSTEM' AND marked_by IS NULL AND attendance_device_id IS NULL)))",
    )


def downgrade() -> None:
    raise RuntimeError("Downgrade would remove Kiosk devices and access logs. Restore a verified backup.")
