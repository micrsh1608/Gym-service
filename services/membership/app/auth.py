from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.hazmat.primitives.serialization import load_pem_private_key, load_pem_public_key
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey
from fastapi import Depends, Header, Request

from .config import Settings
from .errors import ApiError
from .models import utc_now


Role = Literal["ADMIN", "STAFF", "MEMBER"]
ROLES = ("ADMIN", "STAFF", "MEMBER")
JWT_ISSUER = "gymflow-membership"
JWT_AUDIENCE = "gymflow-api"
JWT_TTL = timedelta(minutes=30)
password_hasher = PasswordHasher()
dummy_password_hash = password_hasher.hash("GymFlow unknown account sentinel")


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    role: Role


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


def issue_token(keys: TokenKeys, principal: Principal) -> str:
    now = utc_now()
    return jwt.encode(
        {
            "iss": JWT_ISSUER,
            "aud": JWT_AUDIENCE,
            "sub": str(principal.user_id),
            "role": principal.role,
            "iat": now,
            "exp": now + JWT_TTL,
        },
        keys.private,
        algorithm="RS256",
    )


def read_principal(
    request: Request,
    authorization: str | None = Header(default=None),
) -> Principal:
    if not authorization:
        raise ApiError(401, "AUTH_REQUIRED", "Cần đăng nhập để tiếp tục.")
    scheme, _, token = authorization.partition(" ")
    try:
        if scheme.lower() != "bearer" or not token:
            raise ValueError("Expected a Bearer token")
        claims = jwt.decode(
            token,
            request.app.state.keys.public,
            algorithms=["RS256"],
            issuer=JWT_ISSUER,
            audience=JWT_AUDIENCE,
            options={"require": ["iss", "aud", "sub", "role", "exp"]},
        )
        if claims["role"] not in ROLES:
            raise ValueError("Unknown role")
        return Principal(UUID(claims["sub"]), claims["role"])
    except (jwt.PyJWTError, ValueError, TypeError) as error:
        raise ApiError(401, "INVALID_TOKEN", "Phiên đăng nhập không hợp lệ hoặc đã hết hạn.") from error


def require_role(principal: Principal, *roles: Role) -> None:
    if principal.role not in roles:
        raise ApiError(403, "FORBIDDEN", "Tài khoản không có quyền thực hiện thao tác này.")


SignedIn = Annotated[Principal, Depends(read_principal)]


def password_matches(password: str, password_hash: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False
