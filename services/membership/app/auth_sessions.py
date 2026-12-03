"""Rotating refresh tokens, multi-device sessions, and reuse detection."""

from datetime import datetime, timedelta
import hashlib
import secrets
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .audit import record_audit
from .auth import (
    Principal,
    SignedIn,
    TokenKeys,
    enforce_same_origin,
    invalid_token,
    is_https_request,
    issue_token,
)
from .config import Settings
from .database import Database
from .errors import ApiError
from .models import AuthRefreshToken, AuthSession, User, as_utc, utc_now
from .schemas import LoginView, SessionView, UserView


REFRESH_COOKIE_NAME = "gymflow_refresh"
REFRESH_COOKIE_PATH = "/api/auth"

router = APIRouter()


def hash_refresh_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def set_refresh_cookie(
    response: Response,
    request: Request,
    settings: Settings,
    raw_token: str,
    expires_at: datetime,
) -> None:
    now = utc_now()
    max_age = max(1, int((as_utc(expires_at) - now).total_seconds()))
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        max_age=max_age,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=is_https_request(request, settings),
        samesite="lax",
    )


def clear_refresh_cookie(response: Response, request: Request, settings: Settings) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=is_https_request(request, settings),
        samesite="lax",
    )


def create_session_tokens(
    database: Session,
    *,
    user: User,
    keys: TokenKeys,
    settings: Settings,
    user_agent: str | None,
    ip_address: str | None,
) -> tuple[LoginView, str, AuthSession]:
    now = utc_now()
    session_expires = now + timedelta(days=settings.refresh_token_ttl_days)
    family_id = uuid4()
    session_row = AuthSession(
        user_id=user.id,
        family_id=family_id,
        user_agent=(user_agent or "")[:255] or None,
        ip_address=(ip_address or "")[:64] or None,
        created_at=now,
        last_seen_at=now,
        expires_at=session_expires,
    )
    database.add(session_row)
    database.flush()

    raw_refresh = secrets.token_urlsafe(48)
    refresh_row = AuthRefreshToken(
        session_id=session_row.id,
        family_id=family_id,
        parent_id=None,
        token_hash=hash_refresh_token(raw_refresh),
        created_at=now,
        expires_at=session_expires,
    )
    database.add(refresh_row)
    database.flush()

    principal = Principal(
        user.id,
        user.role,
        user.token_version,
        password_change_only=False,
        session_id=session_row.id,
    )
    access_token = issue_token(keys, principal, settings=settings)
    view = LoginView(
        access_token=access_token,
        expires_in=int(principal.ttl_for(settings).total_seconds()),
        user=UserView.from_user(user),
        session_id=session_row.id,
    )
    return view, raw_refresh, session_row


def revoke_user_sessions(database: Session, user_id: UUID, *, reason: str) -> None:
    now = utc_now()
    session_ids = database.scalars(
        select(AuthSession.id).where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
    ).all()
    if not session_ids:
        return
    database.execute(
        update(AuthSession)
        .where(AuthSession.id.in_(session_ids))
        .values(revoked_at=now, revocation_reason=reason)
    )
    database.execute(
        update(AuthRefreshToken)
        .where(AuthRefreshToken.session_id.in_(session_ids), AuthRefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def revoke_session_family(database: Session, family_id: UUID, *, reason: str) -> None:
    now = utc_now()
    database.execute(
        update(AuthSession)
        .where(AuthSession.family_id == family_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now, revocation_reason=reason)
    )
    database.execute(
        update(AuthRefreshToken)
        .where(AuthRefreshToken.family_id == family_id, AuthRefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def revoke_single_session(database: Session, session_row: AuthSession, *, reason: str) -> None:
    now = utc_now()
    if session_row.revoked_at is None:
        session_row.revoked_at = now
        session_row.revocation_reason = reason
    database.execute(
        update(AuthRefreshToken)
        .where(AuthRefreshToken.session_id == session_row.id, AuthRefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


@router.post("/api/auth/refresh")
def refresh_session(request: Request, response: Response, database: Database) -> LoginView:
    settings: Settings = request.app.state.settings
    enforce_same_origin(request, settings, require_origin=True)
    raw_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_token:
        clear_refresh_cookie(response, request, settings)
        raise invalid_token()

    now = utc_now()
    token_hash = hash_refresh_token(raw_token)
    refresh_row = database.scalar(
        select(AuthRefreshToken).where(AuthRefreshToken.token_hash == token_hash).with_for_update()
    )
    if refresh_row is None:
        clear_refresh_cookie(response, request, settings)
        raise invalid_token()

    session_row = database.scalar(
        select(AuthSession).where(AuthSession.id == refresh_row.session_id).with_for_update()
    )
    if session_row is None:
        clear_refresh_cookie(response, request, settings)
        raise invalid_token()

    # Reuse / replay detection: a previously used or rotated token invalidates the entire family!
    if refresh_row.used_at is not None or refresh_row.rotated_at is not None or refresh_row.revoked_at is not None:
        revoke_session_family(database, refresh_row.family_id, reason="REUSE_DETECTED")
        record_audit(
            database,
            actor_id=session_row.user_id,
            actor_role="SYSTEM",
            action="REFRESH_TOKEN_REUSE_DETECTED",
            resource_type="AUTH_SESSION",
            resource_id=session_row.id,
            correlation_id=request.state.correlation_id,
            reason="Refresh token reuse detected; entire session family revoked.",
            after_state={"family_id": str(refresh_row.family_id)},
        )
        database.commit()
        clear_refresh_cookie(response, request, settings)
        raise invalid_token()

    user = database.get(User, session_row.user_id, with_for_update=True, populate_existing=True)
    if (
        session_row.revoked_at is not None
        or as_utc(session_row.expires_at) <= now
        or as_utc(refresh_row.expires_at) <= now
        or user is None
        or not user.is_active
        or user.must_change_password
        or (user.email_verification_required and user.email_verified_at is None)
    ):
        revoke_single_session(database, session_row, reason="EXPIRED_OR_INACTIVE")
        database.commit()
        clear_refresh_cookie(response, request, settings)
        raise invalid_token()

    refresh_row.used_at = now
    refresh_row.rotated_at = now
    session_row.last_seen_at = now

    new_raw = secrets.token_urlsafe(48)
    new_row = AuthRefreshToken(
        session_id=session_row.id,
        family_id=session_row.family_id,
        parent_id=refresh_row.id,
        token_hash=hash_refresh_token(new_raw),
        created_at=now,
        expires_at=as_utc(session_row.expires_at),
    )
    database.add(new_row)
    database.commit()

    principal = Principal(
        user.id,
        user.role,
        user.token_version,
        password_change_only=False,
        session_id=session_row.id,
    )
    access_token = issue_token(request.app.state.keys, principal, settings=settings)
    set_refresh_cookie(response, request, settings, new_raw, as_utc(session_row.expires_at))
    return LoginView(
        access_token=access_token,
        expires_in=int(principal.ttl_for(settings).total_seconds()),
        user=UserView.from_user(user),
        session_id=session_row.id,
    )


@router.post("/api/auth/logout", status_code=204)
def logout_session(request: Request, response: Response, database: Database) -> Response:
    settings: Settings = request.app.state.settings
    raw_cookie = request.cookies.get(REFRESH_COOKIE_NAME)
    auth_header = request.headers.get("Authorization")
    if raw_cookie and not auth_header:
        enforce_same_origin(request, settings, require_origin=True)
    elif raw_cookie:
        enforce_same_origin(request, settings, require_origin=False)

    session_to_revoke: AuthSession | None = None
    if raw_cookie:
        refresh_row = database.scalar(
            select(AuthRefreshToken).where(AuthRefreshToken.token_hash == hash_refresh_token(raw_cookie))
        )
        if refresh_row is not None:
            session_to_revoke = database.scalar(
                select(AuthSession).where(AuthSession.id == refresh_row.session_id).with_for_update()
            )

    if session_to_revoke is None and auth_header:
        from .auth import verify_principal

        try:
            principal = verify_principal(request, auth_header, allow_password_change=False)
            if principal.session_id is not None:
                session_to_revoke = database.scalar(
                    select(AuthSession)
                    .where(AuthSession.id == principal.session_id, AuthSession.user_id == principal.user_id)
                    .with_for_update()
                )
        except ApiError:
            pass

    if session_to_revoke is not None:
        revoke_single_session(database, session_to_revoke, reason="LOGOUT")
        database.commit()

    clear_refresh_cookie(response, request, settings)
    response.status_code = 204
    return response


@router.post("/api/auth/logout-all", status_code=204)
def logout_all_sessions(
    request: Request,
    response: Response,
    principal: SignedIn,
    database: Database,
) -> Response:
    settings: Settings = request.app.state.settings
    user = database.get(User, principal.user_id, with_for_update=True, populate_existing=True)
    if user is None or not principal.matches_account(user):
        raise invalid_token()
    user.token_version += 1
    revoke_user_sessions(database, user.id, reason="LOGOUT_ALL")
    record_audit(
        database,
        actor_id=user.id,
        actor_role=user.role,
        action="LOGOUT_ALL",
        resource_type="USER",
        resource_id=user.id,
        correlation_id=request.state.correlation_id,
        after_state={"token_version": user.token_version},
    )
    database.commit()
    clear_refresh_cookie(response, request, settings)
    response.status_code = 204
    return response


@router.get("/api/auth/sessions")
def list_sessions(principal: SignedIn, database: Database) -> list[SessionView]:
    now = utc_now()
    rows = database.scalars(
        select(AuthSession)
        .where(
            AuthSession.user_id == principal.user_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
        )
        .order_by(AuthSession.last_seen_at.desc(), AuthSession.created_at.desc())
    ).all()
    return [
        SessionView(
            id=row.id,
            user_agent=row.user_agent,
            ip_address=row.ip_address,
            created_at=as_utc(row.created_at),
            last_seen_at=as_utc(row.last_seen_at),
            expires_at=as_utc(row.expires_at),
            is_current=principal.session_id == row.id,
        )
        for row in rows
    ]


@router.delete("/api/auth/sessions/{session_id}", status_code=204)
def revoke_my_session(
    session_id: UUID,
    request: Request,
    response: Response,
    principal: SignedIn,
    database: Database,
) -> Response:
    settings: Settings = request.app.state.settings
    session_row = database.scalar(
        select(AuthSession)
        .where(AuthSession.id == session_id, AuthSession.user_id == principal.user_id)
        .with_for_update()
    )
    if session_row is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy phiên đăng nhập.")
    revoke_single_session(database, session_row, reason="USER_REVOKED")
    record_audit(
        database,
        actor_id=principal.user_id,
        actor_role=principal.role,
        action="SESSION_REVOKED",
        resource_type="AUTH_SESSION",
        resource_id=session_row.id,
        correlation_id=request.state.correlation_id,
    )
    database.commit()
    if principal.session_id == session_row.id:
        clear_refresh_cookie(response, request, settings)
    response.status_code = 204
    return response
