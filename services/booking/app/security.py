import os
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, cast
from uuid import UUID

import jwt
from fastapi import Depends, Header, Request
from pydantic import BaseModel, Field, StrictBool

from .errors import ApiError
from .membership_client import fetch_membership

Role = Literal["MEMBER", "STAFF", "ADMIN"]


@dataclass(frozen=True)
class Actor:
    id: UUID
    role: Role
    session_id: UUID | None = None


class LiveAccount(BaseModel):
    account_id: UUID
    is_active: StrictBool
    role: Role
    token_version: Annotated[int, Field(strict=True, ge=1)]
    session_id: UUID | None = None
    session_active: StrictBool | None = None


def public_key() -> bytes:
    path = os.environ.get("JWT_PUBLIC_KEY_FILE", "/run/gymflow/keys/jwt-public.pem")
    return Path(path).read_bytes()


def optional_actor(request: Request, authorization: Annotated[str | None, Header()] = None) -> Actor | None:
    if authorization is None:
        return None

    scheme, _, token = authorization.partition(" ")
    invalid = ApiError(401, "INVALID_TOKEN", "Mã truy cập không hợp lệ hoặc đã hết hạn.")
    try:
        if scheme.lower() != "bearer" or not token.strip():
            raise ValueError("Bearer token required")
        claims = jwt.decode(
            token.strip(),
            public_key(),
            algorithms=["RS256"],
            issuer="gymflow-membership",
            audience="gymflow-api",
            options={"require": ["iss", "aud", "sub", "exp", "role"], "strict_aud": True},
        )
        role = claims["role"]
        if role not in ("MEMBER", "STAFF", "ADMIN"):
            raise ValueError("Unknown role")
        token_version = claims.get("token_version", 1)
        if type(token_version) is not int or token_version < 1:
            raise ValueError("Invalid token version")
        actor_id = UUID(claims["sub"])
        raw_sid = claims.get("sid")
        session_id = UUID(raw_sid) if raw_sid is not None else None
    except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
        raise invalid from exc
    except OSError as exc:
        raise ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Chưa thể kiểm tra mã truy cập.") from exc

    params = {"sid": str(session_id)} if session_id is not None else None
    current = fetch_membership(
        f"/internal/accounts/{actor_id}/status",
        request.state.correlation_id,
        LiveAccount,
        params=params,
        allow_missing=True,
    )
    if current is None or not current.is_active or current.role != role or current.token_version != token_version:
        raise invalid
    if session_id is not None and current.session_active is False:
        raise invalid
    if current.account_id != actor_id:
        raise ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Kết quả xác minh tài khoản không khớp.")
    return Actor(id=actor_id, role=cast(Role, role), session_id=session_id)


OptionalActor = Annotated[Actor | None, Depends(optional_actor)]


def require_role(actor: Actor | None, *roles: Role) -> Actor:
    if actor is None:
        raise ApiError(401, "AUTH_REQUIRED", "Vui lòng đăng nhập.")
    if actor.role not in roles:
        raise ApiError(403, "FORBIDDEN", "Bạn không có quyền thực hiện thao tác này.")
    return actor


def require_staff(actor: OptionalActor) -> Actor:
    return require_role(actor, "ADMIN", "STAFF")


def require_admin(actor: OptionalActor) -> Actor:
    return require_role(actor, "ADMIN")


def require_member(actor: OptionalActor) -> Actor:
    return require_role(actor, "MEMBER")


def require_authenticated(actor: OptionalActor) -> Actor:
    return require_role(actor, "MEMBER", "STAFF", "ADMIN")


Staff = Annotated[Actor, Depends(require_staff)]
Admin = Annotated[Actor, Depends(require_admin)]
Member = Annotated[Actor, Depends(require_member)]
Authenticated = Annotated[Actor, Depends(require_authenticated)]
