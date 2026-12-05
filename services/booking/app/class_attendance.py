from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .attendance import lock_member
from .audit import record_audit
from .classes import booked_count, class_unavailable, class_view, lock_class
from .errors import ApiError, missing_resource
from .models import Booking, BookingHold, ClassWaitlistEntry, GymClass, TrainingRoom
from .outbox import enqueue_booking_event
from .query import Database
from .schemas import (
    AttendanceCorrectionRequest,
    BookingView,
    ClassIncidentRequest,
    ClassView,
    CompleteClassRequest,
    MarkAttendanceRequest,
    now_utc,
)
from .security import Admin, Staff
from .strikes import (
    record_strike,
    release_restricted_member_holds_and_waitlist,
    sync_strike_on_attendance_correction,
)


router = APIRouter(prefix="/api/classes", tags=["Class attendance"])


def finalize_class_completion(
    db: Session,
    class_id: UUID,
    *,
    actor_id: UUID | None,
    actor_role: Literal["STAFF", "ADMIN", "SYSTEM"],
    correlation_id: str,
    allow_auto_review_guard: bool,
    waive_no_show_strikes: bool = False,
    reason: str | None = None,
    now_override: datetime | None = None,
) -> tuple[GymClass, str | None, Literal["ALREADY_COMPLETED", "SKIPPED", "NEEDS_REVIEW", "COMPLETED"]]:
    """Shared idempotent class finalization used by both Staff/Admin and the SYSTEM worker.

    Strictly acquires locks in lock_member(sorted member_ids) -> lock_class(class_id) order
    so automatic completion can never deadlock with concurrent booking, cancellation, or waitlist promotion.
    """
    restricted_member_ids: list[UUID] = []
    gym_class: GymClass | None = None
    rname: str | None = None
    outcome: Literal["ALREADY_COMPLETED", "SKIPPED", "NEEDS_REVIEW", "COMPLETED"] = "SKIPPED"

    for attempt in range(3):
        with db.begin():
            pending_member_ids = sorted(
                set(
                    db.scalars(
                        select(Booking.member_id).where(
                            Booking.class_id == class_id,
                            Booking.status == "BOOKED",
                        )
                    ).all()
                ),
                key=str,
            )

        retry_needed = False
        with db.begin():
            for mid in pending_member_ids:
                lock_member(db, mid)
            gym_class = lock_class(db, class_id)
            rname = (
                db.scalar(select(TrainingRoom.name).where(TrainingRoom.id == gym_class.room_id))
                if gym_class.room_id
                else None
            )
            if gym_class.status == "COMPLETED":
                return gym_class, rname, "ALREADY_COMPLETED"

            completed_at = now_override if now_override is not None else now_utc()
            if gym_class.status != "SCHEDULED" or completed_at < gym_class.ends_at:
                if allow_auto_review_guard:
                    return gym_class, rname, "SKIPPED"
                raise class_unavailable()

            pending_bookings = list(
                db.scalars(
                    select(Booking)
                    .where(Booking.class_id == class_id, Booking.status == "BOOKED")
                    .order_by(Booking.member_id.asc(), Booking.id.asc())
                    .with_for_update()
                )
            )
            actual_member_ids = {b.member_id for b in pending_bookings}
            if not actual_member_ids.issubset(set(pending_member_ids)):
                retry_needed = True
            else:
                db.execute(
                    update(BookingHold)
                    .where(BookingHold.class_id == class_id, BookingHold.status == "ACTIVE")
                    .values(status="EXPIRED", resolved_at=completed_at)
                )
                db.execute(
                    update(ClassWaitlistEntry)
                    .where(
                        ClassWaitlistEntry.class_id == class_id,
                        ClassWaitlistEntry.status.in_(("WAITING", "OFFERED")),
                    )
                    .values(status="EXPIRED", closed_at=completed_at)
                )

                attended_count = (
                    db.scalar(
                        select(func.count(Booking.id)).where(
                            Booking.class_id == class_id,
                            Booking.status == "ATTENDED",
                        )
                    )
                    or 0
                )

                # Guard against unfair automatic NO_SHOW strikes when an incident was reported
                # or when no attendance evidence exists at all for a class with pending bookings.
                if allow_auto_review_guard and (
                    gym_class.has_attendance_incident or (len(pending_bookings) > 0 and attended_count == 0)
                ):
                    review_reason = (
                        "INCIDENT_REPORTED" if gym_class.has_attendance_incident else "NO_ATTENDANCE_EVIDENCE"
                    )
                    if gym_class.finalization_status != "NEEDS_REVIEW" or gym_class.review_reason != review_reason:
                        gym_class.finalization_status = "NEEDS_REVIEW"
                        gym_class.review_reason = review_reason
                        enqueue_booking_event(
                            db,
                            event_type="booking.class.needs_review",
                            dedup_key=f"class:{gym_class.id}:v{gym_class.schedule_version}:review:{review_reason}",
                            correlation_id=correlation_id,
                            occurred_at=completed_at,
                            data={
                                "class_id": str(gym_class.id),
                                "class_name": gym_class.name,
                                "starts_at": gym_class.starts_at.isoformat(),
                                "ends_at": gym_class.ends_at.isoformat(),
                                "review_reason": review_reason,
                                "pending_count": len(pending_bookings),
                                "attended_count": attended_count,
                            },
                        )
                        record_audit(
                            db,
                            actor_id=None,
                            actor_role="SYSTEM",
                            action="CLASS_NEEDS_REVIEW",
                            resource_type="GYM_CLASS",
                            resource_id=gym_class.id,
                            correlation_id=correlation_id,
                            reason=review_reason,
                            after_state={
                                "finalization_status": "NEEDS_REVIEW",
                                "pending_count": len(pending_bookings),
                                "attended_count": attended_count,
                                "has_attendance_incident": gym_class.has_attendance_incident,
                            },
                        )
                    return gym_class, rname, "NEEDS_REVIEW"

                gym_class.status = "COMPLETED"
                gym_class.completed_at = completed_at
                gym_class.finalization_status = "FINALIZED"
                gym_class.finalized_by_role = actor_role
                gym_class.review_reason = None

                is_system = actor_role == "SYSTEM"
                for booking in pending_bookings:
                    booking.status = "NO_SHOW"
                    booking.marked_at = completed_at
                    booking.marked_by = None if is_system else actor_id
                    booking.attendance_source = "SYSTEM" if is_system else "STAFF"
                    booking.attendance_device_id = None
                    if not waive_no_show_strikes:
                        _, created_restriction = record_strike(
                            db,
                            booking_id=booking.id,
                            member_id=booking.member_id,
                            strike_type="NO_SHOW",
                            occurred_at=gym_class.ends_at,
                            decision_now=completed_at,
                            correlation_id=correlation_id,
                        )
                        if created_restriction is not None and booking.member_id not in restricted_member_ids:
                            restricted_member_ids.append(booking.member_id)

                record_audit(
                    db,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    action="CLASS_COMPLETED",
                    resource_type="GYM_CLASS",
                    resource_id=gym_class.id,
                    correlation_id=correlation_id,
                    reason=reason,
                    after_state={
                        "finalization_status": "FINALIZED",
                        "finalized_by_role": actor_role,
                        "no_show_count": len(pending_bookings),
                        "attended_count": attended_count,
                        "waive_no_show_strikes": waive_no_show_strikes,
                    },
                )
                outcome = "COMPLETED"

        if not retry_needed:
            break
    else:
        raise ApiError(409, "CLASS_UNAVAILABLE", "Danh sách lớp đang thay đổi đồng thời. Vui lòng thử lại.")

    for mid in restricted_member_ids:
        try:
            release_restricted_member_holds_and_waitlist(db, mid, correlation_id)
        except Exception:
            pass

    assert gym_class is not None
    return gym_class, rname, outcome


@router.patch("/{class_id}/bookings/{booking_id}/attendance")
def mark_attendance(
    class_id: UUID, booking_id: UUID, body: MarkAttendanceRequest, db: Database, actor: Staff,
) -> BookingView:
    with db.begin():
        gym_class = lock_class(db, class_id)
        marked_at = now_utc()
        if gym_class.status != "SCHEDULED" or marked_at < gym_class.starts_at:
            raise class_unavailable()
        booking = db.scalar(select(Booking).where(Booking.id == booking_id, Booking.class_id == class_id).with_for_update())
        if booking is None:
            raise missing_resource()
        if booking.status == body.status:
            return BookingView.model_validate(booking)
        if booking.status != "BOOKED":
            raise ApiError(409, "BOOKING_NOT_MARKABLE", "Không thể điểm danh lượt đặt đã hủy hoặc đã chốt.")
        booking.status = body.status
        booking.attended_at = marked_at
        booking.marked_at = marked_at
        booking.marked_by = actor.id
        booking.attendance_source = "STAFF"
        booking.attendance_device_id = None
    return BookingView.model_validate(booking)


@router.post("/{class_id}/bookings/{booking_id}/attendance/correction")
def correct_attendance(
    class_id: UUID,
    booking_id: UUID,
    body: AttendanceCorrectionRequest,
    db: Database,
    actor: Admin,
    request: Request,
) -> BookingView:
    with db.begin():
        target_member_id = db.scalar(
            select(Booking.member_id).where(Booking.id == booking_id, Booking.class_id == class_id)
        )
    if target_member_id is None:
        raise missing_resource()

    with db.begin():
        # Consistent global lock order: member lock BEFORE class lock.
        lock_member(db, target_member_id)
        gym_class = lock_class(db, class_id)
        now = now_utc()
        if gym_class.status == "CANCELLED" or (gym_class.status == "SCHEDULED" and now < gym_class.starts_at):
            raise class_unavailable()
        booking = db.scalar(
            select(Booking).where(Booking.id == booking_id, Booking.class_id == class_id).with_for_update()
        )
        if booking is None or booking.member_id != target_member_id:
            raise missing_resource()
        if booking.status not in ("ATTENDED", "NO_SHOW"):
            raise ApiError(
                409,
                "BOOKING_NOT_CORRECTABLE",
                "Chỉ có thể điều chỉnh giữa CÓ MẶT và VẮNG cho lượt đặt đã được điểm danh hoặc chốt lớp.",
            )
        if booking.status == body.status:
            return BookingView.model_validate(booking)

        before = {
            "status": booking.status,
            "attended_at": booking.attended_at.isoformat() if booking.attended_at else None,
            "marked_by": str(booking.marked_by) if booking.marked_by else None,
            "marked_at": booking.marked_at.isoformat() if booking.marked_at else None,
        }
        booking.status = body.status
        booking.attended_at = now if body.status == "ATTENDED" else None
        booking.marked_at = now
        booking.marked_by = actor.id
        booking.attendance_source = "STAFF"
        booking.attendance_device_id = None
        sync_strike_on_attendance_correction(
            db,
            booking=booking,
            gym_class=gym_class,
            new_status=body.status,
            actor_id=actor.id,
            reason=body.reason,
            now=now,
            correlation_id=request.state.correlation_id,
        )
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="CLASS_ATTENDANCE_CORRECTED",
            resource_type="BOOKING",
            resource_id=booking.id,
            correlation_id=request.state.correlation_id,
            reason=body.reason,
            before_state=before,
            after_state={
                "class_id": str(class_id),
                "member_id": str(booking.member_id),
                "status": booking.status,
                "attended_at": booking.attended_at.isoformat() if booking.attended_at else None,
                "marked_by": str(actor.id),
                "marked_at": now.isoformat(),
            },
        )
    return BookingView.model_validate(booking)


@router.post("/{class_id}/incident")
def report_class_incident(
    class_id: UUID,
    body: ClassIncidentRequest,
    db: Database,
    actor: Staff,
    request: Request,
) -> ClassView:
    with db.begin():
        gym_class = lock_class(db, class_id)
        rname = (
            db.scalar(select(TrainingRoom.name).where(TrainingRoom.id == gym_class.room_id))
            if gym_class.room_id
            else None
        )
        if gym_class.status != "SCHEDULED":
            raise class_unavailable()
        now = now_utc()
        gym_class.has_attendance_incident = True
        gym_class.incident_note = body.note
        gym_class.incident_reported_at = now
        gym_class.incident_reported_by = actor.id
        if now >= gym_class.ends_at:
            gym_class.finalization_status = "NEEDS_REVIEW"
            gym_class.review_reason = "INCIDENT_REPORTED"
            pending_count = (
                db.scalar(
                    select(func.count(Booking.id)).where(
                        Booking.class_id == class_id,
                        Booking.status == "BOOKED",
                    )
                )
                or 0
            )
            enqueue_booking_event(
                db,
                event_type="booking.class.needs_review",
                dedup_key=f"class:{gym_class.id}:v{gym_class.schedule_version}:review:INCIDENT_REPORTED",
                correlation_id=request.state.correlation_id,
                occurred_at=now,
                data={
                    "class_id": str(gym_class.id),
                    "class_name": gym_class.name,
                    "starts_at": gym_class.starts_at.isoformat(),
                    "ends_at": gym_class.ends_at.isoformat(),
                    "review_reason": "INCIDENT_REPORTED",
                    "pending_count": pending_count,
                },
            )
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="CLASS_INCIDENT_REPORTED",
            resource_type="GYM_CLASS",
            resource_id=gym_class.id,
            correlation_id=request.state.correlation_id,
            reason=body.note,
            after_state={
                "has_attendance_incident": True,
                "finalization_status": gym_class.finalization_status,
                "review_reason": gym_class.review_reason,
            },
        )
        return class_view(gym_class, booked_count(db, class_id), rname)


@router.post("/{class_id}/complete")
def complete_class(
    class_id: UUID,
    db: Database,
    actor: Staff,
    request: Request,
    body: CompleteClassRequest | None = None,
) -> ClassView:
    actor_role: Literal["STAFF", "ADMIN"] = "ADMIN" if actor.role == "ADMIN" else "STAFF"
    gym_class, rname, _ = finalize_class_completion(
        db,
        class_id,
        actor_id=actor.id,
        actor_role=actor_role,
        correlation_id=request.state.correlation_id,
        allow_auto_review_guard=False,
        waive_no_show_strikes=body.waive_no_show_strikes if body is not None else False,
        reason=body.reason if body is not None else None,
    )
    with db.begin():
        return class_view(gym_class, booked_count(db, class_id), rname)
