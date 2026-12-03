import hashlib
import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import utcnow
from .gateways import Callback, CallbackError
from .models import PaymentAttempt, PaymentOrder, PaymentReviewRecord
from .orders import finalize_payment, flag_review, locked_attempt

TERMINAL_ORDER_STATES = {"PAID", "FAILED", "CANCELLED"}
HARD_REVIEW_REASONS = {
    "TRANSACTION_ALREADY_RECORDED",
    "TRANSACTION_NUMBER_MISMATCH",
    "SUCCESS_ON_CLOSED_ATTEMPT",
    "PROVIDER_REVERSAL_OR_FRAUD",
    "AMOUNT_MISMATCH",
    "WRONG_ACCOUNT",
    "LATE_TRANSFER",
    "DUPLICATE_TRANSFER",
    "AMBIGUOUS_MATCH",
}


def order_for_callback(session: Session, callback: Callback, *, lock: bool = False) -> PaymentOrder:
    order_id = session.scalar(select(PaymentAttempt.payment_order_id).where(
        PaymentAttempt.txn_ref == callback.txn_ref, PaymentAttempt.provider == "VNPAY",
    ))
    if order_id is None:
        raise CallbackError("01")
    query = select(PaymentOrder).where(PaymentOrder.id == order_id, PaymentOrder.provider == "VNPAY")
    order = session.scalar(query.with_for_update() if lock else query)
    if order is None:
        raise CallbackError("01")
    if callback.amount_scaled != order.amount_vnd * 100:
        raise CallbackError("04")
    return order


def record_evidence(
    session: Session,
    order: PaymentOrder,
    attempt: PaymentAttempt,
    callback: Callback,
    reason: str,
    *,
    source: str = "IPN",
) -> None:
    facts = {
        "reason": reason[:40],
        "provider_transaction_no": callback.transaction_no,
        "amount_vnd": order.amount_vnd,
        "provider_response_code": callback.response_code[:2],
        "provider_transaction_status": callback.transaction_status[:2],
    }
    fingerprint = hashlib.sha256(json.dumps(facts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    previous = session.scalar(select(PaymentReviewRecord.id).where(
        PaymentReviewRecord.payment_attempt_id == attempt.id,
        PaymentReviewRecord.evidence_fingerprint == fingerprint,
    ))
    if previous is None:
        session.add(PaymentReviewRecord(
            payment_order_id=order.id,
            payment_attempt_id=attempt.id,
            source=source,
            evidence_fingerprint=fingerprint,
            observed_at=utcnow(),
            **facts,
        ))


def block_for_review(
    session: Session,
    order: PaymentOrder,
    attempt: PaymentAttempt,
    callback: Callback,
    reason: str,
    *,
    source: str = "IPN",
) -> str:
    flag_review(order, attempt, reason)
    record_evidence(session, order, attempt, callback, reason, source=source)
    return "99"


def has_hard_review_conflict(session: Session, order_id) -> bool:
    return (
        session.scalar(
            select(PaymentReviewRecord.id)
            .where(
                PaymentReviewRecord.payment_order_id == order_id,
                PaymentReviewRecord.reason.in_(HARD_REVIEW_REASONS),
            )
            .limit(1)
        )
        is not None
    )


def confirm_vnpay(session: Session, callback: Callback) -> str:
    with session.begin():
        order = order_for_callback(session, callback, lock=True)
        attempt = session.scalar(select(PaymentAttempt).where(
            PaymentAttempt.payment_order_id == order.id,
            PaymentAttempt.txn_ref == callback.txn_ref,
            PaymentAttempt.provider == "VNPAY",
        ).with_for_update())
        if attempt is None:
            raise CallbackError("01")
        outcome = callback.outcome

        if order.status in TERMINAL_ORDER_STATES:
            accepted = attempt.status == "PAID" and attempt.provider_transaction_no == callback.transaction_no
            if outcome == "PAID" and not accepted:
                record_evidence(session, order, attempt, callback, "SUCCESS_AFTER_ORDER_CLOSED")
            return "02"

        if attempt.status == "FAILED":
            if outcome == "PAID":
                flag_review(order, locked_attempt(session, order.id), "SUCCESS_ON_CLOSED_ATTEMPT")
                record_evidence(session, order, attempt, callback, "SUCCESS_ON_CLOSED_ATTEMPT")
                return "99"
            return "02"

        if order.status == "REVIEW" and has_hard_review_conflict(session, order.id):
            if outcome == "PAID":
                record_evidence(session, order, attempt, callback, attempt.review_reason or "SUCCESS_WHILE_REVIEW_BLOCKED")
            return "99"

        prior_number = attempt.provider_transaction_no or attempt.last_callback_transaction_no
        attempt.last_callback_at = utcnow()
        attempt.provider_response_code = callback.response_code
        attempt.provider_transaction_status = callback.transaction_status
        if callback.transaction_no is not None:
            attempt.last_callback_transaction_no = callback.transaction_no
        if prior_number and callback.transaction_no != prior_number and (callback.transaction_no or outcome == "FAILED"):
            return block_for_review(session, order, attempt, callback, "TRANSACTION_NUMBER_MISMATCH")
        if outcome == "PENDING":
            return block_for_review(session, order, attempt, callback, "UNCONFIRMED_PROVIDER_STATUS")
        if callback.transaction_no and not reserve_provider_transaction(session, attempt, callback.transaction_no):
            return block_for_review(session, order, attempt, callback, "TRANSACTION_ALREADY_RECORDED")

        attempt.review_reason = None
        finalize_payment(session, order, attempt, outcome, terminal_failure=False)
        return "00"


def reserve_provider_transaction(session: Session, attempt: PaymentAttempt, transaction_no: str) -> bool:
    try:
        with session.begin_nested():
            attempt.provider_transaction_no = transaction_no
            session.flush()
    except IntegrityError:
        existing = session.scalar(select(PaymentAttempt.id).where(
            PaymentAttempt.provider == attempt.provider,
            PaymentAttempt.provider_transaction_no == transaction_no,
            PaymentAttempt.id != attempt.id,
        ))
        if existing is None:
            raise
        return False
    return True
