import logging
import re
from contextlib import asynccontextmanager
from datetime import timedelta
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from .attendance import router as attendance_router
from .audit import router as audit_router
from .class_attendance import router as class_attendance_router
from .classes import room_name_query, router as classes_router
from .database import engine
from .eligibility import fetch_eligibility_raw
from .errors import ApiError, error_response, missing_resource
from .kiosk import router as kiosk_router
from .models import Booking, GymClass
from .query import Database, Limit, Offset, total_rows
from .rooms import router as rooms_router
from .schemas import BookingClassView, BookingView, MemberBookingQuotaView, MyBookingView, Page
from .security import Member
from .storage import configured_avatar_storage
from .strikes import (
    RESTRICTION_DAYS,
    db_now,
    get_active_restriction,
    late_cancellation_hours,
    member_strikes_router,
    router as strikes_router,
)
from .trainer_avatar import router as trainer_avatar_router
from .trainers import router as trainers_router
from .waitlist import count_member_future_slots, router as waitlist_router


@asynccontextmanager
async def lifespan(application: FastAPI):
    with configured_avatar_storage() as storage:
        application.state.trainer_avatar_storage = storage
        yield


app = FastAPI(title="GymFlow Booking & Attendance", version="2.0.0", lifespan=lifespan)
app.include_router(classes_router)
app.include_router(waitlist_router)
app.include_router(strikes_router)
app.include_router(member_strikes_router)
app.include_router(class_attendance_router)
app.include_router(attendance_router)
app.include_router(kiosk_router)
app.include_router(trainers_router)
app.include_router(trainer_avatar_router)
app.include_router(rooms_router)
app.include_router(audit_router)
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


@app.get("/api/bookings/me/quota", tags=["Bookings"])
def my_booking_quota(db: Database, actor: Member, request: Request) -> MemberBookingQuotaView:
    with db.begin():
        now = db_now(db)
    entitlement = fetch_eligibility_raw(
        actor.id,
        now,
        request.state.correlation_id,
        purpose="GROUP_CLASS",
        until=now + timedelta(seconds=1),
    )
    with db.begin():
        now_db = db_now(db)
        future_booked, active_holds = count_member_future_slots(db, actor.id, now_db)
        active_restriction = get_active_restriction(db, actor.id, now_db, reconcile=False)

    allows_classes = bool(entitlement.eligible and entitlement.allows_group_classes)
    allows_waitlist = bool(allows_classes and entitlement.allows_waitlist)
    advance_days = entitlement.booking_advance_days if allows_classes else 0
    max_future = entitlement.max_future_bookings if allows_classes else 0
    used_total = future_booked + active_holds
    if not allows_classes:
        remaining: int | None = 0
    elif max_future is None:
        remaining = None
    else:
        remaining = max(0, max_future - used_total)

    return MemberBookingQuotaView(
        allows_group_classes=allows_classes,
        allows_waitlist=allows_waitlist,
        plan_name=entitlement.plan_name,
        subscription_ends_at=entitlement.ends_at if entitlement.eligible else None,
        booking_advance_days=advance_days,
        max_future_bookings=max_future,
        used_future_bookings=used_total,
        active_hold_count=active_holds,
        remaining_future_bookings=remaining,
        is_restricted=active_restriction is not None,
        restricted_until=active_restriction.ends_at if active_restriction is not None else None,
        late_cancellation_hours=late_cancellation_hours(),
        restriction_days=RESTRICTION_DAYS,
    )


@app.get("/api/bookings/me", tags=["Bookings"])
def my_bookings(db: Database, actor: Member, limit: Limit = 20, offset: Offset = 0) -> Page[MyBookingView]:
    scope = Booking.member_id == actor.id
    statement = select(Booking, GymClass, room_name_query).join(GymClass, Booking.class_id == GymClass.id).where(scope)
    rows = db.execute(statement.order_by(Booking.booked_at.desc(), Booking.id).offset(offset).limit(limit))
    return Page[MyBookingView](
        items=[
            MyBookingView(
                **BookingView.model_validate(booking).model_dump(),
                gym_class=BookingClassView(
                    name=gym_class.name,
                    instructor=gym_class.instructor,
                    starts_at=gym_class.starts_at,
                    ends_at=gym_class.ends_at,
                    status=gym_class.status,
                    trainer_id=gym_class.trainer_id,
                    room_id=gym_class.room_id,
                    room_name=rname,
                ),
            )
            for booking, gym_class, rname in rows
        ],
        limit=limit,
        offset=offset,
        total=total_rows(db, select(Booking.id).where(scope)),
    )
