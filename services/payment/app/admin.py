from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import AwareDatetime
from sqlalchemy import case, exists, func, or_, select

from .api import Database
from .audit import record_audit
from .auth import Actor, require_admin
from .cash import receipt_view
from .db import as_utc, utcnow
from .errors import ApiError, correlation_id
from .gateways import VIETNAM_TIME
from .models import (
    CashReceipt,
    PaymentAttempt,
    PaymentAuditLog,
    PaymentOrder,
    PaymentReviewRecord,
    SepayAttemptDetail,
)
from .orders import effective_order_status, order_view
from .reconciliation import ReconcileRateLimitError, reconcile_vnpay_order
from .schemas import (
    AdminOrderView,
    AttemptView,
    AuditLogList,
    AuditLogView,
    OrderList,
    PaymentStatsView,
    PaymentStatus,
    Provider,
    ReconcileRequest,
    ReconcileView,
    ReviewRecordView,
    ReviewResolutionRequest,
    StaffCashSummaryItem,
    StaffCashSummaryView,
)
from .sepay import reconcile_sepay_order

router = APIRouter(prefix="/api/payments/admin", dependencies=[Depends(require_admin)])
AdminActor = Annotated[Actor, Depends(require_admin)]


def finance_timestamp():
    return case((PaymentOrder.status == "PAID", PaymentOrder.paid_at), else_=PaymentOrder.created_at)


def unresolved_late_evidence_exists():
    return exists().where(
        PaymentReviewRecord.payment_order_id == PaymentOrder.id,
        PaymentReviewRecord.reason.in_(("SUCCESS_AFTER_ORDER_CLOSED", "DUPLICATE_TRANSFER", "LATE_TRANSFER")),
        PaymentReviewRecord.resolution_status != "RESOLVED_WITH_EVIDENCE",
    )


def requires_review_condition(effective):
    return or_(effective == "REVIEW", unresolved_late_evidence_exists())


def validate_window(from_at: AwareDatetime | None, to_at: AwareDatetime | None) -> None:
    if from_at is not None and to_at is not None and from_at >= to_at:
        raise ApiError(422, "VALIDATION_ERROR", "The end of the period must follow its start.")


def resolve_window(
    from_at: AwareDatetime | None, to_at: AwareDatetime | None,
) -> tuple[AwareDatetime, AwareDatetime]:
    if from_at is None and to_at is None:
        local_midnight = utcnow().astimezone(VIETNAM_TIME).replace(hour=0, minute=0, second=0, microsecond=0)
        return local_midnight, local_midnight + timedelta(days=1)
    if from_at is None or to_at is None:
        raise ApiError(422, "VALIDATION_ERROR", "Supply both period bounds or leave both empty for today.")
    validate_window(from_at, to_at)
    return from_at, to_at


@router.get("/orders")
def list_orders(
    session: Database,
    provider: Provider | None = None,
    status: PaymentStatus | None = None,
    member_id: UUID | None = None,
    from_at: AwareDatetime | None = None,
    to_at: AwareDatetime | None = None,
    needs_review: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderList:
    validate_window(from_at, to_at)
    effective = effective_order_status()
    timestamp = finance_timestamp()
    conditions = []
    if provider is not None:
        conditions.append(PaymentOrder.provider == provider)
    if status is not None:
        conditions.append(effective == status)
    if member_id is not None:
        conditions.append(PaymentOrder.member_id == member_id)
    if from_at is not None:
        conditions.append(timestamp >= as_utc(from_at))
    if to_at is not None:
        conditions.append(timestamp < as_utc(to_at))
    if needs_review is not None:
        requires_attention = requires_review_condition(effective)
        conditions.append(requires_attention if needs_review else ~requires_attention)

    total = session.scalar(select(func.count()).select_from(PaymentOrder).where(*conditions))
    query = (
        select(PaymentOrder, effective).where(*conditions)
        .order_by(timestamp.desc(), PaymentOrder.id.desc()).offset(offset).limit(limit)
    )
    return OrderList(
        items=[order_view(order, current) for order, current in session.execute(query)],
        limit=limit, offset=offset, total=total or 0,
    )


@router.get("/orders/{id}")
def order_details(id: UUID, session: Database) -> AdminOrderView:
    row = session.execute(select(PaymentOrder, effective_order_status()).where(PaymentOrder.id == id)).one_or_none()
    if row is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment order not found.")
    order, status = row
    attempts = list(session.scalars(select(PaymentAttempt).where(PaymentAttempt.payment_order_id == id).order_by(
        PaymentAttempt.created_at.desc(), PaymentAttempt.id.desc(),
    )))
    evidence = list(session.scalars(select(PaymentReviewRecord).where(PaymentReviewRecord.payment_order_id == id).order_by(
        PaymentReviewRecord.observed_at.desc(), PaymentReviewRecord.id.desc(),
    )))
    sepay_codes = {
        detail.payment_attempt_id: detail.payment_code
        for detail in session.scalars(select(SepayAttemptDetail).where(SepayAttemptDetail.payment_order_id == id))
    }
    now = utcnow()
    attempt_views = []
    for attempt in attempts:
        view = AttemptView.model_validate(attempt)
        updates: dict[str, object] = {}
        if attempt.id in sepay_codes:
            updates["payment_code"] = sepay_codes[attempt.id]
        if status == "REVIEW" and attempt.status == "PENDING" and as_utc(attempt.expires_at) <= now:
            updates["status"] = "REVIEW"
            updates["review_reason"] = "ATTEMPT_EXPIRED"
        if updates:
            view = view.model_copy(update=updates)
        attempt_views.append(view)

    has_unresolved_late = any(
        item.reason in {"SUCCESS_AFTER_ORDER_CLOSED", "DUPLICATE_TRANSFER", "LATE_TRANSFER"}
        and item.resolution_status != "RESOLVED_WITH_EVIDENCE"
        for item in evidence
    )
    needs_review = status == "REVIEW" or has_unresolved_late
    can_reconcile = order.provider in {"VNPAY", "SEPAY"} and len(attempts) > 0 and (
        status in {"REVIEW", "PENDING"} or has_unresolved_late
    )
    return AdminOrderView(
        **order_view(order, status).model_dump(),
        attempts=attempt_views,
        review_records=[ReviewRecordView.model_validate(item) for item in evidence],
        receipt=receipt_view(session, order) if status == "PAID" else None,
        needs_review=needs_review,
        can_reconcile=can_reconcile,
    )


@router.post("/orders/{id}/reconcile")
def reconcile_order(
    id: UUID,
    request: Request,
    response: Response,
    session: Database,
    actor: AdminActor,
    body: ReconcileRequest | None = None,
) -> ReconcileView:
    client_ip = request.client.host if request.client and request.client.host else "127.0.0.1"
    order = session.get(PaymentOrder, id)
    if order is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment order not found.")
    provider = order.provider
    session.rollback()
    try:
        if provider == "SEPAY":
            return reconcile_sepay_order(
                session,
                order_id=id,
                attempt_id=body.attempt_id if body else None,
                actor=actor,
                settings=request.app.state.settings,
                sepay_client=request.app.state.sepay_client,
                correlation_id=correlation_id(request),
            )
        if provider == "VNPAY":
            return reconcile_vnpay_order(
                session,
                order_id=id,
                attempt_id=body.attempt_id if body else None,
                actor=actor,
                settings=request.app.state.settings,
                vnpay_client=request.app.state.vnpay_client,
                correlation_id=correlation_id(request),
                client_ip=client_ip,
            )
        raise ApiError(409, "PAYMENT_NOT_RECONCILABLE", "Only SePay and legacy VNPay orders support reconciliation.")
    except ReconcileRateLimitError as exc:
        response.headers["Retry-After"] = str(exc.retry_after_seconds)
        raise


@router.post("/orders/{id}/review-records/{record_id}/resolution")
def update_review_resolution(
    id: UUID,
    record_id: UUID,
    body: ReviewResolutionRequest,
    request: Request,
    session: Database,
    actor: AdminActor,
) -> ReviewRecordView:
    with session.begin():
        order = session.scalar(select(PaymentOrder).where(PaymentOrder.id == id).with_for_update())
        if order is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment order not found.")
        record = session.scalar(
            select(PaymentReviewRecord)
            .where(PaymentReviewRecord.id == record_id, PaymentReviewRecord.payment_order_id == id)
            .with_for_update()
        )
        if record is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Review record not found.")

        effective = session.scalar(select(effective_order_status()).where(PaymentOrder.id == id))
        if body.resolution_status == "RESOLVED_WITH_EVIDENCE" and effective == "REVIEW":
            raise ApiError(
                409,
                "PAYMENT_REVIEW_REQUIRED",
                "Cannot mark RESOLVED_WITH_EVIDENCE while the order itself is still in REVIEW. Reconcile via provider first or record ACKNOWLEDGED.",
            )

        before_state = {
            "resolution_status": record.resolution_status,
            "resolution_note": record.resolution_note,
            "resolution_evidence_ref": record.resolution_evidence_ref,
        }
        now = utcnow()
        record.resolution_status = body.resolution_status
        record.resolved_at = now
        record.resolved_by = actor.id
        record.resolution_note = body.note
        record.resolution_evidence_ref = body.evidence_ref

        record_audit(
            session,
            actor_id=actor.id,
            actor_role=actor.role,
            action="REVIEW_RECORD_UPDATED",
            resource_type="PAYMENT_REVIEW_RECORD",
            resource_id=record.id,
            correlation_id=correlation_id(request),
            reason=body.note,
            before_state=before_state,
            after_state={
                "order_id": str(order.id),
                "resolution_status": record.resolution_status,
                "resolution_note": record.resolution_note,
                "resolution_evidence_ref": record.resolution_evidence_ref,
            },
        )
    return ReviewRecordView.model_validate(record)


@router.get("/stats")
def finance_stats(
    session: Database, from_at: AwareDatetime | None = None, to_at: AwareDatetime | None = None,
) -> PaymentStatsView:
    from_at, to_at = resolve_window(from_at, to_at)
    start, end = as_utc(from_at), as_utc(to_at)
    timestamp = finance_timestamp()
    status = effective_order_status()
    paid = PaymentOrder.status == "PAID"
    totals = session.execute(select(
        func.coalesce(func.sum(PaymentOrder.amount_vnd).filter(paid, PaymentOrder.provider == "CASH"), 0)
        .label("cash_paid_amount_vnd"),
        func.coalesce(func.sum(PaymentOrder.amount_vnd).filter(paid, PaymentOrder.provider == "SEPAY"), 0)
        .label("sepay_test_paid_amount_vnd"),
        func.coalesce(func.sum(PaymentOrder.amount_vnd).filter(paid, PaymentOrder.provider == "VNPAY"), 0)
        .label("vnpay_sandbox_paid_amount_vnd"),
        func.coalesce(func.sum(PaymentOrder.amount_vnd).filter(paid, PaymentOrder.provider == "MOCK"), 0)
        .label("mock_paid_amount_vnd"),
        func.count().filter(paid).label("paid_count"),
        func.count().filter(status == "PENDING").label("pending_count"),
        func.count().filter(status == "REVIEW").label("review_count"),
        func.count().filter(status == "FAILED").label("failed_count"),
        func.count().filter(status == "CANCELLED").label("cancelled_count"),
    ).select_from(PaymentOrder).where(timestamp >= start, timestamp < end)).mappings().one()

    created_orders_count = session.scalar(
        select(func.count()).select_from(PaymentOrder).where(
            PaymentOrder.created_at >= start, PaymentOrder.created_at < end,
        )
    ) or 0

    late_evidence = unresolved_late_evidence_exists()
    backlog_row = session.execute(select(
        func.count(PaymentOrder.id).filter(or_(status == "REVIEW", late_evidence)).label("review_backlog_count"),
        func.count(PaymentOrder.id).filter(status != "REVIEW", late_evidence).label("unresolved_late_success_count"),
    ).select_from(PaymentOrder)).mappings().one()

    return PaymentStatsView(
        from_at=start,
        to_at=end,
        **totals,
        created_orders_count=created_orders_count,
        review_backlog_count=backlog_row["review_backlog_count"] or 0,
        unresolved_late_success_count=backlog_row["unresolved_late_success_count"] or 0,
    )


@router.get("/cash-by-staff")
def cash_by_staff(
    session: Database, from_at: AwareDatetime | None = None, to_at: AwareDatetime | None = None,
) -> StaffCashSummaryView:
    from_at, to_at = resolve_window(from_at, to_at)
    start, end = as_utc(from_at), as_utc(to_at)
    rows = session.execute(
        select(
            CashReceipt.received_by.label("staff_id"),
            func.count(CashReceipt.id).label("receipt_count"),
            func.coalesce(func.sum(CashReceipt.amount_vnd), 0).label("total_amount_vnd"),
        )
        .where(CashReceipt.received_at >= start, CashReceipt.received_at < end)
        .group_by(CashReceipt.received_by)
        .order_by(func.sum(CashReceipt.amount_vnd).desc(), CashReceipt.received_by)
    ).mappings().all()
    items = [
        StaffCashSummaryItem(
            staff_id=row["staff_id"],
            receipt_count=int(row["receipt_count"]),
            total_amount_vnd=int(row["total_amount_vnd"]),
        )
        for row in rows
    ]
    return StaffCashSummaryView(
        from_at=start,
        to_at=end,
        items=items,
        total_receipt_count=sum(item.receipt_count for item in items),
        total_amount_vnd=sum(item.total_amount_vnd for item in items),
    )


@router.get("/audit-logs")
def list_audit_logs(
    session: Database,
    action: str | None = None,
    resource_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditLogList:
    conditions = []
    if action:
        conditions.append(PaymentAuditLog.action == action)
    if resource_id:
        conditions.append(PaymentAuditLog.resource_id == resource_id)
    total = session.scalar(select(func.count()).select_from(PaymentAuditLog).where(*conditions)) or 0
    rows = session.scalars(
        select(PaymentAuditLog)
        .where(*conditions)
        .order_by(PaymentAuditLog.created_at.desc(), PaymentAuditLog.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return AuditLogList(
        items=[AuditLogView.model_validate(row) for row in rows],
        limit=limit,
        offset=offset,
        total=total,
    )
