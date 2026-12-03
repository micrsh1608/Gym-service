import os

import httpx
from pydantic import BaseModel, ValidationError

from .errors import ApiError


def fetch_membership[T: BaseModel](
    path: str,
    correlation_id: str,
    response_type: type[T],
    *,
    params: dict[str, str] | None = None,
    allow_missing: bool = False,
) -> T | None:
    base_url = os.environ.get("MEMBERSHIP_BASE_URL", "http://membership:8000")
    token = os.environ.get("BOOKING_MEMBERSHIP_TOKEN")
    unavailable = ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Tạm thời không thể xác minh thông tin hội viên.")
    if not token:
        raise unavailable
    try:
        response = httpx.get(
            f"{base_url.rstrip('/')}{path}",
            params=params,
            headers={"X-Service-Token": token, "X-Correlation-ID": correlation_id},
            timeout=3.0,
            trust_env=False,
        )
        if response.status_code == 404 and allow_missing:
            return None
        response.raise_for_status()
        return response_type.model_validate_json(response.content)
    except (httpx.HTTPError, httpx.InvalidURL, ValidationError) as exc:
        raise unavailable from exc
