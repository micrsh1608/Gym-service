import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

VNPAY_SANDBOX_URL = "https://sandbox.vnpayment.vn/paymentv2/vpcpay.html"
VNPAY_SANDBOX_QUERYDR_URL = "https://sandbox.vnpayment.vn/merchant_webapi/api/transaction"
SEPAY_SANDBOX_API_BASE_URL = "https://userapi-sandbox.sepay.vn"


def boolean_env(name: str, default: bool | None) -> bool | None:
    value = os.environ.get(name, "").strip().lower()
    if not value:
        return default
    if value in {"true", "false"}:
        return value == "true"
    raise ValueError(f"{name} must be true or false")


def int_env(name: str, default: int, *, minimum: int = 0) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    value = int(raw)
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def float_env(name: str, default: float, *, minimum: float = 0.5) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    value = float(raw)
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    jwt_public_key_file: Path
    membership_payment_token: str = field(default="", repr=False)
    payment_membership_token: str = field(default="", repr=False)
    membership_base_url: str = "http://membership:8000"
    app_env: str = "production"
    payment_provider: str = "SEPAY"
    payment_cash_enabled: bool = True
    payment_sepay_enabled: bool = True
    payment_vnpay_enabled: bool = False
    payment_mock_enabled: bool | None = None
    app_web_base_url: str = "http://localhost:8080"
    rabbitmq_url: str = field(default="", repr=False)
    # Legacy VNPay (retained for historical reconciliation/callbacks)
    vnpay_tmn_code: str = ""
    vnpay_hash_secret: str = field(default="", repr=False)
    vnpay_return_url: str = ""
    vnpay_payment_url: str = VNPAY_SANDBOX_URL
    vnpay_querydr_url: str = VNPAY_SANDBOX_QUERYDR_URL
    vnpay_querydr_timeout_seconds: float = 5.0
    # SePay VietQR Test mode
    sepay_mode: str = "test"
    sepay_api_base_url: str = SEPAY_SANDBOX_API_BASE_URL
    sepay_api_token: str = field(default="", repr=False)
    sepay_payment_prefix: str = "GF"
    sepay_webhook_secret: str = field(default="", repr=False)
    sepay_bank_code: str = ""
    sepay_bank_account: str = ""
    sepay_account_holder: str = ""
    sepay_api_timeout_seconds: float = 8.0
    reconcile_cooldown_seconds: int = 10

    def __post_init__(self) -> None:
        if self.payment_provider not in {"MOCK", "VNPAY", "SEPAY"}:
            raise ValueError("PAYMENT_PROVIDER must be MOCK, VNPAY, or SEPAY")
        base = urlsplit(self.app_web_base_url)
        if (
            base.scheme not in {"http", "https"}
            or not base.hostname
            or base.username is not None
            or base.password is not None
            or base.path not in {"", "/"}
            or base.query
            or base.fragment
        ):
            raise ValueError("APP_WEB_BASE_URL must be a trusted web origin")
        if self.sepay_mode not in {"test", "live"}:
            raise ValueError("SEPAY_MODE must be test or live")

    @property
    def mock_enabled(self) -> bool:
        if self.app_env not in {"development", "test"}:
            return False
        if self.payment_mock_enabled is not None:
            return self.payment_mock_enabled
        return self.payment_provider == "MOCK"

    @property
    def sepay_checkout_configured(self) -> bool:
        if not self.payment_sepay_enabled:
            return False
        return bool(
            self.sepay_bank_code.strip()
            and self.sepay_bank_account.strip()
            and self.sepay_account_holder.strip()
            and self.sepay_payment_prefix.strip()
        )

    @property
    def sepay_api_configured(self) -> bool:
        parsed = urlsplit(self.sepay_api_base_url.strip())
        return bool(
            parsed.scheme == "https"
            and parsed.hostname
            and self.sepay_api_token.strip()
        )

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("DATABASE_URL", "postgresql+psycopg://localhost/payment"),
            jwt_public_key_file=Path(os.environ.get("JWT_PUBLIC_KEY_FILE", "/run/gymflow/keys/jwt-public.pem")),
            membership_payment_token=os.environ.get("MEMBERSHIP_PAYMENT_TOKEN", ""),
            payment_membership_token=os.environ.get("PAYMENT_MEMBERSHIP_TOKEN", ""),
            membership_base_url=os.environ.get("MEMBERSHIP_BASE_URL") or "http://membership:8000",
            app_env=os.environ.get("APP_ENV", "production").lower(),
            payment_provider=(os.environ.get("PAYMENT_PROVIDER") or "SEPAY").upper(),
            payment_cash_enabled=bool(boolean_env("PAYMENT_CASH_ENABLED", True)),
            payment_sepay_enabled=bool(boolean_env("PAYMENT_SEPAY_ENABLED", True)),
            payment_vnpay_enabled=bool(boolean_env("PAYMENT_VNPAY_ENABLED", False)),
            payment_mock_enabled=boolean_env("PAYMENT_MOCK_ENABLED", None),
            app_web_base_url=os.environ.get("APP_WEB_BASE_URL", "http://localhost:8080"),
            rabbitmq_url=os.environ.get("RABBITMQ_URL", ""),
            vnpay_tmn_code=os.environ.get("VNPAY_TMN_CODE", ""),
            vnpay_hash_secret=os.environ.get("VNPAY_HASH_SECRET", ""),
            vnpay_return_url=os.environ.get("VNPAY_RETURN_URL", ""),
            vnpay_payment_url=os.environ.get("VNPAY_PAYMENT_URL", VNPAY_SANDBOX_URL),
            vnpay_querydr_url=os.environ.get("VNPAY_QUERYDR_URL", VNPAY_SANDBOX_QUERYDR_URL),
            vnpay_querydr_timeout_seconds=float_env("VNPAY_QUERYDR_TIMEOUT_SECONDS", 5.0),
            sepay_mode=(os.environ.get("SEPAY_MODE") or "test").strip().lower(),
            sepay_api_base_url=(os.environ.get("SEPAY_API_BASE_URL") or SEPAY_SANDBOX_API_BASE_URL).strip().rstrip("/"),
            sepay_api_token=os.environ.get("SEPAY_API_TOKEN", "").strip(),
            sepay_payment_prefix=(os.environ.get("SEPAY_PAYMENT_PREFIX") or "GF").strip().upper(),
            sepay_webhook_secret=os.environ.get("SEPAY_WEBHOOK_SECRET", "").strip(),
            sepay_bank_code=os.environ.get("SEPAY_BANK_CODE", "").strip(),
            sepay_bank_account=os.environ.get("SEPAY_BANK_ACCOUNT", "").strip(),
            sepay_account_holder=os.environ.get("SEPAY_ACCOUNT_HOLDER", "").strip(),
            sepay_api_timeout_seconds=float_env("SEPAY_API_TIMEOUT_SECONDS", 8.0),
            reconcile_cooldown_seconds=int_env("PAYMENT_RECONCILE_COOLDOWN_SECONDS", 10),
        )
