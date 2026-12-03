from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .audit import record_audit
from .errors import ApiError, missing_resource
from .models import GymClass, TrainingRoom
from .query import Database, Limit, Offset, total_rows
from .schemas import Page, RoomCreate, RoomUpdate, RoomView, now_utc
from .security import Admin, Authenticated, require_role

router = APIRouter(prefix="/api/rooms", tags=["Training rooms"])


def lock_rooms(db: Session, *room_ids: UUID) -> dict[UUID, TrainingRoom]:
    ids = {room_id for room_id in room_ids if room_id is not None}
    if not ids:
        return {}
    rooms = db.scalars(
        select(TrainingRoom)
        .where(TrainingRoom.id.in_(ids))
        .order_by(TrainingRoom.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    if len(rooms) != len(ids):
        raise missing_resource()
    return {room.id: room for room in rooms}


@router.get("")
def list_rooms(
    db: Database,
    actor: Authenticated,
    include_inactive: bool = False,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[RoomView]:
    statement = select(TrainingRoom)
    if include_inactive:
        require_role(actor, "STAFF", "ADMIN")
    else:
        statement = statement.where(TrainingRoom.is_active.is_(True))
    if q and (search := q.strip()):
        statement = statement.where(or_(
            TrainingRoom.name.icontains(search, autoescape=True),
            TrainingRoom.description.icontains(search, autoescape=True),
        ))
    rows = db.scalars(statement.order_by(TrainingRoom.name, TrainingRoom.id).offset(offset).limit(limit)).all()
    return Page[RoomView](
        items=[RoomView.model_validate(row) for row in rows],
        limit=limit,
        offset=offset,
        total=total_rows(db, statement),
    )


@router.get("/{room_id}")
def get_room(room_id: UUID, db: Database, actor: Authenticated) -> RoomView:
    room = db.get(TrainingRoom, room_id)
    if room is None or (actor.role == "MEMBER" and not room.is_active):
        raise missing_resource()
    return RoomView.model_validate(room)


@router.post("", status_code=201)
def create_room(body: RoomCreate, db: Database, actor: Admin, request: Request) -> RoomView:
    room = TrainingRoom(**body.model_dump())
    try:
        with db.begin():
            existing = db.scalar(select(TrainingRoom.id).where(func.lower(TrainingRoom.name) == body.name.lower()))
            if existing is not None:
                raise ApiError(409, "ROOM_NAME_TAKEN", "Tên phòng tập đã tồn tại.")
            db.add(room)
            db.flush()
            record_audit(
                db,
                actor_id=actor.id,
                actor_role=actor.role,
                action="ROOM_CREATED",
                resource_type="TRAINING_ROOM",
                resource_id=room.id,
                correlation_id=request.state.correlation_id,
                after_state={"name": room.name, "capacity": room.capacity, "is_active": room.is_active},
            )
    except IntegrityError as exc:
        raise ApiError(409, "ROOM_NAME_TAKEN", "Tên phòng tập đã tồn tại.") from exc
    return RoomView.model_validate(room)


@router.patch("/{room_id}")
def update_room(room_id: UUID, body: RoomUpdate, db: Database, actor: Admin, request: Request) -> RoomView:
    changes = body.model_dump(exclude_unset=True)
    try:
        with db.begin():
            room = lock_rooms(db, room_id)[room_id]
            before = {"name": room.name, "capacity": room.capacity, "is_active": room.is_active}
            if "name" in changes and changes["name"].lower() != room.name.lower():
                conflict = db.scalar(
                    select(TrainingRoom.id).where(
                        func.lower(TrainingRoom.name) == changes["name"].lower(),
                        TrainingRoom.id != room.id,
                    )
                )
                if conflict is not None:
                    raise ApiError(409, "ROOM_NAME_TAKEN", "Tên phòng tập đã tồn tại.")

            now = now_utc()
            if room.is_active and changes.get("is_active") is False:
                assigned = db.scalar(
                    select(GymClass.id).where(
                        GymClass.room_id == room.id,
                        GymClass.status == "SCHEDULED",
                        GymClass.ends_at > now,
                    ).limit(1)
                )
                if assigned is not None:
                    raise ApiError(
                        409,
                        "ROOM_HAS_FUTURE_CLASSES",
                        "Hãy chuyển phòng hoặc hủy các lớp đang diễn ra/sắp tới trước khi ngừng hoạt động phòng.",
                    )

            new_capacity = changes.get("capacity", room.capacity)
            if new_capacity < room.capacity:
                oversized = db.scalar(
                    select(GymClass.id).where(
                        GymClass.room_id == room.id,
                        GymClass.status == "SCHEDULED",
                        GymClass.ends_at > now,
                        GymClass.capacity > new_capacity,
                    ).limit(1)
                )
                if oversized is not None:
                    raise ApiError(
                        409,
                        "ROOM_CAPACITY_CONFLICT",
                        "Không thể giảm sức chứa phòng thấp hơn sức chứa của lớp đã lên lịch.",
                    )

            for field, value in changes.items():
                setattr(room, field, value)
            record_audit(
                db,
                actor_id=actor.id,
                actor_role=actor.role,
                action="ROOM_UPDATED",
                resource_type="TRAINING_ROOM",
                resource_id=room.id,
                correlation_id=request.state.correlation_id,
                before_state=before,
                after_state={"name": room.name, "capacity": room.capacity, "is_active": room.is_active},
            )
    except IntegrityError as exc:
        raise ApiError(409, "ROOM_NAME_TAKEN", "Tên phòng tập đã tồn tại.") from exc
    return RoomView.model_validate(room)
