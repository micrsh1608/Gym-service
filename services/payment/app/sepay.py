"""SePay VietQR Test mode: EMVCo QR generation, HMAC-SHA256 webhook verification, and API v2 reconciliation."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import hmac
import io
import json
import logging
import re
import secrets
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import segno
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .audit import record_audit
from .auth import Actor
from .callbacks import TERMINAL_ORDER_STATES, has_hard_review_conflict, reserve_provider_transaction
from .config import Settings
from .db import as_utc, utcnow
from .errors import ApiError
from .gateways import VIETNAM_TIME
from .models import (
    PaymentAttempt,
    PaymentOrder,
    PaymentReviewRecord,
    SepayAttemptDetail,
    SepayTransactionObservation,
)
from .orders import ACTIVE_ATTEMPT_STATUSES, finalize_payment, flag_review, locked_attempt
from .schemas import ReconcileEvidenceView, ReconcileOutcome, ReconcileView


log = logging.getLogger("uvicorn.error")

MAX_WEBHOOK_BODY_BYTES = 64 * 1024
WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS = 300
SEPAY_MAX_RECONCILE_PAGES = 10
SEPAY_PAGE_LIMIT = 50

# NAPAS 247 Bank BIN lookup for VietQR EMVCo payload generation.
NAPAS_BANK_BINS = {
    "MB": "970422",
    "MBBANK": "970422",
    "VCB": "970436",
    "VIETCOMBANK": "970436",
    "ICB": "970415",
    "VIETINBANK": "970415",
    "BIDV": "970418",
    "TCB": "970407",
    "TECHCOMBANK": "970407",
    "ACB": "970416",
    "VPB": "970432",
    "VPBANK": "970432",
    "TPB": "970423",
    "TPBANK": "970423",
    "STB": "970403",
    "SACOMBANK": "970403",
    "VBA": "970405",
    "AGRIBANK": "970405",
    "OCB": "970448",
    "MSB": "970426",
    "VIB": "970441",
    "HDB": "970437",
    "HDBANK": "970437",
    "SHB": "970443",
    "EXIMBANK": "970431",
    "LPB": "970449",
    "SCB": "970429",
    "SEAB": "970440",
    "SEABANK": "970440",
    "CAKE": "546034",
    "UBANK": "546035",
    "TIMO": "963388",
}


def _tlv(tag: str, value: str) -> str:
    encoded = value.encode("utf-8")
    return f"{tag}{len(encoded):02d}{value}"


def _crc16_ccitt(data: bytes) -> str:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def build_vietqr_emvco_payload(
    *,
    bank_code: str,
    bank_account: str,
    amount_vnd: int,
    payment_code: str,
) -> str:
    """Build standard NAPAS 247 VietQR EMVCo string with CRC16-CCITT."""
    normalized_bank = re.sub(r"[^A-Za-z0-9]", "", bank_code).upper()
    bin_code = NAPAS_BANK_BINS.get(normalized_bank, normalized_bank if normalized_bank.isdigit() else "970422")
    beneficiary = _tlv("00", bin_code) + _tlv("01", bank_account.strip())
    napas_block = _tlv("00", "A000000727") + _tlv("01", beneficiary) + _tlv("02", "QRIBFTTA")
    additional = _tlv("08", payment_code.strip())
    body = (
        _tlv("00", "01")
        + _tlv("01", "12")
        + _tlv("38", napas_block)
        + _tlv("53", "704")
        + _tlv("54", str(int(amount_vnd)))
        + _tlv("58", "VN")
        + _tlv("62", additional)
        + "6304"
    )
    return body + _crc16_ccitt(body.encode("utf-8"))


def render_vietqr_svg(
    *,
    bank_code: str,
    bank_account: str,
    amount_vnd: int,
    payment_code: str,
) -> bytes:
    payload = build_vietqr_emvco_payload(
        bank_code=bank_code,
        bank_account=bank_account,
        amount_vnd=amount_vnd,
        payment_code=payment_code,
    )
    qr = segno.make(payload, error="m")
    buffer = io.BytesIO()
    qr.save(buffer, kind="svg", border=2, omitsize=True, dark="#111b17", light="#ffffff", xmldecl=False)
    return buffer.getvalue()


def generate_payment_code(prefix: str) -> str:
    clean_prefix = re.sub(r"[^A-Z0-9]", "", prefix.upper()) or "GF"
    # 8 digits after prefix -> e.g. GF48291037 (universally accepted by SePay & VN bank transfer rules)
    digits = "".join(str(secrets.randbelow(10)) for _ in range(8))
    return f"{clean_prefix}{digits}"


def _extract_codes(prefix: str, supplied_code: str | None, content: str | None) -> tuple[str | None, bool]:
    """Return (resolved_code, is_ambiguous). Matches exact word-bounded codes starting with prefix."""
    clean_prefix = re.escape(re.sub(r"[^A-Z0-9]", "", prefix.upper()) or "GF")
    pattern = re.compile(rf"(?<![A-Za-z0-9])({clean_prefix}[A-Z0-9]{{6,16}})(?![A-Za-z0-9])", re.IGNORECASE)

    if supplied_code:
        candidate = supplied_code.strip().upper()
        if pattern.fullmatch(candidate):
            return candidate, False

    if not content:
        return None, False

    matches = {m.group(1).upper() for m in pattern.finditer(content)}
    if len(matches) == 1:
        return next(iter(matches)), False
    if len(matches) > 1:
        return None, True
    return None, False


def _parse_sepay_datetime(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text_val = raw.strip()
    try:
        parsed = datetime.fromisoformat(text_val.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=VIETNAM_TIME).astimezone(UTC)
        return parsed.astimezone(UTC)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(text_val, fmt).replace(tzinfo=VIETNAM_TIME).astimezone(UTC)
        except ValueError:
            continue
    return None


def _normalize_bank(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def _normalize_account(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", "", value.strip()).upper()


def _parse_vnd_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        stripped = value.strip()
        if re.fullmatch(r"\d+(\.0+)?", stripped):
            return int(stripped.split(".", 1)[0])
    return None


@dataclass(frozen=True)
class NormalizedSepayTransaction:
    source: str  # 'WEBHOOK' | 'API_V2'
    source_tx_id: str
    bank_code: str | None
    account_number: str | None
    sub_account: str | None
    transfer_type: str  # 'in' | 'out' | ...
    amount_vnd: int
    supplied_code: str | None
    content: str | None
    reference_code: str | None
    transaction_at: datetime | None

    @property
    def canonical_match_key(self) -> str | None:
        """Only build a cross-source match key when bank + account + verified non-empty reference_code exist."""
        acct = _normalize_account(self.account_number or self.sub_account)
        ref = (self.reference_code or "").strip().upper()
        bank = _normalize_bank(self.bank_code)
        if not acct or not ref or not bank:
            return None
        parts = f"{bank}|{acct}|{ref}|{self.amount_vnd}"
        return hashlib.sha256(parts.encode("utf-8")).hexdigest()

    @property
    def provider_transaction_ref(self) -> str:
        """Stable unique reference stored on PaymentAttempt.provider_transaction_no."""
        if self.canonical_match_key:
            return f"SEPAY:{self.canonical_match_key[:32]}"
        return f"SEPAY:{self.source}:{self.source_tx_id}"


def verify_sepay_webhook_signature(
    *,
    raw_body: bytes,
    timestamp_header: str | None,
    signature_header: str | None,
    secret: str,
    now_utc: datetime | None = None,
) -> None:
    if not secret:
        raise ApiError(401, "INVALID_WEBHOOK_SIGNATURE", "SePay webhook secret is not configured.")
    if not timestamp_header or not signature_header:
        raise ApiError(401, "INVALID_WEBHOOK_SIGNATURE", "Missing SePay webhook signature headers.")
    ts_str = timestamp_header.strip()
    if not re.fullmatch(r"\d{9,12}", ts_str):
        raise ApiError(401, "INVALID_WEBHOOK_SIGNATURE", "Invalid SePay webhook timestamp.")
    ts_int = int(ts_str)
    now_epoch = int((now_utc or utcnow()).timestamp())
    if abs(now_epoch - ts_int) > WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS:
        raise ApiError(401, "INVALID_WEBHOOK_SIGNATURE", "SePay webhook timestamp outside allowed window.")

    signed_payload = ts_str.encode("utf-8") + b"." + raw_body
    expected_hex = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    expected = f"sha256={expected_hex}"
    if not hmac.compare_digest(signature_header.strip().lower(), expected.lower()):
        raise ApiError(401, "INVALID_WEBHOOK_SIGNATURE", "Invalid SePay webhook signature.")


def normalize_webhook_payload(payload: dict[str, Any]) -> NormalizedSepayTransaction:
    if not isinstance(payload, dict):
        raise ApiError(400, "INVALID_WEBHOOK_PAYLOAD", "Expected JSON object payload.")
    tx_id = payload.get("id")
    if tx_id is None or str(tx_id).strip() == "":
        raise ApiError(422, "VALIDATION_ERROR", "Missing webhook transaction id.")
    transfer_type = str(payload.get("transferType") or "").strip().lower()
    if transfer_type not in {"in", "out"}:
        raise ApiError(422, "VALIDATION_ERROR", "Invalid transferType.")
    amount = _parse_vnd_int(payload.get("transferAmount"))
    if amount is None or amount < 0:
        raise ApiError(422, "VALIDATION_ERROR", "transferAmount must be a non-negative integer VND.")
    return NormalizedSepayTransaction(
        source="WEBHOOK",
        source_tx_id=str(tx_id).strip(),
        bank_code=str(payload.get("gateway") or "").strip() or None,
        account_number=str(payload.get("accountNumber") or "").strip() or None,
        sub_account=str(payload.get("subAccount") or "").strip() or None,
        transfer_type=transfer_type,
        amount_vnd=amount,
        supplied_code=str(payload.get("code") or "").strip() or None,
        content=str(payload.get("content") or "").strip() or None,
        reference_code=str(payload.get("referenceCode") or "").strip() or None,
        transaction_at=_parse_sepay_datetime(payload.get("transactionDate")),
    )


def normalize_api_v2_transaction(item: dict[str, Any]) -> NormalizedSepayTransaction | None:
    if not isinstance(item, dict):
        return None
    tx_id = str(item.get("id") or "").strip()
    if not tx_id:
        return None
    transfer_type = str(item.get("transfer_type") or "").strip().lower()
    if transfer_type not in {"in", "out"}:
        amount_in = _parse_vnd_int(item.get("amount_in")) or 0
        amount_out = _parse_vnd_int(item.get("amount_out")) or 0
        transfer_type = "in" if amount_in > 0 else "out" if amount_out > 0 else "unknown"
    amount = _parse_vnd_int(item.get("amount_in") if transfer_type == "in" else item.get("amount_out"))
    if amount is None:
        amount = _parse_vnd_int(item.get("amount_in")) or _parse_vnd_int(item.get("amount_out")) or 0
    return NormalizedSepayTransaction(
        source="API_V2",
        source_tx_id=tx_id,
        bank_code=str(item.get("bank_brand_name") or "").strip() or None,
        account_number=str(item.get("account_number") or "").strip() or None,
        sub_account=str(item.get("va") or "").strip() or None,
        transfer_type=transfer_type,
        amount_vnd=max(0, amount),
        supplied_code=str(item.get("code") or "").strip() or None,
        content=str(item.get("transaction_content") or "").strip() or None,
        reference_code=str(item.get("reference_number") or "").strip() or None,
        transaction_at=_parse_sepay_datetime(item.get("transaction_date")),
    )


def _record_sepay_review(
    session: Session,
    *,
    order: PaymentOrder,
    attempt: PaymentAttempt,
    tx: NormalizedSepayTransaction,
    reason: str,
) -> None:
    source_label = "SEPAY_WEBHOOK" if tx.source == "WEBHOOK" else "SEPAY_API"
    safe_amount = tx.amount_vnd if 0 < tx.amount_vnd <= 9_999_999_999 else order.amount_vnd
    facts = {
        "source": source_label,
        "reason": reason[:40],
        "tx_id": tx.source_tx_id,
        "reference_code": tx.reference_code,
        "amount_vnd": safe_amount,
    }
    fingerprint = hashlib.sha256(json.dumps(facts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    existing = session.scalar(
        select(PaymentReviewRecord.id).where(
            PaymentReviewRecord.payment_attempt_id == attempt.id,
            PaymentReviewRecord.evidence_fingerprint == fingerprint,
        )
    )
    if existing is None:
        session.add(
            PaymentReviewRecord(
                payment_order_id=order.id,
                payment_attempt_id=attempt.id,
                source=source_label,
                reason=reason[:40],
                provider_transaction_no=(tx.reference_code or tx.source_tx_id)[:100],
                amount_vnd=safe_amount,
                provider_response_code="SP",
                provider_transaction_status="RV",
                observed_at=utcnow(),
                evidence_fingerprint=fingerprint,
            )
        )


def _account_matches(tx: NormalizedSepayTransaction, expected_account: str) -> bool:
    expected = _normalize_account(expected_account)
    if not expected:
        return False
    return _normalize_account(tx.account_number) == expected or _normalize_account(tx.sub_account) == expected


def _record_observation(
    session: Session,
    *,
    tx: NormalizedSepayTransaction,
    payment_code: str | None,
    order_id: UUID | None,
    attempt_id: UUID | None,
    outcome: str,
    reason: str | None,
) -> SepayTransactionObservation:
    obs = SepayTransactionObservation(
        source=tx.source,
        source_tx_id=tx.source_tx_id,
        payment_order_id=order_id,
        payment_attempt_id=attempt_id,
        bank_code=tx.bank_code[:64] if tx.bank_code else None,
        account_number=(tx.account_number or tx.sub_account or "")[:64] or None,
        transfer_type=tx.transfer_type[:16],
        amount_vnd=tx.amount_vnd,
        payment_code=payment_code[:64] if payment_code else None,
        reference_code=tx.reference_code[:128] if tx.reference_code else None,
        content_summary=(tx.content or "")[:255] or None,
        transaction_at=tx.transaction_at,
        canonical_match_key=tx.canonical_match_key,
        outcome=outcome[:32],
        reason=reason[:64] if reason else None,
        observed_at=utcnow(),
    )
    session.add(obs)
    session.flush()
    return obs


def process_sepay_transaction(
    session: Session,
    tx: NormalizedSepayTransaction,
    settings: Settings,
    *,
    target_order_id: UUID | None = None,
) -> tuple[str, str | None, PaymentOrder | None]:
    """
    Shared transactional processor for BOTH SePay Webhook and API v2 Reconciliation.
    Always locks PaymentOrder BEFORE PaymentAttempt to prevent deadlocks.
    Returns (outcome, reason, order).
    """
    # 1. Per-source dedup check first.
    existing_obs = session.scalar(
        select(SepayTransactionObservation).where(
            SepayTransactionObservation.source == tx.source,
            SepayTransactionObservation.source_tx_id == tx.source_tx_id,
        )
    )
    if existing_obs is not None:
        order = session.get(PaymentOrder, existing_obs.payment_order_id) if existing_obs.payment_order_id else None
        return "DUPLICATE_OBSERVATION", existing_obs.reason, order

    # 2. Ignore outbound transfers.
    if tx.transfer_type != "in":
        _record_observation(
            session, tx=tx, payment_code=None, order_id=None, attempt_id=None,
            outcome="IGNORED_OUTBOUND", reason="OUTBOUND_TRANSFER",
        )
        return "IGNORED_OUTBOUND", "OUTBOUND_TRANSFER", None

    # 3. Extract payment code.
    code, ambiguous_code = _extract_codes(settings.sepay_payment_prefix, tx.supplied_code, tx.content)
    if ambiguous_code:
        _record_observation(
            session, tx=tx, payment_code=None, order_id=target_order_id, attempt_id=None,
            outcome="AMBIGUOUS_MATCH", reason="AMBIGUOUS_MATCH",
        )
        return "AMBIGUOUS_MATCH", "AMBIGUOUS_MATCH", None

    if not code:
        _record_observation(
            session, tx=tx, payment_code=None, order_id=target_order_id, attempt_id=None,
            outcome="UNKNOWN_CODE", reason="UNKNOWN_CODE",
        )
        return "UNKNOWN_CODE", "UNKNOWN_CODE", None

    # 4. Resolve SepayAttemptDetail by unique payment_code.
    detail = session.scalar(select(SepayAttemptDetail).where(SepayAttemptDetail.payment_code == code))
    if detail is None:
        _record_observation(
            session, tx=tx, payment_code=code, order_id=target_order_id, attempt_id=None,
            outcome="UNKNOWN_CODE", reason="UNKNOWN_CODE",
        )
        return "UNKNOWN_CODE", "UNKNOWN_CODE", None

    if target_order_id is not None and detail.payment_order_id != target_order_id:
        return "UNKNOWN_CODE", "DIFFERENT_ORDER", None

    # 5. Lock PaymentOrder BEFORE PaymentAttempt (exact same lock hierarchy everywhere).
    order = session.scalar(
        select(PaymentOrder)
        .where(PaymentOrder.id == detail.payment_order_id, PaymentOrder.provider == "SEPAY")
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if order is None:
        _record_observation(
            session, tx=tx, payment_code=code, order_id=None, attempt_id=None,
            outcome="UNKNOWN_CODE", reason="ORDER_NOT_FOUND",
        )
        return "UNKNOWN_CODE", "ORDER_NOT_FOUND", None

    attempt = session.scalar(
        select(PaymentAttempt)
        .where(PaymentAttempt.id == detail.payment_attempt_id, PaymentAttempt.payment_order_id == order.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if attempt is None:
        _record_observation(
            session, tx=tx, payment_code=code, order_id=order.id, attempt_id=None,
            outcome="UNKNOWN_CODE", reason="ATTEMPT_NOT_FOUND",
        )
        return "UNKNOWN_CODE", "ATTEMPT_NOT_FOUND", order

    # 6. Validate receiving account matches configured SePay account on this attempt.
    expected_acct = detail.bank_account or settings.sepay_bank_account
    if not _account_matches(tx, expected_acct):
        _record_observation(
            session, tx=tx, payment_code=code, order_id=order.id, attempt_id=attempt.id,
            outcome="WRONG_ACCOUNT", reason="WRONG_ACCOUNT",
        )
        _record_sepay_review(session, order=order, attempt=attempt, tx=tx, reason="WRONG_ACCOUNT")
        if order.status not in TERMINAL_ORDER_STATES:
            flag_review(order, attempt, "WRONG_ACCOUNT")
        return "WRONG_ACCOUNT", "WRONG_ACCOUNT", order

    # 7. Validate exact integer VND amount.
    if tx.amount_vnd != order.amount_vnd:
        _record_observation(
            session, tx=tx, payment_code=code, order_id=order.id, attempt_id=attempt.id,
            outcome="AMOUNT_MISMATCH", reason="AMOUNT_MISMATCH",
        )
        _record_sepay_review(session, order=order, attempt=attempt, tx=tx, reason="AMOUNT_MISMATCH")
        if order.status not in TERMINAL_ORDER_STATES:
            flag_review(order, attempt, "AMOUNT_MISMATCH")
        return "AMOUNT_MISMATCH", "AMOUNT_MISMATCH", order

    # 8. Cross-source canonical match check (Webhook vs API v2 representing the SAME bank transfer).
    if tx.canonical_match_key:
        same_canonical = session.scalar(
            select(SepayTransactionObservation).where(
                SepayTransactionObservation.payment_order_id == order.id,
                SepayTransactionObservation.canonical_match_key == tx.canonical_match_key,
                SepayTransactionObservation.outcome == "MATCHED_PAID",
            ).limit(1)
        )
        if same_canonical is not None:
            _record_observation(
                session, tx=tx, payment_code=code, order_id=order.id, attempt_id=attempt.id,
                outcome="MATCHED_PAID", reason="CANONICAL_DUPLICATE_CONFIRMED",
            )
            return "MATCHED_PAID", "CANONICAL_DUPLICATE_CONFIRMED", order

    # 9. Handle already-terminal orders (PAID / FAILED / CANCELLED).
    if order.status == "PAID":
        # Different transaction arrived for an already paid order -> DUPLICATE_TRANSFER (keep single entitlement!).
        _record_observation(
            session, tx=tx, payment_code=code, order_id=order.id, attempt_id=attempt.id,
            outcome="DUPLICATE_TRANSFER", reason="DUPLICATE_TRANSFER",
        )
        _record_sepay_review(session, order=order, attempt=attempt, tx=tx, reason="DUPLICATE_TRANSFER")
        return "DUPLICATE_TRANSFER", "DUPLICATE_TRANSFER", order

    if order.status in {"FAILED", "CANCELLED"}:
        _record_observation(
            session, tx=tx, payment_code=code, order_id=order.id, attempt_id=attempt.id,
            outcome="ORDER_ALREADY_CLOSED", reason="SUCCESS_AFTER_ORDER_CLOSED",
        )
        _record_sepay_review(session, order=order, attempt=attempt, tx=tx, reason="SUCCESS_AFTER_ORDER_CLOSED")
        return "ORDER_ALREADY_CLOSED", "SUCCESS_AFTER_ORDER_CLOSED", order

    # 10. Check closed/superseded attempt or late transfer outside attempt window.
    now = utcnow()
    attempt_created = as_utc(detail.created_at)
    attempt_expires = as_utc(detail.expires_at)
    paid_within_window = (
        tx.transaction_at is not None
        and (attempt_created - timedelta(minutes=2)) <= as_utc(tx.transaction_at) <= attempt_expires
    )

    if attempt.status == "FAILED":
        # Late transfer arriving against a superseded/closed attempt -> flag review, never auto-settle!
        _record_observation(
            session, tx=tx, payment_code=code, order_id=order.id, attempt_id=attempt.id,
            outcome="LATE_TRANSFER", reason="LATE_TRANSFER",
        )
        flag_review(order, locked_attempt(session, order.id), "LATE_TRANSFER")
        _record_sepay_review(session, order=order, attempt=attempt, tx=tx, reason="LATE_TRANSFER")
        return "LATE_TRANSFER", "LATE_TRANSFER", order

    if now > attempt_expires and not paid_within_window:
        _record_observation(
            session, tx=tx, payment_code=code, order_id=order.id, attempt_id=attempt.id,
            outcome="LATE_TRANSFER", reason="LATE_TRANSFER",
        )
        flag_review(order, attempt, "LATE_TRANSFER")
        _record_sepay_review(session, order=order, attempt=attempt, tx=tx, reason="LATE_TRANSFER")
        return "LATE_TRANSFER", "LATE_TRANSFER", order

    # 11. Block automatic settlement if order already has hard review conflicts.
    if order.status == "REVIEW" and (
        has_hard_review_conflict(session, order.id)
        or attempt.review_reason not in (None, "ATTEMPT_EXPIRED", "SEPAY_AWAITING_RECONCILE")
    ):
        _record_observation(
            session, tx=tx, payment_code=code, order_id=order.id, attempt_id=attempt.id,
            outcome="REVIEW_BLOCKED", reason=attempt.review_reason or "REVIEW_BLOCKED",
        )
        _record_sepay_review(session, order=order, attempt=attempt, tx=tx, reason=attempt.review_reason or "REVIEW_BLOCKED")
        return "REVIEW_BLOCKED", attempt.review_reason or "REVIEW_BLOCKED", order

    # 12. Reserve unique provider transaction reference and settle order + Outbox atomically!
    provider_ref = tx.provider_transaction_ref
    if not reserve_provider_transaction(session, attempt, provider_ref):
        _record_observation(
            session, tx=tx, payment_code=code, order_id=order.id, attempt_id=attempt.id,
            outcome="DUPLICATE_TRANSFER", reason="TRANSACTION_ALREADY_RECORDED",
        )
        flag_review(order, attempt, "TRANSACTION_ALREADY_RECORDED")
        _record_sepay_review(session, order=order, attempt=attempt, tx=tx, reason="TRANSACTION_ALREADY_RECORDED")
        return "DUPLICATE_TRANSFER", "TRANSACTION_ALREADY_RECORDED", order

    attempt.last_callback_at = now
    attempt.last_callback_transaction_no = (tx.reference_code or tx.source_tx_id)[:100]
    attempt.review_reason = None
    finalize_payment(session, order, attempt, "PAID", terminal_failure=False)
    _record_observation(
        session, tx=tx, payment_code=code, order_id=order.id, attempt_id=attempt.id,
        outcome="MATCHED_PAID", reason=None,
    )
    return "MATCHED_PAID", None, order


def handle_sepay_webhook(
    session: Session,
    *,
    raw_body: bytes,
    timestamp_header: str | None,
    signature_header: str | None,
    settings: Settings,
) -> dict[str, bool]:
    if len(raw_body) > MAX_WEBHOOK_BODY_BYTES:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "Webhook payload exceeds maximum allowed size.")

    # Verify HMAC signature BEFORE parsing JSON!
    verify_sepay_webhook_signature(
        raw_body=raw_body,
        timestamp_header=timestamp_header,
        signature_header=signature_header,
        secret=settings.sepay_webhook_secret,
    )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError(400, "INVALID_WEBHOOK_PAYLOAD", "Malformed JSON webhook body.") from exc

    tx = normalize_webhook_payload(payload)
    try:
        with session.begin():
            outcome, reason, order = process_sepay_transaction(session, tx, settings)
            log.info(
                "sepay webhook processed tx_id=%s outcome=%s reason=%s order_id=%s",
                tx.source_tx_id,
                outcome,
                reason,
                order.id if order else None,
            )
    except IntegrityError:
        # Concurrent duplicate delivery of the same webhook id: treat safely as already recorded.
        return {"success": True}
    return {"success": True}


def _fetch_sepay_transactions(
    client: httpx.Client,
    settings: Settings,
    *,
    since: datetime,
    until: datetime,
    correlation_id: UUID,
) -> tuple[list[NormalizedSepayTransaction] | None, bool, str | None]:
    """
    Fetch paginated transactions from SePay HTTPS sandbox API v2.
    Returns (transactions, scan_complete, error_code).
    """
    parsed = urlsplit(settings.sepay_api_base_url)
    if parsed.scheme != "https" or not parsed.hostname:
        return None, False, "INVALID_API_BASE_URL"

    url = f"{settings.sepay_api_base_url.rstrip('/')}/v2/transactions"
    headers = {
        "Authorization": f"Bearer {settings.sepay_api_token}",
        "Accept": "application/json",
        "User-Agent": "GymFlow/2.0",
        "X-Correlation-ID": str(correlation_id),
    }
    since_vn = (as_utc(since) - timedelta(minutes=5)).astimezone(VIETNAM_TIME).strftime("%Y-%m-%d %H:%M:%S")
    until_vn = (as_utc(until) + timedelta(minutes=5)).astimezone(VIETNAM_TIME).strftime("%Y-%m-%d %H:%M:%S")

    results: list[NormalizedSepayTransaction] = []
    page = 1
    retries_left = 2

    while page <= SEPAY_MAX_RECONCILE_PAGES:
        params = {
            "limit": str(SEPAY_PAGE_LIMIT),
            "page": str(page),
            "transaction_date_min": since_vn,
            "transaction_date_max": until_vn,
        }
        try:
            response = client.get(url, params=params, headers=headers, timeout=settings.sepay_api_timeout_seconds)
        except httpx.TimeoutException:
            return None, False, "TIMEOUT"
        except httpx.HTTPError:
            return None, False, "TRANSPORT_ERROR"

        if response.status_code == 429:
            if retries_left <= 0:
                return None, False, "HTTP_429"
            retries_left -= 1
            retry_after = response.headers.get("Retry-After", "1").strip()
            delay = min(3.0, max(0.2, float(retry_after) if retry_after.isdigit() else 1.0))
            time.sleep(delay)
            continue

        if response.status_code != 200:
            return None, False, f"HTTP_{response.status_code}"

        try:
            body = response.json()
        except ValueError:
            return None, False, "INVALID_JSON"

        items = body.get("data") if isinstance(body, dict) else None
        if not isinstance(items, list):
            return None, False, "INVALID_SCHEMA"

        for raw in items:
            normalized = normalize_api_v2_transaction(raw)
            if normalized is not None:
                results.append(normalized)

        pagination = (body.get("meta") or {}).get("pagination") if isinstance(body, dict) else None
        has_more = bool(pagination.get("has_more")) if isinstance(pagination, dict) else False
        if not has_more:
            return results, True, None
        page += 1

    # Reached page cap while has_more is still True -> scan is NOT complete!
    return results, False, None


def reconcile_sepay_order(
    session: Session,
    *,
    order_id: UUID,
    attempt_id: UUID | None,
    actor: Actor,
    settings: Settings,
    sepay_client: httpx.Client,
    correlation_id: UUID,
) -> ReconcileView:
    from .reconciliation import ReconcileRateLimitError

    if not settings.sepay_api_configured:
        raise ApiError(503, "PAYMENT_UNAVAILABLE", "SePay API v2 reconciliation is not configured.")

    # Phase 1: short read transaction without holding row locks across outbound HTTPS calls.
    with session.begin():
        order = session.get(PaymentOrder, order_id)
        if order is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment order not found.")
        if order.provider != "SEPAY":
            raise ApiError(409, "PAYMENT_NOT_RECONCILABLE", "Only SePay orders use SePay reconciliation.")

        attempts = list(
            session.scalars(
                select(PaymentAttempt)
                .where(PaymentAttempt.payment_order_id == order.id, PaymentAttempt.provider == "SEPAY")
                .order_by(PaymentAttempt.created_at.desc(), PaymentAttempt.id.desc())
            )
        )
        if not attempts:
            raise ApiError(409, "PAYMENT_NOT_RECONCILABLE", "This SePay order has no attempt to reconcile.")

        if attempt_id is not None:
            target = next((a for a in attempts if a.id == attempt_id), None)
            if target is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment attempt not found for this order.")
        else:
            target = next((a for a in attempts if a.status in ACTIVE_ATTEMPT_STATUSES), attempts[0])

        now = utcnow()
        if settings.reconcile_cooldown_seconds > 0 and target.last_reconciled_at is not None:
            elapsed = (now - as_utc(target.last_reconciled_at)).total_seconds()
            remaining = settings.reconcile_cooldown_seconds - elapsed
            if remaining > 0:
                raise ReconcileRateLimitError(max(1, int(remaining + 0.999)))

        details = list(
            session.scalars(
                select(SepayAttemptDetail).where(SepayAttemptDetail.payment_order_id == order.id)
            )
        )
        code_map = {d.payment_code.upper(): d for d in details}
        target_detail = next((d for d in details if d.payment_attempt_id == target.id), None)
        if target_detail is None:
            raise ApiError(409, "PAYMENT_NOT_RECONCILABLE", "Missing SePay payment code metadata for attempt.")

        target_attempt_id = target.id
        target_code = target_detail.payment_code
        scan_since = min(as_utc(d.created_at) for d in details)
        scan_until = max(now, max(as_utc(d.expires_at) for d in details))

    request_id = uuid4().hex

    # Phase 2: outbound HTTPS call to SePay API v2 with zero DB locks held.
    transactions, scan_complete, api_error = _fetch_sepay_transactions(
        sepay_client,
        settings,
        since=scan_since,
        until=scan_until,
        correlation_id=correlation_id,
    )

    # Filter inbound/matching candidates for any of this order's payment codes.
    matching_candidates: list[NormalizedSepayTransaction] = []
    if transactions is not None:
        for tx in transactions:
            if tx.transfer_type != "in":
                continue
            resolved_code, ambiguous = _extract_codes(settings.sepay_payment_prefix, tx.supplied_code, tx.content)
            if not ambiguous and resolved_code and resolved_code in code_map:
                matching_candidates.append(tx)

    # Phase 3: lock PaymentOrder -> PaymentAttempt and apply reconciled outcome.
    with session.begin():
        order = session.scalar(
            select(PaymentOrder)
            .where(PaymentOrder.id == order_id, PaymentOrder.provider == "SEPAY")
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if order is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment order not found.")
        attempt = session.scalar(
            select(PaymentAttempt)
            .where(PaymentAttempt.id == target_attempt_id, PaymentAttempt.payment_order_id == order.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if attempt is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Payment attempt not found.")

        now = utcnow()
        before_state = {
            "order_status": order.status,
            "attempt_status": attempt.status,
            "review_reason": attempt.review_reason,
        }
        attempt.last_reconciled_at = now
        attempt.last_reconcile_request_id = request_id

        outcome: ReconcileOutcome
        detail_msg: str
        matched_tx_ref: str | None = None

        if api_error is not None:
            if order.status == "PENDING" and attempt.status == "PENDING" and as_utc(attempt.expires_at) <= now:
                flag_review(order, attempt, attempt.review_reason or "ATTEMPT_EXPIRED")
            outcome = "PROVIDER_UNAVAILABLE"
            detail_msg = f"SePay API v2 error: {api_error}"
        elif len(matching_candidates) > 1:
            # Check if all candidates share the same canonical key (same transfer) or are distinct transfers!
            canonical_keys = {tx.canonical_match_key for tx in matching_candidates if tx.canonical_match_key}
            if len(canonical_keys) == 1 and all(tx.canonical_match_key is not None for tx in matching_candidates):
                matching_candidates = [matching_candidates[0]]
            else:
                for tx in matching_candidates:
                    process_sepay_transaction(session, tx, settings, target_order_id=order.id)
                if order.status not in TERMINAL_ORDER_STATES:
                    flag_review(order, attempt, "AMBIGUOUS_MATCH")
                _record_sepay_review(session, order=order, attempt=attempt, tx=matching_candidates[0], reason="AMBIGUOUS_MATCH")
                outcome = "CONFLICT"
                detail_msg = f"Found {len(matching_candidates)} distinct SePay transactions matching this order; manual review required."
                matching_candidates = []
        else:
            outcome = "STILL_UNKNOWN"
            detail_msg = ""

        if api_error is None and not detail_msg:
            if len(matching_candidates) == 1:
                tx = matching_candidates[0]
                matched_tx_ref = tx.reference_code or tx.source_tx_id
                tx_outcome, tx_reason, _ = process_sepay_transaction(session, tx, settings, target_order_id=order.id)
                if tx_outcome == "MATCHED_PAID" or (tx_outcome == "DUPLICATE_OBSERVATION" and order.status == "PAID"):
                    outcome = "CONFIRMED_PAID"
                    detail_msg = "SePay API v2 confirmed matching inbound transfer; order finalized PAID."
                elif tx_outcome in {"AMOUNT_MISMATCH", "WRONG_ACCOUNT", "LATE_TRANSFER", "DUPLICATE_TRANSFER", "ORDER_ALREADY_CLOSED", "AMBIGUOUS_MATCH", "REVIEW_BLOCKED"}:
                    outcome = "CONFLICT"
                    detail_msg = f"SePay transaction conflict detected: {tx_reason or tx_outcome}."
                else:
                    outcome = "STILL_UNKNOWN"
                    detail_msg = f"SePay transaction did not settle order ({tx_outcome})."
            else:
                # Zero matching transactions in SePay API v2 response.
                if order.status == "PAID":
                    outcome = "CONFIRMED_PAID"
                    detail_msg = "Order was already confirmed PAID."
                elif not scan_complete:
                    if order.status == "PENDING" and as_utc(attempt.expires_at) <= now:
                        flag_review(order, attempt, attempt.review_reason or "ATTEMPT_EXPIRED")
                    outcome = "STILL_UNKNOWN"
                    detail_msg = "SePay pagination limit reached before covering full window; keeping order in REVIEW."
                elif as_utc(attempt.expires_at) > now:
                    outcome = "STILL_UNKNOWN"
                    detail_msg = "Attempt has not expired yet and no transfer observed; keeping order open."
                elif has_hard_review_conflict(session, order.id):
                    outcome = "CONFLICT"
                    detail_msg = "Order has unresolved review conflict; cannot reopen retry automatically."
                else:
                    # Full window scanned after expiry with zero inbound transfers & no conflict -> safe to close attempt & allow retry!
                    if attempt.status in ACTIVE_ATTEMPT_STATUSES:
                        attempt.review_reason = None
                        finalize_payment(session, order, attempt, "FAILED", terminal_failure=False)
                    elif order.status == "REVIEW" and locked_attempt(session, order.id) is None:
                        order.status = "PENDING"
                    outcome = "CONFIRMED_NOT_PAID"
                    detail_msg = "Full SePay API v2 scan confirmed no inbound transfer for expired code; old attempt closed and order reopened for safe retry."

        attempt.last_reconcile_outcome = outcome
        effective_status = (
            "REVIEW"
            if order.status == "PENDING" and attempt.status == "PENDING" and as_utc(attempt.expires_at) <= now
            else order.status
        )
        can_retry = order.status == "PENDING" and locked_attempt(session, order.id) is None

        record_audit(
            session,
            actor_id=actor.id,
            actor_role=actor.role,
            action="PAYMENT_RECONCILED",
            resource_type="PAYMENT_ORDER",
            resource_id=order.id,
            correlation_id=correlation_id,
            reason=detail_msg,
            before_state=before_state,
            after_state={
                "provider": "SEPAY",
                "payment_code": target_code,
                "order_status": effective_status,
                "attempt_id": str(attempt.id),
                "attempt_status": attempt.status,
                "outcome": outcome,
                "request_id": request_id,
                "matched_tx_ref": matched_tx_ref,
            },
        )

        return ReconcileView(
            payment_order_id=order.id,
            attempt_id=attempt.id,
            outcome=outcome,
            order_status=effective_status,
            attempt_status=attempt.status,
            can_retry=can_retry,
            evidence=ReconcileEvidenceView(
                request_id=request_id,
                txn_ref=target_code,
                transaction_date=as_utc(attempt.created_at).astimezone(VIETNAM_TIME).strftime("%Y%m%d%H%M%S"),
                provider_transaction_no=matched_tx_ref or attempt.provider_transaction_no,
                bank_code=settings.sepay_bank_code or None,
                detail=detail_msg,
            ),
        )
