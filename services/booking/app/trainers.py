from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Request
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from .audit import record_audit
from .errors import ApiError, missing_resource
from .models import GymClass, Trainer
from .query import Database, Limit, Offset, total_rows
from .schemas import Page, TrainerCreate, TrainerUpdate, TrainerView, now_utc
from .security import Actor, Admin, Authenticated, require_role


router = APIRouter(prefix="/api/trainers", tags=["Trainers"])


def trainer_view(trainer: Trainer, actor: Actor) -> TrainerView:
    view = TrainerView(
        id=trainer.id,
        trainer_code=trainer.trainer_code,
        full_name=trainer.full_name,
        specialization=trainer.specialization,
        bio=trainer.bio,
        is_active=trainer.is_active,
        avatar_url=f"/api/trainers/{trainer.id}/avatar" if trainer.avatar_object_key else None,
    )
    if actor.role != "MEMBER":
        view.phone = trainer.phone
    return view


def lock_trainers(db: Session, *trainer_ids: UUID) -> dict[UUID, Trainer]:
    ids = set(trainer_ids)
    trainers = db.scalars(
        select(Trainer).where(Trainer.id.in_(ids)).order_by(Trainer.id).with_for_update()
        .execution_options(populate_existing=True),
    ).all()
    if len(trainers) != len(ids):
        raise missing_resource()
    return {trainer.id: trainer for trainer in trainers}


@router.get("", response_model_exclude_unset=True)
def list_trainers(
    db: Database,
    actor: Authenticated,
    include_inactive: bool = False,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[TrainerView]:
    statement = select(Trainer)
    if include_inactive:
        require_role(actor, "STAFF", "ADMIN")
    else:
        statement = statement.where(Trainer.is_active.is_(True))
    if q and (search := q.strip()):
        statement = statement.where(or_(
            Trainer.full_name.icontains(search, autoescape=True),
            Trainer.specialization.icontains(search, autoescape=True),
            Trainer.trainer_code.icontains(search, autoescape=True),
        ))
    rows = db.scalars(statement.order_by(Trainer.full_name, Trainer.id).offset(offset).limit(limit)).all()
    return Page(items=[trainer_view(row, actor) for row in rows], total=total_rows(db, statement), offset=offset, limit=limit)


@router.get("/{trainer_id}", response_model_exclude_unset=True)
def get_trainer(trainer_id: UUID, db: Database, actor: Authenticated) -> TrainerView:
    trainer = db.get(Trainer, trainer_id)
    if trainer is None or (actor.role == "MEMBER" and not trainer.is_active):
        raise missing_resource()
    return trainer_view(trainer, actor)


def trainer_audit_state(trainer: Trainer) -> dict[str, object]:
    return {
        "trainer_code": trainer.trainer_code,
        "full_name": trainer.full_name,
        "specialization": trainer.specialization,
        "phone": trainer.phone,
        "is_active": trainer.is_active,
    }


@router.post("", status_code=201)
def create_trainer(body: TrainerCreate, db: Database, actor: Admin, request: Request) -> TrainerView:
    identifier = uuid4()
    trainer = Trainer(id=identifier, trainer_code=f"TR{identifier.hex[:18].upper()}", **body.model_dump())
    with db.begin():
        db.add(trainer)
        db.flush()
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="TRAINER_CREATED",
            resource_type="TRAINER",
            resource_id=trainer.id,
            correlation_id=request.state.correlation_id,
            after_state=trainer_audit_state(trainer),
        )
    return trainer_view(trainer, actor)


@router.patch("/{trainer_id}")
def update_trainer(trainer_id: UUID, body: TrainerUpdate, db: Database, actor: Admin, request: Request) -> TrainerView:
    changes = body.model_dump(exclude_unset=True)
    with db.begin():
        trainer = lock_trainers(db, trainer_id)[trainer_id]
        before = trainer_audit_state(trainer)
        now = now_utc()
        if trainer.is_active and changes.get("is_active") is False:
            assigned = db.scalar(select(GymClass.id).where(
                GymClass.trainer_id == trainer_id, GymClass.status == "SCHEDULED", GymClass.ends_at > now,
            ).limit(1))
            if assigned is not None:
                raise ApiError(409, "TRAINER_HAS_FUTURE_CLASSES", "Hãy đổi huấn luyện viên hoặc hủy các lớp sắp tới trước.")
        for field, value in changes.items():
            setattr(trainer, field, value)
        if "full_name" in changes and trainer.full_name != before["full_name"]:
            db.execute(
                update(GymClass)
                .where(
                    GymClass.trainer_id == trainer_id,
                    GymClass.status == "SCHEDULED",
                    GymClass.ends_at > now,
                )
                .values(instructor=trainer.full_name)
            )
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="TRAINER_UPDATED",
            resource_type="TRAINER",
            resource_id=trainer.id,
            correlation_id=request.state.correlation_id,
            before_state=before,
            after_state=trainer_audit_state(trainer),
        )
    return trainer_view(trainer, actor)
