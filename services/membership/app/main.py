import logging
from contextlib import asynccontextmanager
from time import perf_counter
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, SQLAlchemyError, TimeoutError
from sqlalchemy.orm import sessionmaker
from starlette.exceptions import HTTPException

from . import accounts, audit, auth_sessions, avatar, google_auth, notifications, pass_qr, plans, policies, staff, subscriptions
from .auth import TokenKeys
from .auth_email import SmtpEmailSender
from .config import Settings
from .database import make_engine
from .errors import ApiError, error_response
from .google_auth import GoogleIdTokenVerifier
from .storage import configured_avatar_storage


logger = logging.getLogger("uvicorn.error")


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        configuration = settings or Settings.from_env()
        application.state.settings = configuration
        application.state.keys = TokenKeys.load(configuration)
        application.state.email_sender = SmtpEmailSender(configuration)
        application.state.google_verifier = GoogleIdTokenVerifier()
        engine = make_engine(configuration.database_url)
        application.state.engine = engine
        application.state.sessions = sessionmaker(engine, expire_on_commit=False)
        try:
            with (
                configured_avatar_storage() as avatar_storage,
                httpx.Client(base_url=configuration.payment_base_url, timeout=3.0, trust_env=False) as client,
            ):
                application.state.avatar_storage = avatar_storage
                application.state.payment_client = client
                yield
        finally:
            engine.dispose()

    application = FastAPI(title="GymFlow Membership", version="2.0.0", lifespan=lifespan)

    @application.middleware("http")
    async def correlation_middleware(request: Request, call_next):
        try:
            correlation = UUID(request.headers.get("X-Correlation-ID", ""))
        except ValueError:
            correlation = uuid4()
        request.state.correlation_id = str(correlation)
        started = perf_counter()
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = request.state.correlation_id
        route = getattr(request.scope.get("route"), "path", "unmatched")
        logger.info(
            "service=membership correlation_id=%s method=%s route=%s status=%s duration_ms=%.1f",
            correlation,
            request.method,
            route,
            response.status_code,
            (perf_counter() - started) * 1000,
        )
        return response

    @application.exception_handler(ApiError)
    async def api_error_handler(request: Request, error: ApiError):
        return error_response(request, error)

    @application.exception_handler(HTTPException)
    async def http_error_handler(request: Request, error: HTTPException):
        if error.status_code == 404:
            return error_response(request, ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy tài nguyên."))
        return error_response(request, ApiError(error.status_code, "HTTP_ERROR", "Yêu cầu không hợp lệ."))

    @application.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, error: RequestValidationError):
        details = [
            {"field": ".".join(str(segment) for segment in issue["loc"]), "message": issue["msg"]}
            for issue in error.errors()
        ]
        return error_response(request, ApiError(422, "VALIDATION_ERROR", "Dữ liệu không hợp lệ.", details))

    @application.exception_handler(OperationalError)
    @application.exception_handler(TimeoutError)
    async def database_error_handler(request: Request, error: Exception):
        return error_response(request, ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Cơ sở dữ liệu chưa sẵn sàng."))

    @application.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "membership"}

    @application.get("/ready")
    def readiness(request: Request) -> dict[str, str]:
        try:
            with request.app.state.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError as error:
            raise ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Cơ sở dữ liệu chưa sẵn sàng.") from error
        return {"status": "ready", "service": "membership"}

    application.include_router(accounts.router)
    application.include_router(auth_sessions.router)
    application.include_router(google_auth.router)
    application.include_router(pass_qr.router)
    application.include_router(staff.router)
    application.include_router(avatar.router)
    application.include_router(plans.router)
    application.include_router(subscriptions.router)
    application.include_router(notifications.router)
    application.include_router(policies.router)
    application.include_router(audit.router)
    return application


app = create_app()
