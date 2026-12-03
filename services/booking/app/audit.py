from typing import Any
from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import BookingAuditLog
from .query import Database, Limit, Offset, total_rows
from .schemas import AuditLogView, Page, now_utc
from .security import Admin

router = APIRouter(prefix="/api/audit/booking", tags=["Audit"])

REDACTED_KEYS = frozenset({
    "password", "password_hash", "token", "access_token", "authorization", "secret", "x-service-token",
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
    db: Session,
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
) -> BookingAuditLog:
    entry = BookingAuditLog(
        actor_id=actor_id,
        actor_role=actor_role,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        reason=reason[:500] if reason else None,
        before_state=sanitize_state(before_state) if before_state is not None else None,
        after_state=sanitize_state(after_state) if after_state is not None else None,
        correlation_id=str(correlation_id),
        created_at=now_utc(),
    )
    db.add(entry)
    return entry


@router.get("")
def list_audit_logs(
    db: Database,
    _actor: Admin,
    action: str | None = None,
    resource_id: str | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[AuditLogView]:
    statement = select(BookingAuditLog)
    if action:
        statement = statement.where(BookingAuditLog.action == action)
    if resource_id:
        statement = statement.where(BookingAuditLog.resource_id == resource_id)
    rows = db.scalars(
        statement.order_by(BookingAuditLog.created_at.desc(), BookingAuditLog.id.desc()).offset(offset).limit(limit)
    )
    return Page[AuditLogView](
        items=[AuditLogView.model_validate(row) for row in rows],
        limit=limit,
        offset=offset,
        total=total_rows(db, statement),
    )
