from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: list[dict[str, str]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


def error_response(request: Request, error: ApiError) -> JSONResponse:
    body = {
        "code": error.code,
        "message": error.message,
        "correlation_id": request.state.correlation_id,
    }
    if error.details is not None:
        body["details"] = error.details
    return JSONResponse(status_code=error.status, content={"error": body}, headers=error.headers)
