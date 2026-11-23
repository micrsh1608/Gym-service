import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from .config import VNPAY_SANDBOX_URL, Settings

VIETNAM_TIME = timezone(timedelta(hours=7))
HASH_FIELDS = {"vnp_SecureHash", "vnp_SecureHashType"}
DEFINITIVE_DECLINES = {"09", "10", "11", "12", "13", "24", "51", "65", "79"}


class GatewayUnavailable(Exception):
    pass


class CallbackError(Exception):
    def __init__(self, response_code: str) -> None:
        self.response_code = response_code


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


def canonical_query(fields: dict[str, str]) -> str:
    return urlencode(sorted((key, value) for key, value in fields.items() if key not in HASH_FIELDS))


def signed_query(fields: dict[str, str], secret: str) -> str:
    query = canonical_query(fields)
    signature = hmac.new(secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha512).hexdigest()
    return f"{query}&vnp_SecureHash={signature}"


class VNPayGateway:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def checkout_url(
        self, order_id: UUID, txn_ref: str, amount_vnd: int, created_at: datetime, expires_at: datetime, ip: str
    ) -> str:
        if (
            not re.fullmatch(r"[A-Za-z0-9]{8}", self.settings.vnpay_tmn_code)
            or not self.settings.vnpay_hash_secret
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
            "vnp_CreateDate": created_at.astimezone(VIETNAM_TIME).strftime("%Y%m%d%H%M%S"),
            "vnp_ExpireDate": expires_at.astimezone(VIETNAM_TIME).strftime("%Y%m%d%H%M%S"),
        }
        return f"{VNPAY_SANDBOX_URL}?{signed_query(fields, self.settings.vnpay_hash_secret)}"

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
