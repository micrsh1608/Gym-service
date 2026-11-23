import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from .api import router
from .config import Settings
from .db import make_session_factory
from .errors import ApiError, correlation_from_header, correlation_id, error_response

log = logging.getLogger("uvicorn.error")
VNPAY_CALLBACK_PATHS = {"/api/payments/vnpay/return", "/api/payments/vnpay/ipn"}


def create_app(settings: Settings, session_factory: sessionmaker | None = None) -> FastAPI:
    app = FastAPI(title="GymFlow Payment", version="1.0.0")
    app.state.settings = settings
    app.state.session_factory = session_factory or make_session_factory(settings.database_url)

    @app.middleware("http")
    async def trace(request: Request, call_next):
        request.state.correlation_id = correlation_from_header(request.headers.get("X-Correlation-ID"))
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = str(correlation_id(request))
        route = request.scope.get("route")
        if route is not None and route.path in VNPAY_CALLBACK_PATHS:
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        if route is not None and route.path not in {"/health", "/ready"}:
            log.info("payment %s %s %d correlation_id=%s", request.method, route.path, response.status_code, correlation_id(request))
        return response

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError) -> JSONResponse:
        return error_response(request, exc)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"field": ".".join(map(str, error["loc"])), "reason": error["msg"]} for error in exc.errors()]
        return error_response(request, ApiError(422, "VALIDATION_ERROR", "Invalid request data."), details)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        log.warning("payment database error=%s correlation_id=%s", type(exc).__name__, correlation_id(request))
        return error_response(request, ApiError(503, "PAYMENT_UNAVAILABLE", "The payment database is unavailable."))

    app.include_router(router)
    return app


app = create_app(Settings.from_env())
