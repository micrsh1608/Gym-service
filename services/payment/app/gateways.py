import hashlib
import hmac
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from .config import VNPAY_SANDBOX_QUERYDR_URL, VNPAY_SANDBOX_URL, Settings

VIETNAM_TIME = timezone(timedelta(hours=7))
HASH_FIELDS = {"vnp_SecureHash", "vnp_SecureHashType"}
DEFINITIVE_DECLINES = {"09", "10", "11", "12", "13", "24", "51", "65", "79"}

# Official VNPay 2.1.0 QueryDR checksum field order:
# https://sandbox.vnpayment.vn/apis/docs/truy-van-hoan-tien/querydr&refund.html
QUERYDR_REQUEST_CHECKSUM_FIELDS = (
    "vnp_RequestId",
    "vnp_Version",
    "vnp_Command",
    "vnp_TmnCode",
    "vnp_TxnRef",
    "vnp_TransactionDate",
    "vnp_CreateDate",
    "vnp_IpAddr",
    "vnp_OrderInfo",
)
QUERYDR_RESPONSE_CHECKSUM_FIELDS = (
    "vnp_ResponseId",
    "vnp_Command",
    "vnp_ResponseCode",
    "vnp_Message",
    "vnp_TmnCode",
    "vnp_TxnRef",
    "vnp_Amount",
    "vnp_BankCode",
    "vnp_PayDate",
    "vnp_TransactionNo",
    "vnp_TransactionType",
    "vnp_TransactionStatus",
    "vnp_OrderInfo",
    "vnp_PromotionCode",
    "vnp_PromotionAmount",
)


class GatewayUnavailable(Exception):
    pass


class CallbackError(Exception):
    def __init__(self, response_code: str) -> None:
        self.response_code = response_code


class QueryDrVerificationError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Callback:
    txn_ref: str
    amount_scaled: int
    response_code: str
    transaction_status: str
    transaction_no: str | None

    @property
    def outcome(self) -> str:
        if self.response_code == "00" and self.transaction_status == "00" and self.transaction_no:
            return "PAID"
        if self.response_code in DEFINITIVE_DECLINES and self.transaction_status == "02":
            return "FAILED"
        return "PENDING"


@dataclass(frozen=True)
class QueryDrResponse:
    response_id: str
    response_code: str
    message: str
    tmn_code: str
    txn_ref: str | None
    amount_scaled: int | None
    bank_code: str | None
    pay_date: str | None
    transaction_no: str | None
    transaction_type: str | None
    transaction_status: str | None

    def to_callback(self, fallback_txn_ref: str, fallback_amount_scaled: int) -> Callback:
        return Callback(
            txn_ref=self.txn_ref or fallback_txn_ref,
            amount_scaled=self.amount_scaled if self.amount_scaled is not None else fallback_amount_scaled,
            response_code=self.response_code,
            transaction_status=self.transaction_status or "99",
            transaction_no=self.transaction_no,
        )


def canonical_query(fields: dict[str, str]) -> str:
    return urlencode(sorted((key, value) for key, value in fields.items() if key not in HASH_FIELDS))


def signed_query(fields: dict[str, str], secret: str) -> str:
    query = canonical_query(fields)
    signature = hmac.new(secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha512).hexdigest()
    return f"{query}&vnp_SecureHash={signature}"


def pipe_checksum_data(fields: Mapping[str, object], ordered_keys: tuple[str, ...]) -> str:
    return "|".join("" if fields.get(key) is None else str(fields.get(key)) for key in ordered_keys)


def sign_pipe_fields(fields: Mapping[str, object], ordered_keys: tuple[str, ...], secret: str) -> str:
    raw = pipe_checksum_data(fields, ordered_keys)
    return hmac.new(secret.encode("utf-8"), raw.encode("utf-8"), hashlib.sha512).hexdigest()


def format_vnpay_timestamp(moment: datetime) -> str:
    return moment.astimezone(VIETNAM_TIME).strftime("%Y%m%d%H%M%S")


class VNPayGateway:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def require_checkout_configuration(self) -> None:
        if (
            not self.settings.payment_vnpay_enabled
            or not re.fullmatch(r"[A-Za-z0-9]{8}", self.settings.vnpay_tmn_code)
            or not self.settings.vnpay_hash_secret.strip()
            or self.settings.vnpay_payment_url != VNPAY_SANDBOX_URL
        ):
            raise GatewayUnavailable()
        try:
            redirect = urlsplit(self.settings.vnpay_return_url)
            port = redirect.port
        except ValueError as exc:
            raise GatewayUnavailable() from exc
        if (
            redirect.scheme != "https"
            or not redirect.hostname
            or redirect.username is not None
            or redirect.password is not None
            or port == 0
            or redirect.query
            or redirect.fragment
        ):
            raise GatewayUnavailable()

    def require_querydr_configuration(self) -> None:
        if (
            not self.settings.payment_vnpay_enabled
            or not re.fullmatch(r"[A-Za-z0-9]{8}", self.settings.vnpay_tmn_code)
            or not self.settings.vnpay_hash_secret.strip()
            or self.settings.vnpay_querydr_url != VNPAY_SANDBOX_QUERYDR_URL
        ):
            raise GatewayUnavailable()

    def checkout_url(
        self, order_id: UUID, txn_ref: str, amount_vnd: int, created_at: datetime, expires_at: datetime, ip: str
    ) -> str:
        self.require_checkout_configuration()
        fields = {
            "vnp_Version": "2.1.0",
            "vnp_Command": "pay",
            "vnp_TmnCode": self.settings.vnpay_tmn_code,
            "vnp_Amount": str(amount_vnd * 100),
            "vnp_CurrCode": "VND",
            "vnp_TxnRef": txn_ref,
            "vnp_OrderInfo": f"GymFlow {order_id.hex}",
            "vnp_OrderType": "other",
            "vnp_Locale": "vn",
            "vnp_ReturnUrl": self.settings.vnpay_return_url,
            "vnp_IpAddr": ip,
            "vnp_CreateDate": format_vnpay_timestamp(created_at),
            "vnp_ExpireDate": format_vnpay_timestamp(expires_at),
        }
        return f"{VNPAY_SANDBOX_URL}?{signed_query(fields, self.settings.vnpay_hash_secret)}"

    def build_querydr_payload(
        self,
        *,
        request_id: str,
        txn_ref: str,
        transaction_date: str,
        order_info: str,
        created_at: datetime,
        ip: str,
        transaction_no: str | None = None,
    ) -> dict[str, str]:
        self.require_querydr_configuration()
        if not re.fullmatch(r"[A-Za-z0-9]{1,32}", request_id):
            raise ValueError("vnp_RequestId must be 1..32 alphanumeric characters")
        if not re.fullmatch(r"[0-9]{14}", transaction_date):
            raise ValueError("vnp_TransactionDate must be yyyyMMddHHmmss (GMT+7)")
        payload: dict[str, str] = {
            "vnp_RequestId": request_id,
            "vnp_Version": "2.1.0",
            "vnp_Command": "querydr",
            "vnp_TmnCode": self.settings.vnpay_tmn_code,
            "vnp_TxnRef": txn_ref,
            "vnp_OrderInfo": order_info[:255],
            "vnp_TransactionDate": transaction_date,
            "vnp_CreateDate": format_vnpay_timestamp(created_at),
            "vnp_IpAddr": ip,
        }
        if transaction_no and re.fullmatch(r"[0-9]{1,15}", transaction_no):
            payload["vnp_TransactionNo"] = transaction_no
        payload["vnp_SecureHash"] = sign_pipe_fields(
            payload, QUERYDR_REQUEST_CHECKSUM_FIELDS, self.settings.vnpay_hash_secret
        )
        return payload

    def verify_querydr_response(
        self,
        raw_payload: object,
        *,
        expected_txn_ref: str,
        expected_amount_vnd: int,
    ) -> QueryDrResponse:
        self.require_querydr_configuration()
        if not isinstance(raw_payload, dict):
            raise QueryDrVerificationError("INVALID_SCHEMA", "QueryDR response must be a JSON object.")

        signature = raw_payload.get("vnp_SecureHash")
        if not isinstance(signature, str) or not re.fullmatch(r"[a-fA-F0-9]{128}", signature):
            raise QueryDrVerificationError("INVALID_SIGNATURE", "QueryDR response signature missing or malformed.")

        expected_sig = sign_pipe_fields(
            raw_payload, QUERYDR_RESPONSE_CHECKSUM_FIELDS, self.settings.vnpay_hash_secret
        )
        if not hmac.compare_digest(expected_sig, signature.lower()):
            raise QueryDrVerificationError("INVALID_SIGNATURE", "QueryDR response signature verification failed.")

        tmn_code = str(raw_payload.get("vnp_TmnCode") or "")
        if tmn_code != self.settings.vnpay_tmn_code:
            raise QueryDrVerificationError("MERCHANT_MISMATCH", "QueryDR response merchant code does not match.")

        command = raw_payload.get("vnp_Command")
        if command not in (None, "", "querydr"):
            raise QueryDrVerificationError("INVALID_SCHEMA", "QueryDR response command mismatch.")

        response_id = str(raw_payload.get("vnp_ResponseId") or "").strip()
        response_code = str(raw_payload.get("vnp_ResponseCode") or "").strip()
        message = str(raw_payload.get("vnp_Message") or "").strip()[:200]
        if not response_id or len(response_id) > 32 or not re.fullmatch(r"[0-9]{2}", response_code):
            raise QueryDrVerificationError("INVALID_SCHEMA", "QueryDR response missing required envelope fields.")

        txn_ref_raw = raw_payload.get("vnp_TxnRef")
        txn_ref = str(txn_ref_raw).strip() if txn_ref_raw not in (None, "") else None
        if txn_ref is not None and txn_ref != expected_txn_ref:
            raise QueryDrVerificationError("REFERENCE_MISMATCH", "QueryDR response TxnRef does not match attempt.")

        amount_scaled: int | None = None
        transaction_no: str | None = None
        transaction_status: str | None = None
        transaction_type: str | None = None
        bank_code = str(raw_payload.get("vnp_BankCode") or "").strip()[:20] or None
        pay_date_raw = str(raw_payload.get("vnp_PayDate") or "").strip()
        pay_date = pay_date_raw if re.fullmatch(r"[0-9]{14}", pay_date_raw) else None

        if response_code == "00":
            if txn_ref != expected_txn_ref:
                raise QueryDrVerificationError("REFERENCE_MISMATCH", "QueryDR success response missing matching TxnRef.")
            amount_str = str(raw_payload.get("vnp_Amount") or "").strip()
            if not re.fullmatch(r"[0-9]{1,12}", amount_str):
                raise QueryDrVerificationError("AMOUNT_MISMATCH", "QueryDR response amount is missing or invalid.")
            amount_scaled = int(amount_str)
            if amount_scaled != expected_amount_vnd * 100:
                raise QueryDrVerificationError("AMOUNT_MISMATCH", "QueryDR response amount does not match order.")

            tx_status = str(raw_payload.get("vnp_TransactionStatus") or "").strip()
            if not re.fullmatch(r"[0-9]{2}", tx_status):
                raise QueryDrVerificationError("INVALID_SCHEMA", "QueryDR response missing vnp_TransactionStatus.")
            transaction_status = tx_status

            tx_type = str(raw_payload.get("vnp_TransactionType") or "").strip()
            if tx_type:
                if not re.fullmatch(r"[0-9]{2}", tx_type):
                    raise QueryDrVerificationError("INVALID_SCHEMA", "QueryDR response has invalid vnp_TransactionType.")
                transaction_type = tx_type

            tx_no_raw = str(raw_payload.get("vnp_TransactionNo") or "").strip()
            if tx_no_raw:
                if not re.fullmatch(r"[0-9]{1,15}", tx_no_raw):
                    raise QueryDrVerificationError("INVALID_SCHEMA", "QueryDR response has invalid vnp_TransactionNo.")
                transaction_no = str(int(tx_no_raw)) if int(tx_no_raw) else None

        return QueryDrResponse(
            response_id=response_id,
            response_code=response_code,
            message=message,
            tmn_code=tmn_code,
            txn_ref=txn_ref,
            amount_scaled=amount_scaled,
            bank_code=bank_code,
            pay_date=pay_date,
            transaction_no=transaction_no,
            transaction_type=transaction_type,
            transaction_status=transaction_status,
        )

    def verify_callback(self, parameters: list[tuple[str, str]]) -> Callback:
        fields = {}
        for key, value in parameters:
            if not key.startswith("vnp_"):
                continue
            if key in fields:
                raise CallbackError("97")
            fields[key] = value

        signature = fields.get("vnp_SecureHash", "")
        query = canonical_query(fields)
        expected = hmac.new(
            self.settings.vnpay_hash_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha512
        ).hexdigest()
        if (
            not self.settings.vnpay_tmn_code
            or not self.settings.vnpay_hash_secret
            or fields.get("vnp_TmnCode") != self.settings.vnpay_tmn_code
            or not re.fullmatch(r"[a-fA-F0-9]{128}", signature)
            or not hmac.compare_digest(expected, signature.lower())
        ):
            raise CallbackError("97")

        reference = fields.get("vnp_TxnRef", "")
        amount = fields.get("vnp_Amount", "")
        response = fields.get("vnp_ResponseCode", "")
        status = fields.get("vnp_TransactionStatus", "")
        transaction = fields.get("vnp_TransactionNo", "")
        if not re.fullmatch(r"[0-9]{1,12}", amount):
            raise CallbackError("04")
        if not all(
            (
                re.fullmatch(r"[a-zA-Z0-9]{1,100}", reference),
                re.fullmatch(r"[0-9]{2}", response),
                re.fullmatch(r"[0-9]{2}", status),
                re.fullmatch(r"[0-9]{1,15}", transaction),
            )
        ):
            raise CallbackError("99")

        transaction_no = str(int(transaction)) if int(transaction) else None
        return Callback(reference, int(amount), response, status, transaction_no)


class MockPaymentGateway:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def checkout_url(self, order_id: UUID) -> str:
        if not self.settings.mock_enabled:
            raise GatewayUnavailable()
        return f"{self.settings.app_web_base_url.rstrip('/')}/payments/{order_id}/mock"
