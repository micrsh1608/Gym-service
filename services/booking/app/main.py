import logging
import re
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from .attendance import router as attendance_router
from .classes import router as classes_router
from .database import engine
from .errors import ApiError, error_response, missing_resource
from .models import Booking, GymClass
from .query import Database, Limit, Offset, total_rows
from .schemas import BookingClassView, BookingView, MyBookingView, Page
from .security import Member

app = FastAPI(title="GymFlow Booking & Attendance")
app.include_router(classes_router)
app.include_router(attendance_router)
logger = logging.getLogger("uvicorn.error")
correlation_pattern = re.compile(r"[a-zA-Z0-9._:-]{1,128}")


@app.middleware("http")
async def correlate_request(request: Request, call_next):
    requested_id = request.headers.get("X-Correlation-ID", "")
    correlation_id = requested_id if correlation_pattern.fullmatch(requested_id) else str(uuid4())
    request.state.correlation_id = correlation_id
    started_at = perf_counter()
    response = await call_next(request)
    response.headers["X-Correlation-ID"] = correlation_id
    route = getattr(request.scope.get("route"), "path", None) or "unmatched"
    logger.log(
        logging.DEBUG if route in ("/health", "/ready") else logging.INFO,
        "method=%s route=%s status=%s elapsed_ms=%.1f correlation_id=%s",
        request.method, route, response.status_code, (perf_counter() - started_at) * 1000, correlation_id,
    )
    return response


@app.exception_handler(ApiError)
def application_error(request: Request, error: ApiError) -> JSONResponse:
    return error_response(request, error)


@app.exception_handler(RequestValidationError)
def request_error(request: Request, error: RequestValidationError) -> JSONResponse:
    details = [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in error.errors()]
    return error_response(request, ApiError(422, "VALIDATION_ERROR", "Dữ liệu không hợp lệ."), details=details)


@app.exception_handler(HTTPException)
def http_error(request: Request, error: HTTPException) -> JSONResponse:
    if error.status_code == 404:
        return error_response(request, missing_resource())
    response = error_response(request, ApiError(error.status_code, "HTTP_ERROR", str(error.detail)))
    if error.headers:
        response.headers.update(error.headers)
    return response


@app.exception_handler(SQLAlchemyError)
def database_error(request: Request, error: SQLAlchemyError) -> JSONResponse:
    logger.warning("database_error=%s correlation_id=%s", type(error).__name__, request.state.correlation_id)
    return error_response(request, ApiError(503, "STORAGE_UNAVAILABLE", "Cơ sở dữ liệu chưa sẵn sàng."))


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
def readiness() -> dict[str, str]:
    try:
        with engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except (KeyError, SQLAlchemyError) as exc:
        raise ApiError(503, "STORAGE_UNAVAILABLE", "Cơ sở dữ liệu chưa sẵn sàng.") from exc
    return {"status": "ready"}


@app.get("/api/bookings/me", tags=["Bookings"])
def my_bookings(db: Database, actor: Member, limit: Limit = 20, offset: Offset = 0) -> Page[MyBookingView]:
    scope = Booking.member_id == actor.id
    statement = select(Booking, GymClass).join(GymClass, Booking.class_id == GymClass.id).where(scope)
    rows = db.execute(statement.order_by(Booking.booked_at.desc(), Booking.id).offset(offset).limit(limit))
    return Page[MyBookingView](
        items=[
            MyBookingView(
                **BookingView.model_validate(booking).model_dump(),
                gym_class=BookingClassView.model_validate(gym_class),
            )
            for booking, gym_class in rows
        ],
        limit=limit,
        offset=offset,
        total=total_rows(db, select(Booking.id).where(scope)),
    )
