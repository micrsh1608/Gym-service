"""Digital Membership Pass status and short-lived RS256 Dynamic QR issuance."""

from datetime import datetime, timedelta
import io
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
import jwt
from pydantic import BaseModel, ConfigDict, model_validator
import segno
from sqlalchemy import select

from .accounts import account_by_id
from .auth import JWT_ISSUER, PASS_QR_AUDIENCE, SignedIn, require_role
from .database import Database
from .errors import ApiError
from .models import Subscription, as_utc, utc_now


router = APIRouter()

QrPurpose = Literal["GYM_ACCESS", "GROUP_CLASS"]


class MemberPassView(BaseModel):
    member_id: UUID
    member_code: str | None
    display_name: str
    is_active: bool
    plan_status: Literal["ACTIVE", "SCHEDULED", "EXPIRED", "NONE"]
    plan_name: str | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    allows_gym: bool = False
    allows_group_classes: bool = False
    booking_advance_days: int | None = None
    max_future_bookings: int | None = None
    allows_waitlist: bool = False
    qr_ttl_seconds: int = 30


class PassQrRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: QrPurpose = "GYM_ACCESS"
    class_id: UUID | None = None

    @model_validator(mode="after")
    def validate_purpose(self):
        if self.purpose == "GROUP_CLASS" and self.class_id is None:
            raise ValueError("class_id là bắt buộc cho mã QR điểm danh lớp.")
        if self.purpose == "GYM_ACCESS" and self.class_id is not None:
            raise ValueError("QR vào phòng tập không gắn class_id.")
        return self


class PassQrView(BaseModel):
    qr_token: str
    expires_at: datetime
    purpose: QrPurpose
    class_id: UUID | None = None
    qr_svg: str


def _render_qr_svg(content: str) -> str:
    qr = segno.make(content, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", border=2, omitsize=True, dark="#111b17", light="#ffffff", xmldecl=False)
    return buf.getvalue().decode("utf-8")


@router.get("/api/profile/me/pass")
def get_my_pass(request: Request, response: Response, principal: SignedIn, database: Database) -> MemberPassView:
    require_role(principal, "MEMBER")
    response.headers["Cache-Control"] = "no-store"
    user = account_by_id(database, principal.user_id)
    now = utc_now()
    paid_subs = list(
        database.scalars(
            select(Subscription)
            .where(
                Subscription.member_id == user.id,
                Subscription.payment_status == "PAID",
                Subscription.fulfillment_status == "FULFILLED",
            )
            .order_by(Subscription.ends_at.desc(), Subscription.id)
        )
    )
    active_subs = [
        s for s in paid_subs if s.starts_at and s.ends_at and as_utc(s.starts_at) <= now < as_utc(s.ends_at)
    ]
    active = next((s for s in active_subs if s.upgrade_target_subscription_id is None), None) or (
        active_subs[0] if active_subs else None
    )
    scheduled = next(
        (s for s in reversed(paid_subs) if s.starts_at and as_utc(s.starts_at) > now),
        None,
    )
    latest_expired = next(
        (s for s in paid_subs if s.ends_at and as_utc(s.ends_at) <= now),
        None,
    )
    chosen = active or scheduled or latest_expired
    plan_status: Literal["ACTIVE", "SCHEDULED", "EXPIRED", "NONE"]
    if active is not None:
        plan_status = "ACTIVE"
    elif scheduled is not None:
        plan_status = "SCHEDULED"
    elif latest_expired is not None:
        plan_status = "EXPIRED"
    else:
        plan_status = "NONE"

    allows_gym = any(bool(s.allows_gym_snapshot) for s in active_subs)
    allows_group_classes = any(bool(s.allows_classes_snapshot) for s in active_subs)
    class_active_subs = [s for s in active_subs if s.allows_classes_snapshot]
    if class_active_subs:
        best_class_sub = max(
            class_active_subs,
            key=lambda s: (
                10_000 if s.max_future_bookings_snapshot is None else s.max_future_bookings_snapshot,
                10_000 if s.booking_advance_days_snapshot is None else s.booking_advance_days_snapshot,
                as_utc(s.ends_at),
                str(s.id),
            ),
        )
        booking_advance_days = best_class_sub.booking_advance_days_snapshot
        max_future_bookings = best_class_sub.max_future_bookings_snapshot
        allows_waitlist = bool(best_class_sub.allows_waitlist_snapshot)
    else:
        booking_advance_days = 0
        max_future_bookings = 0
        allows_waitlist = False

    plan_name = chosen.plan_name_snapshot if chosen else None
    if active is not None and not active.allows_classes_snapshot and allows_group_classes and plan_name:
        plan_name = f"{plan_name} + Lớp nhóm"

    return MemberPassView(
        member_id=user.id,
        member_code=user.member_code,
        display_name=user.display_name,
        is_active=user.is_active,
        plan_status=plan_status,
        plan_name=plan_name,
        starts_at=as_utc(chosen.starts_at) if chosen and chosen.starts_at else None,
        ends_at=as_utc(chosen.ends_at) if chosen and chosen.ends_at else None,
        allows_gym=allows_gym,
        allows_group_classes=allows_group_classes,
        booking_advance_days=booking_advance_days,
        max_future_bookings=max_future_bookings,
        allows_waitlist=allows_waitlist,
        qr_ttl_seconds=request.app.state.settings.pass_qr_ttl_seconds,
    )


@router.post("/api/profile/me/pass/qr")
def issue_my_pass_qr(
    body: PassQrRequest,
    request: Request,
    response: Response,
    principal: SignedIn,
    database: Database,
) -> PassQrView:
    require_role(principal, "MEMBER")
    response.headers["Cache-Control"] = "no-store"
    user = account_by_id(database, principal.user_id)
    if not user.is_active:
        raise ApiError(403, "MEMBER_INACTIVE", "Tài khoản hội viên đang bị khóa.")

    settings = request.app.state.settings
    now = utc_now()
    expires_at = now + timedelta(seconds=settings.pass_qr_ttl_seconds)
    # Minimal zero-PII JWT payload with dedicated Booking QR audience.
    claims: dict[str, object] = {
        "iss": JWT_ISSUER,
        "aud": PASS_QR_AUDIENCE,
        "sub": str(user.id),
        "jti": str(uuid4()),
        "iat": now,
        "exp": expires_at,
        "purpose": body.purpose,
    }
    if principal.session_id is not None:
        claims["sid"] = str(principal.session_id)
    if body.class_id is not None:
        claims["class_id"] = str(body.class_id)

    token = jwt.encode(claims, request.app.state.keys.private, algorithm="RS256")
    return PassQrView(
        qr_token=token,
        expires_at=expires_at,
        purpose=body.purpose,
        class_id=body.class_id,
        qr_svg=_render_qr_svg(token),
    )
