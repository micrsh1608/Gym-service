from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, StrictBool

from .errors import ApiError
from .membership_client import fetch_membership
from .schemas import UTCDateTime


EligibilityPurpose = Literal["GYM_ACCESS", "GROUP_CLASS"]
MAX_ALLOWED_ADVANCE_DAYS = 365
MAX_ALLOWED_FUTURE_BOOKINGS = 100


class Eligibility(BaseModel):
    member_id: UUID
    eligible: StrictBool
    checked_at: UTCDateTime
    reason: Literal["ELIGIBLE", "MEMBER_NOT_FOUND", "MEMBER_INACTIVE", "NO_VALID_SUBSCRIPTION", "BENEFIT_DENIED"]
    subscription_id: UUID | None
    starts_at: UTCDateTime | None = None
    ends_at: UTCDateTime | None
    allows_gym: StrictBool
    allows_group_classes: StrictBool
    plan_name: str | None = None
    booking_advance_days: int | None = None
    max_future_bookings: int | None = None
    allows_waitlist: StrictBool = True
    entitlement_version: int = 1


def fetch_eligibility_raw(
    member_id: UUID,
    at: datetime,
    correlation_id: str,
    *,
    purpose: EligibilityPurpose = "GYM_ACCESS",
    until: datetime | None = None,
) -> Eligibility:
    params = {"at": at.isoformat(), "purpose": purpose}
    if until is not None:
        params["until"] = until.isoformat()
    result = fetch_membership(
        f"/internal/members/{member_id}/eligibility", correlation_id, Eligibility, params=params,
    )
    if (
        result is None
        or result.member_id != member_id
        or result.checked_at != at
        or result.eligible != (result.reason == "ELIGIBLE")
    ):
        raise ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Kết quả xác minh gói tập không khớp.")
    if result.booking_advance_days is not None and not (0 <= result.booking_advance_days <= MAX_ALLOWED_ADVANCE_DAYS):
        raise ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Cấu hình cửa sổ đặt lớp từ Membership không hợp lệ.")
    if result.max_future_bookings is not None and not (0 <= result.max_future_bookings <= MAX_ALLOWED_FUTURE_BOOKINGS):
        raise ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Cấu hình giới hạn suất đặt lớp từ Membership không hợp lệ.")
    return result


def ensure_eligible(
    member_id: UUID,
    at: datetime,
    correlation_id: str,
    *,
    purpose: EligibilityPurpose = "GYM_ACCESS",
    until: datetime | None = None,
) -> Eligibility:
    result = fetch_eligibility_raw(member_id, at, correlation_id, purpose=purpose, until=until)
    if not result.eligible:
        if result.reason == "BENEFIT_DENIED":
            raise ApiError(403, "MEMBERSHIP_BENEFIT_REQUIRED", "Gói tập hiện tại không có quyền với hoạt động này.")
        if result.reason == "MEMBER_INACTIVE":
            raise ApiError(403, "MEMBER_INACTIVE", "Tài khoản hội viên đang bị khóa.")
        raise ApiError(403, "MEMBERSHIP_REQUIRED", "Hội viên cần gói có hiệu lực vào thời điểm yêu cầu.")
    if (
        result.subscription_id is None
        or result.ends_at is None
        or result.ends_at <= at
        or (purpose == "GROUP_CLASS" and (not result.allows_group_classes or until is None or result.ends_at < until))
        or (purpose == "GYM_ACCESS" and not result.allows_gym)
    ):
        raise ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Kết quả xác minh quyền tập không khớp.")
    if purpose == "GROUP_CLASS":
        if result.booking_advance_days is not None and result.booking_advance_days <= 0:
            raise ApiError(403, "MEMBERSHIP_BENEFIT_REQUIRED", "Gói tập hiện tại không hỗ trợ đặt lớp nhóm.")
        if result.max_future_bookings is not None and result.max_future_bookings <= 0:
            raise ApiError(403, "MEMBERSHIP_BENEFIT_REQUIRED", "Gói tập hiện tại không hỗ trợ đặt lớp nhóm.")
    return result


def enforce_booking_advance_window(entitlement: Eligibility, class_starts_at: datetime, now: datetime) -> None:
    if entitlement.booking_advance_days is None:
        return
    if entitlement.booking_advance_days <= 0:
        raise ApiError(403, "MEMBERSHIP_BENEFIT_REQUIRED", "Gói tập hiện tại không hỗ trợ đặt lớp nhóm.")
    max_start = now + timedelta(days=entitlement.booking_advance_days)
    if class_starts_at > max_start:
        available_at = class_starts_at - timedelta(days=entitlement.booking_advance_days)
        raise ApiError(
            403,
            "BOOKING_ADVANCE_LIMIT",
            f"Gói hiện tại chỉ cho phép đặt lớp trước tối đa {entitlement.booking_advance_days} ngày.",
            data={
                "booking_advance_days": entitlement.booking_advance_days,
                "available_at": available_at.isoformat(),
                "class_starts_at": class_starts_at.isoformat(),
            },
        )
