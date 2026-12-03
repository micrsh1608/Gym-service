from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


OPEN_SESSION_PREDICATE = "checked_out_at IS NULL AND closed_at IS NULL AND legacy_record = FALSE"
COUNTED_BOOKING_PREDICATE = "status NOT IN ('CANCELLED', 'RELEASED_UNCLAIMED')"
COUNTED_BOOKING_STATUSES = ("BOOKED", "ATTENDED", "NO_SHOW")
ACTIVE_RESTRICTION_PREDICATE = "status = 'ACTIVE'"
CONSUMED_RESTRICTION_STRIKE_PREDICATE = "released_at IS NULL"


def _default_class_finalization_status(context) -> str:
    params = context.get_current_parameters()
    return "FINALIZED" if params.get("status") == "COMPLETED" else "PENDING"


def _default_kiosk_access_mode(context) -> str | None:
    params = context.get_current_parameters()
    return "BIDIRECTIONAL" if params.get("scope") == "GYM" else None


class Trainer(Base):
    __tablename__ = "trainers"
    __table_args__ = (Index("ix_trainers_active_name", "is_active", "full_name", "id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    trainer_code: Mapped[str] = mapped_column(String(20), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20))
    specialization: Mapped[str] = mapped_column(String(150))
    bio: Mapped[str | None] = mapped_column(Text)
    avatar_object_key: Mapped[str | None] = mapped_column(String(400))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class TrainingRoom(Base):
    __tablename__ = "training_rooms"
    __table_args__ = (
        UniqueConstraint("name", name="uq_training_rooms_name"),
        CheckConstraint("capacity > 0", name="ck_training_rooms_capacity"),
        Index("ix_training_rooms_active_name", "is_active", "name", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120))
    capacity: Mapped[int]
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class GymClass(Base):
    __tablename__ = "gym_classes"
    __table_args__ = (
        CheckConstraint("capacity > 0", name="ck_classes_capacity"),
        CheckConstraint("ends_at > starts_at", name="ck_classes_time_range"),
        CheckConstraint("status IN ('SCHEDULED', 'CANCELLED', 'COMPLETED')", name="ck_classes_status"),
        CheckConstraint(
            "(status = 'COMPLETED') = (completed_at IS NOT NULL) AND "
            "(completed_at IS NULL OR completed_at >= ends_at)",
            name="ck_classes_completed_at",
        ),
        CheckConstraint("cancellation_reason IS NULL OR status = 'CANCELLED'", name="ck_classes_cancel_reason"),
        CheckConstraint(
            "finalization_status IN ('PENDING', 'FINALIZED', 'NEEDS_REVIEW')",
            name="ck_classes_finalization_status",
        ),
        CheckConstraint(
            "(status = 'COMPLETED' AND finalization_status = 'FINALIZED') OR "
            "(status <> 'COMPLETED' AND finalization_status <> 'FINALIZED')",
            name="ck_classes_finalization_state",
        ),
        CheckConstraint(
            "finalized_by_role IS NULL OR finalized_by_role IN ('STAFF', 'ADMIN', 'SYSTEM')",
            name="ck_classes_finalized_by_role",
        ),
        CheckConstraint("schedule_version >= 1", name="ck_classes_schedule_version"),
        Index("ix_classes_status_start", "status", "starts_at", "id"),
        Index("ix_classes_status_end", "status", "ends_at", "finalization_status"),
        Index("ix_classes_trainer_status_start", "trainer_id", "status", "starts_at"),
        Index("ix_classes_room_status_start", "room_id", "status", "starts_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120))
    instructor: Mapped[str] = mapped_column(String(120))
    trainer_id: Mapped[UUID] = mapped_column(ForeignKey("trainers.id", name="fk_classes_trainer_id"))
    room_id: Mapped[UUID | None] = mapped_column(ForeignKey("training_rooms.id", name="fk_classes_room_id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    capacity: Mapped[int]
    status: Mapped[str] = mapped_column(String(16), default="SCHEDULED")
    cancellation_reason: Mapped[str | None] = mapped_column(String(500))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finalization_status: Mapped[str] = mapped_column(
        String(16), default=_default_class_finalization_status, server_default=text("'PENDING'")
    )
    finalized_by_role: Mapped[str | None] = mapped_column(String(16))
    has_attendance_incident: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    incident_note: Mapped[str | None] = mapped_column(String(500))
    incident_reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    incident_reported_by: Mapped[UUID | None]
    review_reason: Mapped[str | None] = mapped_column(String(500))
    schedule_version: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))


class KioskDevice(Base):
    __tablename__ = "kiosk_devices"
    __table_args__ = (
        CheckConstraint("scope IN ('GYM', 'CLASS')", name="ck_kiosk_devices_scope"),
        CheckConstraint("status IN ('PENDING', 'ACTIVE', 'REVOKED')", name="ck_kiosk_devices_status"),
        CheckConstraint(
            "(scope = 'GYM' AND access_mode IN ('ENTRY', 'EXIT', 'BIDIRECTIONAL')) OR "
            "(scope = 'CLASS' AND access_mode IS NULL)",
            name="ck_kiosk_devices_access_mode",
        ),
        UniqueConstraint("credential_hash", name="uq_kiosk_devices_credential_hash"),
        Index("ix_kiosk_devices_scope_status", "scope", "status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120))
    scope: Mapped[str] = mapped_column(String(16))
    access_mode: Mapped[str | None] = mapped_column(String(16), default=_default_kiosk_access_mode)
    assigned_class_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("gym_classes.id", name="fk_kiosk_devices_class_id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default="PENDING", server_default=text("'PENDING'"))
    credential_hash: Mapped[str | None] = mapped_column(String(64))
    credential_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class KioskActivationCode(Base):
    __tablename__ = "kiosk_activation_codes"
    __table_args__ = (
        UniqueConstraint("code_hash", name="uq_kiosk_activation_codes_hash"),
        Index("ix_kiosk_activation_device", "device_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    device_id: Mapped[UUID] = mapped_column(
        ForeignKey("kiosk_devices.id", name="fk_kiosk_activation_device_id", ondelete="CASCADE")
    )
    code_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class KioskScanRequest(Base):
    __tablename__ = "kiosk_scan_requests"
    __table_args__ = (
        UniqueConstraint("device_id", "idempotency_key", name="uq_kiosk_scan_device_key"),
        Index("ix_kiosk_scan_expires", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    device_id: Mapped[UUID] = mapped_column(
        ForeignKey("kiosk_devices.id", name="fk_kiosk_scan_device_id", ondelete="CASCADE")
    )
    idempotency_key: Mapped[UUID]
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int] = mapped_column(Integer)
    response_body: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ConsumedQrJti(Base):
    __tablename__ = "consumed_qr_jtis"
    __table_args__ = (
        UniqueConstraint("issuer", "jti", name="uq_consumed_qr_issuer_jti"),
        Index("ix_consumed_qr_expires", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    issuer: Mapped[str] = mapped_column(String(64))
    jti: Mapped[str] = mapped_column(String(64))
    device_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("kiosk_devices.id", name="fk_consumed_qr_device_id", ondelete="SET NULL")
    )
    member_id: Mapped[UUID]
    purpose: Mapped[str] = mapped_column(String(24))
    consumed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint(
            "status IN ('BOOKED', 'CANCELLED', 'ATTENDED', 'NO_SHOW', 'RELEASED_UNCLAIMED')",
            name="ck_bookings_status",
        ),
        CheckConstraint(
            "(status = 'CANCELLED') = (cancelled_at IS NOT NULL)",
            name="ck_bookings_cancelled_at",
        ),
        CheckConstraint(
            "(status = 'RELEASED_UNCLAIMED') = (released_at IS NOT NULL)",
            name="ck_bookings_released_at",
        ),
        CheckConstraint(
            "release_reason IS NULL OR status = 'RELEASED_UNCLAIMED'",
            name="ck_bookings_release_reason",
        ),
        CheckConstraint(
            "attendance_source IS NULL OR attendance_source IN ('STAFF', 'KIOSK', 'SYSTEM')",
            name="ck_bookings_attendance_source",
        ),
        CheckConstraint(
            "((status NOT IN ('ATTENDED', 'NO_SHOW')) AND marked_at IS NULL AND marked_by IS NULL "
            "AND attendance_source IS NULL AND attendance_device_id IS NULL) OR "
            "((status IN ('ATTENDED', 'NO_SHOW')) AND marked_at IS NOT NULL AND ("
            "(attendance_source = 'STAFF' AND marked_by IS NOT NULL AND attendance_device_id IS NULL) OR "
            "(attendance_source = 'KIOSK' AND attendance_device_id IS NOT NULL AND marked_by IS NULL) OR "
            "(attendance_source = 'SYSTEM' AND marked_by IS NULL AND attendance_device_id IS NULL)))",
            name="ck_bookings_attendance_mark",
        ),
        CheckConstraint("(status = 'ATTENDED') = (attended_at IS NOT NULL)", name="ck_bookings_attended_at"),
        CheckConstraint("cancellation_reason IS NULL OR status = 'CANCELLED'", name="ck_bookings_cancel_reason"),
        Index(
            "uq_bookings_active",
            "class_id",
            "member_id",
            unique=True,
            postgresql_where=text(COUNTED_BOOKING_PREDICATE),
        ),
        Index("ix_bookings_class_time", "class_id", "booked_at", "id"),
        Index("ix_bookings_member_time", "member_id", "booked_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    class_id: Mapped[UUID] = mapped_column(ForeignKey("gym_classes.id"))
    member_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(String(20), default="BOOKED")
    booked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    release_reason: Mapped[str | None] = mapped_column(String(500))
    attended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    marked_by: Mapped[UUID | None]
    marked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attendance_source: Mapped[str | None] = mapped_column(String(16))
    attendance_device_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("kiosk_devices.id", name="fk_bookings_attendance_device_id", ondelete="SET NULL")
    )
    cancellation_reason: Mapped[str | None] = mapped_column(String(500))


class Attendance(Base):
    __tablename__ = "attendance_records"
    __table_args__ = (
        CheckConstraint(
            "checked_out_at IS NULL OR checked_out_at >= checked_in_at",
            name="ck_attendance_chronology",
        ),
        CheckConstraint(
            "check_in_source IN ('STAFF', 'KIOSK', 'LEGACY')",
            name="ck_attendance_checkin_source",
        ),
        CheckConstraint(
            "check_out_source IS NULL OR check_out_source IN ('STAFF', 'KIOSK', 'SYSTEM')",
            name="ck_attendance_checkout_source",
        ),
        CheckConstraint(
            "(check_in_source = 'KIOSK' AND check_in_device_id IS NOT NULL AND staff_id IS NULL) OR "
            "(check_in_source IN ('STAFF', 'LEGACY') AND staff_id IS NOT NULL AND check_in_device_id IS NULL)",
            name="ck_attendance_checkin_actor",
        ),
        CheckConstraint(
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
            name="ck_attendance_closure_state",
        ),
        Index("uq_attendance_open_member", "member_id", unique=True, postgresql_where=text(OPEN_SESSION_PREDICATE)),
        Index("ix_attendance_member_time", "member_id", "checked_in_at", "id"),
        Index("ix_attendance_date", "local_date", "checked_in_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    member_id: Mapped[UUID]
    staff_id: Mapped[UUID | None]
    check_in_source: Mapped[str] = mapped_column(String(16), default="STAFF", server_default=text("'STAFF'"))
    check_in_device_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("kiosk_devices.id", name="fk_attendance_checkin_device_id", ondelete="SET NULL")
    )
    checked_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    local_date: Mapped[date] = mapped_column(Date)
    checked_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    check_out_staff_id: Mapped[UUID | None]
    check_out_source: Mapped[str | None] = mapped_column(String(16))
    check_out_device_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("kiosk_devices.id", name="fk_attendance_checkout_device_id", ondelete="SET NULL")
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closure_kind: Mapped[str | None] = mapped_column(String(24))
    closed_by: Mapped[UUID | None]
    closure_reason: Mapped[str | None] = mapped_column(String(500))
    legacy_record: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class BookingAuditLog(Base):
    __tablename__ = "booking_audit_logs"
    __table_args__ = (
        Index("ix_booking_audit_created", "created_at", "id"),
        Index("ix_booking_audit_resource", "resource_type", "resource_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_id: Mapped[UUID | None]
    actor_role: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(64))
    resource_type: Mapped[str] = mapped_column(String(40))
    resource_id: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(500))
    before_state: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    after_state: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    correlation_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


ACTIVE_WAITLIST_PREDICATE = "status IN ('WAITING', 'OFFERED')"
ACTIVE_HOLD_PREDICATE = "status = 'ACTIVE'"


class ClassWaitlistEntry(Base):
    __tablename__ = "class_waitlist_entries"
    __table_args__ = (
        CheckConstraint(
            "status IN ('WAITING', 'OFFERED', 'ACCEPTED', 'EXPIRED', 'WITHDRAWN', 'CANCELLED')",
            name="ck_waitlist_status",
        ),
        Index(
            "uq_waitlist_active_class_member",
            "class_id",
            "member_id",
            unique=True,
            postgresql_where=text(ACTIVE_WAITLIST_PREDICATE),
        ),
        Index("ix_waitlist_fifo", "class_id", "status", "enqueued_at", "id"),
        Index("ix_waitlist_member_status", "member_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    class_id: Mapped[UUID] = mapped_column(
        ForeignKey("gym_classes.id", name="fk_waitlist_class_id", ondelete="CASCADE")
    )
    member_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(String(16), default="WAITING", server_default=text("'WAITING'"))
    enqueued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    standby_checked_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    offered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BookingHold(Base):
    __tablename__ = "booking_holds"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE', 'ACCEPTED', 'EXPIRED', 'CANCELLED')", name="ck_holds_status"),
        CheckConstraint("expires_at >= created_at", name="ck_holds_window"),
        Index(
            "uq_holds_active_waitlist",
            "waitlist_entry_id",
            unique=True,
            postgresql_where=text(ACTIVE_HOLD_PREDICATE),
        ),
        Index(
            "uq_holds_active_class_member",
            "class_id",
            "member_id",
            unique=True,
            postgresql_where=text(ACTIVE_HOLD_PREDICATE),
        ),
        Index("ix_holds_class_status_expires", "class_id", "status", "expires_at"),
        Index("ix_holds_status_expires", "status", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    class_id: Mapped[UUID] = mapped_column(
        ForeignKey("gym_classes.id", name="fk_holds_class_id", ondelete="CASCADE")
    )
    waitlist_entry_id: Mapped[UUID] = mapped_column(
        ForeignKey("class_waitlist_entries.id", name="fk_holds_waitlist_id", ondelete="CASCADE")
    )
    member_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", server_default=text("'ACTIVE'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    booking_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("bookings.id", name="fk_holds_booking_id", ondelete="SET NULL")
    )


class BookingStrike(Base):
    __tablename__ = "booking_strikes"
    __table_args__ = (
        CheckConstraint("strike_type IN ('LATE_CANCELLATION', 'NO_SHOW')", name="ck_booking_strikes_type"),
        CheckConstraint("expires_at > occurred_at", name="ck_booking_strikes_window"),
        CheckConstraint(
            "(is_active = TRUE AND reversed_at IS NULL) OR (is_active = FALSE AND reversed_at IS NOT NULL)",
            name="ck_booking_strikes_reversal_state",
        ),
        UniqueConstraint("booking_id", "strike_type", name="uq_booking_strikes_booking_type"),
        Index("ix_booking_strikes_member_active", "member_id", "is_active", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    booking_id: Mapped[UUID] = mapped_column(
        ForeignKey("bookings.id", name="fk_strikes_booking_id", ondelete="CASCADE")
    )
    member_id: Mapped[UUID]
    strike_type: Mapped[str] = mapped_column(String(24))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reversed_by: Mapped[UUID | None]
    reversal_reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BookingRestriction(Base):
    __tablename__ = "booking_restrictions"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE', 'EXPIRED', 'REVOKED')", name="ck_booking_restrictions_status"),
        CheckConstraint("ends_at > starts_at", name="ck_booking_restrictions_window"),
        CheckConstraint(
            "(status = 'REVOKED' AND revoked_at IS NOT NULL) OR "
            "(status <> 'REVOKED' AND revoked_at IS NULL AND revoked_by IS NULL AND reversal_reason IS NULL)",
            name="ck_booking_restrictions_revoke_state",
        ),
        Index(
            "uq_booking_restrictions_active_member",
            "member_id",
            unique=True,
            postgresql_where=text(ACTIVE_RESTRICTION_PREDICATE),
        ),
        Index("ix_booking_restrictions_member_ends", "member_id", "ends_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    member_id: Mapped[UUID]
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    trigger_strike_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("booking_strikes.id", name="fk_restrictions_trigger_strike_id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", server_default=text("'ACTIVE'"))
    reason: Mapped[str] = mapped_column(
        String(200),
        default="THREE_ACTIVE_STRIKES_IN_30_DAYS",
        server_default=text("'THREE_ACTIVE_STRIKES_IN_30_DAYS'"),
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[UUID | None]
    reversal_reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BookingRestrictionStrike(Base):
    __tablename__ = "booking_restriction_strikes"
    __table_args__ = (
        UniqueConstraint("restriction_id", "strike_id", name="uq_restriction_strikes_pair"),
        Index(
            "uq_restriction_strikes_consumed",
            "strike_id",
            unique=True,
            postgresql_where=text(CONSUMED_RESTRICTION_STRIKE_PREDICATE),
        ),
        Index("ix_restriction_strikes_restriction", "restriction_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    restriction_id: Mapped[UUID] = mapped_column(
        ForeignKey("booking_restrictions.id", name="fk_restriction_strikes_restriction_id", ondelete="CASCADE")
    )
    strike_id: Mapped[UUID] = mapped_column(
        ForeignKey("booking_strikes.id", name="fk_restriction_strikes_strike_id", ondelete="CASCADE")
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BookingOutboxEvent(Base):
    __tablename__ = "booking_outbox_events"
    __table_args__ = (
        UniqueConstraint("dedup_key", name="uq_booking_outbox_dedup_key"),
        Index("ix_booking_outbox_pending", "published_at", "next_attempt_at", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    event_type: Mapped[str] = mapped_column(String(64))
    dedup_key: Mapped[str] = mapped_column(String(160))
    correlation_id: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_error: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
