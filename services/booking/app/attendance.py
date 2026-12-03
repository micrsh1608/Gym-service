from datetime import date, timedelta
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Request
from sqlalchemy import BigInteger, func, literal, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .audit import record_audit
from .eligibility import ensure_eligible
from .errors import ApiError, invalid_input, missing_resource
from .models import Attendance, Booking, ConsumedQrJti, GymClass, KioskDevice, OPEN_SESSION_PREDICATE
from .query import Database, Limit, Offset, total_rows
from .schemas import (
    AdminCloseSessionRequest,
    AttendanceView,
    CheckInRequest,
    CheckOutRequest,
    MemberOpenVisitView,
    MemberScanStatusView,
    Page,
    now_utc,
    stale_session_hours,
)
from .security import Member, Staff

router = APIRouter(prefix="/api/attendance", tags=["Attendance"])
gym_timezone = ZoneInfo("Asia/Ho_Chi_Minh")


def lock_member(db: Session, member_id: UUID) -> None:
    """Shared per-member PostgreSQL transaction advisory lock across Staff, Kiosk, and Booking flows."""
    lock_id = int.from_bytes(member_id.bytes[:8], byteorder="big", signed=True)
    db.execute(select(func.pg_advisory_xact_lock(literal(lock_id, type_=BigInteger))))


@router.post("/check-in", status_code=201)
def check_in(body: CheckInRequest, db: Database, actor: Staff, request: Request) -> AttendanceView:
    checked_in_at = now_utc()
    ensure_eligible(body.member_id, checked_in_at, request.state.correlation_id, purpose="GYM_ACCESS")
    with db.begin():
        lock_member(db, body.member_id)
        record = db.scalar(
            insert(Attendance)
            .values(
                member_id=body.member_id,
                staff_id=actor.id,
                check_in_source="STAFF",
                check_in_device_id=None,
                checked_in_at=checked_in_at,
                local_date=checked_in_at.astimezone(gym_timezone).date(),
            )
            .on_conflict_do_nothing(
                index_elements=[Attendance.member_id],
                index_where=text(OPEN_SESSION_PREDICATE),
            )
            .returning(Attendance)
        )
        if record is None:
            raise ApiError(409, "ALREADY_CHECKED_IN", "Hội viên đang có lượt tập chưa check-out.")
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="STAFF_MANUAL_CHECK_IN",
            resource_type="ATTENDANCE",
            resource_id=record.id,
            correlation_id=request.state.correlation_id,
            reason=body.reason,
            after_state={"member_id": str(body.member_id), "source": "STAFF"},
        )
    return AttendanceView.model_validate(record)


@router.post("/{attendance_id}/check-out")
def check_out(
    attendance_id: UUID,
    db: Database,
    actor: Staff,
    request: Request,
    body: CheckOutRequest | None = None,
) -> AttendanceView:
    with db.begin():
        member_id = db.scalar(select(Attendance.member_id).where(Attendance.id == attendance_id))
        if member_id is None:
            raise missing_resource()
        lock_member(db, member_id)
        record = db.scalar(select(Attendance).where(Attendance.id == attendance_id).with_for_update())
        if record is None:
            raise missing_resource()
        if record.legacy_record:
            raise ApiError(409, "GYM_SESSION_NOT_OPEN", "Lượt check-in lịch sử không có phiên đang mở.")
        if record.closure_kind in ("ADMIN_KNOWN_TIME", "ADMIN_UNKNOWN_TIME"):
            raise ApiError(409, "GYM_SESSION_NOT_OPEN", "Phiên tập đã được đóng bất thường trước đó.")
        if record.checked_out_at is None and record.closed_at is None:
            checked_out_at = now_utc()
            if checked_out_at < record.checked_in_at:
                raise ApiError(409, "GYM_SESSION_CLOCK_CONFLICT", "Giờ check-out chưa hợp lệ. Hãy thử lại.")
            record.checked_out_at = checked_out_at
            record.check_out_staff_id = actor.id
            record.check_out_source = "STAFF"
            record.check_out_device_id = None
            record.closed_at = checked_out_at
            record.closed_by = actor.id
            record.closure_kind = "NORMAL"
            record_audit(
                db,
                actor_id=actor.id,
                actor_role=actor.role,
                action="STAFF_MANUAL_CHECK_OUT",
                resource_type="ATTENDANCE",
                resource_id=record.id,
                correlation_id=request.state.correlation_id,
                reason=body.reason if body is not None else None,
                after_state={"member_id": str(record.member_id), "source": "STAFF", "checked_out_at": checked_out_at.isoformat()},
            )
    return AttendanceView.model_validate(record)


@router.post("/{attendance_id}/close")
def admin_close_session(
    attendance_id: UUID,
    body: AdminCloseSessionRequest,
    db: Database,
    actor: Staff,
    request: Request,
) -> AttendanceView:
    with db.begin():
        member_id = db.scalar(select(Attendance.member_id).where(Attendance.id == attendance_id))
        if member_id is None:
            raise missing_resource()
        lock_member(db, member_id)
        record = db.scalar(select(Attendance).where(Attendance.id == attendance_id).with_for_update())
        if record is None:
            raise missing_resource()
        if record.legacy_record or record.closed_at is not None or record.checked_out_at is not None:
            raise ApiError(409, "GYM_SESSION_NOT_OPEN", "Chỉ có thể đóng bất thường phiên tập đang mở.")

        now = now_utc()
        before = {
            "status": "OPEN",
            "checked_in_at": record.checked_in_at.isoformat(),
            "local_date": record.local_date.isoformat(),
        }
        if body.actual_checked_out_at is not None:
            if body.actual_checked_out_at < record.checked_in_at or body.actual_checked_out_at > now:
                raise invalid_input("Giờ ra thực tế phải nằm trong khoảng từ lúc check-in đến hiện tại.")
            record.closure_kind = "ADMIN_KNOWN_TIME"
            record.checked_out_at = body.actual_checked_out_at
            record.check_out_staff_id = actor.id
        else:
            record.closure_kind = "ADMIN_UNKNOWN_TIME"
            record.checked_out_at = None
            record.check_out_staff_id = None

        record.check_out_source = "STAFF"
        record.check_out_device_id = None
        record.closed_at = now
        record.closed_by = actor.id
        record.closure_reason = body.reason

        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="ATTENDANCE_ADMIN_CLOSED",
            resource_type="ATTENDANCE",
            resource_id=record.id,
            correlation_id=request.state.correlation_id,
            reason=body.reason,
            before_state=before,
            after_state={
                "status": "CLOSED",
                "closure_kind": record.closure_kind,
                "checked_out_at": record.checked_out_at.isoformat() if record.checked_out_at else None,
                "closed_at": record.closed_at.isoformat(),
            },
        )
    return AttendanceView.model_validate(record)


@router.get("/open")
def open_sessions(
    db: Database,
    _actor: Staff,
    member_id: UUID | None = None,
    stale_only: bool = False,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[AttendanceView]:
    return attendance_page(db, limit, offset, member_id=member_id, open_only=True, stale_only=stale_only)


@router.get("/me/scan-status")
def my_scan_status(
    db: Database,
    actor: Member,
    jti: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
) -> MemberScanStatusView:
    open_row = db.scalar(
        select(Attendance)
        .where(Attendance.member_id == actor.id, text(OPEN_SESSION_PREDICATE))
        .order_by(Attendance.checked_in_at.desc())
    )
    open_gym_visit = (
        MemberOpenVisitView(id=open_row.id, checked_in_at=open_row.checked_in_at)
        if open_row is not None
        else None
    )
    if not jti:
        return MemberScanStatusView(qr_status="PENDING", open_gym_visit=open_gym_visit)

    consumed = db.scalar(
        select(ConsumedQrJti).where(
            ConsumedQrJti.issuer == "gymflow-membership",
            ConsumedQrJti.jti == jti.strip(),
            ConsumedQrJti.member_id == actor.id,
        )
    )
    if consumed is None:
        return MemberScanStatusView(qr_status="PENDING", open_gym_visit=open_gym_visit)

    device = db.get(KioskDevice, consumed.device_id) if consumed.device_id else None
    device_name = device.name if device else None

    if consumed.purpose == "GYM_ACCESS":
        checked_in = db.scalar(
            select(Attendance).where(
                Attendance.member_id == actor.id,
                Attendance.checked_in_at == consumed.consumed_at,
            )
        )
        if checked_in is not None:
            return MemberScanStatusView(
                qr_status="CONSUMED",
                outcome="CHECKED_IN",
                occurred_at=consumed.consumed_at,
                device_name=device_name,
                message="Check-in thành công! Chúc bạn buổi tập hiệu quả.",
                open_gym_visit=open_gym_visit,
            )
        checked_out = db.scalar(
            select(Attendance).where(
                Attendance.member_id == actor.id,
                Attendance.checked_out_at == consumed.consumed_at,
            )
        )
        if checked_out is not None:
            return MemberScanStatusView(
                qr_status="CONSUMED",
                outcome="CHECKED_OUT",
                occurred_at=consumed.consumed_at,
                device_name=device_name,
                message="Check-out thành công! Hẹn gặp lại bạn.",
                open_gym_visit=open_gym_visit,
            )
        return MemberScanStatusView(
            qr_status="CONSUMED",
            outcome="REJECTED",
            occurred_at=consumed.consumed_at,
            device_name=device_name,
            message="Lượt quét vừa bị từ chối (quét quá nhanh). Vui lòng chờ vài giây rồi tạo mã QR mới.",
            open_gym_visit=open_gym_visit,
        )

    if consumed.purpose == "GROUP_CLASS":
        attended_row = db.execute(
            select(Booking, GymClass.name)
            .join(GymClass, GymClass.id == Booking.class_id)
            .where(Booking.member_id == actor.id, Booking.attended_at == consumed.consumed_at)
        ).first()
        if attended_row is not None:
            class_name = attended_row[1]
            return MemberScanStatusView(
                qr_status="CONSUMED",
                outcome="CLASS_ATTENDED",
                occurred_at=consumed.consumed_at,
                device_name=device_name,
                class_name=class_name,
                message=f"Điểm danh lớp {class_name} thành công!",
                open_gym_visit=open_gym_visit,
            )
        if device is not None and device.assigned_class_id is not None:
            already_row = db.execute(
                select(Booking, GymClass.name)
                .join(GymClass, GymClass.id == Booking.class_id)
                .where(
                    Booking.member_id == actor.id,
                    Booking.class_id == device.assigned_class_id,
                    Booking.status == "ATTENDED",
                )
            ).first()
            if already_row is not None:
                class_name = already_row[1]
                return MemberScanStatusView(
                    qr_status="CONSUMED",
                    outcome="ALREADY_ATTENDED",
                    occurred_at=consumed.consumed_at,
                    device_name=device_name,
                    class_name=class_name,
                    message=f"Bạn đã được điểm danh lớp {class_name} trước đó.",
                    open_gym_visit=open_gym_visit,
                )
        return MemberScanStatusView(
            qr_status="CONSUMED",
            outcome="REJECTED",
            occurred_at=consumed.consumed_at,
            device_name=device_name,
            message="Mã QR đã được quét nhưng chưa ghi nhận điểm danh. Vui lòng kiểm tra lịch đặt lớp.",
            open_gym_visit=open_gym_visit,
        )

    return MemberScanStatusView(
        qr_status="CONSUMED",
        outcome="REJECTED",
        occurred_at=consumed.consumed_at,
        device_name=device_name,
        message="Mã QR đã được sử dụng.",
        open_gym_visit=open_gym_visit,
    )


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
    open_only: bool = False,
    stale_only: bool = False,
) -> Page[AttendanceView]:
    statement = select(Attendance)
    if member_id is not None:
        statement = statement.where(Attendance.member_id == member_id)
    if local_date is not None:
        statement = statement.where(Attendance.local_date == local_date)
    if open_only or stale_only:
        statement = statement.where(text(OPEN_SESSION_PREDICATE))
    if stale_only:
        now = now_utc()
        today_vn = now.astimezone(gym_timezone).date()
        cutoff = now - timedelta(hours=stale_session_hours())
        statement = statement.where(or_(Attendance.local_date < today_vn, Attendance.checked_in_at <= cutoff))
    rows = db.scalars(statement.order_by(Attendance.checked_in_at.desc(), Attendance.id).offset(offset).limit(limit))
    return Page[AttendanceView](
        items=[AttendanceView.model_validate(row) for row in rows],
        limit=limit,
        offset=offset,
        total=total_rows(db, statement),
    )
