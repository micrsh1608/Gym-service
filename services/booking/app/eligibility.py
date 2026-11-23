import os
from datetime import datetime
from uuid import UUID

import httpx
from pydantic import BaseModel, StrictBool, ValidationError

from .errors import ApiError
from .schemas import UTCDateTime


class Eligibility(BaseModel):
    member_id: UUID
    eligible: StrictBool
    checked_at: UTCDateTime


def ensure_eligible(member_id: UUID, at: datetime, correlation_id: str) -> None:
    base_url = os.environ.get("MEMBERSHIP_BASE_URL", "http://membership:8000")
    token = os.environ.get("BOOKING_MEMBERSHIP_TOKEN")
    unavailable = ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Tạm thời không thể xác minh gói tập.")
    if not token:
        raise unavailable

    try:
        response = httpx.get(
            f"{base_url.rstrip('/')}/internal/members/{member_id}/eligibility",
            params={"at": at.isoformat()},
            headers={"X-Service-Token": token, "X-Correlation-ID": correlation_id},
            timeout=3.0,
            trust_env=False,
        )
        response.raise_for_status()
        result = Eligibility.model_validate_json(response.content)
    except (httpx.HTTPError, httpx.InvalidURL, ValidationError) as exc:
        raise unavailable from exc

    if result.member_id != member_id or result.checked_at != at:
        raise unavailable
    if not result.eligible:
        raise ApiError(403, "MEMBERSHIP_REQUIRED", "Hội viên cần gói có hiệu lực vào thời điểm yêu cầu.")
