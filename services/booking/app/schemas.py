import os
import re
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    StrictBool,
    computed_field,
    model_validator,
)

rfc3339 = re.compile(r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})")
GYM_TIMEZONE = ZoneInfo("Asia/Ho_Chi_Minh")


def stale_session_hours() -> int:
    raw = os.environ.get("STALE_SESSION_HOURS", "").strip()
    if not raw:
        return 8
    try:
        return max(1, int(raw))
    except ValueError:
        return 8


def require_rfc3339(value: object) -> datetime | str:
    if isinstance(value, datetime) or (isinstance(value, str) and rfc3339.fullmatch(value)):
        return value
    raise ValueError("Thời gian phải theo RFC 3339 và có múi giờ.")


def normalize_phone_input(value: object) -> object:
    if not isinstance(value, str):
        return value
    cleaned = re.sub(r"[\s().-]+", "", value.strip())
    if re.fullmatch(r"0[1-9][0-9]{8,9}", cleaned):
        return f"+84{cleaned[1:]}"
    return cleaned


UTCDateTime = Annotated[
    AwareDatetime,
    BeforeValidator(require_rfc3339),
    AfterValidator(lambda value: value.astimezone(UTC)),
]
ClassText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Capacity = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]
ClassStatus = Literal["SCHEDULED", "CANCELLED", "COMPLETED"]
ClassFinalizationStatus = Literal["PENDING", "FINALIZED", "NEEDS_REVIEW"]
BookingStatus = Literal["BOOKED", "CANCELLED", "ATTENDED", "NO_SHOW", "RELEASED_UNCLAIMED"]
ClosureKind = Literal["NORMAL", "ADMIN_KNOWN_TIME", "ADMIN_UNKNOWN_TIME"]
WaitlistState = Literal["NONE", "WAITING", "OFFERED", "ACCEPTED", "EXPIRED", "WITHDRAWN", "CANCELLED"]
StrikeType = Literal["LATE_CANCELLATION", "NO_SHOW"]
RestrictionStatus = Literal["ACTIVE", "EXPIRED", "REVOKED"]
KioskAccessMode = Literal["ENTRY", "EXIT", "BIDIRECTIONAL"]
TrainerSpecialization = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
Phone = Annotated[str, BeforeValidator(normalize_phone_input), StringConstraints(pattern=r"^\+?[0-9]{8,15}$")]
Bio = Annotated[str, StringConstraints(strip_whitespace=True, max_length=3000)]
ReasonText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class WriteModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RoomCreate(WriteModel):
    name: ClassText
    capacity: Capacity
    description: Bio | None = None
    is_active: StrictBool = True


class RoomUpdate(WriteModel):
    name: ClassText | None = None
    capacity: Capacity | None = None
    description: Bio | None = None
    is_active: StrictBool | None = None

    @model_validator(mode="after")
    def fields_supplied(self) -> Self:
        required = self.model_fields_set & {"name", "capacity", "is_active"}
        if not self.model_fields_set or any(getattr(self, key) is None for key in required):
            raise ValueError("Cần gửi thông tin cập nhật hợp lệ.")
        return self


class RoomView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    capacity: int
    description: str | None
    is_active: bool


class ClassFields(WriteModel):
    name: ClassText
    starts_at: UTCDateTime
    ends_at: UTCDateTime
    capacity: Capacity


class ClassCreate(ClassFields):
    trainer_id: UUID
    room_id: UUID


class ClassUpdate(WriteModel):
    name: ClassText | None = None
    trainer_id: UUID | None = None
    room_id: UUID | None = None
    starts_at: UTCDateTime | None = None
    ends_at: UTCDateTime | None = None
    capacity: Capacity | None = None

    @model_validator(mode="after")
    def fields_supplied(self) -> Self:
        if not self.model_fields_set or any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("Cần gửi ít nhất một trường cập nhật. Giá trị null không hợp lệ.")
        return self


class EmptyBody(WriteModel):
    pass


class CheckInRequest(WriteModel):
    member_id: UUID
    reason: ReasonText | None = None


class CheckOutRequest(WriteModel):
    reason: ReasonText | None = None


class StandbyCheckInRequest(WriteModel):
    member_id: UUID


class StandbyReleaseRequest(WriteModel):
    reason: ReasonText | None = None


class ReclaimBookingRequest(WriteModel):
    reason: ReasonText


class AdminCloseSessionRequest(WriteModel):
    reason: ReasonText
    actual_checked_out_at: UTCDateTime | None = None


class CancelClassRequest(WriteModel):
    reason: ReasonText


class MarkAttendanceRequest(WriteModel):
    status: Literal["ATTENDED"]


class AttendanceCorrectionRequest(WriteModel):
    status: Literal["ATTENDED", "NO_SHOW"]
    reason: ReasonText


class StrikeReverseRequest(WriteModel):
    reason: ReasonText


class ClassIncidentRequest(WriteModel):
    note: ReasonText


class CompleteClassRequest(WriteModel):
    waive_no_show_strikes: StrictBool = False
    reason: ReasonText | None = None

    @model_validator(mode="after")
    def require_reason_when_waiving(self) -> Self:
        if self.waive_no_show_strikes and not self.reason:
            raise ValueError("Cần ghi lý do khi miễn tính strike vắng mặt.")
        return self


class TrainerCreate(WriteModel):
    full_name: ClassText
    specialization: TrainerSpecialization
    phone: Phone | None = None
    bio: Bio | None = None
    is_active: StrictBool = True


class TrainerUpdate(WriteModel):
    full_name: ClassText | None = None
    specialization: TrainerSpecialization | None = None
    phone: Phone | None = None
    bio: Bio | None = None
    is_active: StrictBool | None = None

    @model_validator(mode="after")
    def fields_supplied(self) -> Self:
        required = self.model_fields_set & {"full_name", "specialization", "is_active"}
        if not self.model_fields_set or any(getattr(self, key) is None for key in required):
            raise ValueError("Cần gửi thông tin cập nhật hợp lệ.")
        return self


class TrainerView(BaseModel):
    id: UUID
    trainer_code: str
    full_name: str
    specialization: str
    bio: str | None
    is_active: bool
    avatar_url: str | None
    phone: str | None = None


class ClassView(ClassFields):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    instructor: ClassText
    booked_count: int
    held_count: int = 0
    seats_remaining: int = 0
    waitlist_count: int = 0
    status: ClassStatus
    trainer_id: UUID
    room_id: UUID | None = None
    room_name: str | None = None
    cancellation_reason: str | None = None
    completed_at: UTCDateTime | None = None
    finalization_status: ClassFinalizationStatus = "PENDING"
    finalized_by_role: Literal["STAFF", "ADMIN", "SYSTEM"] | None = None
    has_attendance_incident: bool = False
    incident_note: str | None = None
    review_reason: str | None = None
    schedule_version: int = 1
    my_waitlist_state: WaitlistState | None = None
    my_waitlist_position: int | None = None
    my_hold_id: UUID | None = None
    my_hold_expires_at: UTCDateTime | None = None


class ClassStats(BaseModel):
    scheduled_class_count: int
    booked_count: int


class BookingView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    class_id: UUID
    member_id: UUID
    status: BookingStatus
    booked_at: UTCDateTime
    cancelled_at: UTCDateTime | None
    released_at: UTCDateTime | None = None
    release_reason: str | None = None
    attended_at: UTCDateTime | None = None
    marked_by: UUID | None = None
    marked_at: UTCDateTime | None = None
    attendance_source: Literal["STAFF", "KIOSK", "SYSTEM"] | None = None
    attendance_device_id: UUID | None = None
    cancellation_reason: str | None = None


class BookingClassView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    instructor: str
    starts_at: UTCDateTime
    ends_at: UTCDateTime
    status: ClassStatus
    trainer_id: UUID
    room_id: UUID | None = None
    room_name: str | None = None


class MyBookingView(BookingView):
    gym_class: BookingClassView


class AttendanceView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    member_id: UUID
    staff_id: UUID | None = None
    check_in_source: Literal["STAFF", "KIOSK", "LEGACY"] = "STAFF"
    check_in_device_id: UUID | None = None
    checked_in_at: UTCDateTime
    local_date: date
    checked_out_at: UTCDateTime | None = None
    check_out_staff_id: UUID | None = None
    check_out_source: Literal["STAFF", "KIOSK", "SYSTEM"] | None = None
    check_out_device_id: UUID | None = None
    closed_at: UTCDateTime | None = None
    closure_kind: ClosureKind | None = None
    closed_by: UUID | None = None
    closure_reason: str | None = None
    legacy_record: bool = False

    @computed_field
    @property
    def status(self) -> Literal["OPEN", "CLOSED"]:
        return "CLOSED" if self.legacy_record or self.checked_out_at is not None or self.closed_at is not None else "OPEN"

    @computed_field
    @property
    def duration_seconds(self) -> int | None:
        if self.legacy_record or self.checked_out_at is None or self.closure_kind == "ADMIN_UNKNOWN_TIME":
            return None
        return int((self.checked_out_at - self.checked_in_at).total_seconds())

    @computed_field
    @property
    def is_stale(self) -> bool:
        return self.stale_reason is not None

    @computed_field
    @property
    def stale_reason(self) -> Literal["PREVIOUS_VN_DAY", "EXCEEDED_MAX_HOURS"] | None:
        if self.status != "OPEN":
            return None
        now = now_utc()
        today_vn = now.astimezone(GYM_TIMEZONE).date()
        if self.local_date < today_vn:
            return "PREVIOUS_VN_DAY"
        if now - self.checked_in_at >= timedelta(hours=stale_session_hours()):
            return "EXCEEDED_MAX_HOURS"
        return None


class AuditLogView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    actor_id: UUID | None
    actor_role: str
    action: str
    resource_type: str
    resource_id: str
    reason: str | None
    before_state: dict[str, Any] | None
    after_state: dict[str, Any] | None
    correlation_id: str
    created_at: UTCDateTime


class Page[T](BaseModel):
    items: list[T]
    limit: int
    offset: int
    total: int


class KioskDeviceCreate(WriteModel):
    name: ClassText
    scope: Literal["GYM", "CLASS"]
    access_mode: KioskAccessMode | None = None
    assigned_class_id: UUID | None = None

    @model_validator(mode="after")
    def validate_mode(self) -> Self:
        if self.scope == "CLASS" and self.access_mode is not None:
            raise ValueError("Kiosk lớp học không dùng access_mode phòng tập.")
        return self


class KioskDevicePatch(WriteModel):
    name: ClassText | None = None
    access_mode: KioskAccessMode | None = None
    assigned_class_id: UUID | None = None
    status: Literal["ACTIVE", "REVOKED"] | None = None

    @model_validator(mode="after")
    def require_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Cần cung cấp ít nhất một thay đổi.")
        return self


class KioskDeviceView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    scope: Literal["GYM", "CLASS"]
    access_mode: KioskAccessMode | None = None
    assigned_class_id: UUID | None = None
    assigned_class_name: str | None = None
    status: Literal["PENDING", "ACTIVE", "REVOKED"]
    activated_at: UTCDateTime | None = None
    last_seen_at: UTCDateTime | None = None
    revoked_at: UTCDateTime | None = None
    created_at: UTCDateTime


class KioskActivationIssueView(BaseModel):
    device_id: UUID
    activation_code: str
    expires_at: UTCDateTime


class KioskActivateBody(WriteModel):
    activation_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=6, max_length=128)]


class KioskDeviceMeView(BaseModel):
    device_id: UUID
    name: str
    scope: Literal["GYM", "CLASS"]
    access_mode: KioskAccessMode | None = None
    assigned_class_id: UUID | None = None
    assigned_class_name: str | None = None
    status: Literal["PENDING", "ACTIVE", "REVOKED"]


class KioskScanBody(WriteModel):
    qr_token: Annotated[str, StringConstraints(strip_whitespace=True, min_length=20, max_length=4096)]


class KioskScanResultView(BaseModel):
    outcome: Literal["CHECKED_IN", "CHECKED_OUT", "CLASS_ATTENDED", "ALREADY_ATTENDED"]
    occurred_at: UTCDateTime
    correlation_id: str
    message: str


class MemberOpenVisitView(BaseModel):
    id: UUID
    checked_in_at: UTCDateTime


class MemberScanStatusView(BaseModel):
    qr_status: Literal["PENDING", "CONSUMED"] = "PENDING"
    outcome: Literal["CHECKED_IN", "CHECKED_OUT", "CLASS_ATTENDED", "ALREADY_ATTENDED", "REJECTED"] | None = None
    occurred_at: UTCDateTime | None = None
    device_name: str | None = None
    class_name: str | None = None
    message: str | None = None
    open_gym_visit: MemberOpenVisitView | None = None


class WaitlistStatusView(BaseModel):
    class_id: UUID
    state: WaitlistState
    position: int | None = None
    hold_id: UUID | None = None
    expires_at: UTCDateTime | None = None
    enqueued_at: UTCDateTime | None = None
    waiting_total: int = 0


class BookingStrikeView(BaseModel):
    id: UUID
    booking_id: UUID
    class_id: UUID
    class_name: str
    class_starts_at: UTCDateTime
    strike_type: StrikeType
    occurred_at: UTCDateTime
    expires_at: UTCDateTime
    is_active: bool
    is_currently_active: bool
    is_consumed: bool = False
    consumed_by_restriction_id: UUID | None = None
    reversed_at: UTCDateTime | None = None
    reversal_reason: str | None = None


class BookingRestrictionView(BaseModel):
    id: UUID
    starts_at: UTCDateTime
    ends_at: UTCDateTime
    status: RestrictionStatus
    reason: str
    trigger_strike_id: UUID | None = None
    revoked_at: UTCDateTime | None = None
    reversal_reason: str | None = None
    strike_ids: list[UUID] = Field(default_factory=list)


class MemberStrikesView(BaseModel):
    active_count: int
    eligible_unconsumed_count: int
    restriction_threshold: int
    restriction_days: int
    late_cancellation_hours: int
    is_restricted: bool
    restricted_until: UTCDateTime | None = None
    restriction_reason: str | None = None
    active_restriction: BookingRestrictionView | None = None
    restriction_history: list[BookingRestrictionView] = Field(default_factory=list)
    items: list[BookingStrikeView]


class StrikeReverseView(BaseModel):
    strike: BookingStrikeView
    revoked_restriction: BookingRestrictionView | None = None


class MemberBookingQuotaView(BaseModel):
    allows_group_classes: bool
    allows_waitlist: bool
    plan_name: str | None = None
    subscription_ends_at: UTCDateTime | None = None
    booking_advance_days: int | None = None
    max_future_bookings: int | None = None
    used_future_bookings: int
    active_hold_count: int
    remaining_future_bookings: int | None = None
    is_restricted: bool
    restricted_until: UTCDateTime | None = None
    late_cancellation_hours: int
    restriction_days: int


def now_utc() -> datetime:
    return datetime.now(UTC)
