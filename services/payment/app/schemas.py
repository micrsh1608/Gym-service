from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .db import as_utc

AmountVnd = Annotated[int, Field(strict=True, gt=0, le=9_999_999_999)]
UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]
Provider = Literal["MOCK", "VNPAY", "CASH", "SEPAY"]
CheckoutProvider = Literal["MOCK", "VNPAY", "SEPAY"]
PaymentStatus = Literal["PENDING", "REVIEW", "PAID", "FAILED", "CANCELLED"]
AttemptStatus = Literal["PENDING", "REVIEW", "PAID", "FAILED"]
ReviewSource = Literal["IPN", "QUERYDR", "SYSTEM", "SEPAY_WEBHOOK", "SEPAY_API"]
ReviewResolutionStatus = Literal["UNRESOLVED", "ACKNOWLEDGED", "RESOLVED_WITH_EVIDENCE"]
ReconcileOutcome = Literal[
    "CONFIRMED_PAID", "CONFIRMED_NOT_PAID", "STILL_UNKNOWN", "CONFLICT", "PROVIDER_UNAVAILABLE",
]
NonEmptyNote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
EvidenceRef = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    subscription_id: UUID
    member_id: UUID
    plan_id: UUID
    amount_vnd: AmountVnd
    currency: Literal["VND"]


class OrderCreate(Snapshot):
    # Only an existing, matching RC1 order can be replayed without a provider.
    provider: Provider | None = None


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
    provider: CheckoutProvider
    checkout_url: str
    expires_at: UtcDatetime
    payment_code: str | None = None
    amount_vnd: int | None = None
    bank_code: str | None = None
    bank_account: str | None = None
    account_holder: str | None = None
    qr_image_url: str | None = None
    mode: Literal["test", "live"] | None = None


class CheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MockResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["SUCCESS", "FAILURE", "TIMEOUT"]


class CashConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    received_amount_vnd: AmountVnd
    note: Annotated[str, Field(max_length=500)] | None = None


class ReceiptView(BaseModel):
    id: UUID | None = None
    payment_order_id: UUID
    subscription_id: UUID
    member_id: UUID
    amount_vnd: AmountVnd
    currency: Literal["VND"]
    provider: Provider
    receipt_no: str | None = None
    provider_transaction_no: str | None = None
    received_by: UUID | None = None
    paid_at: UtcDatetime
    status: Literal["PAID"] = "PAID"
    note: str | None = None


class AttemptView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    txn_ref: str
    provider: CheckoutProvider
    status: AttemptStatus
    payment_code: str | None = None
    provider_transaction_no: str | None
    provider_response_code: str | None
    provider_transaction_status: str | None
    provider_transaction_date: str | None = None
    last_callback_at: UtcDatetime | None
    last_callback_transaction_no: str | None
    last_reconciled_at: UtcDatetime | None = None
    last_reconcile_outcome: str | None = None
    review_reason: str | None
    created_at: UtcDatetime
    expires_at: UtcDatetime
    confirmed_at: UtcDatetime | None


class ReviewRecordView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    payment_order_id: UUID
    payment_attempt_id: UUID
    source: ReviewSource = "IPN"
    reason: str
    provider_transaction_no: str | None
    amount_vnd: AmountVnd
    provider_response_code: str
    provider_transaction_status: str
    observed_at: UtcDatetime
    resolution_status: ReviewResolutionStatus = "UNRESOLVED"
    resolved_at: UtcDatetime | None = None
    resolved_by: UUID | None = None
    resolution_note: str | None = None
    resolution_evidence_ref: str | None = None


class AdminOrderView(OrderView):
    attempts: list[AttemptView]
    review_records: list[ReviewRecordView]
    receipt: ReceiptView | None = None
    needs_review: bool = False
    can_reconcile: bool = False


class ReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt_id: UUID | None = None


class ReconcileEvidenceView(BaseModel):
    request_id: str
    txn_ref: str
    transaction_date: str
    response_id: str | None = None
    response_code: str | None = None
    transaction_status: str | None = None
    transaction_type: str | None = None
    provider_transaction_no: str | None = None
    bank_code: str | None = None
    pay_date: str | None = None
    message: str | None = None
    detail: str | None = None


class ReconcileView(BaseModel):
    payment_order_id: UUID
    attempt_id: UUID
    outcome: ReconcileOutcome
    order_status: PaymentStatus
    attempt_status: AttemptStatus
    can_retry: bool
    evidence: ReconcileEvidenceView


class ReviewResolutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution_status: Literal["ACKNOWLEDGED", "RESOLVED_WITH_EVIDENCE"]
    note: NonEmptyNote
    evidence_ref: EvidenceRef | None = None

    @model_validator(mode="after")
    def require_evidence_for_resolution(self):
        if self.resolution_status == "RESOLVED_WITH_EVIDENCE" and not self.evidence_ref:
            raise ValueError("evidence_ref is required when marking RESOLVED_WITH_EVIDENCE.")
        return self


class PaymentStatsView(BaseModel):
    from_at: UtcDatetime
    to_at: UtcDatetime
    timezone: Literal["Asia/Ho_Chi_Minh"] = "Asia/Ho_Chi_Minh"
    cash_paid_amount_vnd: int
    sepay_test_paid_amount_vnd: int = 0
    vnpay_sandbox_paid_amount_vnd: int
    mock_paid_amount_vnd: int
    paid_count: int
    pending_count: int
    review_count: int
    failed_count: int
    cancelled_count: int
    created_orders_count: int = 0
    review_backlog_count: int = 0
    unresolved_late_success_count: int = 0


class StaffCashSummaryItem(BaseModel):
    staff_id: UUID
    receipt_count: int
    total_amount_vnd: int


class StaffCashSummaryView(BaseModel):
    from_at: UtcDatetime
    to_at: UtcDatetime
    timezone: Literal["Asia/Ho_Chi_Minh"] = "Asia/Ho_Chi_Minh"
    items: list[StaffCashSummaryItem]
    total_receipt_count: int
    total_amount_vnd: int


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
    created_at: UtcDatetime


class AuditLogList(BaseModel):
    items: list[AuditLogView]
    limit: int
    offset: int
    total: int
