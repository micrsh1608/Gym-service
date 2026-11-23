from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from .eligibility import ensure_eligible
from .errors import ApiError, invalid_input, missing_resource
from .models import Booking, GymClass
from .query import ClassRange, Database, Limit, Offset, total_rows
from .schemas import BookingView, ClassCreate, ClassStats, ClassUpdate, ClassView, EmptyBody, Page, now_utc
from .security import Admin, Member, OptionalActor, Staff

router = APIRouter(prefix="/api/classes", tags=["Classes"])

active_count_query = (
    select(func.count(Booking.id))
    .where(Booking.class_id == GymClass.id, Booking.status == "BOOKED")
    .correlate(GymClass)
    .scalar_subquery()
)


def class_view(gym_class: GymClass, booked_count: int) -> ClassView:
    return ClassView(
        id=gym_class.id,
        name=gym_class.name,
        instructor=gym_class.instructor,
        starts_at=gym_class.starts_at,
        ends_at=gym_class.ends_at,
        capacity=gym_class.capacity,
        status=gym_class.status,
        booked_count=booked_count,
    )


def class_conditions(time_range: tuple[datetime | None, datetime | None]) -> list[ColumnElement[bool]]:
    starts_from, starts_to = time_range
    conditions = [GymClass.status == "SCHEDULED"]
    if starts_from is not None:
        conditions.append(GymClass.starts_at >= starts_from)
    if starts_to is not None:
        conditions.append(GymClass.starts_at < starts_to)
    return conditions


def lock_class(db: Session, class_id: UUID) -> GymClass:
    gym_class = db.scalar(select(GymClass).where(GymClass.id == class_id).with_for_update())
    if gym_class is None:
        raise missing_resource()
    return gym_class


def booked_count(db: Session, class_id: UUID) -> int:
    return db.scalar(
        select(func.count(Booking.id)).where(Booking.class_id == class_id, Booking.status == "BOOKED")
    ) or 0


def class_unavailable() -> ApiError:
    return ApiError(409, "CLASS_UNAVAILABLE", "Lớp không còn khả dụng cho thao tác này.")


def validate_new_schedule(starts_at: datetime, ends_at: datetime) -> None:
    if ends_at <= starts_at:
        raise invalid_input("Giờ kết thúc phải sau giờ bắt đầu.")
    if starts_at <= now_utc():
        raise invalid_input("Giờ bắt đầu phải ở trong tương lai.")


@router.get("")
def list_classes(db: Database, time_range: ClassRange, limit: Limit = 20, offset: Offset = 0) -> Page[ClassView]:
    conditions = class_conditions(time_range)
    rows = db.execute(
        select(GymClass, active_count_query)
        .where(*conditions)
        .order_by(GymClass.starts_at, GymClass.id)
        .offset(offset)
        .limit(limit)
    )
    return Page[ClassView](
        items=[class_view(gym_class, count) for gym_class, count in rows],
        limit=limit,
        offset=offset,
        total=total_rows(db, select(GymClass.id).where(*conditions)),
    )


@router.get("/stats")
def class_stats(db: Database, _actor: Admin, time_range: ClassRange) -> ClassStats:
    class_count, booking_count = db.execute(
        select(func.count(GymClass.id), func.coalesce(func.sum(active_count_query), 0))
        .where(*class_conditions(time_range))
    ).one()
    return ClassStats(scheduled_class_count=class_count, booked_count=booking_count)


@router.get("/{class_id}")
def get_class(class_id: UUID, db: Database, actor: OptionalActor) -> ClassView:
    row = db.execute(select(GymClass, active_count_query).where(GymClass.id == class_id)).one_or_none()
    if row is None:
        raise missing_resource()
    gym_class, count = row
    if gym_class.status == "CANCELLED" and (actor is None or actor.role == "MEMBER"):
        raise missing_resource()
    return class_view(gym_class, count)


@router.post("", status_code=201)
def create_class(body: ClassCreate, db: Database, _actor: Staff) -> ClassView:
    validate_new_schedule(body.starts_at, body.ends_at)
    gym_class = GymClass(**body.model_dump())
    with db.begin():
        db.add(gym_class)
        db.flush()
    return class_view(gym_class, 0)


@router.patch("/{class_id}")
def change_class(class_id: UUID, body: ClassUpdate, db: Database, _actor: Staff) -> ClassView:
    changes = body.model_dump(exclude_unset=True)
    with db.begin():
        gym_class = lock_class(db, class_id)
        if gym_class.status != "SCHEDULED":
            raise class_unavailable()
        count = booked_count(db, class_id)
        starts_at = changes.get("starts_at", gym_class.starts_at)
        ends_at = changes.get("ends_at", gym_class.ends_at)
        if starts_at != gym_class.starts_at or ends_at != gym_class.ends_at:
            if count:
                raise class_unavailable()
            validate_new_schedule(starts_at, ends_at)
        if changes.get("capacity", gym_class.capacity) < count:
            raise ApiError(409, "CLASS_UNAVAILABLE", "Sức chứa thấp hơn số chỗ đã đặt.")
        for field, value in changes.items():
            setattr(gym_class, field, value)
    return class_view(gym_class, count)


@router.delete("/{class_id}", status_code=204)
def cancel_class(class_id: UUID, db: Database, _actor: Staff) -> Response:
    with db.begin():
        gym_class = lock_class(db, class_id)
        if gym_class.status == "CANCELLED":
            return Response(status_code=204)
        cancelled_at = now_utc()
        if gym_class.starts_at <= cancelled_at:
            raise class_unavailable()
        gym_class.status = "CANCELLED"
        db.execute(
            update(Booking)
            .where(Booking.class_id == class_id, Booking.status == "BOOKED")
            .values(status="CANCELLED", cancelled_at=cancelled_at)
        )
    return Response(status_code=204)


@router.post("/{class_id}/book", status_code=201)
def book_class(
    class_id: UUID, db: Database, actor: Member, request: Request, _body: EmptyBody | None = None,
) -> BookingView:
    with db.begin():
        snapshot = db.execute(
            select(GymClass.starts_at, GymClass.status).where(GymClass.id == class_id)
        ).one_or_none()
    if snapshot is None:
        raise missing_resource()
    if snapshot.status != "SCHEDULED" or snapshot.starts_at <= now_utc():
        raise class_unavailable()

    ensure_eligible(actor.id, snapshot.starts_at, request.state.correlation_id)

    with db.begin():
        gym_class = lock_class(db, class_id)
        booked_at = now_utc()
        if (
            gym_class.status != "SCHEDULED"
            or gym_class.starts_at != snapshot.starts_at
            or gym_class.starts_at <= booked_at
        ):
            raise class_unavailable()
        existing = db.scalar(select(Booking.id).where(
            Booking.class_id == class_id, Booking.member_id == actor.id, Booking.status == "BOOKED",
        ))
        if existing is not None:
            raise ApiError(409, "ALREADY_BOOKED", "Bạn đã đặt lớp này.")
        if booked_count(db, class_id) >= gym_class.capacity:
            raise ApiError(409, "CLASS_FULL", "Lớp đã hết chỗ.")
        booking = Booking(class_id=class_id, member_id=actor.id, booked_at=booked_at)
        db.add(booking)
        db.flush()
    return BookingView.model_validate(booking)


@router.delete("/{class_id}/book", status_code=204)
def cancel_booking(class_id: UUID, db: Database, actor: Member) -> Response:
    with db.begin():
        gym_class = lock_class(db, class_id)
        member_bookings = select(Booking).where(Booking.class_id == class_id, Booking.member_id == actor.id)
        active_booking = db.scalar(member_bookings.where(Booking.status == "BOOKED"))
        if active_booking is None:
            if db.scalar(member_bookings.limit(1)) is None:
                raise missing_resource()
            return Response(status_code=204)
        cancelled_at = now_utc()
        if gym_class.starts_at <= cancelled_at:
            raise class_unavailable()
        active_booking.status = "CANCELLED"
        active_booking.cancelled_at = cancelled_at
    return Response(status_code=204)


@router.get("/{class_id}/bookings")
def class_bookings(class_id: UUID, db: Database, _actor: Staff, limit: Limit = 20, offset: Offset = 0) -> Page[BookingView]:
    if db.get(GymClass, class_id) is None:
        raise missing_resource()
    return booking_page(db, Booking.class_id == class_id, limit, offset)


def booking_page(db: Session, condition: ColumnElement[bool], limit: int, offset: int) -> Page[BookingView]:
    statement = select(Booking).where(condition)
    rows = db.scalars(statement.order_by(Booking.booked_at.desc(), Booking.id).offset(offset).limit(limit))
    return Page[BookingView](
        items=[BookingView.model_validate(row) for row in rows],
        limit=limit,
        offset=offset,
        total=total_rows(db, statement),
    )
