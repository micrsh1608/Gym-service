import hmac
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

import httpx
import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi import Depends, Header, Request
from jwt import InvalidTokenError
from pydantic import BaseModel, Field, StrictBool, ValidationError

from .errors import ApiError, correlation_id

Role = Literal["MEMBER", "STAFF", "ADMIN"]


@dataclass(frozen=True)
class Actor:
    id: UUID
    role: Role
    token_version: int
    session_id: UUID | None = None


class AccountStatus(BaseModel):
    account_id: UUID
    is_active: StrictBool
    role: Role
    token_version: Annotated[int, Field(strict=True, ge=1)]
    session_id: UUID | None = None
    session_active: StrictBool | None = None


def require_membership_service(
    request: Request,
    tokens: Annotated[list[str] | None, Header(alias="X-Service-Token")] = None,
) -> None:
    expected = request.app.state.settings.membership_payment_token
    if not tokens or len(tokens) != 1 or not expected or not hmac.compare_digest(tokens[0].encode(), expected.encode()):
        raise ApiError(401, "INVALID_SERVICE_TOKEN", "Invalid service credentials.")


def signed_actor(
    request: Request,
    authorization: Annotated[list[str] | None, Header()] = None,
) -> Actor:
    if authorization and len(authorization) != 1:
        raise ApiError(401, "INVALID_TOKEN", "Exactly one authorization credential is required.")
    scheme, _, token = (authorization[0] if authorization else "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ApiError(401, "AUTH_REQUIRED", "A member access token is required.")

    try:
        public_key = load_pem_public_key(request.app.state.settings.jwt_public_key_file.read_bytes())
        if not isinstance(public_key, RSAPublicKey) or public_key.key_size < 2048:
            raise ValueError("expected an RSA public key of at least 2048 bits")
    except (OSError, ValueError, UnsupportedAlgorithm) as exc:
        raise ApiError(503, "PAYMENT_UNAVAILABLE", "JWT verification is temporarily unavailable.") from exc

    try:
        payload = jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            audience="gymflow-api",
            issuer="gymflow-membership",
            options={"require": ["sub", "role", "exp", "aud", "iss"], "strict_aud": True},
        )
        member_id = UUID(payload["sub"])
        role = payload["role"]
        if role not in ("MEMBER", "STAFF", "ADMIN"):
            raise ValueError("unknown role")
        version = payload.get("token_version", 1)
        if type(version) is not int or version < 1:
            raise ValueError("invalid token version")
        raw_sid = payload.get("sid")
        session_id = UUID(raw_sid) if raw_sid is not None else None
    except (InvalidTokenError, ValueError, TypeError) as exc:
        raise ApiError(401, "INVALID_TOKEN", "Invalid or expired access token.") from exc
    return Actor(member_id, role, version, session_id=session_id)


SignedActor = Annotated[Actor, Depends(signed_actor)]


def require_current_actor(request: Request, actor: SignedActor) -> Actor:
    settings = request.app.state.settings
    unavailable = ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Could not verify the active account.")
    revoked = ApiError(401, "INVALID_TOKEN", "The account or session is no longer valid.")
    if not settings.payment_membership_token:
        raise unavailable
    params = {"sid": str(actor.session_id)} if actor.session_id is not None else None
    try:
        response = request.app.state.membership_client.get(
            f"/internal/accounts/{actor.id}/status",
            params=params,
            headers={"X-Service-Token": settings.payment_membership_token, "X-Correlation-ID": str(correlation_id(request))},
        )
        if response.status_code == 404:
            raise revoked
        response.raise_for_status()
        account = AccountStatus.model_validate_json(response.content)
    except (httpx.HTTPError, httpx.InvalidURL, ValidationError) as exc:
        raise unavailable from exc
    if account.account_id != actor.id:
        raise unavailable
    if not account.is_active or account.role != actor.role or account.token_version != actor.token_version:
        raise revoked
    if actor.session_id is not None and account.session_active is False:
        raise revoked
    return actor


def require_member(request: Request, actor: SignedActor) -> UUID:
    if actor.role != "MEMBER":
        raise ApiError(403, "FORBIDDEN", "Only members can access their payment orders.")
    return require_current_actor(request, actor).id


def require_cashier(request: Request, actor: SignedActor) -> Actor:
    if actor.role not in ("ADMIN", "STAFF"):
        raise ApiError(403, "FORBIDDEN", "Only staff or administrators can manage cash payments.")
    return require_current_actor(request, actor)


def require_admin(request: Request, actor: SignedActor) -> Actor:
    if actor.role != "ADMIN":
        raise ApiError(403, "FORBIDDEN", "Only administrators can access finance.")
    return require_current_actor(request, actor)
