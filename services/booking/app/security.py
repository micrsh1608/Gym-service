import os
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, cast
from uuid import UUID

import jwt
from fastapi import Depends, Header

from .errors import ApiError

Role = Literal["MEMBER", "STAFF", "ADMIN"]


@dataclass(frozen=True)
class Actor:
    id: UUID
    role: Role


def public_key() -> bytes:
    path = os.environ.get("JWT_PUBLIC_KEY_FILE", "/run/gymflow/keys/jwt-public.pem")
    return Path(path).read_bytes()


def optional_actor(authorization: Annotated[str | None, Header()] = None) -> Actor | None:
    if authorization is None:
        return None

    scheme, _, token = authorization.partition(" ")
    try:
        if scheme.lower() != "bearer" or not token.strip():
            raise ValueError("Bearer token required")
        claims = jwt.decode(
            token.strip(),
            public_key(),
            algorithms=["RS256"],
            issuer="gymflow-membership",
            audience="gymflow-api",
            options={"require": ["iss", "aud", "sub", "exp", "role"]},
        )
        role = claims["role"]
        if role not in ("MEMBER", "STAFF", "ADMIN"):
            raise ValueError("Unknown role")
        return Actor(id=UUID(claims["sub"]), role=cast(Role, role))
    except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
        raise ApiError(401, "INVALID_TOKEN", "Mã truy cập không hợp lệ hoặc đã hết hạn.") from exc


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


Staff = Annotated[Actor, Depends(require_staff)]
Admin = Annotated[Actor, Depends(require_admin)]
Member = Annotated[Actor, Depends(require_member)]
