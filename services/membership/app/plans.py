from uuid import UUID

from fastapi import APIRouter, Header, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import SignedIn, read_principal, require_role
from .database import Database, Limit, Offset, paginate
from .errors import ApiError
from .models import Plan
from .schemas import Page, PlanBody, PlanPatch, PlanView


router = APIRouter(prefix="/api/plans")


def find_plan(database: Session, plan_id: UUID) -> Plan:
    plan = database.get(Plan, plan_id)
    if plan is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy gói tập.")
    return plan


@router.get("")
def list_plans(
    request: Request,
    database: Database,
    include_inactive: bool = False,
    limit: Limit = 20,
    offset: Offset = 0,
    authorization: str | None = Header(default=None),
) -> Page[PlanView]:
    statement = select(Plan).order_by(Plan.name, Plan.id)
    if include_inactive:
        require_role(read_principal(request, authorization), "ADMIN")
    else:
        statement = statement.where(Plan.is_active.is_(True))
    plans, total = paginate(database, statement, limit, offset)
    return Page(items=[PlanView.model_validate(plan) for plan in plans], limit=limit, offset=offset, total=total)


@router.post("", status_code=201)
def create_plan(body: PlanBody, principal: SignedIn, database: Database) -> PlanView:
    require_role(principal, "ADMIN")
    plan = Plan(**body.model_dump())
    database.add(plan)
    database.commit()
    return PlanView.model_validate(plan)


@router.patch("/{plan_id}")
def patch_plan(plan_id: UUID, body: PlanPatch, principal: SignedIn, database: Database) -> PlanView:
    require_role(principal, "ADMIN")
    plan = find_plan(database, plan_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(plan, field, value)
    database.commit()
    return PlanView.model_validate(plan)


@router.delete("/{plan_id}", status_code=204)
def disable_plan(plan_id: UUID, principal: SignedIn, database: Database) -> Response:
    require_role(principal, "ADMIN")
    plan = find_plan(database, plan_id)
    plan.is_active = False
    database.commit()
    return Response(status_code=204)
