import hashlib
import hmac
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from .audit import record_audit
from .auth import (
    PasswordPrincipal,
    Principal,
    Role,
    SignedIn,
    dummy_password_hash,
    invalid_token,
    issue_token,
    password_hasher,
    password_matches,
    require_role,
)
from .auth_email import (
    PURPOSE_EMAIL_VERIFY,
    PURPOSE_PASSWORD_RESET,
    build_password_reset_email,
    build_verification_email,
    consume_action_token,
    issue_action_token,
)
from .auth_sessions import (
    clear_refresh_cookie,
    create_session_tokens,
    revoke_user_sessions,
    set_refresh_cookie,
)
from .config import Settings
from .database import Database, Limit, Offset, paginate
from .errors import ApiError
from .models import AuthIdentity, AuthSession, LoginRateLimit, Subscription, User, as_utc, utc_now
from .policies import record_policy_consent
from .schemas import (
    AcceptedActionView,
    AccountStatusView,
    AdminResetPasswordBody,
    ChangePasswordBody,
    CounterAccountBody,
    EmailActionRequest,
    EmailVerifyBody,
    LoginBody,
    LoginView,
    MemberPatch,
    MemberStatsView,
    Page,
    PasswordResetBody,
    ProfilePatch,
    RegisterBody,
    UserView,
    normalize_phone,
)


router = APIRouter()


def account_by_id(database: Session, user_id: UUID, *, lock: bool = False) -> User:
    user = database.get(User, user_id, with_for_update=lock, populate_existing=lock)
    if user is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy tài khoản.")
    return user


def account_by_role(database: Session, user_id: UUID, role: Role, *, lock: bool = False) -> User:
    user = account_by_id(database, user_id, lock=lock)
    if user.role != role:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy tài khoản.")
    return user


def member_by_id(database: Session, member_id: UUID) -> User:
    return account_by_role(database, member_id, "MEMBER")


def trusted_client_ip(request: Request, settings: Settings) -> str:
    peer = request.client.host if request.client and request.client.host else "unknown"
    if peer in settings.trusted_proxy_ips:
        forwarded = request.headers.get("X-Forwarded-For", "")
        hops = [part.strip() for part in forwarded.split(",") if part.strip()]
        for hop in reversed(hops):
            if hop not in settings.trusted_proxy_ips:
                return hop[:64]
    return peer[:64]


def _rate_limit_keys(ip: str, normalized_email: str) -> tuple[str, str]:
    acct_hash = hashlib.sha256(f"{ip}|{normalized_email}".encode("utf-8")).hexdigest()
    ip_hash = hashlib.sha256(ip.encode("utf-8")).hexdigest()
    return f"acct:{acct_hash}", f"ip:{ip_hash}"


def _action_rate_limit_keys(purpose: str, ip: str, normalized_email: str) -> tuple[str, str]:
    email_hash = hashlib.sha256(f"{purpose}|email|{normalized_email}".encode("utf-8")).hexdigest()
    ip_hash = hashlib.sha256(f"{purpose}|ip|{ip}".encode("utf-8")).hexdigest()
    return f"act:{email_hash}", f"actip:{ip_hash}"


def _check_login_rate_limit(database: Session, keys: tuple[str, str]) -> None:
    now = utc_now()
    rows = database.scalars(
        select(LoginRateLimit).where(LoginRateLimit.bucket_key.in_(keys))
    ).all()
    retry_after = 0
    for row in rows:
        if row.blocked_until is not None and as_utc(row.blocked_until) > now:
            remaining = int((as_utc(row.blocked_until) - now).total_seconds() + 0.999)
            retry_after = max(retry_after, remaining)
    if retry_after > 0:
        raise ApiError(
            429,
            "RATE_LIMITED",
            f"Bạn đã thử quá nhiều lần. Vui lòng thử lại sau {retry_after} giây.",
            headers={"Retry-After": str(retry_after)},
        )


def _bump_bucket(
    database: Session,
    *,
    bucket_key: str,
    scope: str,
    max_attempts: int,
    window_seconds: int,
    cooldown_seconds: int,
    now,
) -> bool:
    row = database.scalar(
        select(LoginRateLimit).where(LoginRateLimit.bucket_key == bucket_key).with_for_update()
    )
    if row is None:
        try:
            with database.begin_nested():
                row = LoginRateLimit(
                    bucket_key=bucket_key,
                    scope=scope,
                    attempts=1,
                    window_started_at=now,
                    blocked_until=now + timedelta(seconds=cooldown_seconds) if max_attempts <= 1 else None,
                    updated_at=now,
                )
                database.add(row)
                database.flush()
            return row.blocked_until is not None
        except IntegrityError:
            row = database.scalar(
                select(LoginRateLimit).where(LoginRateLimit.bucket_key == bucket_key).with_for_update()
            )
            if row is None:
                raise

    window_expired = (now - as_utc(row.window_started_at)).total_seconds() >= window_seconds
    cooldown_expired = row.blocked_until is not None and as_utc(row.blocked_until) <= now
    if window_expired or cooldown_expired:
        row.attempts = 1
        row.window_started_at = now
        row.blocked_until = now + timedelta(seconds=cooldown_seconds) if max_attempts <= 1 else None
    else:
        row.attempts += 1
        if row.attempts >= max_attempts:
            row.blocked_until = now + timedelta(seconds=cooldown_seconds)
    row.updated_at = now
    return row.blocked_until is not None and as_utc(row.blocked_until) > now


def _record_login_failure(
    database: Session,
    request: Request,
    settings: Settings,
    keys: tuple[str, str],
) -> None:
    now = utc_now()
    acct_key, ip_key = keys
    acct_blocked = _bump_bucket(
        database,
        bucket_key=acct_key,
        scope="ACCOUNT_IP",
        max_attempts=settings.login_rate_limit_max_attempts,
        window_seconds=settings.login_rate_limit_window_seconds,
        cooldown_seconds=settings.login_rate_limit_cooldown_seconds,
        now=now,
    )
    ip_blocked = _bump_bucket(
        database,
        bucket_key=ip_key,
        scope="IP",
        max_attempts=settings.login_ip_rate_limit_max_attempts,
        window_seconds=settings.login_rate_limit_window_seconds,
        cooldown_seconds=settings.login_rate_limit_cooldown_seconds,
        now=now,
    )
    if acct_blocked or ip_blocked:
        record_audit(
            database,
            actor_id=None,
            actor_role="ANONYMOUS",
            action="LOGIN_RATE_LIMITED",
            resource_type="AUTH_LOGIN",
            resource_id=acct_key[:64],
            correlation_id=request.state.correlation_id,
            reason="Exceeded login failure threshold.",
            after_state={
                "account_ip_blocked": acct_blocked,
                "ip_blocked": ip_blocked,
                "cooldown_seconds": settings.login_rate_limit_cooldown_seconds,
            },
        )
    database.commit()


def _enforce_action_rate_limit(
    database: Session,
    request: Request,
    settings: Settings,
    purpose: str,
    normalized_email: str,
) -> None:
    ip = trusted_client_ip(request, settings)
    keys = _action_rate_limit_keys(purpose, ip, normalized_email)
    _check_login_rate_limit(database, keys)
    now = utc_now()
    _bump_bucket(
        database,
        bucket_key=keys[0],
        scope="ACTION_EMAIL",
        max_attempts=settings.login_rate_limit_max_attempts,
        window_seconds=settings.login_rate_limit_window_seconds,
        cooldown_seconds=settings.login_rate_limit_cooldown_seconds,
        now=now,
    )
    _bump_bucket(
        database,
        bucket_key=keys[1],
        scope="ACTION_IP",
        max_attempts=settings.login_ip_rate_limit_max_attempts,
        window_seconds=settings.login_rate_limit_window_seconds,
        cooldown_seconds=settings.login_rate_limit_cooldown_seconds,
        now=now,
    )


def _linked_providers(database: Session, user_id: UUID) -> list[str]:
    return list(
        database.scalars(
            select(AuthIdentity.provider).where(AuthIdentity.user_id == user_id).order_by(AuthIdentity.provider)
        ).all()
    )


@router.get(
    "/internal/accounts/{account_id}/status",
    response_model=AccountStatusView,
    response_model_exclude_none=True,
)
def account_status(
    account_id: UUID,
    request: Request,
    database: Database,
    sid: UUID | None = Query(default=None),
    x_service_token: str = Header(default=""),
) -> AccountStatusView:
    settings = request.app.state.settings
    credentials = (settings.booking_membership_token, settings.payment_membership_token)
    if not any(token and hmac.compare_digest(x_service_token.encode(), token.encode()) for token in credentials):
        raise ApiError(401, "INVALID_SERVICE_TOKEN", "Yêu cầu xác thực dịch vụ nội bộ.")
    account = database.execute(
        select(User.id, User.is_active, User.role, User.token_version).where(User.id == account_id)
    ).one_or_none()
    if account is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy tài khoản.")

    session_active: bool | None = None
    if sid is not None:
        now = utc_now()
        session_row = database.execute(
            select(AuthSession.revoked_at, AuthSession.expires_at).where(
                AuthSession.id == sid,
                AuthSession.user_id == account_id,
            )
        ).one_or_none()
        session_active = bool(
            session_row is not None
            and session_row.revoked_at is None
            and as_utc(session_row.expires_at) > now
        )
    return AccountStatusView(
        account_id=account.id,
        is_active=account.is_active,
        role=account.role,
        token_version=account.token_version,
        session_id=sid,
        session_active=session_active,
    )


def create_account(
    database: Session,
    body: RegisterBody,
    role: Role,
    *,
    temporary_password: bool = False,
    require_email_verification: bool = False,
) -> User:
    email = body.email.lower()
    user = User(
        email=email,
        password_hash=password_hasher.hash(body.password),
        display_name=body.display_name,
        phone=body.phone,
        date_of_birth=body.date_of_birth,
        role=role,
        must_change_password=temporary_password,
        email_verified_at=None,
        email_verification_required=require_email_verification,
    )
    database.add(user)
    try:
        database.commit()
    except IntegrityError as error:
        database.rollback()
        if database.scalar(select(User.id).where(User.email == email)) is not None:
            raise ApiError(409, "EMAIL_TAKEN", "Email đã được đăng ký.") from error
        raise
    return user


@router.post("/api/auth/register", status_code=201)
def register(body: RegisterBody, request: Request, database: Database) -> UserView:
    settings: Settings = request.app.state.settings
    email = body.email.lower()
    user = User(
        email=email,
        password_hash=password_hasher.hash(body.password),
        display_name=body.display_name,
        phone=body.phone,
        date_of_birth=body.date_of_birth,
        role="MEMBER",
        must_change_password=False,
        email_verified_at=None,
        email_verification_required=True,
    )
    database.add(user)
    try:
        database.flush()
        if body.accepted_policy_version:
            record_policy_consent(
                database,
                member_id=user.id,
                policy_version=body.accepted_policy_version,
                source="REGISTER",
                correlation_id=request.state.correlation_id,
            )
        _, raw_token = issue_action_token(
            database,
            user=user,
            purpose=PURPOSE_EMAIL_VERIFY,
            ttl=timedelta(hours=settings.email_verify_ttl_hours),
        )
        database.commit()
    except IntegrityError as error:
        database.rollback()
        if database.scalar(select(User.id).where(User.email == email)) is not None:
            raise ApiError(409, "EMAIL_TAKEN", "Email đã được đăng ký.") from error
        raise
    email_msg = build_verification_email(settings, user, raw_token)
    request.app.state.email_sender.send(email_msg)
    return UserView.from_user(user)


@router.post("/api/auth/email/resend", status_code=202)
def resend_verification_email(body: EmailActionRequest, request: Request, database: Database) -> AcceptedActionView:
    settings: Settings = request.app.state.settings
    normalized_email = body.email.strip().lower()
    _enforce_action_rate_limit(database, request, settings, PURPOSE_EMAIL_VERIFY, normalized_email)

    user = database.scalar(select(User).where(User.email == normalized_email).with_for_update())
    raw_token: str | None = None
    if user is not None and user.is_active and user.email_verified_at is None:
        _, raw_token = issue_action_token(
            database,
            user=user,
            purpose=PURPOSE_EMAIL_VERIFY,
            ttl=timedelta(hours=settings.email_verify_ttl_hours),
        )
    database.commit()

    if user is not None and raw_token is not None:
        request.app.state.email_sender.send(build_verification_email(settings, user, raw_token))
    return AcceptedActionView(
        message="Nếu tài khoản cần xác minh, liên kết mới đã được gửi đến địa chỉ email của bạn.",
    )


@router.post("/api/auth/email/verify", status_code=204)
def verify_email(body: EmailVerifyBody, request: Request, database: Database) -> Response:
    consumed = consume_action_token(database, raw_token=body.token, purpose=PURPOSE_EMAIL_VERIFY)
    if consumed is None:
        raise ApiError(400, "INVALID_ACTION_TOKEN", "Liên kết xác minh không hợp lệ hoặc đã hết hạn.")
    _, user = consumed
    now = utc_now()
    user.email_verified_at = now
    user.email_verification_required = False
    record_audit(
        database,
        actor_id=user.id,
        actor_role=user.role,
        action="EMAIL_VERIFIED",
        resource_type="USER",
        resource_id=user.id,
        correlation_id=request.state.correlation_id,
    )
    database.commit()
    return Response(status_code=204)


@router.post("/api/auth/password/forgot", status_code=202)
def forgot_password(body: EmailActionRequest, request: Request, database: Database) -> AcceptedActionView:
    settings: Settings = request.app.state.settings
    normalized_email = body.email.strip().lower()
    _enforce_action_rate_limit(database, request, settings, PURPOSE_PASSWORD_RESET, normalized_email)

    user = database.scalar(select(User).where(User.email == normalized_email).with_for_update())
    raw_token: str | None = None
    if user is not None and user.is_active:
        _, raw_token = issue_action_token(
            database,
            user=user,
            purpose=PURPOSE_PASSWORD_RESET,
            ttl=timedelta(minutes=settings.password_reset_ttl_minutes),
        )
    database.commit()

    if user is not None and raw_token is not None:
        request.app.state.email_sender.send(build_password_reset_email(settings, user, raw_token))
    return AcceptedActionView(
        message="Nếu tài khoản tồn tại, hướng dẫn đặt lại mật khẩu đã được gửi đến địa chỉ email của bạn.",
    )


@router.post("/api/auth/password/reset", status_code=204)
def reset_password_with_token(
    body: PasswordResetBody,
    request: Request,
    response: Response,
    database: Database,
) -> Response:
    settings: Settings = request.app.state.settings
    consumed = consume_action_token(database, raw_token=body.token, purpose=PURPOSE_PASSWORD_RESET)
    if consumed is None:
        raise ApiError(400, "INVALID_ACTION_TOKEN", "Liên kết đặt lại mật khẩu không hợp lệ hoặc đã hết hạn.")
    token_row, user = consumed
    now = utc_now()
    user.password_hash = password_hasher.hash(body.new_password)
    user.must_change_password = False
    user.token_version += 1
    if user.email_verified_at is None and token_row.target_email == user.email:
        user.email_verified_at = now
        user.email_verification_required = False
    revoke_user_sessions(database, user.id, reason="PASSWORD_RESET")
    record_audit(
        database,
        actor_id=user.id,
        actor_role=user.role,
        action="PASSWORD_RESET_SELF",
        resource_type="USER",
        resource_id=user.id,
        correlation_id=request.state.correlation_id,
        after_state={"token_version": user.token_version},
    )
    database.commit()
    clear_refresh_cookie(response, request, settings)
    response.status_code = 204
    return response


@router.post("/api/auth/login")
def login(body: LoginBody, request: Request, response: Response, database: Database) -> LoginView:
    settings: Settings = request.app.state.settings
    normalized_email = body.email.lower()
    ip = trusted_client_ip(request, settings)
    keys = _rate_limit_keys(ip, normalized_email)
    _check_login_rate_limit(database, keys)

    user = database.scalar(select(User).where(User.email == normalized_email))
    stored_hash = user.password_hash if user is not None else dummy_password_hash
    if not password_matches(body.password, stored_hash) or user is None or not user.is_active:
        _record_login_failure(database, request, settings, keys)
        raise ApiError(401, "INVALID_CREDENTIALS", "Email hoặc mật khẩu không hợp lệ.")

    # Clear the account+IP failure bucket on legitimate password match.
    database.execute(delete(LoginRateLimit).where(LoginRateLimit.bucket_key == keys[0]))

    if user.email_verification_required and user.email_verified_at is None:
        database.commit()
        raise ApiError(403, "EMAIL_NOT_VERIFIED", "Vui lòng xác minh địa chỉ email trước khi đăng nhập.")

    if user.must_change_password:
        database.commit()
        principal = Principal(user.id, user.role, user.token_version, password_change_only=True)
        return LoginView(
            access_token=issue_token(request.app.state.keys, principal, settings=settings),
            expires_in=int(principal.ttl_for(settings).total_seconds()),
            user=UserView.from_user(user, linked_providers=_linked_providers(database, user.id)),
        )

    view, raw_refresh, session_row = create_session_tokens(
        database,
        user=user,
        keys=request.app.state.keys,
        settings=settings,
        user_agent=request.headers.get("User-Agent"),
        ip_address=ip,
    )
    providers = _linked_providers(database, user.id)
    database.commit()
    set_refresh_cookie(response, request, settings, raw_refresh, as_utc(session_row.expires_at))
    return LoginView(
        access_token=view.access_token,
        expires_in=view.expires_in,
        user=UserView.from_user(user, linked_providers=providers),
        session_id=session_row.id,
    )


@router.post("/api/auth/change-password", status_code=204)
def change_password(
    body: ChangePasswordBody,
    request: Request,
    response: Response,
    principal: PasswordPrincipal,
    database: Database,
) -> Response:
    settings: Settings = request.app.state.settings
    user = account_by_id(database, principal.user_id, lock=True)
    if not principal.matches_account(user):
        raise invalid_token()
    if not password_matches(body.old_password, user.password_hash):
        raise ApiError(400, "INVALID_CURRENT_PASSWORD", "Mật khẩu hiện tại không đúng.")
    user.password_hash = password_hasher.hash(body.new_password)
    user.token_version += 1
    user.must_change_password = False
    revoke_user_sessions(database, user.id, reason="PASSWORD_CHANGED")
    database.commit()
    clear_refresh_cookie(response, request, settings)
    response.status_code = 204
    return response


@router.get("/api/profile/me")
def get_profile(principal: SignedIn, database: Database) -> UserView:
    user = account_by_id(database, principal.user_id)
    return UserView.from_user(user, linked_providers=_linked_providers(database, user.id))


@router.patch("/api/profile/me")
def patch_profile(body: ProfilePatch, principal: SignedIn, database: Database) -> UserView:
    user = account_by_id(database, principal.user_id, lock=True)
    if not principal.matches_account(user):
        raise invalid_token()
    patch_account(database, user, body)
    return UserView.from_user(user, linked_providers=_linked_providers(database, user.id))


def patch_account(
    database: Session,
    user: User,
    body: ProfilePatch,
    *,
    audit_actor: Principal | None = None,
    correlation_id: str | None = None,
) -> None:
    changes = body.model_dump(exclude_unset=True)
    before = {
        "display_name": user.display_name,
        "phone": user.phone,
        "date_of_birth": user.date_of_birth.isoformat() if user.date_of_birth else None,
        "is_active": user.is_active,
        "token_version": user.token_version,
    }
    status_changed = "is_active" in changes and changes["is_active"] != user.is_active
    if status_changed:
        user.token_version += 1
        revoke_user_sessions(database, user.id, reason="ACCOUNT_STATUS_CHANGED")
    for field, value in changes.items():
        setattr(user, field, value)
    if audit_actor is not None and correlation_id is not None:
        if status_changed:
            action = f"{user.role}_UNLOCKED" if user.is_active else f"{user.role}_LOCKED"
        else:
            action = f"{user.role}_UPDATED"
        record_audit(
            database,
            actor_id=audit_actor.user_id,
            actor_role=audit_actor.role,
            action=action,
            resource_type="USER",
            resource_id=user.id,
            correlation_id=correlation_id,
            before_state=before,
            after_state={
                "display_name": user.display_name,
                "phone": user.phone,
                "date_of_birth": user.date_of_birth.isoformat() if user.date_of_birth else None,
                "is_active": user.is_active,
                "token_version": user.token_version,
            },
        )
    database.commit()


def reset_account_password(
    database: Session,
    user: User,
    body: AdminResetPasswordBody,
    actor: Principal,
    correlation_id: str,
) -> User:
    before = {
        "token_version": user.token_version,
        "must_change_password": user.must_change_password,
    }
    user.password_hash = password_hasher.hash(body.temporary_password)
    user.token_version += 1
    user.must_change_password = True
    revoke_user_sessions(database, user.id, reason="ADMIN_PASSWORD_RESET")
    record_audit(
        database,
        actor_id=actor.user_id,
        actor_role=actor.role,
        action="PASSWORD_RESET",
        resource_type="USER",
        resource_id=user.id,
        correlation_id=correlation_id,
        reason=body.reason,
        before_state=before,
        after_state={
            "token_version": user.token_version,
            "must_change_password": user.must_change_password,
        },
    )
    database.commit()
    return user


def account_page(database: Session, role: Role, q: str | None, limit: int, offset: int) -> Page[UserView]:
    statement = select(User).options(defer(User.password_hash)).where(User.role == role).order_by(User.created_at.desc(), User.id)
    if q and (term := q.strip()):
        try:
            phone = normalize_phone(term)
        except ValueError:
            phone = term
        statement = statement.where(or_(
            User.display_name.icontains(term, autoescape=True), User.email.icontains(term, autoescape=True),
            User.member_code.icontains(term, autoescape=True), User.phone.icontains(phone, autoescape=True),
        ))
    users, total = paginate(database, statement, limit, offset)
    return Page(items=[UserView.from_user(user, own_profile=False) for user in users], limit=limit, offset=offset, total=total)


@router.get("/api/members")
def list_members(
    principal: SignedIn,
    database: Database,
    q: Annotated[str | None, Query(max_length=254)] = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[UserView]:
    require_role(principal, "ADMIN", "STAFF")
    return account_page(database, "MEMBER", q, limit, offset)


@router.post("/api/members", status_code=201)
def create_member(body: CounterAccountBody, principal: SignedIn, database: Database) -> UserView:
    require_role(principal, "ADMIN", "STAFF")
    return UserView.from_user(
        create_account(database, body, "MEMBER", temporary_password=True, require_email_verification=False),
        own_profile=False,
    )


@router.get("/api/members/stats")
def member_stats(principal: SignedIn, database: Database) -> MemberStatsView:
    require_role(principal, "ADMIN")
    now = utc_now()
    horizon_days = 7
    cutoff = now + timedelta(days=horizon_days)
    current = and_(Subscription.starts_at <= now, Subscription.ends_at > now)
    distinct_members = func.count(Subscription.member_id.distinct())
    active, scheduled, expiring = database.execute(
        select(
            distinct_members.filter(current),
            distinct_members.filter(Subscription.starts_at > now),
            distinct_members.filter(current, Subscription.ends_at <= cutoff),
        )
        .join(User, User.id == Subscription.member_id)
        .where(User.role == "MEMBER", User.is_active.is_(True), Subscription.payment_status == "PAID")
    ).one()
    total = database.scalar(select(func.count()).select_from(User).where(User.role == "MEMBER"))
    return MemberStatsView(
        total_members=total or 0, active_members=active, scheduled_members=scheduled,
        expiring_members=expiring, expiring_within_days=horizon_days,
    )


@router.get("/api/members/{member_id}")
def get_member(member_id: UUID, principal: SignedIn, database: Database) -> UserView:
    require_role(principal, "ADMIN", "STAFF")
    return UserView.from_user(member_by_id(database, member_id), own_profile=False)


@router.patch("/api/members/{member_id}")
def patch_member(
    member_id: UUID,
    body: MemberPatch,
    request: Request,
    principal: SignedIn,
    database: Database,
) -> UserView:
    require_role(principal, "ADMIN")
    member = account_by_role(database, member_id, "MEMBER", lock=True)
    patch_account(database, member, body, audit_actor=principal, correlation_id=request.state.correlation_id)
    return UserView.from_user(member, own_profile=False)


@router.post("/api/members/{member_id}/reset-password")
def reset_member_password(
    member_id: UUID,
    body: AdminResetPasswordBody,
    request: Request,
    principal: SignedIn,
    database: Database,
) -> UserView:
    require_role(principal, "ADMIN")
    member = account_by_role(database, member_id, "MEMBER", lock=True)
    reset_account_password(database, member, body, principal, request.state.correlation_id)
    return UserView.from_user(member, own_profile=False)
