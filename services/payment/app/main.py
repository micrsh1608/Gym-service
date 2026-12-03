import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from .admin import router as admin_router
from .api import router
from .cash import router as cash_router
from .config import Settings
from .db import make_session_factory
from .errors import ApiError, correlation_from_header, correlation_id, error_response
from .reconciliation import ReconcileRateLimitError

log = logging.getLogger("uvicorn.error")
CALLBACK_PATHS = {"/api/payments/vnpay/return", "/api/payments/vnpay/ipn", "/api/payments/sepay/webhook"}


def create_app(
    settings: Settings,
    session_factory: sessionmaker | None = None,
    membership_client: httpx.Client | None = None,
    vnpay_client: httpx.Client | None = None,
    sepay_client: httpx.Client | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        if membership_client is None:
            app.state.membership_client.close()
        if vnpay_client is None:
            app.state.vnpay_client.close()
        if sepay_client is None:
            app.state.sepay_client.close()

    app = FastAPI(title="GymFlow Payment", version="2.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.session_factory = session_factory or make_session_factory(settings.database_url)
    app.state.membership_client = membership_client or httpx.Client(
        base_url=settings.membership_base_url, timeout=3.0, trust_env=False,
    )
    app.state.vnpay_client = vnpay_client or httpx.Client(
        timeout=settings.vnpay_querydr_timeout_seconds, trust_env=False,
    )
    app.state.sepay_client = sepay_client or httpx.Client(
        timeout=settings.sepay_api_timeout_seconds, trust_env=False,
    )

    @app.middleware("http")
    async def trace(request: Request, call_next):
        request.state.correlation_id = correlation_from_header(request.headers.get("X-Correlation-ID"))
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = str(correlation_id(request))
        route = request.scope.get("route")
        if route is not None and route.path in CALLBACK_PATHS:
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        if route is not None and route.path not in {"/health", "/ready"}:
            log.info("payment %s %s %d correlation_id=%s", request.method, route.path, response.status_code, correlation_id(request))
        return response

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError) -> JSONResponse:
        response = error_response(request, exc)
        if isinstance(exc, ReconcileRateLimitError):
            response.headers["Retry-After"] = str(exc.retry_after_seconds)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"field": ".".join(map(str, error["loc"])), "reason": error["msg"]} for error in exc.errors()]
        return error_response(request, ApiError(422, "VALIDATION_ERROR", "Invalid request data."), details)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        log.warning("payment database error=%s correlation_id=%s", type(exc).__name__, correlation_id(request))
        return error_response(request, ApiError(503, "PAYMENT_UNAVAILABLE", "The payment database is unavailable."))

    app.include_router(router)
    app.include_router(cash_router)
    app.include_router(admin_router)
    return app


app = create_app(Settings.from_env())
