import hmac
from uuid import UUID

import httpx
from fastapi import APIRouter, Header, Request, Response
from pydantic import AwareDatetime, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import SignedIn, require_role
from .database import Database, Limit, Offset, paginate
from .errors import ApiError
from .models import Plan, Subscription, User, as_utc, utc_now
from .schemas import Eligibility, OrderSnapshot, Page, PaymentOrderLink, PurchaseBody, PurchaseView


router = APIRouter()


def save_purchase(
    database: Session,
    member_id: UUID,
    plan_id: UUID,
    key: UUID,
) -> tuple[Subscription, bool]:
    # Serialize purchases for a member without keeping a lock while calling Payment.
    member = database.scalar(select(User.id).where(User.id == member_id).with_for_update())
    if member is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy hội viên.")
    existing = database.scalar(
        select(Subscription).where(Subscription.member_id == member_id, Subscription.idempotency_key == key)
    )
    if existing is not None:
        if existing.plan_id != plan_id:
            raise ApiError(409, "IDEMPOTENCY_CONFLICT", "Khóa này đã được dùng cho một gói khác.")
        database.commit()
        return existing, False

    plan = database.scalar(select(Plan).where(Plan.id == plan_id).with_for_update())
    if plan is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy gói tập.")
    if not plan.is_active:
        raise ApiError(409, "PLAN_UNAVAILABLE", "Gói tập đã ngừng bán.")
    purchase = Subscription(
        member_id=member_id,
        plan_id=plan.id,
        idempotency_key=key,
        plan_name_snapshot=plan.name,
        amount_vnd=plan.amount_vnd,
        duration_days=plan.duration_days,
    )
    database.add(purchase)
    database.commit()
    return purchase, True


def request_order(request: Request, purchase: Subscription) -> UUID:
    settings = request.app.state.settings
    snapshot = OrderSnapshot(
        subscription_id=purchase.id,
        member_id=purchase.member_id,
        plan_id=purchase.plan_id,
        amount_vnd=purchase.amount_vnd,
        currency=purchase.currency,
    )
    try:
        response = request.app.state.payment_client.post(
            "/internal/payment-orders",
            headers={
                "X-Service-Token": settings.membership_payment_token,
                "Idempotency-Key": str(purchase.id),
                "X-Correlation-ID": request.state.correlation_id,
            },
            json=snapshot.model_dump(mode="json"),
        )
        response.raise_for_status()
        order = PaymentOrderLink.model_validate_json(response.content)
    except (httpx.HTTPError, ValidationError) as error:
        raise ApiError(503, "PAYMENT_UNAVAILABLE", "Chưa tạo được đơn thanh toán. Hãy thử lại.") from error
    if order.model_dump(exclude={"id"}) != snapshot.model_dump():
        raise ApiError(503, "PAYMENT_UNAVAILABLE", "Đơn thanh toán không khớp lượt mua.")
    return order.id


def link_order(database: Session, purchase: Subscription, order_id: UUID) -> None:
    # Refresh the locked row in case a concurrent retry linked it after our request began.
    current = database.scalar(
        select(Subscription)
        .where(Subscription.id == purchase.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if current is None or current.payment_order_id not in (None, order_id):
        raise ApiError(503, "PAYMENT_UNAVAILABLE", "Chưa thể liên kết đơn thanh toán.")
    current.payment_order_id = order_id
    database.commit()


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
    if idempotency_key is None:
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "Thiếu Idempotency-Key.")

    purchase, created = save_purchase(database, principal.user_id, body.plan_id, idempotency_key)
    if purchase.payment_order_id is None:
        order_id = request_order(request, purchase)
        link_order(database, purchase, order_id)
    response.status_code = 201 if created else 200
    return PurchaseView.from_subscription(purchase, utc_now())


@router.get("/api/subscriptions/me")
def list_purchases(
    principal: SignedIn,
    database: Database,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[PurchaseView]:
    require_role(principal, "MEMBER")
    statement = (
        select(Subscription)
        .where(Subscription.member_id == principal.user_id)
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
    x_service_token: str = Header(default=""),
) -> Eligibility:
    expected_token = request.app.state.settings.booking_membership_token
    if not hmac.compare_digest(x_service_token.encode(), expected_token.encode()):
        raise ApiError(401, "INVALID_SERVICE_TOKEN", "Yêu cầu xác thực dịch vụ nội bộ.")
    checked_at = as_utc(at)
    user = database.get(User, member_id)
    if user is None or user.role != "MEMBER":
        return Eligibility(member_id=member_id, eligible=False, reason="MEMBER_NOT_FOUND", checked_at=checked_at)
    if not user.is_active:
        return Eligibility(member_id=member_id, eligible=False, reason="MEMBER_INACTIVE", checked_at=checked_at)

    subscription = database.scalar(
        select(Subscription)
        .where(
            Subscription.member_id == member_id,
            Subscription.payment_status == "PAID",
            Subscription.starts_at <= checked_at,
            Subscription.ends_at > checked_at,
        )
        .order_by(Subscription.ends_at.desc(), Subscription.id)
        .limit(1)
    )
    if subscription is None:
        return Eligibility(member_id=member_id, eligible=False, reason="NO_VALID_SUBSCRIPTION", checked_at=checked_at)
    return Eligibility(
        member_id=member_id,
        eligible=True,
        reason="ELIGIBLE",
        checked_at=checked_at,
        subscription_id=subscription.id,
        ends_at=as_utc(subscription.ends_at),
    )
