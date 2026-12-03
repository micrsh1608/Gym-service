from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, *, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.data = data


def missing_resource() -> ApiError:
    return ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy tài nguyên.")


def invalid_input(message: str) -> ApiError:
    return ApiError(422, "VALIDATION_ERROR", message)


def error_response(
    request: Request, error: ApiError, *, details: list[dict[str, str]] | None = None
) -> JSONResponse:
    body: dict[str, Any] = {
        "code": error.code,
        "message": error.message,
        "correlation_id": request.state.correlation_id,
    }
    if details:
        body["details"] = details
    if error.data:
        body["data"] = error.data
    headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else None
    return JSONResponse({"error": body}, status_code=error.status, headers=headers)
