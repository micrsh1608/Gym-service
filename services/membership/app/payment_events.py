from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from .audit import record_audit
from .models import ProcessedEvent, Subscription, User, as_utc, utc_now
from .notifications import create_notification
from .schemas import OrderSnapshot


PAYMENT_SUCCEEDED = "payment.succeeded"
PAYMENT_FAILED = "payment.failed"
PAYMENT_CANCELLED = "payment.cancelled"
PAYMENT_EVENT_TYPES = (PAYMENT_SUCCEEDED, PAYMENT_FAILED, PAYMENT_CANCELLED)
PAYMENT_EVENT_STATUS = {PAYMENT_SUCCEEDED: "PAID", PAYMENT_FAILED: "PAYMENT_FAILED", PAYMENT_CANCELLED: "CANCELLED"}
TerminalReason = Annotated[str, StringConstraints(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]


class RejectedPaymentEvent(ValueError):
    pass


class PaymentEventData(OrderSnapshot):
    model_config = ConfigDict(extra="forbid")

    payment_order_id: UUID


class PaymentSucceededData(PaymentEventData):
    paid_at: AwareDatetime


class PaymentFailedData(PaymentEventData):
    failed_at: AwareDatetime
    reason: TerminalReason


class PaymentCancelledData(PaymentEventData):
    cancelled_at: AwareDatetime
    reason: TerminalReason


class PaymentEventEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    occurred_at: AwareDatetime
    correlation_id: UUID


class PaymentSucceeded(PaymentEventEnvelope):
    event_type: Literal["payment.succeeded"]
    data: PaymentSucceededData


class PaymentFailed(PaymentEventEnvelope):
    event_type: Literal["payment.failed"]
    data: PaymentFailedData


class PaymentCancelled(PaymentEventEnvelope):
    event_type: Literal["payment.cancelled"]
    data: PaymentCancelledData


PaymentEvent = Annotated[PaymentSucceeded | PaymentFailed | PaymentCancelled, Field(discriminator="event_type")]
payment_event_adapter = TypeAdapter(PaymentEvent)


def activate_subscription(
    sessions: sessionmaker,
    event: PaymentEvent,
) -> Literal["activated", "duplicate", "ignored", "failed", "cancelled", "review_required"]:
    data = event.data
    with sessions.begin() as database:
        # Purchases and renewals for one member take this lock before touching subscriptions.
        member = database.scalar(select(User).where(User.id == data.member_id).with_for_update())
        if member is None or member.role != "MEMBER":
            raise RejectedPaymentEvent("member_not_found")
        subscription = database.scalar(
            select(Subscription).where(Subscription.id == data.subscription_id).with_for_update()
        )
        if subscription is None:
            raise RejectedPaymentEvent("subscription_not_found")
        if (
            subscription.member_id != data.member_id
            or subscription.plan_id != data.plan_id
            or subscription.amount_vnd != data.amount_vnd
            or subscription.currency != data.currency
            or subscription.payment_method not in ("LEGACY", data.provider)
            or subscription.payment_order_id not in (None, data.payment_order_id)
        ):
            raise RejectedPaymentEvent("snapshot_mismatch")

        processed = database.get(ProcessedEvent, event.event_id)
        if processed is not None and (processed.subscription_id != subscription.id or processed.event_type != event.event_type):
            raise RejectedPaymentEvent("event_id_already_used")
        if processed is None:
            database.add(ProcessedEvent(event_id=event.event_id, subscription_id=subscription.id, event_type=event.event_type))

        if subscription.payment_status == "PAID":
            if subscription.payment_order_id != data.payment_order_id:
                raise RejectedPaymentEvent("paid_subscription_has_different_order")
            if subscription.payment_method == "LEGACY":
                subscription.payment_method = data.provider
            return "duplicate" if isinstance(event, PaymentSucceeded) else "ignored"

        event_status = PAYMENT_EVENT_STATUS[event.event_type]
        if subscription.payment_status != "PENDING_PAYMENT":
            if subscription.payment_status != event_status or subscription.payment_order_id != data.payment_order_id:
                raise RejectedPaymentEvent("terminal_status_conflict")
            return "duplicate"

        if processed is not None:
            raise RejectedPaymentEvent("processed_event_has_unpaid_subscription")

        subscription.payment_order_id = data.payment_order_id
        subscription.payment_method = data.provider

        if isinstance(event, PaymentCancelled):
            subscription.payment_status = event_status
            subscription.cancelled_at = as_utc(event.data.cancelled_at)
            subscription.failure_reason = event.data.reason
            return "cancelled"
        if isinstance(event, PaymentFailed):
            subscription.payment_status = event_status
            subscription.failure_reason = event.data.reason
            return "failed"

        now = utc_now()
        if subscription.upgrade_target_subscription_id is not None:
            target = database.scalar(
                select(Subscription)
                .where(Subscription.id == subscription.upgrade_target_subscription_id)
                .with_for_update()
            )
            valid_target = (
                target is not None
                and target.member_id == subscription.member_id
                and target.payment_status == "PAID"
                and target.fulfillment_status == "FULFILLED"
                and target.upgrade_target_subscription_id is None
                and target.allows_gym_snapshot
                and not target.allows_classes_snapshot
                and target.starts_at is not None
                and target.ends_at is not None
                and as_utc(target.ends_at) > now
            )
            if not valid_target:
                expired_target = (
                    target is not None
                    and target.member_id == subscription.member_id
                    and target.payment_status == "PAID"
                    and target.ends_at is not None
                    and as_utc(target.ends_at) <= now
                )
                reason = "ADDON_TARGET_EXPIRED" if expired_target else "ADDON_TARGET_INVALID"
                subscription.payment_status = "PAID"
                subscription.starts_at = None
                subscription.ends_at = None
                subscription.fulfillment_status = "REQUIRES_REVIEW"
                subscription.fulfillment_reason = reason
                record_audit(
                    database,
                    actor_id=None,
                    actor_role="SYSTEM",
                    action="ADDON_FULFILLMENT_REVIEW_REQUIRED",
                    resource_type="SUBSCRIPTION",
                    resource_id=subscription.id,
                    correlation_id=str(event.correlation_id),
                    reason=reason,
                    after_state={
                        "payment_order_id": str(data.payment_order_id),
                        "upgrade_target_subscription_id": str(subscription.upgrade_target_subscription_id),
                        "payment_status": "PAID",
                        "fulfillment_status": "REQUIRES_REVIEW",
                        "fulfillment_reason": reason,
                    },
                )
                create_notification(
                    database,
                    member_id=subscription.member_id,
                    notification_type="membership.addon.review_required",
                    title="Đã nhận thanh toán nâng cấp lớp — đang chờ quầy xử lý",
                    body=(
                        f"GymFlow đã nhận {subscription.amount_vnd:,}đ cho gói bổ sung quyền lớp, "
                        f"tuy nhiên gói gốc đã hết hạn hoặc không còn hợp lệ tại thời điểm kích hoạt. "
                        f"Mã đơn {data.payment_order_id} đã chuyển hàng đợi rà soát để quầy hỗ trợ trực tiếp."
                    ),
                    dedup_key=f"addon-review:{data.payment_order_id}",
                    action_route="/subscriptions",
                    enqueue_email=True,
                )
                return "review_required"

            subscription.starts_at = now
            subscription.ends_at = as_utc(target.ends_at)
            subscription.payment_status = "PAID"
            subscription.fulfillment_status = "FULFILLED"
            subscription.fulfillment_reason = None
            create_notification(
                database,
                member_id=subscription.member_id,
                notification_type="membership.payment.activated",
                title=f"Đã mở quyền lớp nhóm: {subscription.plan_name_snapshot}",
                body=f"Thanh toán {subscription.amount_vnd:,}đ đã xác nhận. Bạn có thể đặt lớp nhóm (tối đa 3 suất tương lai, đặt trước 7 ngày) ngay bây giờ.",
                dedup_key=f"payment-activated:{data.payment_order_id}",
                action_route="/classes",
                enqueue_email=True,
            )
            return "activated"

        latest_end = database.scalar(
            select(func.max(Subscription.ends_at)).where(
                Subscription.member_id == member.id,
                Subscription.payment_status == "PAID",
                Subscription.fulfillment_status == "FULFILLED",
                Subscription.upgrade_target_subscription_id.is_(None),
                Subscription.id != subscription.id,
            )
        )
        starts_at = now
        if latest_end is not None:
            starts_at = max(starts_at, as_utc(latest_end))
        ends_at = starts_at + timedelta(days=subscription.duration_days)

        subscription.starts_at = starts_at
        subscription.ends_at = ends_at
        subscription.payment_status = "PAID"
        subscription.fulfillment_status = "FULFILLED"
        subscription.fulfillment_reason = None
        create_notification(
            database,
            member_id=subscription.member_id,
            notification_type="membership.payment.activated",
            title=f"Kích hoạt thành công gói {subscription.plan_name_snapshot}",
            body=f"Thanh toán {subscription.amount_vnd:,}đ cho gói {subscription.plan_name_snapshot} ({subscription.duration_days} ngày) đã được xác nhận.",
            dedup_key=f"payment-activated:{data.payment_order_id}",
            action_route="/subscriptions",
            enqueue_email=True,
        )
        return "activated"
