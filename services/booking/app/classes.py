from datetime import datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from .attendance import lock_member
from .audit import record_audit
from .eligibility import enforce_booking_advance_window, ensure_eligible
from .errors import ApiError, invalid_input, missing_resource
from .models import (
    Booking, BookingHold, COUNTED_BOOKING_STATUSES, ClassWaitlistEntry, GymClass, Trainer, TrainingRoom,
)
from .outbox import enqueue_booking_event
from .query import ClassRange, Database, Limit, Offset, total_rows
from .rooms import lock_rooms
from .schemas import (
    BookingView, CancelClassRequest, ClassCreate, ClassStats, ClassStatus, ClassUpdate, ClassView, EmptyBody, Page,
    WaitlistStatusView, now_utc,
)
from .security import Admin, Member, OptionalActor, Staff, optional_actor, require_role
from .strikes import (
    db_now, ensure_not_restricted, late_cancellation_hours, record_strike,
    release_restricted_member_holds_and_waitlist,
)
from .trainers import lock_trainers
from .waitlist import (
    _build_waitlist_status, active_hold_count, enforce_future_booking_limit, expire_overdue_holds_for_class,
    occupied_seat_count, promote_waitlist_for_class, waiting_count,
)

router = APIRouter(prefix="/api/classes", tags=["Classes"])

active_count_query = (
    select(func.count(Booking.id))
    .where(Booking.class_id == GymClass.id, Booking.status.in_(COUNTED_BOOKING_STATUSES))
    .correlate(GymClass)
    .scalar_subquery()
)

active_hold_query = (
    select(func.count(BookingHold.id))
    .where(
        BookingHold.class_id == GymClass.id,
        BookingHold.status == "ACTIVE",
        BookingHold.expires_at > func.now(),
    )
    .correlate(GymClass)
    .scalar_subquery()
)

waitlist_count_query = (
    select(func.count(ClassWaitlistEntry.id))
    .where(ClassWaitlistEntry.class_id == GymClass.id, ClassWaitlistEntry.status == "WAITING")
    .correlate(GymClass)
    .scalar_subquery()
)

room_name_query = (
    select(TrainingRoom.name)
    .where(TrainingRoom.id == GymClass.room_id)
    .correlate(GymClass)
    .scalar_subquery()
)


def class_view(
    gym_class: GymClass,
    booked_count_value: int,
    room_name: str | None = None,
    *,
    held_count_value: int = 0,
    waitlist_count_value: int = 0,
    viewer_waitlist: WaitlistStatusView | None = None,
) -> ClassView:
    remaining = max(0, gym_class.capacity - booked_count_value - held_count_value)
    return ClassView(
        id=gym_class.id,
        name=gym_class.name,
        instructor=gym_class.instructor,
        starts_at=gym_class.starts_at,
        ends_at=gym_class.ends_at,
        capacity=gym_class.capacity,
        status=gym_class.status,
        booked_count=booked_count_value,
        held_count=held_count_value,
        seats_remaining=remaining,
        waitlist_count=waitlist_count_value,
        trainer_id=gym_class.trainer_id,
        room_id=gym_class.room_id,
        room_name=room_name,
        cancellation_reason=gym_class.cancellation_reason,
        completed_at=gym_class.completed_at,
        finalization_status=gym_class.finalization_status,
        finalized_by_role=gym_class.finalized_by_role,
        has_attendance_incident=gym_class.has_attendance_incident,
        incident_note=gym_class.incident_note,
        review_reason=gym_class.review_reason,
        schedule_version=gym_class.schedule_version,
        my_waitlist_state=viewer_waitlist.state if viewer_waitlist is not None else None,
        my_waitlist_position=viewer_waitlist.position if viewer_waitlist is not None else None,
        my_hold_id=viewer_waitlist.hold_id if viewer_waitlist is not None else None,
        my_hold_expires_at=viewer_waitlist.expires_at if viewer_waitlist is not None else None,
    )


def class_conditions(
    time_range: tuple[datetime | None, datetime | None], status: ClassStatus = "SCHEDULED",
) -> list[ColumnElement[bool]]:
    starts_from, starts_to = time_range
    conditions = [GymClass.status == status]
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
        select(func.count(Booking.id)).where(
            Booking.class_id == class_id, Booking.status.in_(COUNTED_BOOKING_STATUSES)
        )
    ) or 0


def class_unavailable() -> ApiError:
    return ApiError(409, "CLASS_UNAVAILABLE", "Lớp không còn khả dụng cho thao tác này.")


def validate_new_schedule(starts_at: datetime, ends_at: datetime) -> None:
    if ends_at <= starts_at:
        raise invalid_input("Giờ kết thúc phải sau giờ bắt đầu.")
    if starts_at <= now_utc():
        raise invalid_input("Giờ bắt đầu phải ở trong tương lai.")


def ensure_trainer_available(
    db: Session, trainer: Trainer, starts_at: datetime, ends_at: datetime, *, exclude: UUID | None = None,
) -> None:
    if not trainer.is_active:
        raise ApiError(409, "TRAINER_INACTIVE", "Huấn luyện viên đã ngừng hoạt động.")
    statement = select(GymClass.id).where(
        GymClass.trainer_id == trainer.id,
        GymClass.status == "SCHEDULED",
        GymClass.starts_at < ends_at,
        GymClass.ends_at > starts_at,
    )
    if exclude is not None:
        statement = statement.where(GymClass.id != exclude)
    if db.scalar(statement.limit(1)) is not None:
        raise ApiError(409, "TRAINER_SCHEDULE_CONFLICT", "Huấn luyện viên đã có lớp trong khung giờ này.")


def ensure_room_available(
    db: Session,
    room: TrainingRoom,
    starts_at: datetime,
    ends_at: datetime,
    capacity: int,
    *,
    exclude: UUID | None = None,
) -> None:
    if not room.is_active:
        raise ApiError(409, "ROOM_INACTIVE", "Phòng tập đã ngừng hoạt động.")
    if capacity > room.capacity:
        raise ApiError(409, "ROOM_CAPACITY_CONFLICT", "Sức chứa lớp vượt quá sức chứa của phòng tập.")
    statement = select(GymClass.id).where(
        GymClass.room_id == room.id,
        GymClass.status == "SCHEDULED",
        GymClass.starts_at < ends_at,
        GymClass.ends_at > starts_at,
    )
    if exclude is not None:
        statement = statement.where(GymClass.id != exclude)
    if db.scalar(statement.limit(1)) is not None:
        raise ApiError(409, "ROOM_SCHEDULE_CONFLICT", "Phòng tập đã có lớp khác trong khung giờ này.")


@router.get("")
def list_classes(
    db: Database,
    time_range: ClassRange,
    request: Request,
    limit: Limit = 20,
    offset: Offset = 0,
    status: ClassStatus = "SCHEDULED",
    trainer_id: UUID | None = None,
    authorization: str | None = Header(default=None),
) -> Page[ClassView]:
    actor = optional_actor(request, authorization) if authorization is not None else None
    if status != "SCHEDULED":
        require_role(actor, "STAFF", "ADMIN")
    conditions = class_conditions(time_range, status)
    if trainer_id is not None:
        conditions.append(GymClass.trainer_id == trainer_id)
    now = db_now(db)
    rows = db.execute(
        select(GymClass, active_count_query, active_hold_query, waitlist_count_query, room_name_query)
        .where(*conditions)
        .order_by(GymClass.starts_at, GymClass.id)
        .offset(offset)
        .limit(limit)
    ).all()
    items = []
    for gym_class, count, holds, wait_total, rname in rows:
        viewer_wl = (
            _build_waitlist_status(db, gym_class.id, actor.id, now)
            if actor is not None and actor.role == "MEMBER"
            else None
        )
        items.append(
            class_view(
                gym_class,
                count,
                rname,
                held_count_value=holds,
                waitlist_count_value=wait_total,
                viewer_waitlist=viewer_wl,
            )
        )
    return Page[ClassView](
        items=items,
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


@router.get("/review-queue")
def class_review_queue(db: Database, _actor: Staff, limit: Limit = 20, offset: Offset = 0) -> Page[ClassView]:
    condition = (GymClass.status == "SCHEDULED") & (
        (GymClass.finalization_status == "NEEDS_REVIEW") | GymClass.has_attendance_incident.is_(True)
    )
    rows = db.execute(
        select(GymClass, active_count_query, active_hold_query, waitlist_count_query, room_name_query)
        .where(condition)
        .order_by(GymClass.ends_at.asc(), GymClass.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return Page[ClassView](
        items=[
            class_view(
                gym_class,
                count,
                rname,
                held_count_value=holds,
                waitlist_count_value=wait_total,
            )
            for gym_class, count, holds, wait_total, rname in rows
        ],
        limit=limit,
        offset=offset,
        total=total_rows(db, select(GymClass.id).where(condition)),
    )


@router.get("/{class_id}")
def get_class(class_id: UUID, db: Database, actor: OptionalActor) -> ClassView:
    now = db_now(db)
    row = db.execute(
        select(GymClass, active_count_query, active_hold_query, waitlist_count_query, room_name_query)
        .where(GymClass.id == class_id)
    ).one_or_none()
    if row is None:
        raise missing_resource()
    gym_class, count, holds, wait_total, rname = row
    if gym_class.status == "CANCELLED" and (actor is None or actor.role == "MEMBER"):
        raise missing_resource()
    viewer_wl = (
        _build_waitlist_status(db, gym_class.id, actor.id, now)
        if actor is not None and actor.role == "MEMBER"
        else None
    )
    return class_view(
        gym_class,
        count,
        rname,
        held_count_value=holds,
        waitlist_count_value=wait_total,
        viewer_waitlist=viewer_wl,
    )


@router.post("", status_code=201)
def create_class(body: ClassCreate, db: Database, _actor: Staff) -> ClassView:
    with db.begin():
        # Consistent lock order across all class mutations: Trainer -> Room -> Class.
        trainer = lock_trainers(db, body.trainer_id)[body.trainer_id]
        room = lock_rooms(db, body.room_id)[body.room_id]
        validate_new_schedule(body.starts_at, body.ends_at)
        ensure_trainer_available(db, trainer, body.starts_at, body.ends_at)
        ensure_room_available(db, room, body.starts_at, body.ends_at, body.capacity)
        gym_class = GymClass(instructor=trainer.full_name, **body.model_dump())
        db.add(gym_class)
        db.flush()
        rname = room.name
    return class_view(gym_class, 0, rname)


@router.patch("/{class_id}")
def change_class(class_id: UUID, body: ClassUpdate, db: Database, _actor: Staff, request: Request) -> ClassView:
    changes = body.model_dump(exclude_unset=True)
    capacity_increased = False
    with db.begin():
        snapshot = db.execute(
            select(GymClass.trainer_id, GymClass.room_id).where(GymClass.id == class_id)
        ).one_or_none()
        if snapshot is None:
            raise missing_resource()
        previous_trainer, previous_room = snapshot
        trainer_id = changes.get("trainer_id", previous_trainer)
        room_id = changes.get("room_id", previous_room)
        # Consistent lock order: Trainers -> Rooms -> GymClass.
        trainers = lock_trainers(db, previous_trainer, trainer_id)
        rooms = lock_rooms(db, *(rid for rid in (previous_room, room_id) if rid is not None))
        gym_class = lock_class(db, class_id)
        now = db_now(db)
        if (
            gym_class.status != "SCHEDULED"
            or gym_class.trainer_id != previous_trainer
            or gym_class.room_id != previous_room
            or gym_class.starts_at <= now
        ):
            raise class_unavailable()
        expire_overdue_holds_for_class(db, class_id, now, request.state.correlation_id)
        count = booked_count(db, class_id)
        holds = active_hold_count(db, class_id, now)
        occupied = count + holds
        previous_capacity = gym_class.capacity
        starts_at = changes.get("starts_at", gym_class.starts_at)
        ends_at = changes.get("ends_at", gym_class.ends_at)
        capacity = changes.get("capacity", gym_class.capacity)
        schedule_changed = (starts_at, ends_at) != (gym_class.starts_at, gym_class.ends_at)
        room_changed = room_id != previous_room
        if schedule_changed and occupied:
            raise class_unavailable()
        if schedule_changed or trainer_id != previous_trainer:
            validate_new_schedule(starts_at, ends_at)
            ensure_trainer_available(db, trainers[trainer_id], starts_at, ends_at, exclude=class_id)
        if schedule_changed or room_changed or "capacity" in changes:
            if room_id is None:
                if schedule_changed:
                    raise ApiError(409, "ROOM_REQUIRED", "Cần phân công phòng tập trước khi đổi lịch lớp.")
            else:
                if schedule_changed:
                    validate_new_schedule(starts_at, ends_at)
                ensure_room_available(db, rooms[room_id], starts_at, ends_at, capacity, exclude=class_id)
        if capacity < occupied:
            raise ApiError(409, "CLASS_UNAVAILABLE", "Sức chứa thấp hơn số chỗ đã đặt hoặc đang giữ chỗ.")
        for field, value in changes.items():
            setattr(gym_class, field, value)
        if trainer_id != previous_trainer:
            gym_class.instructor = trainers[trainer_id].full_name
        if schedule_changed or room_changed or trainer_id != previous_trainer:
            gym_class.schedule_version = (gym_class.schedule_version or 1) + 1
            booked_members = list(
                db.scalars(
                    select(Booking.member_id).where(Booking.class_id == class_id, Booking.status == "BOOKED")
                ).all()
            )
            for mid in booked_members:
                enqueue_booking_event(
                    db,
                    event_type="booking.class.rescheduled",
                    dedup_key=f"class:{class_id}:v{gym_class.schedule_version}:rescheduled:{mid}",
                    correlation_id=request.state.correlation_id,
                    occurred_at=now,
                    data={
                        "member_id": str(mid),
                        "class_id": str(class_id),
                        "class_name": gym_class.name,
                        "starts_at": gym_class.starts_at.isoformat(),
                        "ends_at": gym_class.ends_at.isoformat(),
                        "schedule_version": gym_class.schedule_version,
                    },
                )
        capacity_increased = capacity > previous_capacity and waiting_count(db, class_id) > 0
        rname = rooms[room_id].name if room_id is not None else None

    if capacity_increased:
        try:
            promote_waitlist_for_class(db, class_id, request.state.correlation_id)
        except Exception:
            pass

    with db.begin():
        now_after = db_now(db)
        return class_view(
            gym_class,
            booked_count(db, class_id),
            rname,
            held_count_value=active_hold_count(db, class_id, now_after),
            waitlist_count_value=waiting_count(db, class_id),
        )


def cancel_scheduled_class(class_id: UUID, db: Session, reason: str, actor, correlation_id: str) -> ClassView:
    with db.begin():
        gym_class = lock_class(db, class_id)
        rname = db.scalar(select(TrainingRoom.name).where(TrainingRoom.id == gym_class.room_id)) if gym_class.room_id else None
        if gym_class.status == "CANCELLED":
            return class_view(gym_class, booked_count(db, class_id), rname)
        cancelled_at = db_now(db)
        if gym_class.status != "SCHEDULED" or gym_class.starts_at <= cancelled_at:
            raise class_unavailable()
        gym_class.status = "CANCELLED"
        gym_class.cancellation_reason = reason
        affected_booking_members = set(
            db.scalars(select(Booking.member_id).where(Booking.class_id == class_id, Booking.status == "BOOKED")).all()
        )
        affected_waitlist_members = set(
            db.scalars(
                select(ClassWaitlistEntry.member_id).where(
                    ClassWaitlistEntry.class_id == class_id,
                    ClassWaitlistEntry.status.in_(("WAITING", "OFFERED")),
                )
            ).all()
        )
        db.execute(
            update(Booking)
            .where(Booking.class_id == class_id, Booking.status == "BOOKED")
            .values(status="CANCELLED", cancelled_at=cancelled_at, cancellation_reason=reason)
        )
        db.execute(
            update(BookingHold)
            .where(BookingHold.class_id == class_id, BookingHold.status == "ACTIVE")
            .values(status="CANCELLED", resolved_at=cancelled_at)
        )
        db.execute(
            update(ClassWaitlistEntry)
            .where(
                ClassWaitlistEntry.class_id == class_id,
                ClassWaitlistEntry.status.in_(("WAITING", "OFFERED")),
            )
            .values(status="CANCELLED", closed_at=cancelled_at)
        )
        for mid in sorted(affected_booking_members | affected_waitlist_members, key=str):
            enqueue_booking_event(
                db,
                event_type="booking.class.cancelled",
                dedup_key=f"class:{class_id}:v{gym_class.schedule_version}:cancelled:{mid}",
                correlation_id=correlation_id,
                occurred_at=cancelled_at,
                data={
                    "member_id": str(mid),
                    "class_id": str(class_id),
                    "class_name": gym_class.name,
                    "starts_at": gym_class.starts_at.isoformat(),
                    "reason": reason,
                },
            )
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="CLASS_CANCELLED",
            resource_type="GYM_CLASS",
            resource_id=gym_class.id,
            correlation_id=correlation_id,
            reason=reason,
            before_state={"status": "SCHEDULED"},
            after_state={"status": "CANCELLED"},
        )
    return class_view(gym_class, 0, rname)


@router.post("/{class_id}/cancel")
def cancel_class(class_id: UUID, body: CancelClassRequest, db: Database, actor: Staff, request: Request) -> ClassView:
    return cancel_scheduled_class(class_id, db, body.reason, actor, request.state.correlation_id)


@router.delete("/{class_id}", status_code=204, deprecated=True)
def cancel_class_legacy(class_id: UUID, db: Database, actor: Staff, request: Request) -> Response:
    cancel_scheduled_class(class_id, db, "Hủy qua API quản lý cũ.", actor, request.state.correlation_id)
    return Response(status_code=204)


@router.post("/{class_id}/book", status_code=201)
def book_class(
    class_id: UUID, db: Database, actor: Member, request: Request, _body: EmptyBody | None = None,
) -> BookingView:
    with db.begin():
        snapshot = db.execute(
            select(GymClass.starts_at, GymClass.ends_at, GymClass.status).where(GymClass.id == class_id)
        ).one_or_none()
        now_pre = db_now(db)
    if snapshot is None:
        raise missing_resource()
    if snapshot.status != "SCHEDULED" or snapshot.starts_at <= now_pre:
        raise class_unavailable()

    entitlement = ensure_eligible(
        actor.id, snapshot.starts_at, request.state.correlation_id, purpose="GROUP_CLASS", until=snapshot.ends_at,
    )
    enforce_booking_advance_window(entitlement, snapshot.starts_at, now_pre)

    with db.begin():
        # Acquire this stable per-member lock before any class row lock to serialize overlapping bookings.
        lock_member(db, actor.id)
        gym_class = lock_class(db, class_id)
        booked_at = db_now(db)
        if (
            gym_class.status != "SCHEDULED"
            or gym_class.starts_at != snapshot.starts_at
            or gym_class.ends_at != snapshot.ends_at
            or gym_class.starts_at <= booked_at
        ):
            raise class_unavailable()
        expire_overdue_holds_for_class(db, class_id, booked_at, request.state.correlation_id)
        existing = db.scalar(select(Booking.id).where(
            Booking.class_id == class_id, Booking.member_id == actor.id, Booking.status == "BOOKED",
        ))
        if existing is not None:
            raise ApiError(409, "ALREADY_BOOKED", "Bạn đã đặt lớp này.")
        ensure_not_restricted(db, actor.id, booked_at)
        enforce_booking_advance_window(entitlement, gym_class.starts_at, booked_at)
        enforce_future_booking_limit(db, actor.id, entitlement, booked_at)
        overlap = db.scalar(select(Booking.id).join(GymClass).where(
            Booking.member_id == actor.id, Booking.status == "BOOKED", GymClass.status == "SCHEDULED",
            GymClass.starts_at < gym_class.ends_at, GymClass.ends_at > gym_class.starts_at,
        ).limit(1))
        if overlap is not None:
            raise ApiError(409, "MEMBER_SCHEDULE_CONFLICT", "Bạn đã đặt một lớp khác trong khung giờ này.")
        if occupied_seat_count(db, class_id, booked_at) >= gym_class.capacity:
            raise ApiError(409, "CLASS_FULL", "Lớp đã hết chỗ.")
        if waiting_count(db, class_id) > 0:
            raise ApiError(409, "WAITLIST_PRIORITY", "Chỗ trống đang được ưu tiên cho danh sách chờ.")
        booking = Booking(class_id=class_id, member_id=actor.id, booked_at=booked_at)
        db.add(booking)
        db.flush()
        enqueue_booking_event(
            db,
            event_type="booking.confirmed",
            dedup_key=f"booking:{booking.id}:CONFIRMED",
            correlation_id=request.state.correlation_id,
            occurred_at=booked_at,
            data={
                "member_id": str(actor.id),
                "booking_id": str(booking.id),
                "class_id": str(class_id),
                "class_name": gym_class.name,
                "class_starts_at": gym_class.starts_at.isoformat(),
                "from_waitlist": False,
            },
        )
    return BookingView.model_validate(booking)


@router.delete("/{class_id}/book", status_code=204)
def cancel_booking(class_id: UUID, db: Database, actor: Member, request: Request) -> Response:
    released = False
    restriction_triggered = False
    with db.begin():
        lock_member(db, actor.id)
        gym_class = lock_class(db, class_id)
        member_bookings = select(Booking).where(Booking.class_id == class_id, Booking.member_id == actor.id)
        active_booking = db.scalar(member_bookings.where(Booking.status.in_(COUNTED_BOOKING_STATUSES)))
        if active_booking is None:
            if db.scalar(member_bookings.limit(1)) is None:
                raise missing_resource()
            return Response(status_code=204)
        cancelled_at = db_now(db)
        if active_booking.status != "BOOKED" or gym_class.status != "SCHEDULED" or gym_class.starts_at <= cancelled_at:
            raise class_unavailable()
        is_late = (gym_class.starts_at - cancelled_at) < timedelta(hours=late_cancellation_hours())
        active_booking.status = "CANCELLED"
        active_booking.cancelled_at = cancelled_at
        active_booking.cancellation_reason = "LATE_CANCELLATION" if is_late else "MEMBER_CANCELLED"
        enqueue_booking_event(
            db,
            event_type="booking.cancelled",
            dedup_key=f"booking:{active_booking.id}:CANCELLED",
            correlation_id=request.state.correlation_id,
            occurred_at=cancelled_at,
            data={
                "member_id": str(actor.id),
                "booking_id": str(active_booking.id),
                "class_id": str(class_id),
                "class_name": gym_class.name,
                "class_starts_at": gym_class.starts_at.isoformat(),
                "is_late": is_late,
            },
        )
        if is_late:
            _, created_restriction = record_strike(
                db,
                booking_id=active_booking.id,
                member_id=actor.id,
                strike_type="LATE_CANCELLATION",
                occurred_at=cancelled_at,
                decision_now=cancelled_at,
                correlation_id=request.state.correlation_id,
            )
            restriction_triggered = created_restriction is not None
            record_audit(
                db,
                actor_id=actor.id,
                actor_role=actor.role,
                action="BOOKING_LATE_CANCELLED",
                resource_type="BOOKING",
                resource_id=active_booking.id,
                correlation_id=request.state.correlation_id,
                reason="LATE_CANCELLATION",
                after_state={
                    "class_id": str(class_id),
                    "strike_recorded": True,
                    "restriction_triggered": restriction_triggered,
                },
            )
        released = True

    if restriction_triggered:
        try:
            release_restricted_member_holds_and_waitlist(db, actor.id, request.state.correlation_id)
        except Exception:
            pass
    if released:
        try:
            promote_waitlist_for_class(db, class_id, request.state.correlation_id)
        except Exception:
            pass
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
