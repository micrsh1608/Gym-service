"""Google Identity Services (GIS) ID token verification, nonce challenge, and account linking."""

from dataclasses import dataclass
from datetime import timedelta
import hashlib
import hmac
import re
import secrets
from time import monotonic
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
import httpx
import jwt
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .audit import record_audit
from .auth import (
    Principal,
    SignedIn,
    enforce_same_origin,
    invalid_token,
    is_https_request,
    issue_token,
    password_matches,
)
from .auth_email import PURPOSE_EMAIL_VERIFY, build_verification_email, issue_action_token
from .auth_sessions import create_session_tokens, set_refresh_cookie
from .config import Settings
from .database import Database
from .errors import ApiError
from .models import AuthIdentity, GoogleAuthChallenge, User, as_utc, utc_now
from .policies import record_policy_consent
from .schemas import (
    GoogleChallengeView,
    GoogleCredentialBody,
    GoogleLinkBody,
    LoginView,
    UserView,
)


GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
GOOGLE_CHALLENGE_COOKIE = "gymflow_google_challenge"
GOOGLE_CHALLENGE_PATH = "/api/auth/google"

router = APIRouter()


@dataclass(frozen=True)
class VerifiedGoogleClaims:
    subject: str
    email: str
    email_verified: bool
    display_name: str
    hosted_domain: str | None
    nonce: str


class GoogleIdTokenVerifier:
    """Verify Google GIS RS256 ID tokens against Google's JWKS endpoint with caching."""

    def __init__(self, *, jwks_url: str = GOOGLE_JWKS_URL, timeout: float = 5.0) -> None:
        self.jwks_url = jwks_url
        self.timeout = timeout
        self._keys_by_kid: dict[str, Any] = {}
        self._expires_at: float = 0.0

    def _fetch_jwks(self, *, force: bool = False) -> dict[str, Any]:
        now = monotonic()
        if not force and self._keys_by_kid and now < self._expires_at:
            return self._keys_by_kid
        try:
            response = httpx.get(self.jwks_url, timeout=self.timeout)
            response.raise_for_status()
            payload = response.json()
            keys: dict[str, Any] = {}
            for jwk in payload.get("keys", []):
                kid = jwk.get("kid")
                if kid and jwk.get("kty") == "RSA":
                    keys[kid] = RSAAlgorithm.from_jwk(jwk)
            if not keys:
                raise ValueError("No RSA keys in Google JWKS")
            max_age = 300
            cache_control = response.headers.get("Cache-Control", "")
            match = re.search(r"max-age=(\d+)", cache_control)
            if match:
                max_age = max(60, min(int(match.group(1)), 3600))
            self._keys_by_kid = keys
            self._expires_at = now + max_age
            return keys
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise ApiError(503, "GOOGLE_AUTH_UNAVAILABLE", "Không thể xác minh chứng thực Google lúc này.") from exc

    def verify(self, credential: str, client_id: str) -> VerifiedGoogleClaims:
        try:
            header = jwt.get_unverified_header(credential)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or not kid:
                raise ValueError("Expected RS256 Google ID token with kid")
        except (jwt.PyJWTError, ValueError) as exc:
            raise ApiError(401, "INVALID_GOOGLE_TOKEN", "Mã xác thực Google không hợp lệ.") from exc

        keys = self._fetch_jwks(force=False)
        public_key = keys.get(kid)
        if public_key is None:
            keys = self._fetch_jwks(force=True)
            public_key = keys.get(kid)
        if public_key is None:
            raise ApiError(401, "INVALID_GOOGLE_TOKEN", "Không tìm thấy khóa ký Google phù hợp.")

        try:
            claims = jwt.decode(
                credential,
                public_key,
                algorithms=["RS256"],
                audience=client_id,
                options={"require": ["iss", "aud", "sub", "exp", "iat", "email", "nonce"], "strict_aud": True},
            )
            if claims.get("iss") not in GOOGLE_ISSUERS:
                raise ValueError("Invalid Google issuer")
            subject = str(claims["sub"]).strip()
            email = str(claims["email"]).strip().lower()
            nonce = str(claims["nonce"]).strip()
            if not subject or not email or not nonce or "@" not in email:
                raise ValueError("Missing required Google identity claims")
            raw_verified = claims.get("email_verified")
            email_verified = raw_verified is True or raw_verified == "true"
            raw_hd = claims.get("hd")
            hosted_domain = str(raw_hd).strip().lower() if isinstance(raw_hd, str) and raw_hd.strip() else None
            raw_name = claims.get("name") or email.split("@", 1)[0]
            display_name = str(raw_name).strip()[:120] or "Hội viên GymFlow"
            return VerifiedGoogleClaims(
                subject=subject,
                email=email,
                email_verified=email_verified,
                display_name=display_name,
                hosted_domain=hosted_domain,
                nonce=nonce,
            )
        except (jwt.PyJWTError, ValueError, TypeError, KeyError) as exc:
            raise ApiError(401, "INVALID_GOOGLE_TOKEN", "Mã xác thực Google không hợp lệ hoặc đã hết hạn.") from exc


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def is_authoritative_google_email(claims: VerifiedGoogleClaims) -> bool:
    if not claims.email_verified:
        return False
    domain = claims.email.rsplit("@", 1)[-1].lower()
    if domain in {"gmail.com", "googlemail.com"}:
        return True
    if claims.hosted_domain and domain == claims.hosted_domain.lower():
        return True
    return False


def _clear_challenge_cookie(response: Response, request: Request, settings: Settings) -> None:
    response.delete_cookie(
        key=GOOGLE_CHALLENGE_COOKIE,
        path=GOOGLE_CHALLENGE_PATH,
        httponly=True,
        secure=is_https_request(request, settings),
        samesite="lax",
    )


def _consume_google_challenge_and_verify(
    database: Session,
    request: Request,
    settings: Settings,
    credential: str,
) -> VerifiedGoogleClaims:
    if not settings.google_client_id:
        raise ApiError(503, "GOOGLE_AUTH_UNAVAILABLE", "Đăng nhập Google chưa được cấu hình.")

    cookie_secret = request.cookies.get(GOOGLE_CHALLENGE_COOKIE)
    if not cookie_secret:
        raise ApiError(401, "GOOGLE_CHALLENGE_INVALID", "Phiên thử thách Google đã hết hạn. Vui lòng thử lại.")

    verifier: GoogleIdTokenVerifier = request.app.state.google_verifier
    claims = verifier.verify(credential, settings.google_client_id)

    now = utc_now()
    challenge = database.scalar(
        select(GoogleAuthChallenge)
        .where(GoogleAuthChallenge.cookie_hash == _digest(cookie_secret))
        .with_for_update()
    )
    if (
        challenge is None
        or challenge.used_at is not None
        or as_utc(challenge.expires_at) <= now
        or not hmac.compare_digest(challenge.nonce_hash, _digest(claims.nonce))
    ):
        raise ApiError(401, "GOOGLE_CHALLENGE_INVALID", "Nonce xác thực Google không hợp lệ hoặc đã được sử dụng.")

    challenge.used_at = now
    database.flush()
    return claims


@router.post("/api/auth/google/challenge")
def create_google_challenge(request: Request, response: Response, database: Database) -> GoogleChallengeView:
    settings: Settings = request.app.state.settings
    enforce_same_origin(request, settings, require_origin=True)
    if not settings.google_client_id:
        raise ApiError(503, "GOOGLE_AUTH_UNAVAILABLE", "Đăng nhập Google chưa được cấu hình.")

    now = utc_now()
    ttl = settings.google_challenge_ttl_seconds
    nonce = secrets.token_urlsafe(32)
    cookie_secret = secrets.token_urlsafe(32)
    database.add(
        GoogleAuthChallenge(
            nonce_hash=_digest(nonce),
            cookie_hash=_digest(cookie_secret),
            created_at=now,
            expires_at=now + timedelta(seconds=ttl),
        )
    )
    database.commit()

    response.set_cookie(
        key=GOOGLE_CHALLENGE_COOKIE,
        value=cookie_secret,
        max_age=ttl,
        path=GOOGLE_CHALLENGE_PATH,
        httponly=True,
        secure=is_https_request(request, settings),
        samesite="lax",
    )
    return GoogleChallengeView(nonce=nonce, client_id=settings.google_client_id, expires_in=ttl)


@router.post("/api/auth/google")
def google_sign_in(body: GoogleCredentialBody, request: Request, response: Response, database: Database):
    from .accounts import trusted_client_ip

    settings: Settings = request.app.state.settings
    enforce_same_origin(request, settings, require_origin=True)
    claims = _consume_google_challenge_and_verify(database, request, settings, body.credential)
    now = utc_now()
    ip = trusted_client_ip(request, settings)
    user_agent = request.headers.get("User-Agent")

    identity = database.scalar(
        select(AuthIdentity).where(
            AuthIdentity.provider == "google",
            AuthIdentity.subject == claims.subject,
        )
    )
    if identity is not None:
        user = database.get(User, identity.user_id, with_for_update=True, populate_existing=True)
        if user is None or not user.is_active:
            database.commit()
            _clear_challenge_cookie(response, request, settings)
            raise ApiError(403, "MEMBER_INACTIVE", "Tài khoản đang bị khóa hoặc không còn hoạt động.")
        if user.email_verification_required and user.email_verified_at is None:
            database.commit()
            _clear_challenge_cookie(response, request, settings)
            raise ApiError(403, "EMAIL_NOT_VERIFIED", "Vui lòng xác minh địa chỉ email trước khi đăng nhập.")
        if user.must_change_password:
            principal = Principal(user.id, user.role, user.token_version, password_change_only=True)
            database.commit()
            _clear_challenge_cookie(response, request, settings)
            return LoginView(
                access_token=issue_token(request.app.state.keys, principal, settings=settings),
                expires_in=int(principal.ttl_for(settings).total_seconds()),
                user=UserView.from_user(user),
            )
        view, raw_refresh, session_row = create_session_tokens(
            database,
            user=user,
            keys=request.app.state.keys,
            settings=settings,
            user_agent=user_agent,
            ip_address=ip,
        )
        database.commit()
        _clear_challenge_cookie(response, request, settings)
        set_refresh_cookie(response, request, settings, raw_refresh, as_utc(session_row.expires_at))
        return view

    # Not yet linked by (provider, subject): check if email already exists (NEVER auto-link!)
    existing_user = database.scalar(select(User).where(User.email == claims.email))
    if existing_user is not None:
        database.commit()
        _clear_challenge_cookie(response, request, settings)
        raise ApiError(
            409,
            "GOOGLE_ACCOUNT_LINK_REQUIRED",
            "Email này đã tồn tại trên GymFlow. Vui lòng đăng nhập bằng mật khẩu rồi liên kết Google trong mục Hồ sơ.",
        )

    # Create a brand new MEMBER account (password_hash=None; never infer Staff/Admin role).
    authoritative = is_authoritative_google_email(claims)
    user = User(
        email=claims.email,
        password_hash=None,
        display_name=claims.display_name,
        role="MEMBER",
        is_active=True,
        email_verified_at=now if authoritative else None,
        email_verification_required=not authoritative,
    )
    database.add(user)
    try:
        database.flush()
        if body.accepted_policy_version:
            record_policy_consent(
                database,
                member_id=user.id,
                policy_version=body.accepted_policy_version,
                source="GOOGLE_REGISTER",
                correlation_id=request.state.correlation_id,
            )
        database.add(
            AuthIdentity(
                user_id=user.id,
                provider="google",
                subject=claims.subject,
                email=claims.email,
                hosted_domain=claims.hosted_domain,
                created_at=now,
            )
        )
        if authoritative:
            view, raw_refresh, session_row = create_session_tokens(
                database,
                user=user,
                keys=request.app.state.keys,
                settings=settings,
                user_agent=user_agent,
                ip_address=ip,
            )
            record_audit(
                database,
                actor_id=user.id,
                actor_role="MEMBER",
                action="GOOGLE_ACCOUNT_CREATED",
                resource_type="USER",
                resource_id=user.id,
                correlation_id=request.state.correlation_id,
                after_state={"email_verified": True, "hosted_domain": claims.hosted_domain},
            )
            database.commit()
            _clear_challenge_cookie(response, request, settings)
            set_refresh_cookie(response, request, settings, raw_refresh, as_utc(session_row.expires_at))
            return view

        # Third-party email without authoritative Google proof: require GymFlow email verification!
        _, raw_verify_token = issue_action_token(
            database,
            user=user,
            purpose=PURPOSE_EMAIL_VERIFY,
            ttl=timedelta(hours=settings.email_verify_ttl_hours),
        )
        record_audit(
            database,
            actor_id=user.id,
            actor_role="MEMBER",
            action="GOOGLE_ACCOUNT_PENDING_VERIFICATION",
            resource_type="USER",
            resource_id=user.id,
            correlation_id=request.state.correlation_id,
            after_state={"email_verified": False},
        )
        database.commit()
    except IntegrityError as exc:
        database.rollback()
        raise ApiError(409, "GOOGLE_ACCOUNT_LINK_REQUIRED", "Tài khoản hoặc định danh Google đã tồn tại.") from exc

    email_msg = build_verification_email(settings, user, raw_verify_token)
    request.app.state.email_sender.send(email_msg)
    pending_response = JSONResponse(
        status_code=202,
        content={
            "status": "EMAIL_VERIFICATION_REQUIRED",
            "email": user.email,
            "message": "Tài khoản đã được tạo nhưng cần xác minh email GymFlow trước khi đăng nhập.",
        },
    )
    _clear_challenge_cookie(pending_response, request, settings)
    return pending_response


@router.post("/api/auth/google/link")
def link_google_account(
    body: GoogleLinkBody,
    request: Request,
    response: Response,
    principal: SignedIn,
    database: Database,
) -> UserView:
    settings: Settings = request.app.state.settings
    enforce_same_origin(request, settings, require_origin=True)
    user = database.get(User, principal.user_id, with_for_update=True, populate_existing=True)
    if user is None or not principal.matches_account(user):
        raise invalid_token()

    # Require deliberate re-authentication with the account password before linking.
    if not password_matches(body.password, user.password_hash):
        raise ApiError(401, "INVALID_CREDENTIALS", "Mật khẩu xác nhận không đúng.")

    claims = _consume_google_challenge_and_verify(database, request, settings, body.credential)
    if claims.email != user.email:
        database.commit()
        _clear_challenge_cookie(response, request, settings)
        raise ApiError(409, "GOOGLE_EMAIL_MISMATCH", "Email Google phải trùng với email tài khoản GymFlow hiện tại.")
    if not claims.email_verified:
        database.commit()
        _clear_challenge_cookie(response, request, settings)
        raise ApiError(409, "GOOGLE_EMAIL_UNVERIFIED", "Email trên tài khoản Google chưa được xác minh.")

    existing_subject = database.scalar(
        select(AuthIdentity).where(AuthIdentity.provider == "google", AuthIdentity.subject == claims.subject)
    )
    if existing_subject is not None:
        database.commit()
        _clear_challenge_cookie(response, request, settings)
        raise ApiError(409, "GOOGLE_IDENTITY_IN_USE", "Tài khoản Google này đã được liên kết trước đó.")

    existing_user_link = database.scalar(
        select(AuthIdentity).where(AuthIdentity.user_id == user.id, AuthIdentity.provider == "google")
    )
    if existing_user_link is not None:
        database.commit()
        _clear_challenge_cookie(response, request, settings)
        raise ApiError(409, "GOOGLE_ALREADY_LINKED", "Tài khoản của bạn đã liên kết Google.")

    now = utc_now()
    database.add(
        AuthIdentity(
            user_id=user.id,
            provider="google",
            subject=claims.subject,
            email=claims.email,
            hosted_domain=claims.hosted_domain,
            created_at=now,
        )
    )
    if is_authoritative_google_email(claims) and user.email_verified_at is None:
        user.email_verified_at = now
        user.email_verification_required = False
    record_audit(
        database,
        actor_id=user.id,
        actor_role=user.role,
        action="GOOGLE_ACCOUNT_LINKED",
        resource_type="USER",
        resource_id=user.id,
        correlation_id=request.state.correlation_id,
        after_state={"provider": "google", "hosted_domain": claims.hosted_domain},
    )
    database.commit()
    _clear_challenge_cookie(response, request, settings)
    return UserView.from_user(user, linked_providers=["google"])
