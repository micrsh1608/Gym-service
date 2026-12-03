from typing import Any
from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import SignedIn, require_role
from .database import Database, Limit, Offset, paginate
from .models import MembershipAuditLog, utc_now
from .schemas import AuditLogView, Page

router = APIRouter(prefix="/api/audit/membership")

REDACTED_KEYS = frozenset({
    "password", "old_password", "new_password", "temporary_password", "password_hash",
    "token", "access_token", "authorization", "secret", "hash_secret", "x-service-token",
})


def sanitize_state(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            lowered = key_str.lower()
            if lowered in REDACTED_KEYS or "password" in lowered or "secret" in lowered or "token" in lowered:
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
    database: Session,
    *,
    actor_id: UUID | None,
    actor_role: str,
    action: str,
    resource_type: str,
    resource_id: str | UUID,
    correlation_id: str,
    reason: str | None = None,
    before_state: dict[str, Any] | None = None,
    after_state: dict[str, Any] | None = None,
) -> MembershipAuditLog:
    entry = MembershipAuditLog(
        actor_id=actor_id,
        actor_role=actor_role,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        reason=reason[:500] if reason else None,
        before_state=sanitize_state(before_state) if before_state is not None else None,
        after_state=sanitize_state(after_state) if after_state is not None else None,
        correlation_id=correlation_id,
        created_at=utc_now(),
    )
    database.add(entry)
    return entry


@router.get("")
def list_audit_logs(
    principal: SignedIn,
    database: Database,
    action: str | None = None,
    resource_id: str | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[AuditLogView]:
    require_role(principal, "ADMIN")
    statement = select(MembershipAuditLog).order_by(MembershipAuditLog.created_at.desc(), MembershipAuditLog.id.desc())
    if action:
        statement = statement.where(MembershipAuditLog.action == action)
    if resource_id:
        statement = statement.where(MembershipAuditLog.resource_id == resource_id)
    rows, total = paginate(database, statement, limit, offset)
    return Page(items=[AuditLogView.model_validate(row) for row in rows], limit=limit, offset=offset, total=total)
