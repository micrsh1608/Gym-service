from datetime import date
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .eligibility import ensure_eligible
from .errors import ApiError
from .models import Attendance
from .query import Database, Limit, Offset, total_rows
from .schemas import AttendanceView, CheckInRequest, Page, now_utc
from .security import Member, Staff

router = APIRouter(prefix="/api/attendance", tags=["Attendance"])
gym_timezone = ZoneInfo("Asia/Ho_Chi_Minh")


@router.post("/check-in", status_code=201)
def check_in(body: CheckInRequest, db: Database, actor: Staff, request: Request) -> AttendanceView:
    checked_in_at = now_utc()
    ensure_eligible(body.member_id, checked_in_at, request.state.correlation_id)
    with db.begin():
        record = db.scalar(
            insert(Attendance)
            .values(
                member_id=body.member_id,
                staff_id=actor.id,
                checked_in_at=checked_in_at,
                local_date=checked_in_at.astimezone(gym_timezone).date(),
            )
            .on_conflict_do_nothing(constraint="uq_attendance_member_date")
            .returning(Attendance)
        )
        if record is None:
            raise ApiError(409, "ALREADY_CHECKED_IN", "Hội viên đã check-in trong ngày.")
    return AttendanceView.model_validate(record)


@router.get("/me")
def my_attendance(db: Database, actor: Member, limit: Limit = 20, offset: Offset = 0) -> Page[AttendanceView]:
    return attendance_page(db, limit, offset, member_id=actor.id)


@router.get("")
def list_attendance(
    db: Database,
    _actor: Staff,
    date_filter: Annotated[date | None, Query(alias="date")] = None,
    member_id: UUID | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[AttendanceView]:
    return attendance_page(db, limit, offset, local_date=date_filter, member_id=member_id)


def attendance_page(
    db: Session,
    limit: int,
    offset: int,
    *,
    local_date: date | None = None,
    member_id: UUID | None = None,
) -> Page[AttendanceView]:
    statement = select(Attendance)
    if member_id is not None:
        statement = statement.where(Attendance.member_id == member_id)
    if local_date is not None:
        statement = statement.where(Attendance.local_date == local_date)
    rows = db.scalars(statement.order_by(Attendance.checked_in_at.desc(), Attendance.id).offset(offset).limit(limit))
    return Page[AttendanceView](
        items=[AttendanceView.model_validate(row) for row in rows],
        limit=limit,
        offset=offset,
        total=total_rows(db, statement),
    )
