from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from .models import ProcessedEvent, Subscription, User, as_utc, utc_now
from .schemas import OrderSnapshot


PAYMENT_SUCCEEDED = "payment.succeeded"


class RejectedPaymentEvent(ValueError):
    pass


class PaymentSucceededData(OrderSnapshot):
    model_config = ConfigDict(extra="forbid")

    payment_order_id: UUID
    provider: Literal["MOCK", "VNPAY"]
    paid_at: AwareDatetime


class PaymentSucceeded(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    event_type: Literal["payment.succeeded"]
    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    occurred_at: AwareDatetime
    correlation_id: UUID
    data: PaymentSucceededData


def activate_subscription(
    sessions: sessionmaker,
    event: PaymentSucceeded,
) -> Literal["activated", "duplicate"]:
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
            or subscription.payment_order_id not in (None, data.payment_order_id)
        ):
            raise RejectedPaymentEvent("snapshot_mismatch")

        processed = database.get(ProcessedEvent, event.event_id)
        if processed is not None and processed.subscription_id != subscription.id:
            raise RejectedPaymentEvent("event_id_already_used")

        if subscription.payment_status == "PAID":
            if subscription.payment_order_id != data.payment_order_id:
                raise RejectedPaymentEvent("paid_subscription_has_different_order")
            if processed is None:
                database.add(ProcessedEvent(event_id=event.event_id, subscription_id=subscription.id))
            return "duplicate"

        if processed is not None:
            raise RejectedPaymentEvent("processed_event_has_unpaid_subscription")

        latest_end = database.scalar(
            select(func.max(Subscription.ends_at)).where(
                Subscription.member_id == member.id,
                Subscription.payment_status == "PAID",
            )
        )
        starts_at = utc_now()
        if latest_end is not None:
            starts_at = max(starts_at, as_utc(latest_end))

        subscription.payment_order_id = data.payment_order_id
        subscription.payment_status = "PAID"
        subscription.starts_at = starts_at
        subscription.ends_at = starts_at + timedelta(days=subscription.duration_days)
        database.add(ProcessedEvent(event_id=event.event_id, subscription_id=subscription.id))
        return "activated"
