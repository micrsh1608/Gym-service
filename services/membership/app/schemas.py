from datetime import datetime
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictBool, StringConstraints, model_validator

from .auth import Role
from .models import MAX_AMOUNT_VND, MAX_DURATION_DAYS, Subscription, User, as_utc


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Email = Annotated[EmailStr, Field(max_length=254)]
Price = Annotated[int, Field(strict=True, ge=1, le=MAX_AMOUNT_VND)]
DurationDays = Annotated[int, Field(strict=True, ge=1, le=MAX_DURATION_DAYS)]
PurchaseStatus = Literal["PENDING_PAYMENT", "SCHEDULED", "ACTIVE", "EXPIRED"]
EligibilityReason = Literal["ELIGIBLE", "MEMBER_NOT_FOUND", "MEMBER_INACTIVE", "NO_VALID_SUBSCRIPTION"]
PageItem = TypeVar("PageItem")


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PatchBody(RequestBody):
    @model_validator(mode="after")
    def require_valid_changes(self):
        if not self.model_fields_set or any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Provide at least one non-null field")
        return self


class RegisterBody(RequestBody):
    email: Email
    password: Annotated[str, Field(min_length=8, max_length=128)]
    display_name: Name


class LoginBody(RequestBody):
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=254)]
    password: Annotated[str, Field(min_length=1, max_length=128)]


class ProfilePatch(RequestBody):
    display_name: Name


class MemberPatch(PatchBody):
    display_name: Name | None = None
    is_active: StrictBool | None = None


class UserView(BaseModel):
    id: UUID
    email: str
    display_name: str
    role: Role
    is_active: bool
    avatar_url: str | None

    @classmethod
    def from_user(cls, user: User, *, own_profile: bool = True) -> "UserView":
        avatar_url = None
        if user.avatar_object_key:
            avatar_url = "/api/profile/me/avatar" if own_profile else f"/api/members/{user.id}/avatar"
        return cls(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=user.role,
            is_active=user.is_active,
            avatar_url=avatar_url,
        )


class LoginView(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserView


class PlanBody(RequestBody):
    name: Name
    amount_vnd: Price
    duration_days: DurationDays
    is_active: StrictBool


class PlanPatch(PatchBody):
    name: Name | None = None
    amount_vnd: Price | None = None
    duration_days: DurationDays | None = None
    is_active: StrictBool | None = None


class PlanView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    amount_vnd: int
    duration_days: int
    is_active: bool


class PurchaseBody(RequestBody):
    plan_id: UUID


class OrderSnapshot(BaseModel):
    subscription_id: UUID
    member_id: UUID
    plan_id: UUID
    amount_vnd: Price
    currency: Literal["VND"]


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
    starts_at: datetime | None
    ends_at: datetime | None
    payment_order_id: UUID | None

    @classmethod
    def from_subscription(cls, subscription: Subscription, now: datetime) -> "PurchaseView":
        starts_at = as_utc(subscription.starts_at) if subscription.starts_at else None
        ends_at = as_utc(subscription.ends_at) if subscription.ends_at else None
        status: PurchaseStatus = "PENDING_PAYMENT"
        if starts_at is not None and ends_at is not None:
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
            starts_at=starts_at,
            ends_at=ends_at,
            payment_order_id=subscription.payment_order_id,
        )


class Eligibility(BaseModel):
    member_id: UUID
    eligible: bool
    reason: EligibilityReason
    checked_at: datetime
    subscription_id: UUID | None = None
    ends_at: datetime | None = None


class Page(BaseModel, Generic[PageItem]):
    items: list[PageItem]
    limit: int
    offset: int
    total: int
