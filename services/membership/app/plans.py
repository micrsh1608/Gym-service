from uuid import UUID

from fastapi import APIRouter, Header, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import record_audit
from .auth import SignedIn, read_principal, require_role
from .database import Database, Limit, Offset, paginate
from .errors import ApiError
from .models import Plan
from .schemas import Page, PlanBody, PlanPatch, PlanView


router = APIRouter(prefix="/api/plans")


def lock_plan(database: Session, plan_id: UUID) -> Plan:
    plan = database.scalar(select(Plan).where(Plan.id == plan_id).with_for_update())
    if plan is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy gói tập.")
    return plan


def plan_state(plan: Plan) -> dict[str, object]:
    return {
        "name": plan.name,
        "amount_vnd": plan.amount_vnd,
        "duration_days": plan.duration_days,
        "is_active": plan.is_active,
        "allows_gym": plan.allows_gym,
        "allows_group_classes": plan.allows_group_classes,
        "booking_advance_days": plan.booking_advance_days,
        "max_future_bookings": plan.max_future_bookings,
        "allows_waitlist": plan.allows_waitlist,
    }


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
def create_plan(body: PlanBody, request: Request, principal: SignedIn, database: Database) -> PlanView:
    require_role(principal, "ADMIN")
    plan = Plan(**body.model_dump())
    database.add(plan)
    database.flush()
    record_audit(
        database,
        actor_id=principal.user_id,
        actor_role=principal.role,
        action="PLAN_CREATED",
        resource_type="MEMBERSHIP_PLAN",
        resource_id=plan.id,
        correlation_id=request.state.correlation_id,
        after_state=plan_state(plan),
    )
    database.commit()
    return PlanView.model_validate(plan)


@router.patch("/{plan_id}")
def patch_plan(plan_id: UUID, body: PlanPatch, request: Request, principal: SignedIn, database: Database) -> PlanView:
    require_role(principal, "ADMIN")
    plan = lock_plan(database, plan_id)
    before = plan_state(plan)
    changes = body.model_dump(exclude_unset=True)
    final_active = changes.get("is_active", plan.is_active)
    final_gym = changes.get("allows_gym", plan.allows_gym)
    final_classes = changes.get("allows_group_classes", plan.allows_group_classes)
    if final_classes and not final_gym:
        raise ApiError(422, "VALIDATION_ERROR", "Quyền tham gia lớp nhóm yêu cầu quyền vào phòng tập.")
    if final_active and not final_gym:
        raise ApiError(422, "VALIDATION_ERROR", "Gói đang mở bán phải có tối thiểu quyền vào phòng tập.")

    if not final_classes:
        if (
            changes.get("booking_advance_days", 0) > 0
            or changes.get("max_future_bookings", 0) > 0
            or changes.get("allows_waitlist") is True
        ):
            raise ApiError(422, "VALIDATION_ERROR", "Gói không có quyền lớp nhóm không thể cấu hình hạn mức đặt lớp.")
        changes["booking_advance_days"] = 0
        changes["max_future_bookings"] = 0
        changes["allows_waitlist"] = False
    else:
        default_advance = plan.booking_advance_days if plan.booking_advance_days > 0 else 7
        default_cap = plan.max_future_bookings if plan.max_future_bookings > 0 else 3
        default_wl = plan.allows_waitlist if plan.allows_group_classes else True
        final_advance = changes.get("booking_advance_days", default_advance)
        final_cap = changes.get("max_future_bookings", default_cap)
        final_wl = changes.get("allows_waitlist", default_wl)
        if final_advance < 1 or final_cap < 1:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "Gói có quyền lớp nhóm phải có cửa sổ đặt trước >= 1 ngày và giới hạn lịch tương lai >= 1.",
            )
        changes["booking_advance_days"] = final_advance
        changes["max_future_bookings"] = final_cap
        changes["allows_waitlist"] = final_wl

    for field, value in changes.items():
        setattr(plan, field, value)
    record_audit(
        database,
        actor_id=principal.user_id,
        actor_role=principal.role,
        action="PLAN_UPDATED",
        resource_type="MEMBERSHIP_PLAN",
        resource_id=plan.id,
        correlation_id=request.state.correlation_id,
        before_state=before,
        after_state=plan_state(plan),
    )
    database.commit()
    return PlanView.model_validate(plan)


@router.delete("/{plan_id}", status_code=204)
def disable_plan(plan_id: UUID, request: Request, principal: SignedIn, database: Database) -> Response:
    require_role(principal, "ADMIN")
    plan = lock_plan(database, plan_id)
    before = plan_state(plan)
    plan.is_active = False
    record_audit(
        database,
        actor_id=principal.user_id,
        actor_role=principal.role,
        action="PLAN_DISABLED",
        resource_type="MEMBERSHIP_PLAN",
        resource_id=plan.id,
        correlation_id=request.state.correlation_id,
        before_state=before,
        after_state=plan_state(plan),
    )
    database.commit()
    return Response(status_code=204)
