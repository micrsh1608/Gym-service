import os
from dataclasses import dataclass, field
from pathlib import Path


def _int_env(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    value = int(raw)
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in {"true", "1", "yes"}:
        return True
    if raw in {"false", "0", "no"}:
        return False
    raise ValueError(f"{name} must be true or false")


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    jwt_private_key_file: Path
    jwt_public_key_file: Path
    membership_payment_token: str = field(repr=False)
    booking_membership_token: str = field(repr=False)
    payment_base_url: str
    payment_membership_token: str | None = field(default=None, repr=False)
    app_env: str = "production"
    app_web_base_url: str = "http://localhost:8080"
    payment_provider: str = ""
    payment_mock_enabled: bool | None = None
    login_rate_limit_max_attempts: int = 5
    login_rate_limit_window_seconds: int = 900
    login_rate_limit_cooldown_seconds: int = 900
    login_ip_rate_limit_max_attempts: int = 25
    trusted_proxy_ips: tuple[str, ...] = ()
    # G1 · Auth, Sessions, Google GIS, SMTP
    access_token_ttl_seconds: int = 900  # 15 minutes
    refresh_token_ttl_days: int = 30
    email_verify_ttl_hours: int = 24
    password_reset_ttl_minutes: int = 30
    google_challenge_ttl_seconds: int = 300
    google_client_id: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = field(default="", repr=False)
    smtp_from: str = ""
    smtp_from_name: str = "GymFlow"
    smtp_use_tls: bool = True
    # G3 · Dynamic QR Pass
    pass_qr_ttl_seconds: int = 30

    @classmethod
    def from_env(cls) -> "Settings":
        mock_flag = os.getenv("PAYMENT_MOCK_ENABLED", "").strip().lower()
        if mock_flag not in {"", "true", "false"}:
            raise ValueError("PAYMENT_MOCK_ENABLED must be true or false")
        proxies = tuple(
            entry.strip() for entry in os.getenv("TRUSTED_PROXY_IPS", "").split(",") if entry.strip()
        )
        return cls(
            database_url=os.environ["DATABASE_URL"],
            jwt_private_key_file=Path(os.environ["JWT_PRIVATE_KEY_FILE"]),
            jwt_public_key_file=Path(os.environ["JWT_PUBLIC_KEY_FILE"]),
            membership_payment_token=os.environ["MEMBERSHIP_PAYMENT_TOKEN"],
            booking_membership_token=os.environ["BOOKING_MEMBERSHIP_TOKEN"],
            payment_base_url=os.getenv("PAYMENT_BASE_URL", "http://payment:8000"),
            payment_membership_token=os.getenv("PAYMENT_MEMBERSHIP_TOKEN") or None,
            app_env=os.getenv("APP_ENV", "production").lower(),
            app_web_base_url=os.getenv("APP_WEB_BASE_URL", "http://localhost:8080").strip().rstrip("/"),
            payment_provider=os.getenv("PAYMENT_PROVIDER", "").upper(),
            payment_mock_enabled=mock_flag == "true" if mock_flag else None,
            login_rate_limit_max_attempts=_int_env("LOGIN_RATE_LIMIT_MAX_ATTEMPTS", 5),
            login_rate_limit_window_seconds=_int_env("LOGIN_RATE_LIMIT_WINDOW_SECONDS", 900),
            login_rate_limit_cooldown_seconds=_int_env("LOGIN_RATE_LIMIT_COOLDOWN_SECONDS", 900),
            login_ip_rate_limit_max_attempts=_int_env("LOGIN_IP_RATE_LIMIT_MAX_ATTEMPTS", 25),
            trusted_proxy_ips=proxies,
            access_token_ttl_seconds=_int_env("ACCESS_TOKEN_TTL_SECONDS", 900, minimum=60),
            refresh_token_ttl_days=_int_env("REFRESH_TOKEN_TTL_DAYS", 30, minimum=1),
            email_verify_ttl_hours=_int_env("EMAIL_VERIFY_TTL_HOURS", 24, minimum=1),
            password_reset_ttl_minutes=_int_env("PASSWORD_RESET_TTL_MINUTES", 30, minimum=5),
            google_challenge_ttl_seconds=_int_env("GOOGLE_CHALLENGE_TTL_SECONDS", 300, minimum=30),
            google_client_id=os.getenv("GOOGLE_CLIENT_ID", "").strip(),
            smtp_host=os.getenv("SMTP_HOST", "").strip(),
            smtp_port=_int_env("SMTP_PORT", 587, minimum=1),
            smtp_username=os.getenv("SMTP_USERNAME", "").strip(),
            smtp_password=os.getenv("SMTP_PASSWORD", ""),
            smtp_from=os.getenv("SMTP_FROM", "").strip(),
            smtp_from_name=os.getenv("SMTP_FROM_NAME", "GymFlow").strip() or "GymFlow",
            smtp_use_tls=_bool_env("SMTP_USE_TLS", True),
            pass_qr_ttl_seconds=_int_env("PASS_QR_TTL_SECONDS", 30, minimum=10),
        )

    @property
    def mock_enabled(self) -> bool:
        if self.app_env not in {"development", "test"}:
            return False
        if self.payment_mock_enabled is not None:
            return self.payment_mock_enabled
        return self.payment_provider == "MOCK"

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)

    def __post_init__(self) -> None:
        for token in (self.membership_payment_token, self.booking_membership_token):
            if not token or not token.isascii():
                raise ValueError("Service tokens must be nonempty ASCII strings")
        if self.payment_membership_token is not None and (
            not self.payment_membership_token or not self.payment_membership_token.isascii()
        ):
            raise ValueError("Service tokens must be nonempty ASCII strings")
