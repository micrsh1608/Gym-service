import re
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Any, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, EmailStr, Field, StrictBool, StringConstraints, model_validator

from .auth import Role
from .models import MAX_AMOUNT_VND, MAX_BOOKING_ADVANCE_DAYS, MAX_DURATION_DAYS, MAX_FUTURE_BOOKINGS, Subscription, User, as_utc


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Email = Annotated[EmailStr, Field(max_length=254)]
Price = Annotated[int, Field(strict=True, ge=1, le=MAX_AMOUNT_VND)]
DurationDays = Annotated[int, Field(strict=True, ge=1, le=MAX_DURATION_DAYS)]
BookingAdvanceDays = Annotated[int, Field(strict=True, ge=0, le=MAX_BOOKING_ADVANCE_DAYS)]
MaxFutureBookings = Annotated[int, Field(strict=True, ge=0, le=MAX_FUTURE_BOOKINGS)]
PurchaseStatus = Literal[
    "PENDING_PAYMENT", "PAYMENT_FAILED", "CANCELLED", "SCHEDULED", "ACTIVE", "EXPIRED", "REQUIRES_REVIEW", "RESOLVED"
]
PurchasePaymentStatus = Literal["PENDING_PAYMENT", "PAID", "PAYMENT_FAILED", "CANCELLED"]
FulfillmentStatus = Literal["PENDING", "FULFILLED", "REQUIRES_REVIEW", "RESOLVED"]
PaymentMethod = Literal["CASH", "SEPAY", "VNPAY", "MOCK"]
PurchaseMethod = Literal["LEGACY", "CASH", "SEPAY", "VNPAY", "MOCK"]
EligibilityReason = Literal["ELIGIBLE", "MEMBER_NOT_FOUND", "MEMBER_INACTIVE", "NO_VALID_SUBSCRIPTION", "BENEFIT_DENIED"]
EligibilityPurpose = Literal["GYM_ACCESS", "GROUP_CLASS"]
PlanDescription = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
AuditReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
PageItem = TypeVar("PageItem")
VIETNAM_TIMEZONE = timezone(timedelta(hours=7))


def normalize_phone(value: object) -> str:
    if not isinstance(value, str) or len(value) > 48:
        raise ValueError("Số điện thoại không hợp lệ.")
    number = re.sub(r"[\s().-]+", "", value)
    if re.fullmatch(r"0[1-9][0-9]{8,9}", number):
        number = f"+84{number[1:]}"
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", number):
        raise ValueError("Nhập số điện thoại Việt Nam hoặc số có mã quốc gia.")
    return number


def validate_date_input(value: object) -> str | date:
    if type(value) is date or isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return value
    raise ValueError("Ngày sinh phải có dạng YYYY-MM-DD.")


def validate_birth_date(value: date) -> date:
    if value > datetime.now(VIETNAM_TIMEZONE).date():
        raise ValueError("Ngày sinh không được nằm trong tương lai.")
    return value


Phone = Annotated[str, BeforeValidator(normalize_phone)]
BirthDate = Annotated[date, BeforeValidator(validate_date_input), AfterValidator(validate_birth_date)]
AccountPassword = Annotated[str, Field(min_length=8, max_length=128)]


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PatchBody(RequestBody):
    @model_validator(mode="after")
    def require_valid_changes(self):
        if not self.model_fields_set or any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Provide at least one non-null field")
        return self


class ContactFields(RequestBody):
    phone: Phone | None = None
    date_of_birth: BirthDate | None = None


class RegisterBody(ContactFields):
    email: Email
    password: AccountPassword
    display_name: Name
    accepted_policy_version: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)] | None = None


class CounterAccountBody(RegisterBody):
    password: Annotated[str, Field(min_length=12, max_length=128)]


class LoginBody(RequestBody):
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=254)]
    password: Annotated[str, Field(min_length=1, max_length=128)]


class ChangePasswordBody(RequestBody):
    old_password: Annotated[str, Field(min_length=1, max_length=128)]
    new_password: AccountPassword

    @model_validator(mode="after")
    def check_new_password(self):
        if self.old_password == self.new_password:
            raise ValueError("Mật khẩu mới phải khác mật khẩu hiện tại.")
        return self


class EmailActionRequest(RequestBody):
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=254)]


class EmailVerifyBody(RequestBody):
    token: Annotated[str, StringConstraints(strip_whitespace=True, min_length=16, max_length=256)]


class PasswordResetBody(RequestBody):
    token: Annotated[str, StringConstraints(strip_whitespace=True, min_length=16, max_length=256)]
    new_password: AccountPassword


class AcceptedActionView(BaseModel):
    status: Literal["accepted"] = "accepted"
    message: str


class GoogleChallengeView(BaseModel):
    nonce: str
    client_id: str
    expires_in: int


class GoogleCredentialBody(RequestBody):
    credential: Annotated[str, StringConstraints(strip_whitespace=True, min_length=20, max_length=8192)]
    accepted_policy_version: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)] | None = None


class GoogleLinkBody(GoogleCredentialBody):
    password: Annotated[str, Field(min_length=1, max_length=128)]


class SessionView(BaseModel):
    id: UUID
    user_agent: str | None
    ip_address: str | None
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    is_current: bool


class AdminResetPasswordBody(RequestBody):
    temporary_password: Annotated[str, Field(min_length=12, max_length=128)]
    reason: AuditReason


class ProfilePatch(ContactFields):
    display_name: Name | None = None
    email_notifications_enabled: StrictBool | None = None

    @model_validator(mode="after")
    def check_patch(self):
        required = self.model_fields_set - {"phone", "date_of_birth"}
        if not self.model_fields_set or any(getattr(self, field) is None for field in required):
            raise ValueError("Cần cung cấp ít nhất một thay đổi hợp lệ.")
        return self


class MemberPatch(ProfilePatch):
    is_active: StrictBool | None = None


class UserView(BaseModel):
    id: UUID
    email: str
    display_name: str
    role: Role
    is_active: bool
    avatar_url: str | None
    member_code: str | None
    phone: str | None
    date_of_birth: date | None
    must_change_password: bool
    email_verified: bool = False
    email_verification_required: bool = False
    email_notifications_enabled: bool = True
    has_password: bool = True
    linked_providers: list[str] = Field(default_factory=list)

    @classmethod
    def from_user(
        cls,
        user: User,
        *,
        own_profile: bool = True,
        linked_providers: list[str] | None = None,
    ) -> "UserView":
        avatar_url = None
        if user.avatar_object_key and (own_profile or user.role == "MEMBER"):
            avatar_url = "/api/profile/me/avatar" if own_profile else f"/api/members/{user.id}/avatar"
        return cls(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=user.role,
            is_active=user.is_active,
            avatar_url=avatar_url,
            member_code=user.member_code,
            phone=user.phone,
            date_of_birth=user.date_of_birth,
            must_change_password=user.must_change_password,
            email_verified=user.email_verified_at is not None,
            email_verification_required=bool(user.email_verification_required),
            email_notifications_enabled=bool(getattr(user, "email_notifications_enabled", True)),
            has_password=bool(user.password_hash),
            linked_providers=linked_providers or [],
        )


class LoginView(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserView
    session_id: UUID | None = None


class AccountStatusView(BaseModel):
    account_id: UUID
    is_active: bool
    role: Role
    token_version: int
    session_id: UUID | None = None
    session_active: bool | None = None


class MemberStatsView(BaseModel):
    total_members: int
    active_members: int
    scheduled_members: int
    expiring_members: int
    expiring_within_days: int


class PlanBody(RequestBody):
    name: Name
    amount_vnd: Price
    duration_days: DurationDays
    is_active: StrictBool
    description: PlanDescription = ""
    allows_gym: StrictBool = True
    allows_group_classes: StrictBool = True
    booking_advance_days: BookingAdvanceDays | None = None
    max_future_bookings: MaxFutureBookings | None = None
    allows_waitlist: StrictBool | None = None

    @model_validator(mode="after")
    def check_benefits(self):
        if self.allows_group_classes and not self.allows_gym:
            raise ValueError("Quyền tham gia lớp nhóm yêu cầu quyền vào phòng tập.")
        if self.is_active and not self.allows_gym:
            raise ValueError("Gói đang mở bán phải có tối thiểu quyền vào phòng tập.")
        if not self.allows_group_classes:
            if (
                (self.booking_advance_days is not None and self.booking_advance_days > 0)
                or (self.max_future_bookings is not None and self.max_future_bookings > 0)
                or self.allows_waitlist is True
            ):
                raise ValueError("Gói không có quyền lớp nhóm phải đặt giới hạn đặt lớp và waitlist bằng 0 / tắt.")
            self.booking_advance_days = 0
            self.max_future_bookings = 0
            self.allows_waitlist = False
        else:
            if self.booking_advance_days is None:
                self.booking_advance_days = 7
            if self.max_future_bookings is None:
                self.max_future_bookings = 3
            if self.allows_waitlist is None:
                self.allows_waitlist = True
            if self.booking_advance_days < 1 or self.max_future_bookings < 1:
                raise ValueError("Gói có quyền lớp nhóm phải có cửa sổ đặt trước >= 1 ngày và số lịch tương lai >= 1.")
        return self


class PlanPatch(PatchBody):
    name: Name | None = None
    amount_vnd: Price | None = None
    duration_days: DurationDays | None = None
    is_active: StrictBool | None = None
    description: PlanDescription | None = None
    allows_gym: StrictBool | None = None
    allows_group_classes: StrictBool | None = None
    booking_advance_days: BookingAdvanceDays | None = None
    max_future_bookings: MaxFutureBookings | None = None
    allows_waitlist: StrictBool | None = None


class PlanView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    amount_vnd: int
    duration_days: int
    is_active: bool
    description: str
    allows_gym: bool
    allows_group_classes: bool
    booking_advance_days: int
    max_future_bookings: int
    allows_waitlist: bool


class PurchaseBody(RequestBody):
    plan_id: UUID
    payment_method: PaymentMethod | None = None


class CashPurchaseBody(RequestBody):
    plan_id: UUID
    payment_method: Literal["CASH"] = "CASH"


class ClassUpgradeBody(RequestBody):
    payment_method: PaymentMethod | None = None


class CashClassUpgradeBody(RequestBody):
    payment_method: Literal["CASH"] = "CASH"


class ClassUpgradeView(BaseModel):
    eligible: bool
    reason: Literal["ELIGIBLE", "ALREADY_HAS_CLASS_ACCESS", "NO_ACTIVE_GYM_PLAN"]
    amount_vnd: int = 50_000
    currency: Literal["VND"] = "VND"
    booking_advance_days: int = 7
    max_future_bookings: int = 3
    allows_waitlist: bool = True
    remaining_days: int | None = None
    target_subscription_id: UUID | None = None
    target_plan_name: str | None = None
    target_ends_at: datetime | None = None
    pending_purchase_id: UUID | None = None
    pending_payment_order_id: UUID | None = None
    pending_payment_method: PurchaseMethod | None = None


class OrderSnapshot(BaseModel):
    subscription_id: UUID
    member_id: UUID
    plan_id: UUID
    amount_vnd: Price
    currency: Literal["VND"]
    provider: PaymentMethod


class PaymentOrderLink(OrderSnapshot):
    id: UUID


class PurchaseView(BaseModel):
    id: UUID
    plan_id: UUID
    plan_name: str
    amount_vnd: int
    currency: Literal["VND"]
    duration_days: int
    status: PurchaseStatus
    payment_status: PurchasePaymentStatus
    fulfillment_status: FulfillmentStatus = "PENDING"
    fulfillment_reason: str | None = None
    fulfillment_resolved_at: datetime | None = None
    fulfillment_resolved_by: UUID | None = None
    fulfillment_resolution_note: str | None = None
    payment_method: PurchaseMethod
    allows_gym_snapshot: bool
    allows_classes_snapshot: bool
    booking_advance_days_snapshot: int | None = None
    max_future_bookings_snapshot: int | None = None
    allows_waitlist_snapshot: bool = False
    starts_at: datetime | None
    ends_at: datetime | None
    payment_order_id: UUID | None
    upgrade_target_subscription_id: UUID | None = None
    cancelled_at: datetime | None
    failure_reason: str | None

    @classmethod
    def from_subscription(cls, subscription: Subscription, now: datetime) -> "PurchaseView":
        starts_at = as_utc(subscription.starts_at) if subscription.starts_at else None
        ends_at = as_utc(subscription.ends_at) if subscription.ends_at else None
        status: PurchaseStatus = subscription.payment_status  # type: ignore[assignment]
        if subscription.payment_status == "PAID":
            if subscription.fulfillment_status == "REQUIRES_REVIEW":
                status = "REQUIRES_REVIEW"
            elif subscription.fulfillment_status == "RESOLVED":
                status = "RESOLVED"
            elif starts_at is not None and ends_at is not None:
                if now < starts_at:
                    status = "SCHEDULED"
                elif now < ends_at:
                    status = "ACTIVE"
                else:
                    status = "EXPIRED"
        return cls(
            id=subscription.id,
            plan_id=subscription.plan_id,
            plan_name=subscription.plan_name_snapshot,
            amount_vnd=subscription.amount_vnd,
            currency=subscription.currency,
            duration_days=subscription.duration_days,
            status=status,
            payment_status=subscription.payment_status,
            fulfillment_status=subscription.fulfillment_status,
            fulfillment_reason=subscription.fulfillment_reason,
            fulfillment_resolved_at=as_utc(subscription.fulfillment_resolved_at) if subscription.fulfillment_resolved_at else None,
            fulfillment_resolved_by=subscription.fulfillment_resolved_by,
            fulfillment_resolution_note=subscription.fulfillment_resolution_note,
            payment_method=subscription.payment_method,
            allows_gym_snapshot=subscription.allows_gym_snapshot,
            allows_classes_snapshot=subscription.allows_classes_snapshot,
            booking_advance_days_snapshot=subscription.booking_advance_days_snapshot,
            max_future_bookings_snapshot=subscription.max_future_bookings_snapshot,
            allows_waitlist_snapshot=bool(subscription.allows_waitlist_snapshot),
            starts_at=starts_at,
            ends_at=ends_at,
            payment_order_id=subscription.payment_order_id,
            upgrade_target_subscription_id=subscription.upgrade_target_subscription_id,
            cancelled_at=as_utc(subscription.cancelled_at) if subscription.cancelled_at else None,
            failure_reason=subscription.failure_reason,
        )


class FulfillmentReviewResolveBody(RequestBody):
    note: AuditReason
    evidence_ref: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None


class FulfillmentReviewItemView(PurchaseView):
    member_id: UUID
    created_at: datetime


class PurchasePreviewView(BaseModel):
    plan_id: UUID
    plan_name: str
    amount_vnd: int
    currency: Literal["VND"] = "VND"
    duration_days: int
    allows_gym: bool
    allows_group_classes: bool
    booking_advance_days: int
    max_future_bookings: int
    allows_waitlist: bool
    is_renewal: bool
    current_active_plan_name: str | None = None
    current_active_ends_at: datetime | None = None
    scheduled_count: int = 0
    estimated_starts_at: datetime
    estimated_ends_at: datetime
    warnings: list[str]
    disclaimer: str


class Eligibility(BaseModel):
    member_id: UUID
    eligible: bool
    reason: EligibilityReason
    checked_at: datetime
    subscription_id: UUID | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    plan_name: str | None = None
    allows_gym: bool = False
    allows_group_classes: bool = False
    booking_advance_days: int | None = None
    max_future_bookings: int | None = None
    allows_waitlist: bool = False
    entitlement_version: int = 2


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
    created_at: datetime


class Page(BaseModel, Generic[PageItem]):
    items: list[PageItem]
    limit: int
    offset: int
    total: int
