from uuid import UUID, uuid4

from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status = status
        self.code = code
        self.message = message


def correlation_id(request: Request) -> UUID:
    return request.state.correlation_id


def correlation_from_header(value: str | None) -> UUID:
    if value:
        try:
            return UUID(value)
        except ValueError:
            pass
    return uuid4()


def error_response(request: Request, error: ApiError, details: list[dict[str, str]] | None = None) -> JSONResponse:
    payload = {"code": error.code, "message": error.message, "correlation_id": str(correlation_id(request))}
    if details:
        payload["details"] = details
    return JSONResponse({"error": payload}, status_code=error.status)
