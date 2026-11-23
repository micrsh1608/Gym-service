import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

VNPAY_SANDBOX_URL = "https://sandbox.vnpayment.vn/paymentv2/vpcpay.html"


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    jwt_public_key_file: Path
    membership_payment_token: str = field(default="", repr=False)
    app_env: str = "production"
    payment_provider: str = "VNPAY"
    app_web_base_url: str = "http://localhost:8080"
    rabbitmq_url: str = field(default="", repr=False)
    vnpay_tmn_code: str = ""
    vnpay_hash_secret: str = field(default="", repr=False)
    vnpay_return_url: str = ""
    vnpay_payment_url: str = VNPAY_SANDBOX_URL

    def __post_init__(self) -> None:
        if self.payment_provider not in {"MOCK", "VNPAY"}:
            raise ValueError("PAYMENT_PROVIDER must be MOCK or VNPAY")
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

    @property
    def mock_enabled(self) -> bool:
        return self.app_env in {"development", "test"} and self.payment_provider == "MOCK"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("DATABASE_URL", "postgresql+psycopg://localhost/payment"),
            jwt_public_key_file=Path(os.environ.get("JWT_PUBLIC_KEY_FILE", "/run/gymflow/keys/jwt-public.pem")),
            membership_payment_token=os.environ.get("MEMBERSHIP_PAYMENT_TOKEN", ""),
            app_env=os.environ.get("APP_ENV", "production").lower(),
            payment_provider=os.environ.get("PAYMENT_PROVIDER", "VNPAY").upper(),
            app_web_base_url=os.environ.get("APP_WEB_BASE_URL", "http://localhost:8080"),
            rabbitmq_url=os.environ.get("RABBITMQ_URL", ""),
            vnpay_tmn_code=os.environ.get("VNPAY_TMN_CODE", ""),
            vnpay_hash_secret=os.environ.get("VNPAY_HASH_SECRET", ""),
            vnpay_return_url=os.environ.get("VNPAY_RETURN_URL", ""),
            vnpay_payment_url=os.environ.get("VNPAY_PAYMENT_URL", VNPAY_SANDBOX_URL),
        )
