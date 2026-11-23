from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from .db import as_utc

AmountVnd = Annotated[int, Field(strict=True, gt=0, le=9_999_999_999)]
UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]
Provider = Literal["MOCK", "VNPAY"]
PaymentStatus = Literal["PENDING", "PAID", "FAILED"]


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    subscription_id: UUID
    member_id: UUID
    plan_id: UUID
    amount_vnd: AmountVnd
    currency: Literal["VND"]


class OrderView(Snapshot):
    id: UUID
    provider: Provider
    status: PaymentStatus
    created_at: UtcDatetime
    paid_at: UtcDatetime | None


class OrderList(BaseModel):
    items: list[OrderView]
    limit: int
    offset: int
    total: int


class CheckoutView(BaseModel):
    payment_order_id: UUID
    provider: Provider
    checkout_url: str
    expires_at: UtcDatetime


class CheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MockResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["SUCCESS", "FAILURE", "TIMEOUT"]
