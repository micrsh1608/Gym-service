import logging
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import record_audit
from .auth import Actor
from .callbacks import (
    TERMINAL_ORDER_STATES,
    block_for_review,
    has_hard_review_conflict,
    record_evidence,
    reserve_provider_transaction,
)
from .config import Settings
from .db import as_utc, utcnow
from .errors import ApiError
from .gateways import (
    Callback,
    GatewayUnavailable,
    QueryDrResponse,
    QueryDrVerificationError,
    VNPayGateway,
    format_vnpay_timestamp,
)
from .models import PaymentAttempt, PaymentOrder
from .orders import ACTIVE_ATTEMPT_STATUSES, finalize_payment, flag_review, locked_attempt
from .schemas import ReconcileEvidenceView, ReconcileOutcome, ReconcileView

log = logging.getLogger("uvicorn.error")

CONFLICT_TRANSACTION_STATUSES = {"04", "07"}
CONFLICT_VERIFICATION_CODES = {"MERCHANT_MISMATCH", "REFERENCE_MISMATCH", "AMOUNT_MISMATCH"}


class ReconcileRateLimitError(ApiError):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(
            429,
            "RECONCILE_RATE_LIMITED",
            f"Please wait {retry_after_seconds} seconds before reconciling this attempt again.",
        )
        self.retry_after_seconds = retry_after_seconds


def select_target_attempt(session: Session, order_id: UUID, attempt_id: UUID | None) -> PaymentAttempt:
    if attempt_id is not None:
        attempt = session.scalar(
            select(PaymentAttempt).where(
                PaymentAttempt.id == attempt_id,
                PaymentAttempt.payment_order_id == order_id,
                PaymentAttempt.provider == "VNPAY",
            )
        )
        if attempt is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment attempt not found for this order.")
        return attempt

    active = session.scalar(
        select(PaymentAttempt)
        .where(
            PaymentAttempt.payment_order_id == order_id,
            PaymentAttempt.provider == "VNPAY",
            PaymentAttempt.status.in_(ACTIVE_ATTEMPT_STATUSES),
        )
        .order_by(PaymentAttempt.created_at.desc(), PaymentAttempt.id.desc())
        .limit(1)
    )
    if active is not None:
        return active

    latest = session.scalar(
        select(PaymentAttempt)
        .where(PaymentAttempt.payment_order_id == order_id, PaymentAttempt.provider == "VNPAY")
        .order_by(PaymentAttempt.created_at.desc(), PaymentAttempt.id.desc())
        .limit(1)
    )
    if latest is None:
        raise ApiError(409, "PAYMENT_NOT_RECONCILABLE", "This order has no VNPay attempt to reconcile.")
    return latest


def _materialize_expired_if_needed(order: PaymentOrder, attempt: PaymentAttempt, now) -> None:
    if order.status == "PENDING" and attempt.status == "PENDING" and as_utc(attempt.expires_at) <= now:
        flag_review(order, attempt, attempt.review_reason or "ATTEMPT_EXPIRED")


def _effective_status_for_order(order: PaymentOrder, attempt: PaymentAttempt, now) -> str:
    if order.status == "PENDING" and attempt.status == "PENDING" and as_utc(attempt.expires_at) <= now:
        return "REVIEW"
    return order.status


def reconcile_vnpay_order(
    session: Session,
    *,
    order_id: UUID,
    attempt_id: UUID | None,
    actor: Actor,
    settings: Settings,
    vnpay_client: httpx.Client,
    correlation_id: UUID,
    client_ip: str = "127.0.0.1",
) -> ReconcileView:
    gateway = VNPayGateway(settings)
    try:
        gateway.require_querydr_configuration()
    except GatewayUnavailable as exc:
        raise ApiError(503, "PAYMENT_UNAVAILABLE", "VNPay QueryDR is not configured.") from exc

    # Phase 1: short read transaction without holding row locks across outbound network I/O.
    with session.begin():
        order = session.get(PaymentOrder, order_id)
        if order is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment order not found.")
        if order.provider != "VNPAY":
            raise ApiError(409, "PAYMENT_NOT_RECONCILABLE", "Only VNPay orders support QueryDR reconciliation.")
        target = select_target_attempt(session, order.id, attempt_id)
        now = utcnow()
        if settings.reconcile_cooldown_seconds > 0 and target.last_reconciled_at is not None:
            elapsed = (now - as_utc(target.last_reconciled_at)).total_seconds()
            remaining = settings.reconcile_cooldown_seconds - elapsed
            if remaining > 0:
                raise ReconcileRateLimitError(max(1, int(remaining + 0.999)))

        target_attempt_id = target.id
        txn_ref = target.txn_ref
        expected_amount_vnd = order.amount_vnd
        transaction_date = target.provider_transaction_date or format_vnpay_timestamp(as_utc(target.created_at))
        known_tx_no = target.provider_transaction_no or target.last_callback_transaction_no

    request_id = uuid4().hex
    payload = gateway.build_querydr_payload(
        request_id=request_id,
        txn_ref=txn_ref,
        transaction_date=transaction_date,
        order_info=f"Query GymFlow {order_id.hex}",
        created_at=utcnow(),
        ip=client_ip,
        transaction_no=known_tx_no,
    )

    # Phase 2: outbound HTTPS call to VNPay QueryDR with zero database locks held.
    verified: QueryDrResponse | None = None
    transport_error: str | None = None
    verification_error: QueryDrVerificationError | None = None
    try:
        response = vnpay_client.post(
            settings.vnpay_querydr_url,
            json=payload,
            headers={"Content-Type": "application/json", "X-Correlation-ID": str(correlation_id)},
            timeout=settings.vnpay_querydr_timeout_seconds,
        )
        if response.status_code != 200:
            transport_error = f"HTTP_{response.status_code}"
        else:
            try:
                raw_json = response.json()
            except ValueError:
                verification_error = QueryDrVerificationError("INVALID_SCHEMA", "QueryDR returned non-JSON body.")
            else:
                verified = gateway.verify_querydr_response(
                    raw_json,
                    expected_txn_ref=txn_ref,
                    expected_amount_vnd=expected_amount_vnd,
                )
    except httpx.TimeoutException:
        transport_error = "TIMEOUT"
    except httpx.HTTPError:
        transport_error = "TRANSPORT_ERROR"
    except QueryDrVerificationError as exc:
        verification_error = exc

    log.info(
        "payment querydr order_id=%s attempt_id=%s request_id=%s response_code=%s tx_status=%s error=%s correlation_id=%s",
        order_id,
        target_attempt_id,
        request_id,
        verified.response_code if verified else None,
        verified.transaction_status if verified else None,
        transport_error or (verification_error.code if verification_error else None),
        correlation_id,
    )

    # Phase 3: acquire locks in the exact same order as IPN (PaymentOrder -> PaymentAttempt) and re-read live state.
    with session.begin():
        order = session.scalar(
            select(PaymentOrder)
            .where(PaymentOrder.id == order_id, PaymentOrder.provider == "VNPAY")
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if order is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment order not found.")
        attempt = session.scalar(
            select(PaymentAttempt)
            .where(
                PaymentAttempt.id == target_attempt_id,
                PaymentAttempt.payment_order_id == order.id,
                PaymentAttempt.provider == "VNPAY",
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if attempt is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment attempt not found.")

        now = utcnow()
        before_state = {
            "order_status": order.status,
            "attempt_status": attempt.status,
            "provider_transaction_no": attempt.provider_transaction_no,
            "review_reason": attempt.review_reason,
        }
        attempt.last_reconciled_at = now
        attempt.last_reconcile_request_id = request_id

        outcome: ReconcileOutcome
        detail: str

        if transport_error is not None:
            _materialize_expired_if_needed(order, attempt, now)
            outcome = "PROVIDER_UNAVAILABLE"
            detail = f"QueryDR network/provider error: {transport_error}"
        elif verification_error is not None:
            _materialize_expired_if_needed(order, attempt, now)
            if order.status == "PENDING" and attempt.status == "PENDING":
                flag_review(order, attempt, f"QUERYDR_{verification_error.code}")
            outcome = "CONFLICT" if verification_error.code in CONFLICT_VERIFICATION_CODES else "PROVIDER_UNAVAILABLE"
            detail = f"QueryDR verification rejected: {verification_error.code}"
        else:
            assert verified is not None
            outcome, detail = _apply_verified_querydr(session, order, attempt, verified, now)

        attempt.last_reconcile_outcome = outcome
        effective_status = _effective_status_for_order(order, attempt, now)
        can_retry = order.status == "PENDING" and locked_attempt(session, order.id) is None

        record_audit(
            session,
            actor_id=actor.id,
            actor_role=actor.role,
            action="PAYMENT_RECONCILED",
            resource_type="PAYMENT_ORDER",
            resource_id=order.id,
            correlation_id=correlation_id,
            reason=detail,
            before_state=before_state,
            after_state={
                "order_status": effective_status,
                "attempt_id": str(attempt.id),
                "attempt_status": attempt.status,
                "outcome": outcome,
                "request_id": request_id,
                "response_code": verified.response_code if verified else None,
                "transaction_status": verified.transaction_status if verified else None,
                "provider_transaction_no": verified.transaction_no if verified else attempt.provider_transaction_no,
            },
        )

        evidence = ReconcileEvidenceView(
            request_id=request_id,
            txn_ref=txn_ref,
            transaction_date=transaction_date,
            response_id=verified.response_id if verified else None,
            response_code=verified.response_code if verified else None,
            transaction_status=verified.transaction_status if verified else None,
            transaction_type=verified.transaction_type if verified else None,
            provider_transaction_no=verified.transaction_no if verified else None,
            bank_code=verified.bank_code if verified else None,
            pay_date=verified.pay_date if verified else None,
            message=verified.message if verified else None,
            detail=detail,
        )
        return ReconcileView(
            payment_order_id=order.id,
            attempt_id=attempt.id,
            outcome=outcome,
            order_status=effective_status,
            attempt_status=attempt.status,
            can_retry=can_retry,
            evidence=evidence,
        )


def _apply_verified_querydr(
    session: Session,
    order: PaymentOrder,
    attempt: PaymentAttempt,
    verified: QueryDrResponse,
    now,
) -> tuple[ReconcileOutcome, str]:
    callback = verified.to_callback(attempt.txn_ref, order.amount_vnd * 100)

    # Non-00 API response code (e.g. 91 not found, 94 duplicate within 5 min, 02/03/97/99 errors).
    # Never interpret missing data or API error as confirmed non-payment.
    if verified.response_code != "00":
        _materialize_expired_if_needed(order, attempt, now)
        if verified.response_code == "91":
            if order.status == "PENDING" and attempt.status == "PENDING":
                flag_review(order, attempt, attempt.review_reason or "QUERYDR_NOT_FOUND")
            if order.status not in TERMINAL_ORDER_STATES:
                record_evidence(session, order, attempt, callback, "QUERYDR_NOT_FOUND", source="QUERYDR")
            return "STILL_UNKNOWN", "VNPay returned 91 (transaction not found); keeping order in REVIEW."
        if verified.response_code == "94":
            return "STILL_UNKNOWN", "VNPay returned 94 (duplicate QueryDR request within API window)."
        return "PROVIDER_UNAVAILABLE", f"VNPay QueryDR API error code {verified.response_code}."

    # Guard transaction type: only payment transactions (01 or absent) can settle the order.
    if verified.transaction_type not in (None, "", "01"):
        _materialize_expired_if_needed(order, attempt, now)
        record_evidence(session, order, attempt, callback, "QUERYDR_NON_PAYMENT_TYPE", source="QUERYDR")
        if order.status not in TERMINAL_ORDER_STATES and attempt.status in ACTIVE_ATTEMPT_STATUSES:
            flag_review(order, attempt, "QUERYDR_NON_PAYMENT_TYPE")
        return "CONFLICT", f"Unexpected VNPay transaction type {verified.transaction_type}."

    tx_status = verified.transaction_status

    # Branch 1: Verified successful payment (vnp_ResponseCode=00 AND vnp_TransactionStatus=00 AND valid TransactionNo).
    if tx_status == "00" and verified.transaction_no:
        if order.status in TERMINAL_ORDER_STATES:
            accepted = (
                order.status == "PAID"
                and attempt.status == "PAID"
                and attempt.provider_transaction_no == verified.transaction_no
            )
            if accepted:
                return "CONFIRMED_PAID", "Order was already confirmed PAID with the matching VNPay transaction."
            record_evidence(session, order, attempt, callback, "SUCCESS_AFTER_ORDER_CLOSED", source="QUERYDR")
            return "CONFLICT", "VNPay reports PAID after the order was closed with a different outcome."

        if attempt.status == "FAILED":
            flag_review(order, locked_attempt(session, order.id), "SUCCESS_ON_CLOSED_ATTEMPT")
            record_evidence(session, order, attempt, callback, "SUCCESS_ON_CLOSED_ATTEMPT", source="QUERYDR")
            return "CONFLICT", "VNPay reports PAID for an attempt already marked FAILED."

        if order.status == "REVIEW" and has_hard_review_conflict(session, order.id):
            record_evidence(
                session,
                order,
                attempt,
                callback,
                attempt.review_reason or "SUCCESS_WHILE_REVIEW_BLOCKED",
                source="QUERYDR",
            )
            return "CONFLICT", "Order has unresolved hard review conflict; manual investigation required."

        prior_number = attempt.provider_transaction_no or attempt.last_callback_transaction_no
        attempt.provider_response_code = verified.response_code
        attempt.provider_transaction_status = tx_status
        attempt.last_callback_transaction_no = verified.transaction_no
        if prior_number and verified.transaction_no != prior_number:
            block_for_review(session, order, attempt, callback, "TRANSACTION_NUMBER_MISMATCH", source="QUERYDR")
            return "CONFLICT", "VNPay transaction number conflicts with prior recorded evidence."
        if not reserve_provider_transaction(session, attempt, verified.transaction_no):
            block_for_review(session, order, attempt, callback, "TRANSACTION_ALREADY_RECORDED", source="QUERYDR")
            return "CONFLICT", "VNPay transaction number is already bound to another payment attempt."

        attempt.review_reason = None
        finalize_payment(session, order, attempt, "PAID", terminal_failure=False)
        return "CONFIRMED_PAID", "Verified PAID via VNPay QueryDR; order finalized and outbox queued."

    # Branch 2: Verified definitive non-payment failure (vnp_ResponseCode=00 AND vnp_TransactionStatus=02).
    if tx_status == "02":
        if order.status in TERMINAL_ORDER_STATES:
            if attempt.status == "PAID":
                record_evidence(session, order, attempt, callback, "CONFLICTING_FAILURE_ON_PAID", source="QUERYDR")
                return "CONFLICT", "Order is already PAID while QueryDR returned failure status 02."
            return "CONFIRMED_NOT_PAID", "Order is already finalized; confirmed attempt was not paid."

        if has_hard_review_conflict(session, order.id):
            record_evidence(session, order, attempt, callback, "UNCONFIRMED_PROVIDER_STATUS", source="QUERYDR")
            return "CONFLICT", "Cannot reopen retry while hard review conflict exists on this order."

        attempt.provider_response_code = verified.response_code
        attempt.provider_transaction_status = tx_status
        if verified.transaction_no is not None:
            attempt.last_callback_transaction_no = verified.transaction_no

        if attempt.status in ACTIVE_ATTEMPT_STATUSES:
            attempt.review_reason = None
            finalize_payment(session, order, attempt, "FAILED", terminal_failure=False)
            return "CONFIRMED_NOT_PAID", "Verified failed attempt (status 02); order reopened to PENDING for safe retry."

        # Attempt was already FAILED; if order had no other active attempt and was REVIEW without hard conflict, reopen.
        if order.status == "REVIEW" and locked_attempt(session, order.id) is None:
            order.status = "PENDING"
        return "CONFIRMED_NOT_PAID", "Attempt already marked FAILED; order ready for safe retry."

    # Branch 3: Reversal / customer debited at bank (04) or suspected fraud (07) -> CONFLICT, keep REVIEW.
    if tx_status in CONFLICT_TRANSACTION_STATUSES:
        if order.status not in TERMINAL_ORDER_STATES:
            block_for_review(session, order, attempt, callback, "PROVIDER_REVERSAL_OR_FRAUD", source="QUERYDR")
        else:
            record_evidence(session, order, attempt, callback, "PROVIDER_REVERSAL_OR_FRAUD", source="QUERYDR")
        return "CONFLICT", f"VNPay reports reversal/fraud status {tx_status}; keep in REVIEW for investigation."

    # Branch 4: Incomplete (01), missing TransactionNo on 00, refund in progress (05/06/09), or unknown code -> STILL_UNKNOWN.
    if order.status not in TERMINAL_ORDER_STATES:
        attempt.provider_response_code = verified.response_code
        if tx_status:
            attempt.provider_transaction_status = tx_status
        block_for_review(session, order, attempt, callback, "UNCONFIRMED_PROVIDER_STATUS", source="QUERYDR")
    else:
        record_evidence(session, order, attempt, callback, "UNCONFIRMED_PROVIDER_STATUS", source="QUERYDR")
    return "STILL_UNKNOWN", f"VNPay transaction status {tx_status} is not final; keeping order in REVIEW."
