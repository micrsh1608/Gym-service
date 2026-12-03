from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from .db import utcnow
from .models import PaymentAuditLog

REDACTED_KEYS = frozenset({
    "password", "password_hash", "token", "access_token", "authorization",
    "secret", "hash_secret", "vnp_securehash", "vnp_hash_secret", "checkout_url",
    "x-service-token", "card_number", "cvv",
})


def sanitize_state(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if key_str.lower() in REDACTED_KEYS or "secret" in key_str.lower() or "password" in key_str.lower():
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = sanitize_state(item)
        return sanitized
    if isinstance(value, list):
        return [sanitize_state(item) for item in value]
    if isinstance(value, UUID):
        return str(value)
    return value


def record_audit(
    session: Session,
    *,
    actor_id: UUID | None,
    actor_role: str,
    action: str,
    resource_type: str,
    resource_id: str | UUID,
    correlation_id: str | UUID,
    reason: str | None = None,
    before_state: dict[str, Any] | None = None,
    after_state: dict[str, Any] | None = None,
) -> PaymentAuditLog:
    entry = PaymentAuditLog(
        actor_id=actor_id,
        actor_role=actor_role,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        reason=reason[:500] if reason else None,
        before_state=sanitize_state(before_state) if before_state is not None else None,
        after_state=sanitize_state(after_state) if after_state is not None else None,
        correlation_id=str(correlation_id),
        created_at=utcnow(),
    )
    session.add(entry)
    return entry
