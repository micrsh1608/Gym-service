import hmac
from typing import Annotated
from uuid import UUID

import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi import Header, Request
from jwt import InvalidTokenError

from .errors import ApiError


def require_membership_service(
    request: Request,
    tokens: Annotated[list[str] | None, Header(alias="X-Service-Token")] = None,
) -> None:
    expected = request.app.state.settings.membership_payment_token
    if not tokens or len(tokens) != 1 or not expected or not hmac.compare_digest(tokens[0].encode(), expected.encode()):
        raise ApiError(401, "INVALID_SERVICE_TOKEN", "Invalid service credentials.")


def require_member(
    request: Request,
    authorization: Annotated[list[str] | None, Header()] = None,
) -> UUID:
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
    except (InvalidTokenError, ValueError, TypeError) as exc:
        raise ApiError(401, "INVALID_TOKEN", "Invalid or expired access token.") from exc

    if role != "MEMBER":
        raise ApiError(403, "FORBIDDEN", "Only members can access payment orders.")
    return member_id
