from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key, load_pem_public_key
from fastapi import Depends, Header, Request
from sqlalchemy import select

from .config import Settings
from .errors import ApiError
from .models import AuthSession, User, as_utc, utc_now


Role = Literal["ADMIN", "STAFF", "MEMBER"]
ROLES = ("ADMIN", "STAFF", "MEMBER")
JWT_ISSUER = "gymflow-membership"
JWT_AUDIENCE = "gymflow-api"
JWT_TTL = timedelta(minutes=15)
PASSWORD_CHANGE_AUDIENCE = "gymflow-password-change"
PASSWORD_CHANGE_TTL = timedelta(minutes=10)
PASS_QR_AUDIENCE = "gymflow-kiosk-qr"
password_hasher = PasswordHasher()
dummy_password_hash = password_hasher.hash("GymFlow unknown account sentinel")


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    role: Role
    token_version: int
    password_change_only: bool = False
    session_id: UUID | None = None

    def ttl_for(self, settings: Settings | None = None) -> timedelta:
        if self.password_change_only:
            return PASSWORD_CHANGE_TTL
        if settings is not None:
            return timedelta(seconds=settings.access_token_ttl_seconds)
        return JWT_TTL

    @property
    def ttl(self) -> timedelta:
        return self.ttl_for()

    def matches_account(self, account) -> bool:
        return bool(
            account is not None
            and account.is_active
            and account.role == self.role
            and account.token_version == self.token_version
            and account.must_change_password == self.password_change_only
        )


@dataclass(frozen=True)
class TokenKeys:
    private: RSAPrivateKey
    public: RSAPublicKey

    @classmethod
    def load(cls, settings: Settings) -> "TokenKeys":
        private = load_pem_private_key(settings.jwt_private_key_file.read_bytes(), password=None)
        public = load_pem_public_key(settings.jwt_public_key_file.read_bytes())
        if not isinstance(private, RSAPrivateKey) or not isinstance(public, RSAPublicKey):
            raise ValueError("GymFlow requires RSA keys for JWT")
        if private.key_size < 2048 or private.public_key().public_numbers() != public.public_numbers():
            raise ValueError("JWT keys must be a matching RSA key pair of at least 2048 bits")
        return cls(private=private, public=public)


def issue_token(keys: TokenKeys, principal: Principal, *, settings: Settings | None = None) -> str:
    now = utc_now()
    claims: dict[str, object] = {
        "iss": JWT_ISSUER,
        "aud": PASSWORD_CHANGE_AUDIENCE if principal.password_change_only else JWT_AUDIENCE,
        "sub": str(principal.user_id),
        "role": principal.role,
        "token_version": principal.token_version,
        "iat": now,
        "exp": now + principal.ttl_for(settings),
    }
    if principal.session_id is not None and not principal.password_change_only:
        claims["sid"] = str(principal.session_id)
    return jwt.encode(claims, keys.private, algorithm="RS256")


def invalid_token() -> ApiError:
    return ApiError(401, "INVALID_TOKEN", "Phiên đăng nhập không hợp lệ hoặc đã hết hạn.")


def is_https_request(request: Request, settings: Settings) -> bool:
    forwarded = request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
    if forwarded == "https":
        return True
    if request.url.scheme == "https":
        return True
    return settings.app_web_base_url.lower().startswith("https://")


def _normalize_origin(raw: str) -> str | None:
    parsed = urlsplit(raw.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def allowed_origins(request: Request, settings: Settings) -> set[str]:
    origins: set[str] = set()
    configured = _normalize_origin(settings.app_web_base_url)
    if configured:
        origins.add(configured)
    host = request.headers.get("Host") or request.url.netloc
    if host:
        scheme = "https" if is_https_request(request, settings) else request.url.scheme or "http"
        req_origin = _normalize_origin(f"{scheme}://{host}")
        if req_origin:
            origins.add(req_origin)
        if request.url.scheme in {"http", "https"}:
            direct = _normalize_origin(f"{request.url.scheme}://{host}")
            if direct:
                origins.add(direct)
    return origins


def enforce_same_origin(request: Request, settings: Settings, *, require_origin: bool = False) -> None:
    sec_fetch_site = request.headers.get("Sec-Fetch-Site", "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
        raise ApiError(403, "CSRF_ORIGIN_MISMATCH", "Yêu cầu không hợp lệ từ nguồn khác.")

    origin_header = request.headers.get("Origin")
    referer_header = request.headers.get("Referer")
    allowed = allowed_origins(request, settings)

    if origin_header is not None:
        normalized = _normalize_origin(origin_header)
        if not normalized or normalized not in allowed:
            raise ApiError(403, "CSRF_ORIGIN_MISMATCH", "Nguồn gốc yêu cầu không được phép.")
        return

    if referer_header is not None:
        normalized = _normalize_origin(referer_header)
        if not normalized or normalized not in allowed:
            raise ApiError(403, "CSRF_ORIGIN_MISMATCH", "Nguồn gốc yêu cầu không được phép.")
        return

    if require_origin:
        raise ApiError(403, "CSRF_ORIGIN_MISMATCH", "Thiếu thông tin Origin hợp lệ cho thao tác dùng cookie.")


def verify_principal(request: Request, authorization: str | None, *, allow_password_change: bool) -> Principal:
    if not authorization:
        raise ApiError(401, "AUTH_REQUIRED", "Cần đăng nhập để tiếp tục.")
    scheme, _, token = authorization.partition(" ")
    audiences = (JWT_AUDIENCE, PASSWORD_CHANGE_AUDIENCE) if allow_password_change else (JWT_AUDIENCE,)
    try:
        if scheme.lower() != "bearer" or not token:
            raise ValueError("Expected a Bearer token")
        claims = jwt.decode(
            token,
            request.app.state.keys.public,
            algorithms=["RS256"],
            issuer=JWT_ISSUER,
            audience=audiences,
            options={"require": ["iss", "aud", "sub", "role", "exp"]},
        )
        version = claims.get("token_version", 1)
        if claims["role"] not in ROLES or claims["aud"] not in audiences or type(version) is not int or version < 1:
            raise ValueError("Invalid account claims")
        raw_sid = claims.get("sid")
        session_id = UUID(raw_sid) if raw_sid is not None else None
        principal = Principal(
            UUID(claims["sub"]),
            claims["role"],
            version,
            claims["aud"] == PASSWORD_CHANGE_AUDIENCE,
            session_id=session_id,
        )
    except (jwt.PyJWTError, ValueError, TypeError) as error:
        raise invalid_token() from error

    # Close the auth read before a protected route starts its own transaction.
    now = utc_now()
    with request.app.state.sessions() as database:
        state = database.execute(select(
            User.is_active, User.role, User.token_version, User.must_change_password,
        ).where(User.id == principal.user_id)).one_or_none()
        if not principal.matches_account(state):
            raise invalid_token()
        if principal.session_id is not None:
            session_row = database.execute(
                select(AuthSession.revoked_at, AuthSession.expires_at).where(
                    AuthSession.id == principal.session_id,
                    AuthSession.user_id == principal.user_id,
                )
            ).one_or_none()
            if (
                session_row is None
                or session_row.revoked_at is not None
                or as_utc(session_row.expires_at) <= now
            ):
                raise invalid_token()
    return principal


def read_principal(request: Request, authorization: str | None = Header(default=None)) -> Principal:
    return verify_principal(request, authorization, allow_password_change=False)


def read_password_principal(request: Request, authorization: str | None = Header(default=None)) -> Principal:
    return verify_principal(request, authorization, allow_password_change=True)


def require_role(principal: Principal, *roles: Role) -> None:
    if principal.role not in roles:
        raise ApiError(403, "FORBIDDEN", "Tài khoản không có quyền thực hiện thao tác này.")


SignedIn = Annotated[Principal, Depends(read_principal)]
PasswordPrincipal = Annotated[Principal, Depends(read_password_principal)]


def password_matches(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        try:
            password_hasher.verify(dummy_password_hash, password)
        except (VerificationError, InvalidHashError):
            pass
        return False
    try:
        return password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False
