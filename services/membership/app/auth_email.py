"""Email verification and password reset tokens + SMTP TLS delivery."""

from dataclasses import dataclass, field
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formataddr
import hashlib
import logging
import os
import secrets
import smtplib
from urllib.parse import urlencode
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .config import Settings
from .models import AuthActionToken, User, as_utc, utc_now


logger = logging.getLogger("uvicorn.error")

PURPOSE_EMAIL_VERIFY = "EMAIL_VERIFY"
PURPOSE_PASSWORD_RESET = "PASSWORD_RESET"

RESERVED_TEST_EMAIL_DOMAINS = (
    "example.com",
    "example.net",
    "example.org",
    "gymflow.local",
    "gymflow.test",
)
RESERVED_TEST_EMAIL_SUFFIXES = (".example", ".invalid", ".local", ".localhost", ".test")


def is_reserved_test_email(address: str) -> bool:
    _, _, domain = address.strip().lower().rpartition("@")
    if not domain:
        return True
    return domain in RESERVED_TEST_EMAIL_DOMAINS or domain.endswith(RESERVED_TEST_EMAIL_SUFFIXES)


@dataclass(frozen=True)
class OutboundEmail:
    recipient: str
    subject: str
    body_text: str
    purpose: str
    action_url: str


@dataclass(frozen=True)
class SmtpMailSettings:
    app_web_base_url: str = "http://localhost:8080"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = field(default="", repr=False)
    smtp_from: str = ""
    smtp_from_name: str = "GymFlow"
    smtp_use_tls: bool = True

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)

    @classmethod
    def from_env(cls) -> "SmtpMailSettings":
        raw_port = os.getenv("SMTP_PORT", "587").strip()
        try:
            port = max(1, int(raw_port))
        except ValueError:
            port = 587
        raw_tls = os.getenv("SMTP_USE_TLS", "true").strip().lower()
        return cls(
            app_web_base_url=os.getenv("APP_WEB_BASE_URL", "http://localhost:8080").strip().rstrip("/"),
            smtp_host=os.getenv("SMTP_HOST", "").strip(),
            smtp_port=port,
            smtp_username=os.getenv("SMTP_USERNAME", "").strip(),
            smtp_password=os.getenv("SMTP_PASSWORD", ""),
            smtp_from=os.getenv("SMTP_FROM", "").strip(),
            smtp_from_name=os.getenv("SMTP_FROM_NAME", "GymFlow").strip() or "GymFlow",
            smtp_use_tls=raw_tls not in {"false", "0", "no"},
        )


class SmtpEmailSender:
    def __init__(self, settings: Settings | SmtpMailSettings, *, timeout: float = 10.0) -> None:
        self.settings = settings
        self.timeout = timeout

    def send(self, email: OutboundEmail) -> bool:
        if not self.settings.smtp_configured:
            logger.warning("service=membership email_send_skipped purpose=%s reason=smtp_not_configured", email.purpose)
            return False
        if is_reserved_test_email(email.recipient):
            logger.info("service=membership email_send_skipped purpose=%s reason=reserved_test_domain", email.purpose)
            return False
        message = EmailMessage()
        message["Subject"] = email.subject
        message["From"] = formataddr((self.settings.smtp_from_name, self.settings.smtp_from))
        message["To"] = email.recipient
        message.set_content(email.body_text)
        try:
            with smtplib.SMTP(self.settings.smtp_host, self.settings.smtp_port, timeout=self.timeout) as smtp:
                smtp.ehlo()
                if self.settings.smtp_use_tls:
                    smtp.starttls()
                    smtp.ehlo()
                if self.settings.smtp_username and self.settings.smtp_password:
                    smtp.login(self.settings.smtp_username, self.settings.smtp_password)
                smtp.send_message(message)
            logger.info("service=membership email_sent purpose=%s", email.purpose)
            return True
        except Exception as error:
            logger.warning(
                "service=membership email_send_failed purpose=%s error=%s",
                email.purpose,
                type(error).__name__,
            )
            return False


def hash_action_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def issue_action_token(
    database: Session,
    *,
    user: User,
    purpose: str,
    ttl: timedelta,
) -> tuple[AuthActionToken, str]:
    now = utc_now()
    # Invalidate prior open action tokens for the same user & purpose in the same transaction.
    database.execute(
        update(AuthActionToken)
        .where(
            AuthActionToken.user_id == user.id,
            AuthActionToken.purpose == purpose,
            AuthActionToken.used_at.is_(None),
            AuthActionToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    raw_token = secrets.token_urlsafe(32)
    record = AuthActionToken(
        user_id=user.id,
        purpose=purpose,
        token_hash=hash_action_token(raw_token),
        target_email=user.email,
        created_at=now,
        expires_at=now + ttl,
    )
    database.add(record)
    database.flush()
    return record, raw_token


def build_verification_email(settings: Settings, user: User, raw_token: str) -> OutboundEmail:
    query = urlencode({"token": raw_token})
    url = f"{settings.app_web_base_url}/verify-email?{query}"
    body = (
        f"Xin chào {user.display_name},\n\n"
        f"Cảm ơn bạn đã đăng ký tài khoản tại GymFlow.\n"
        f"Vui lòng mở liên kết sau để xác minh địa chỉ email của bạn "
        f"(hiệu lực trong {settings.email_verify_ttl_hours} giờ):\n\n"
        f"{url}\n\n"
        f"Nếu bạn không thực hiện yêu cầu này, hãy bỏ qua email này."
    )
    return OutboundEmail(
        recipient=user.email,
        subject="GymFlow — Xác minh địa chỉ email của bạn",
        body_text=body,
        purpose=PURPOSE_EMAIL_VERIFY,
        action_url=url,
    )


def build_password_reset_email(settings: Settings, user: User, raw_token: str) -> OutboundEmail:
    query = urlencode({"token": raw_token})
    url = f"{settings.app_web_base_url}/reset-password?{query}"
    body = (
        f"Xin chào {user.display_name},\n\n"
        f"GymFlow nhận được yêu cầu đặt lại mật khẩu cho tài khoản của bạn.\n"
        f"Mở liên kết sau để đặt mật khẩu mới (hiệu lực trong {settings.password_reset_ttl_minutes} phút, dùng một lần):\n\n"
        f"{url}\n\n"
        f"Nếu bạn không yêu cầu đặt lại mật khẩu, tài khoản của bạn vẫn an toàn và không có thay đổi nào được thực hiện."
    )
    return OutboundEmail(
        recipient=user.email,
        subject="GymFlow — Đặt lại mật khẩu tài khoản",
        body_text=body,
        purpose=PURPOSE_PASSWORD_RESET,
        action_url=url,
    )


def consume_action_token(
    database: Session,
    *,
    raw_token: str,
    purpose: str,
) -> tuple[AuthActionToken, User] | None:
    now = utc_now()
    token_hash = hash_action_token(raw_token.strip())
    record = database.scalar(
        select(AuthActionToken)
        .where(AuthActionToken.token_hash == token_hash, AuthActionToken.purpose == purpose)
        .with_for_update()
    )
    if (
        record is None
        or record.used_at is not None
        or record.revoked_at is not None
        or as_utc(record.expires_at) <= now
    ):
        return None
    user = database.get(User, record.user_id, with_for_update=True, populate_existing=True)
    if user is None or not user.is_active:
        return None
    record.used_at = now
    database.execute(
        update(AuthActionToken)
        .where(
            AuthActionToken.user_id == user.id,
            AuthActionToken.purpose == purpose,
            AuthActionToken.id != record.id,
            AuthActionToken.used_at.is_(None),
            AuthActionToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    return record, user
