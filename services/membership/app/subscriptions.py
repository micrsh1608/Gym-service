import hmac
import math
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import AwareDatetime, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .accounts import member_by_id
from .audit import record_audit
from .auth import Principal, SignedIn, invalid_token, require_role
from .database import Database, Limit, Offset, paginate
from .errors import ApiError
from .models import MAX_DURATION_DAYS, Plan, Subscription, User, as_utc, utc_now
from .schemas import (
    CashClassUpgradeBody,
    CashPurchaseBody,
    ClassUpgradeBody,
    ClassUpgradeView,
    Eligibility,
    EligibilityPurpose,
    FulfillmentReviewItemView,
    FulfillmentReviewResolveBody,
    FulfillmentStatus,
    OrderSnapshot,
    Page,
    PaymentMethod,
    PaymentOrderLink,
    PurchaseBody,
    PurchasePreviewView,
    PurchaseView,
)


router = APIRouter()
CLASS_UPGRADE_AMOUNT_VND = 50_000
CLASS_UPGRADE_ADVANCE_DAYS = 7
CLASS_UPGRADE_MAX_FUTURE = 3
CLASS_UPGRADE_ALLOWS_WAITLIST = True


def save_purchase(
    database: Session,
    member_id: UUID,
    principal: Principal,
    body: PurchaseBody | CashPurchaseBody,
    key: UUID,
    default_method: PaymentMethod,
    mock_enabled: bool,
) -> tuple[Subscription, bool]:
    # Serialize purchases for a member without keeping a lock while calling Payment.
    member = database.scalar(select(User).where(User.id == member_id).with_for_update())
    if member is None or member.role != "MEMBER":
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy hội viên.")
    if principal.user_id == member_id and not principal.matches_account(member):
        raise invalid_token()
    if not member.is_active:
        raise ApiError(403, "FORBIDDEN", "Tài khoản hội viên đang bị khóa.")
    existing = database.scalar(
        select(Subscription).where(Subscription.member_id == member_id, Subscription.idempotency_key == key)
    )
    if existing is not None:
        if (existing.plan_id != body.plan_id or existing.created_by != principal.user_id or
                (body.payment_method is not None and existing.payment_method != body.payment_method)):
            raise ApiError(409, "IDEMPOTENCY_CONFLICT", "Khóa này đã được dùng cho lượt mua có thông tin khác.")
        database.commit()
        return existing, False

    method = body.payment_method or default_method
    if method == "VNPAY":
        raise ApiError(409, "PAYMENT_PROVIDER_UNAVAILABLE", "VNPay không còn mở cho đơn mới. Vui lòng chọn SePay VietQR hoặc Tiền mặt.")
    if method == "MOCK" and not mock_enabled:
        raise ApiError(409, "PAYMENT_PROVIDER_UNAVAILABLE", "Thanh toán mô phỏng chưa được bật.")
    plan = database.scalar(select(Plan).where(Plan.id == body.plan_id).with_for_update())
    if plan is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy gói tập.")
    if not plan.is_active or not plan.allows_gym:
        raise ApiError(409, "PLAN_UNAVAILABLE", "Gói tập đã ngừng bán hoặc chưa có quyền vào phòng tập.")
    purchase = Subscription(
        member_id=member_id,
        plan_id=plan.id,
        idempotency_key=key,
        plan_name_snapshot=plan.name,
        amount_vnd=plan.amount_vnd,
        duration_days=plan.duration_days,
        payment_method=method,
        allows_gym_snapshot=plan.allows_gym,
        allows_classes_snapshot=plan.allows_group_classes,
        booking_advance_days_snapshot=plan.booking_advance_days,
        max_future_bookings_snapshot=plan.max_future_bookings,
        allows_waitlist_snapshot=plan.allows_waitlist,
        fulfillment_status="PENDING",
        created_by=principal.user_id,
    )
    database.add(purchase)
    database.commit()
    return purchase, True


def order_snapshot(purchase: Subscription, provider: PaymentMethod) -> OrderSnapshot:
    return OrderSnapshot(
        subscription_id=purchase.id,
        member_id=purchase.member_id,
        plan_id=purchase.plan_id,
        amount_vnd=purchase.amount_vnd,
        currency=purchase.currency,
        provider=provider,
    )


def _validate_order_link(purchase: Subscription, order: PaymentOrderLink) -> PaymentOrderLink:
    if (
        purchase.payment_method not in ("LEGACY", order.provider)
        or order.model_dump(exclude={"id"}) != order_snapshot(purchase, order.provider).model_dump()
    ):
        raise ApiError(503, "PAYMENT_UNAVAILABLE", "Đơn thanh toán không khớp lượt mua.")
    return order


def request_order(
    request: Request,
    purchase: Subscription,
    *,
    prefer_lookup: bool = False,
    allow_create: bool = True,
) -> PaymentOrderLink:
    settings = request.app.state.settings
    client = request.app.state.payment_client
    headers = {
        "X-Service-Token": settings.membership_payment_token,
        "X-Correlation-ID": request.state.correlation_id,
    }
    try:
        if purchase.payment_method == "LEGACY":
            response = client.get(f"/internal/payment-orders/by-subscription/{purchase.id}", headers=headers)
            if response.status_code == 404:
                raise ApiError(409, "LEGACY_PAYMENT_UNRESOLVED", "Chưa tìm được đơn cũ để đối chiếu phương thức thanh toán.")
            response.raise_for_status()
            return _validate_order_link(purchase, PaymentOrderLink.model_validate_json(response.content))

        if prefer_lookup:
            lookup = client.get(f"/internal/payment-orders/by-subscription/{purchase.id}", headers=headers)
            if lookup.status_code == 200:
                return _validate_order_link(purchase, PaymentOrderLink.model_validate_json(lookup.content))
            if lookup.status_code != 404:
                lookup.raise_for_status()
            if not allow_create:
                raise ApiError(403, "FORBIDDEN", "Tài khoản hội viên đang bị khóa nên không thể tạo đơn thanh toán mới.")
            if purchase.payment_method == "MOCK" and not settings.mock_enabled:
                raise ApiError(409, "PAYMENT_PROVIDER_UNAVAILABLE", "Thanh toán mô phỏng chưa được bật.")

        response = client.post(
            "/internal/payment-orders",
            headers={**headers, "Idempotency-Key": str(purchase.id)},
            json=order_snapshot(purchase, purchase.payment_method).model_dump(mode="json"),
        )
        if response.status_code == 409:
            # Recover if a remote order for this subscription was committed by a concurrent or legacy key.
            lookup = client.get(f"/internal/payment-orders/by-subscription/{purchase.id}", headers=headers)
            if lookup.status_code == 200:
                return _validate_order_link(purchase, PaymentOrderLink.model_validate_json(lookup.content))
        if response.status_code == 503:
            body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
            if body.get("error", {}).get("code") == "PAYMENT_METHOD_UNAVAILABLE":
                raise ApiError(503, "PAYMENT_METHOD_UNAVAILABLE", "Phương thức thanh toán này hiện không khả dụng.")
        response.raise_for_status()
        order = PaymentOrderLink.model_validate_json(response.content)
    except ApiError:
        raise
    except (httpx.HTTPError, ValidationError, ValueError) as error:
        raise ApiError(503, "PAYMENT_UNAVAILABLE", "Chưa tạo được đơn thanh toán. Hãy thử lại.") from error
    return _validate_order_link(purchase, order)


def link_order(database: Session, purchase: Subscription, order: PaymentOrderLink) -> Subscription:
    # Refresh the locked row in case a concurrent retry or payment event updated it while calling Payment.
    current = database.scalar(
        select(Subscription)
        .where(Subscription.id == purchase.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        current is None
        or current.payment_order_id not in (None, order.id)
        or current.payment_method not in ("LEGACY", order.provider)
    ):
        raise ApiError(503, "PAYMENT_UNAVAILABLE", "Chưa thể liên kết đơn thanh toán.")
    if current.payment_order_id is None:
        current.payment_order_id = order.id
    if current.payment_method == "LEGACY":
        current.payment_method = order.provider
    # Never alter payment_status / starts_at / ends_at here: events own activation/terminal transitions.
    database.commit()
    return current


def purchase_for_member(
    member_id: UUID,
    body: PurchaseBody | CashPurchaseBody,
    request: Request,
    response: Response,
    principal: Principal,
    database: Session,
    idempotency_key: UUID | None,
) -> PurchaseView:
    if idempotency_key is None:
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "Thiếu Idempotency-Key.")
    settings = request.app.state.settings
    default_method: PaymentMethod = "MOCK" if settings.payment_provider == "MOCK" and settings.mock_enabled else "CASH"
    purchase, created = save_purchase(
        database, member_id, principal, body, idempotency_key, default_method, settings.mock_enabled,
    )
    if purchase.payment_order_id is None and purchase.payment_status == "PENDING_PAYMENT":
        purchase = link_order(database, purchase, request_order(request, purchase))
    response.status_code = 201 if created else 200
    return PurchaseView.from_subscription(purchase, utc_now())


def resume_purchase(
    database: Session,
    request: Request,
    *,
    member_id: UUID,
    purchase_id: UUID,
    allow_methods: tuple[str, ...] | None,
    member_active: bool,
) -> PurchaseView:
    purchase = database.scalar(
        select(Subscription).where(Subscription.id == purchase_id, Subscription.member_id == member_id)
    )
    if purchase is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy lượt mua gói tập.")
    if allow_methods is not None and purchase.payment_method not in allow_methods:
        raise ApiError(403, "FORBIDDEN", "Chỉ hỗ trợ phục hồi đơn tiền mặt tại quầy cho vai trò nhân viên.")
    if purchase.payment_status != "PENDING_PAYMENT" or purchase.payment_order_id is not None:
        return PurchaseView.from_subscription(purchase, utc_now())
    # Call Payment outside any DB lock, preferring remote lookup first to recover committed orders.
    order = request_order(request, purchase, prefer_lookup=True, allow_create=member_active)
    linked = link_order(database, purchase, order)
    return PurchaseView.from_subscription(linked, utc_now())


def _active_paid_subscriptions(database: Session, member_id: UUID, now: datetime) -> list[Subscription]:
    paid = database.scalars(
        select(Subscription)
        .where(
            Subscription.member_id == member_id,
            Subscription.payment_status == "PAID",
            Subscription.fulfillment_status == "FULFILLED",
        )
        .order_by(Subscription.ends_at.desc(), Subscription.id)
    ).all()
    return [
        sub for sub in paid
        if sub.starts_at is not None and sub.ends_at is not None and as_utc(sub.starts_at) <= now < as_utc(sub.ends_at)
    ]


def build_class_upgrade_status(database: Session, member_id: UUID) -> ClassUpgradeView:
    now = utc_now()
    active_subs = _active_paid_subscriptions(database, member_id, now)
    if any(sub.allows_classes_snapshot for sub in active_subs):
        return ClassUpgradeView(
            eligible=False,
            reason="ALREADY_HAS_CLASS_ACCESS",
            amount_vnd=CLASS_UPGRADE_AMOUNT_VND,
            booking_advance_days=CLASS_UPGRADE_ADVANCE_DAYS,
            max_future_bookings=CLASS_UPGRADE_MAX_FUTURE,
            allows_waitlist=CLASS_UPGRADE_ALLOWS_WAITLIST,
        )
    target = next(
        (
            sub for sub in active_subs
            if sub.allows_gym_snapshot and not sub.allows_classes_snapshot and sub.upgrade_target_subscription_id is None
        ),
        None,
    )
    if target is None or target.ends_at is None:
        return ClassUpgradeView(
            eligible=False,
            reason="NO_ACTIVE_GYM_PLAN",
            amount_vnd=CLASS_UPGRADE_AMOUNT_VND,
            booking_advance_days=CLASS_UPGRADE_ADVANCE_DAYS,
            max_future_bookings=CLASS_UPGRADE_MAX_FUTURE,
            allows_waitlist=CLASS_UPGRADE_ALLOWS_WAITLIST,
        )
    remaining_days = max(1, min(MAX_DURATION_DAYS, math.ceil((as_utc(target.ends_at) - now).total_seconds() / 86400)))
    pending = database.scalar(
        select(Subscription)
        .where(
            Subscription.member_id == member_id,
            Subscription.upgrade_target_subscription_id == target.id,
            Subscription.payment_status == "PENDING_PAYMENT",
        )
        .order_by(Subscription.created_at.desc(), Subscription.id)
    )
    return ClassUpgradeView(
        eligible=True,
        reason="ELIGIBLE",
        amount_vnd=CLASS_UPGRADE_AMOUNT_VND,
        booking_advance_days=CLASS_UPGRADE_ADVANCE_DAYS,
        max_future_bookings=CLASS_UPGRADE_MAX_FUTURE,
        allows_waitlist=CLASS_UPGRADE_ALLOWS_WAITLIST,
        remaining_days=remaining_days,
        target_subscription_id=target.id,
        target_plan_name=target.plan_name_snapshot,
        target_ends_at=as_utc(target.ends_at),
        pending_purchase_id=pending.id if pending else None,
        pending_payment_order_id=pending.payment_order_id if pending else None,
        pending_payment_method=pending.payment_method if pending else None,
    )


def save_class_upgrade(
    database: Session,
    member_id: UUID,
    principal: Principal,
    body: ClassUpgradeBody | CashClassUpgradeBody,
    key: UUID,
    default_method: PaymentMethod,
    mock_enabled: bool,
) -> tuple[Subscription, bool]:
    member = database.scalar(select(User).where(User.id == member_id).with_for_update())
    if member is None or member.role != "MEMBER":
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy hội viên.")
    if principal.user_id == member_id and not principal.matches_account(member):
        raise invalid_token()
    if not member.is_active:
        raise ApiError(403, "FORBIDDEN", "Tài khoản hội viên đang bị khóa.")

    existing = database.scalar(
        select(Subscription).where(Subscription.member_id == member_id, Subscription.idempotency_key == key)
    )
    if existing is not None:
        if (
            existing.upgrade_target_subscription_id is None
            or existing.created_by != principal.user_id
            or (body.payment_method is not None and existing.payment_method != body.payment_method)
        ):
            raise ApiError(409, "IDEMPOTENCY_CONFLICT", "Khóa này đã được dùng cho giao dịch có thông tin khác.")
        database.commit()
        return existing, False

    method = body.payment_method or default_method
    if method == "VNPAY":
        raise ApiError(409, "PAYMENT_PROVIDER_UNAVAILABLE", "VNPay không còn mở cho đơn mới. Vui lòng chọn SePay VietQR hoặc Tiền mặt.")
    if method == "MOCK" and not mock_enabled:
        raise ApiError(409, "PAYMENT_PROVIDER_UNAVAILABLE", "Thanh toán mô phỏng chưa được bật.")

    now = utc_now()
    active_subs = _active_paid_subscriptions(database, member_id, now)
    if any(sub.allows_classes_snapshot for sub in active_subs):
        raise ApiError(409, "ALREADY_HAS_CLASS_ACCESS", "Gói hiện tại của bạn đã bao gồm quyền đặt lớp nhóm.")
    target = next(
        (
            sub for sub in active_subs
            if sub.allows_gym_snapshot and not sub.allows_classes_snapshot and sub.upgrade_target_subscription_id is None
        ),
        None,
    )
    if target is None or target.ends_at is None:
        raise ApiError(409, "NO_ACTIVE_GYM_PLAN", "Bạn cần có gói tập phòng gym đang còn hiệu lực để mua thêm quyền đặt lớp.")

    pending = database.scalar(
        select(Subscription).where(
            Subscription.member_id == member_id,
            Subscription.upgrade_target_subscription_id == target.id,
            Subscription.payment_status == "PENDING_PAYMENT",
        )
    )
    if pending is not None:
        raise ApiError(409, "UPGRADE_ALREADY_PENDING", "Bạn đang có một đơn mở quyền đặt lớp chờ thanh toán. Hãy tiếp tục hoặc hủy đơn đó trước.")

    remaining_days = max(1, min(MAX_DURATION_DAYS, math.ceil((as_utc(target.ends_at) - now).total_seconds() / 86400)))
    upgrade_name = f"Mở quyền đặt lớp ({target.plan_name_snapshot})"[:120]
    purchase = Subscription(
        member_id=member_id,
        plan_id=target.plan_id,
        idempotency_key=key,
        plan_name_snapshot=upgrade_name,
        amount_vnd=CLASS_UPGRADE_AMOUNT_VND,
        duration_days=remaining_days,
        payment_method=method,
        allows_gym_snapshot=True,
        allows_classes_snapshot=True,
        booking_advance_days_snapshot=CLASS_UPGRADE_ADVANCE_DAYS,
        max_future_bookings_snapshot=CLASS_UPGRADE_MAX_FUTURE,
        allows_waitlist_snapshot=CLASS_UPGRADE_ALLOWS_WAITLIST,
        fulfillment_status="PENDING",
        created_by=principal.user_id,
        upgrade_target_subscription_id=target.id,
    )
    database.add(purchase)
    database.commit()
    return purchase, True


def upgrade_classes_for_member(
    member_id: UUID,
    body: ClassUpgradeBody | CashClassUpgradeBody,
    request: Request,
    response: Response,
    principal: Principal,
    database: Session,
    idempotency_key: UUID | None,
) -> PurchaseView:
    if idempotency_key is None:
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "Thiếu Idempotency-Key.")
    settings = request.app.state.settings
    default_method: PaymentMethod = "MOCK" if settings.payment_provider == "MOCK" and settings.mock_enabled else "CASH"
    purchase, created = save_class_upgrade(
        database, member_id, principal, body, idempotency_key, default_method, settings.mock_enabled,
    )
    if purchase.payment_order_id is None and purchase.payment_status == "PENDING_PAYMENT":
        purchase = link_order(database, purchase, request_order(request, purchase))
    response.status_code = 201 if created else 200
    return PurchaseView.from_subscription(purchase, utc_now())


def build_purchase_preview(database: Session, member_id: UUID, plan_id: UUID) -> PurchasePreviewView:
    plan = database.get(Plan, plan_id)
    if plan is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy gói tập.")
    if not plan.is_active or not plan.allows_gym:
        raise ApiError(409, "PLAN_UNAVAILABLE", "Gói tập đã ngừng bán hoặc chưa có quyền vào phòng tập.")

    now = utc_now()
    paid_subscriptions = database.scalars(
        select(Subscription)
        .where(
            Subscription.member_id == member_id,
            Subscription.payment_status == "PAID",
            Subscription.fulfillment_status == "FULFILLED",
        )
        .order_by(Subscription.ends_at.desc(), Subscription.id)
    ).all()

    active_subs = [
        sub for sub in paid_subscriptions
        if sub.starts_at and sub.ends_at and as_utc(sub.starts_at) <= now < as_utc(sub.ends_at)
    ]
    base_paid_subscriptions = [sub for sub in paid_subscriptions if sub.upgrade_target_subscription_id is None]
    active = next((sub for sub in active_subs if sub.upgrade_target_subscription_id is None), None) or (
        active_subs[0] if active_subs else None
    )
    active_has_classes = any(sub.allows_classes_snapshot for sub in active_subs)
    scheduled = [sub for sub in base_paid_subscriptions if sub.starts_at and as_utc(sub.starts_at) > now]
    latest_end = max((as_utc(sub.ends_at) for sub in base_paid_subscriptions if sub.ends_at is not None), default=None)

    estimated_starts = max(now, latest_end) if latest_end is not None else now
    estimated_ends = estimated_starts + timedelta(days=plan.duration_days)
    is_renewal = latest_end is not None and latest_end > now

    warnings: list[str] = []
    if is_renewal:
        warnings.append(
            "Gói mới sẽ bắt đầu nối tiếp ngay sau khi gói hiện tại và các gói đã lên lịch kết thúc."
        )
    if scheduled:
        warnings.append(f"Bạn đang có {len(scheduled)} gói đã lên lịch chờ kích hoạt trước đó.")
    if active is not None and not active_has_classes and plan.allows_group_classes:
        warnings.append(
            "Gói hiện tại chưa bao gồm quyền lớp nhóm. Quyền đặt lớp của gói mới chỉ có hiệu lực khi gói mới bắt đầu; hệ thống không nâng cấp tức thời (bạn có thể thanh toán thêm 50.000 đ ở mục Mở quyền đặt lớp để dùng ngay)."
        )

    return PurchasePreviewView(
        plan_id=plan.id,
        plan_name=plan.name,
        amount_vnd=plan.amount_vnd,
        duration_days=plan.duration_days,
        allows_gym=plan.allows_gym,
        allows_group_classes=plan.allows_group_classes,
        booking_advance_days=plan.booking_advance_days,
        max_future_bookings=plan.max_future_bookings,
        allows_waitlist=plan.allows_waitlist,
        is_renewal=is_renewal,
        current_active_plan_name=active.plan_name_snapshot if active else None,
        current_active_ends_at=as_utc(active.ends_at) if active and active.ends_at else None,
        scheduled_count=len(scheduled),
        estimated_starts_at=estimated_starts,
        estimated_ends_at=estimated_ends,
        warnings=warnings,
        disclaimer="Thời gian hiệu lực trên chỉ là dự kiến tại thời điểm xem trước; mốc kích hoạt chính thức do máy chủ tính khi thanh toán được xác nhận.",
    )


@router.post("/api/subscriptions/purchases", status_code=201)
def create_purchase(
    body: PurchaseBody,
    request: Request,
    response: Response,
    principal: SignedIn,
    database: Database,
    idempotency_key: UUID | None = Header(default=None),
) -> PurchaseView:
    require_role(principal, "MEMBER")
    return purchase_for_member(principal.user_id, body, request, response, principal, database, idempotency_key)


@router.get("/api/subscriptions/me/preview")
def preview_my_purchase(
    plan_id: UUID,
    principal: SignedIn,
    database: Database,
) -> PurchasePreviewView:
    require_role(principal, "MEMBER")
    return build_purchase_preview(database, principal.user_id, plan_id)


@router.get("/api/subscriptions/me/class-upgrade")
def get_my_class_upgrade(principal: SignedIn, database: Database) -> ClassUpgradeView:
    require_role(principal, "MEMBER")
    return build_class_upgrade_status(database, principal.user_id)


@router.post("/api/subscriptions/class-upgrade", status_code=201)
def create_my_class_upgrade(
    body: ClassUpgradeBody,
    request: Request,
    response: Response,
    principal: SignedIn,
    database: Database,
    idempotency_key: UUID | None = Header(default=None),
) -> PurchaseView:
    require_role(principal, "MEMBER")
    return upgrade_classes_for_member(principal.user_id, body, request, response, principal, database, idempotency_key)


@router.post("/api/subscriptions/me/{purchase_id}/resume")
def resume_my_purchase(
    purchase_id: UUID,
    request: Request,
    principal: SignedIn,
    database: Database,
) -> PurchaseView:
    require_role(principal, "MEMBER")
    return resume_purchase(
        database,
        request,
        member_id=principal.user_id,
        purchase_id=purchase_id,
        allow_methods=None,
        member_active=True,
    )


@router.post("/api/members/{member_id}/purchases", status_code=201)
def counter_purchase(
    member_id: UUID,
    body: CashPurchaseBody,
    request: Request,
    response: Response,
    principal: SignedIn,
    database: Database,
    idempotency_key: UUID | None = Header(default=None),
) -> PurchaseView:
    require_role(principal, "ADMIN", "STAFF")
    cashier = database.get(User, principal.user_id)
    if not principal.matches_account(cashier):
        raise invalid_token()
    return purchase_for_member(member_id, body, request, response, principal, database, idempotency_key)


@router.get("/api/members/{member_id}/subscriptions/preview")
def preview_member_purchase(
    member_id: UUID,
    plan_id: UUID,
    principal: SignedIn,
    database: Database,
) -> PurchasePreviewView:
    require_role(principal, "ADMIN", "STAFF")
    member_by_id(database, member_id)
    return build_purchase_preview(database, member_id, plan_id)


@router.get("/api/members/{member_id}/class-upgrade")
def get_member_class_upgrade(
    member_id: UUID,
    principal: SignedIn,
    database: Database,
) -> ClassUpgradeView:
    require_role(principal, "ADMIN", "STAFF")
    member_by_id(database, member_id)
    return build_class_upgrade_status(database, member_id)


@router.post("/api/members/{member_id}/class-upgrade", status_code=201)
def counter_class_upgrade(
    member_id: UUID,
    body: CashClassUpgradeBody,
    request: Request,
    response: Response,
    principal: SignedIn,
    database: Database,
    idempotency_key: UUID | None = Header(default=None),
) -> PurchaseView:
    require_role(principal, "ADMIN", "STAFF")
    cashier = database.get(User, principal.user_id)
    if not principal.matches_account(cashier):
        raise invalid_token()
    return upgrade_classes_for_member(member_id, body, request, response, principal, database, idempotency_key)


@router.post("/api/members/{member_id}/subscriptions/{purchase_id}/resume")
def resume_member_purchase(
    member_id: UUID,
    purchase_id: UUID,
    request: Request,
    principal: SignedIn,
    database: Database,
) -> PurchaseView:
    require_role(principal, "ADMIN", "STAFF")
    cashier = database.get(User, principal.user_id)
    if not principal.matches_account(cashier):
        raise invalid_token()
    member = member_by_id(database, member_id)
    return resume_purchase(
        database,
        request,
        member_id=member.id,
        purchase_id=purchase_id,
        allow_methods=("CASH",),
        member_active=member.is_active,
    )


@router.get("/api/subscriptions/me")
def list_purchases(
    principal: SignedIn,
    database: Database,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[PurchaseView]:
    require_role(principal, "MEMBER")
    return member_purchases(database, principal.user_id, limit, offset)


@router.get("/api/members/{member_id}/subscriptions")
def list_member_purchases(
    member_id: UUID,
    principal: SignedIn,
    database: Database,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[PurchaseView]:
    require_role(principal, "ADMIN", "STAFF")
    member_by_id(database, member_id)
    return member_purchases(database, member_id, limit, offset)


def member_purchases(database: Session, member_id: UUID, limit: int, offset: int) -> Page[PurchaseView]:
    statement = (
        select(Subscription)
        .where(Subscription.member_id == member_id)
        .order_by(Subscription.created_at.desc(), Subscription.id)
    )
    subscriptions, total = paginate(database, statement, limit, offset)
    now = utc_now()
    return Page(
        items=[PurchaseView.from_subscription(purchase, now) for purchase in subscriptions],
        limit=limit,
        offset=offset,
        total=total,
    )


@router.get("/api/subscriptions/me/{purchase_id}")
def get_my_purchase(purchase_id: UUID, principal: SignedIn, database: Database) -> PurchaseView:
    require_role(principal, "MEMBER")
    purchase = database.scalar(
        select(Subscription).where(Subscription.id == purchase_id, Subscription.member_id == principal.user_id)
    )
    if purchase is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy lượt mua gói tập.")
    return PurchaseView.from_subscription(purchase, utc_now())


@router.get("/internal/members/{member_id}/eligibility")
def get_eligibility(
    member_id: UUID,
    at: AwareDatetime,
    request: Request,
    database: Database,
    until: AwareDatetime | None = None,
    purpose: EligibilityPurpose = "GYM_ACCESS",
    x_service_token: str = Header(default=""),
) -> Eligibility:
    expected_token = request.app.state.settings.booking_membership_token
    if not hmac.compare_digest(x_service_token.encode(), expected_token.encode()):
        raise ApiError(401, "INVALID_SERVICE_TOKEN", "Yêu cầu xác thực dịch vụ nội bộ.")
    checked_at = as_utc(at)
    end_at = as_utc(until) if until is not None else None
    if (purpose == "GROUP_CLASS" and end_at is None) or (end_at is not None and end_at <= checked_at):
        raise ApiError(422, "VALIDATION_ERROR", "Khoảng kiểm tra quyền tập phải có thời điểm kết thúc sau thời điểm bắt đầu.")
    user = database.get(User, member_id)
    if user is None or user.role != "MEMBER":
        return Eligibility(member_id=member_id, eligible=False, reason="MEMBER_NOT_FOUND", checked_at=checked_at)
    if not user.is_active:
        return Eligibility(member_id=member_id, eligible=False, reason="MEMBER_INACTIVE", checked_at=checked_at)

    return subscription_eligibility(database, member_id, checked_at, end_at if purpose == "GROUP_CLASS" else None)


@router.get("/api/subscriptions/review-queue")
def list_fulfillment_review_queue(
    principal: SignedIn,
    database: Database,
    status: Literal["REQUIRES_REVIEW", "RESOLVED"] | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[FulfillmentReviewItemView]:
    require_role(principal, "ADMIN", "STAFF")
    statuses = (status,) if status is not None else ("REQUIRES_REVIEW", "RESOLVED")
    statement = (
        select(Subscription)
        .where(Subscription.fulfillment_status.in_(statuses))
        .order_by(Subscription.created_at.desc(), Subscription.id)
    )
    rows, total = paginate(database, statement, limit, offset)
    now = utc_now()
    items = [
        FulfillmentReviewItemView(
            **PurchaseView.from_subscription(row, now).model_dump(),
            member_id=row.member_id,
            created_at=as_utc(row.created_at),
        )
        for row in rows
    ]
    return Page(items=items, limit=limit, offset=offset, total=total)


@router.post("/api/subscriptions/{subscription_id}/resolve-review")
def resolve_fulfillment_review(
    subscription_id: UUID,
    body: FulfillmentReviewResolveBody,
    request: Request,
    principal: SignedIn,
    database: Database,
) -> FulfillmentReviewItemView:
    require_role(principal, "ADMIN")
    sub = database.scalar(select(Subscription).where(Subscription.id == subscription_id).with_for_update())
    if sub is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy bản ghi gói tập cần xử lý.")
    if sub.fulfillment_status != "REQUIRES_REVIEW":
        raise ApiError(409, "SUBSCRIPTION_NOT_IN_REVIEW", "Bản ghi này không ở trạng thái chờ xử lý ngoại lệ cấp quyền.")
    now = utc_now()
    before = {
        "payment_status": sub.payment_status,
        "fulfillment_status": sub.fulfillment_status,
        "fulfillment_reason": sub.fulfillment_reason,
    }
    note_text = body.note if not body.evidence_ref else f"{body.note} [Ref: {body.evidence_ref}]"
    sub.fulfillment_status = "RESOLVED"
    sub.fulfillment_resolved_at = now
    sub.fulfillment_resolved_by = principal.user_id
    sub.fulfillment_resolution_note = note_text[:500]
    record_audit(
        database,
        actor_id=principal.user_id,
        actor_role=principal.role,
        action="SUBSCRIPTION_FULFILLMENT_RESOLVED",
        resource_type="SUBSCRIPTION",
        resource_id=sub.id,
        correlation_id=request.state.correlation_id,
        reason=sub.fulfillment_resolution_note,
        before_state=before,
        after_state={
            "payment_status": sub.payment_status,
            "fulfillment_status": sub.fulfillment_status,
            "fulfillment_reason": sub.fulfillment_reason,
            "evidence_ref": body.evidence_ref,
        },
    )
    database.commit()
    return FulfillmentReviewItemView(
        **PurchaseView.from_subscription(sub, now).model_dump(),
        member_id=sub.member_id,
        created_at=as_utc(sub.created_at),
    )


def _rank_class_subscription(sub: Subscription) -> tuple[int, int, datetime, str]:
    """Deterministic selection when multiple active subscriptions cover a class (never sum quotas)."""
    cap_rank = 10_000 if sub.max_future_bookings_snapshot is None else sub.max_future_bookings_snapshot
    adv_rank = 10_000 if sub.booking_advance_days_snapshot is None else sub.booking_advance_days_snapshot
    return (cap_rank, adv_rank, as_utc(sub.ends_at), str(sub.id))


def subscription_eligibility(
    database: Session,
    member_id: UUID,
    checked_at: datetime,
    class_ends_at: datetime | None,
) -> Eligibility:
    window = (
        select(Subscription)
        .where(
            Subscription.member_id == member_id,
            Subscription.payment_status == "PAID",
            Subscription.fulfillment_status == "FULFILLED",
            Subscription.starts_at <= checked_at,
            Subscription.ends_at > checked_at,
        )
        .order_by(Subscription.ends_at.desc(), Subscription.id)
    )
    if class_ends_at is not None:
        window = window.where(Subscription.ends_at >= class_ends_at)
    candidates = list(database.scalars(window).all())
    if not candidates:
        return Eligibility(member_id=member_id, eligible=False, reason="NO_VALID_SUBSCRIPTION", checked_at=checked_at)

    if class_ends_at is not None:
        class_candidates = [sub for sub in candidates if sub.allows_classes_snapshot]
        if class_candidates:
            subscription = max(class_candidates, key=_rank_class_subscription)
            eligible = True
        else:
            subscription = candidates[0]
            eligible = False
    else:
        gym_candidates = [sub for sub in candidates if sub.allows_gym_snapshot]
        if gym_candidates:
            # Prefer a class-capable subscription if one covers checked_at so callers reading quota at `now`
            # see the member's authoritative class entitlement too (e.g. Basic + Class Add-on).
            class_gym = [sub for sub in gym_candidates if sub.allows_classes_snapshot]
            subscription = max(class_gym, key=_rank_class_subscription) if class_gym else gym_candidates[0]
            eligible = True
        else:
            subscription = candidates[0]
            eligible = False

    return Eligibility(
        member_id=member_id,
        eligible=eligible,
        reason="ELIGIBLE" if eligible else "BENEFIT_DENIED",
        checked_at=checked_at,
        subscription_id=subscription.id,
        starts_at=as_utc(subscription.starts_at) if subscription.starts_at else None,
        ends_at=as_utc(subscription.ends_at) if subscription.ends_at else None,
        plan_name=subscription.plan_name_snapshot,
        allows_gym=subscription.allows_gym_snapshot,
        allows_group_classes=subscription.allows_classes_snapshot,
        booking_advance_days=subscription.booking_advance_days_snapshot,
        max_future_bookings=subscription.max_future_bookings_snapshot,
        allows_waitlist=bool(subscription.allows_waitlist_snapshot),
        entitlement_version=2,
    )
