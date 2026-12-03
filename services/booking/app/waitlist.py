"""FIFO class waitlist, timed seat holds, quota enforcement, and deadlock-free promotion logic."""

from datetime import datetime, timedelta
import os
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .attendance import lock_member
from .audit import record_audit
from .eligibility import Eligibility, enforce_booking_advance_window, ensure_eligible
from .errors import ApiError, missing_resource
from .models import Booking, BookingHold, COUNTED_BOOKING_STATUSES, ClassWaitlistEntry, GymClass
from .outbox import enqueue_booking_event
from .query import Database
from .schemas import (
    BookingView,
    EmptyBody,
    ReclaimBookingRequest,
    StandbyCheckInRequest,
    StandbyReleaseRequest,
    WaitlistStatusView,
)
from .security import Member, Staff
from .strikes import db_now, ensure_not_restricted, get_active_restriction


router = APIRouter(prefix="/api/classes", tags=["Waitlist & Holds"])

DEFAULT_HOLD_TTL_MINUTES = 10
OFFER_CUTOFF_MINUTES = 15
MIN_OFFER_RESPONSE_MINUTES = 2
STANDBY_CHECKIN_EARLY_MINUTES = 15
STANDBY_RELEASE_BEFORE_START_MINUTES = 5


def hold_ttl_minutes() -> int:
    raw = os.environ.get("WAITLIST_HOLD_TTL_MINUTES", "").strip()
    if not raw:
        return DEFAULT_HOLD_TTL_MINUTES
    try:
        return max(1, min(60, int(raw)))
    except ValueError:
        return DEFAULT_HOLD_TTL_MINUTES


def standby_release_enabled() -> bool:
    return os.environ.get("CLASS_STANDBY_RELEASE_ENABLED", "false").strip().lower() in {"1", "true", "yes"}


def active_hold_count(db: Session, class_id: UUID, now: datetime) -> int:
    return (
        db.scalar(
            select(func.count(BookingHold.id)).where(
                BookingHold.class_id == class_id,
                BookingHold.status == "ACTIVE",
                BookingHold.expires_at > now,
            )
        )
        or 0
    )


def waiting_count(db: Session, class_id: UUID) -> int:
    return (
        db.scalar(
            select(func.count(ClassWaitlistEntry.id)).where(
                ClassWaitlistEntry.class_id == class_id,
                ClassWaitlistEntry.status == "WAITING",
            )
        )
        or 0
    )


def occupied_seat_count(db: Session, class_id: UUID, now: datetime) -> int:
    booked = (
        db.scalar(
            select(func.count(Booking.id)).where(
                Booking.class_id == class_id,
                Booking.status.in_(COUNTED_BOOKING_STATUSES),
            )
        )
        or 0
    )
    return booked + active_hold_count(db, class_id, now)


def count_member_future_slots(
    db: Session,
    member_id: UUID,
    now: datetime,
    *,
    exclude_hold_id: UUID | None = None,
) -> tuple[int, int]:
    """Count future BOOKED classes and unexpired ACTIVE holds for a member across all classes."""
    future_booked = (
        db.scalar(
            select(func.count(Booking.id))
            .join(GymClass, Booking.class_id == GymClass.id)
            .where(
                Booking.member_id == member_id,
                Booking.status == "BOOKED",
                GymClass.status == "SCHEDULED",
                GymClass.starts_at > now,
            )
        )
        or 0
    )
    hold_stmt = (
        select(func.count(BookingHold.id))
        .join(GymClass, BookingHold.class_id == GymClass.id)
        .where(
            BookingHold.member_id == member_id,
            BookingHold.status == "ACTIVE",
            BookingHold.expires_at > now,
            GymClass.status == "SCHEDULED",
            GymClass.starts_at > now,
        )
    )
    if exclude_hold_id is not None:
        hold_stmt = hold_stmt.where(BookingHold.id != exclude_hold_id)
    future_holds = db.scalar(hold_stmt) or 0
    return future_booked, future_holds


def enforce_future_booking_limit(
    db: Session,
    member_id: UUID,
    entitlement: Eligibility,
    now: datetime,
    *,
    exclude_hold_id: UUID | None = None,
) -> None:
    if entitlement.max_future_bookings is None:
        return
    if entitlement.max_future_bookings <= 0:
        raise ApiError(403, "MEMBERSHIP_BENEFIT_REQUIRED", "Gói tập hiện tại không hỗ trợ đặt lớp nhóm.")
    future_booked, future_holds = count_member_future_slots(
        db, member_id, now, exclude_hold_id=exclude_hold_id
    )
    current = future_booked + future_holds
    if current >= entitlement.max_future_bookings:
        raise ApiError(
            409,
            "FUTURE_BOOKING_LIMIT",
            f"Bạn đã sử dụng {current}/{entitlement.max_future_bookings} suất lớp tương lai theo gói hiện tại.",
            data={
                "limit": entitlement.max_future_bookings,
                "current": current,
                "future_booked": future_booked,
                "active_holds": future_holds,
            },
        )


def expire_overdue_holds_for_class(
    db: Session,
    class_id: UUID,
    now: datetime,
    correlation_id: str,
) -> int:
    """Expire overdue ACTIVE holds for a class inside an already-locked class transaction."""
    overdue = list(
        db.scalars(
            select(BookingHold)
            .where(
                BookingHold.class_id == class_id,
                BookingHold.status == "ACTIVE",
                BookingHold.expires_at <= now,
            )
            .with_for_update()
        )
    )
    for hold in overdue:
        hold.status = "EXPIRED"
        hold.resolved_at = now
        entry = db.scalar(
            select(ClassWaitlistEntry)
            .where(ClassWaitlistEntry.id == hold.waitlist_entry_id)
            .with_for_update()
        )
        if entry is not None and entry.status == "OFFERED":
            entry.status = "EXPIRED"
            entry.closed_at = now
        record_audit(
            db,
            actor_id=None,
            actor_role="SYSTEM",
            action="WAITLIST_HOLD_EXPIRED",
            resource_type="BOOKING_HOLD",
            resource_id=hold.id,
            correlation_id=correlation_id,
            after_state={"class_id": str(class_id), "member_id": str(hold.member_id), "status": "EXPIRED"},
        )
        cls_name = db.scalar(select(GymClass.name).where(GymClass.id == class_id)) or "Lớp nhóm"
        enqueue_booking_event(
            db,
            event_type="booking.waitlist.closed",
            dedup_key=f"hold:{hold.id}:EXPIRED",
            correlation_id=correlation_id,
            occurred_at=now,
            data={
                "member_id": str(hold.member_id),
                "class_id": str(class_id),
                "class_name": cls_name,
                "hold_id": str(hold.id),
                "terminal_status": "EXPIRED",
                "reason": "HOLD_EXPIRED",
            },
        )
    return len(overdue)


def _member_has_schedule_conflict(
    db: Session,
    member_id: UUID,
    starts_at: datetime,
    ends_at: datetime,
    *,
    exclude_class_id: UUID | None = None,
) -> bool:
    stmt = (
        select(Booking.id)
        .join(GymClass, Booking.class_id == GymClass.id)
        .where(
            Booking.member_id == member_id,
            Booking.status == "BOOKED",
            GymClass.status == "SCHEDULED",
            GymClass.starts_at < ends_at,
            GymClass.ends_at > starts_at,
        )
    )
    if exclude_class_id is not None:
        stmt = stmt.where(GymClass.id != exclude_class_id)
    return db.scalar(stmt.limit(1)) is not None


def _build_waitlist_status(
    db: Session,
    class_id: UUID,
    member_id: UUID,
    now: datetime,
) -> WaitlistStatusView:
    total_waiting = waiting_count(db, class_id)
    active_entry = db.scalar(
        select(ClassWaitlistEntry)
        .where(
            ClassWaitlistEntry.class_id == class_id,
            ClassWaitlistEntry.member_id == member_id,
            ClassWaitlistEntry.status.in_(("WAITING", "OFFERED")),
        )
        .order_by(ClassWaitlistEntry.enqueued_at.desc(), ClassWaitlistEntry.id.desc())
        .limit(1)
    )
    if active_entry is not None:
        if active_entry.status == "WAITING":
            ahead = (
                db.scalar(
                    select(func.count(ClassWaitlistEntry.id)).where(
                        ClassWaitlistEntry.class_id == class_id,
                        ClassWaitlistEntry.status == "WAITING",
                        or_(
                            ClassWaitlistEntry.enqueued_at < active_entry.enqueued_at,
                            (
                                (ClassWaitlistEntry.enqueued_at == active_entry.enqueued_at)
                                & (ClassWaitlistEntry.id <= active_entry.id)
                            ),
                        ),
                    )
                )
                or 1
            )
            return WaitlistStatusView(
                class_id=class_id,
                state="WAITING",
                position=ahead,
                hold_id=None,
                expires_at=None,
                enqueued_at=active_entry.enqueued_at,
                waiting_total=total_waiting,
            )
        if active_entry.status == "OFFERED":
            hold = db.scalar(
                select(BookingHold).where(
                    BookingHold.waitlist_entry_id == active_entry.id,
                    BookingHold.status == "ACTIVE",
                )
            )
            if hold is not None and hold.expires_at > now:
                return WaitlistStatusView(
                    class_id=class_id,
                    state="OFFERED",
                    position=None,
                    hold_id=hold.id,
                    expires_at=hold.expires_at,
                    enqueued_at=active_entry.enqueued_at,
                    waiting_total=total_waiting,
                )
            return WaitlistStatusView(
                class_id=class_id,
                state="EXPIRED",
                position=None,
                hold_id=None,
                expires_at=None,
                enqueued_at=active_entry.enqueued_at,
                waiting_total=total_waiting,
            )

    latest = db.scalar(
        select(ClassWaitlistEntry)
        .where(
            ClassWaitlistEntry.class_id == class_id,
            ClassWaitlistEntry.member_id == member_id,
        )
        .order_by(ClassWaitlistEntry.enqueued_at.desc(), ClassWaitlistEntry.id.desc())
        .limit(1)
    )
    if latest is not None:
        return WaitlistStatusView(
            class_id=class_id,
            state=latest.status,
            position=None,
            hold_id=None,
            expires_at=None,
            enqueued_at=latest.enqueued_at,
            waiting_total=total_waiting,
        )
    return WaitlistStatusView(
        class_id=class_id,
        state="NONE",
        position=None,
        hold_id=None,
        expires_at=None,
        enqueued_at=None,
        waiting_total=total_waiting,
    )


def promote_waitlist_for_class(db: Session, class_id: UUID, correlation_id: str) -> int:
    """Safely expire overdue holds and offer freed seats to FIFO waitlist entries.

    Lock discipline:
    - Phase 1 acquires ONLY GymClass FOR UPDATE, expires overdue holds, snapshots free seats and FIFO candidates.
    - Phase 2 performs Membership HTTP eligibility checks OUTSIDE any DB lock.
      * Transient 503 stops promotion immediately without dropping the queued member (direct bookers stay blocked by WAITLIST_PRIORITY).
      * Definite 403 marks that candidate ineligible so the next FIFO member can be promoted.
    - Phase 3 acquires lock_member in sorted UUID order BEFORE GymClass FOR UPDATE (consistent global lock order),
      re-validates restriction, advance window, future-slot cap, schedule conflict, and issues holds atomically.
    """
    promoted_total = 0

    for _ in range(5):
        # Phase 1: short lock to expire holds & snapshot candidates.
        with db.begin():
            gym_class = db.scalar(select(GymClass).where(GymClass.id == class_id).with_for_update())
            if gym_class is None:
                return promoted_total
            now = db_now(db)
            expire_overdue_holds_for_class(db, class_id, now, correlation_id)
            if gym_class.status != "SCHEDULED" or gym_class.starts_at <= now:
                return promoted_total
            free_seats = max(0, gym_class.capacity - occupied_seat_count(db, class_id, now))
            if free_seats == 0:
                return promoted_total
            candidates = list(
                db.execute(
                    select(ClassWaitlistEntry.id, ClassWaitlistEntry.member_id)
                    .where(
                        ClassWaitlistEntry.class_id == class_id,
                        ClassWaitlistEntry.status == "WAITING",
                    )
                    .order_by(ClassWaitlistEntry.enqueued_at.asc(), ClassWaitlistEntry.id.asc())
                    .limit(free_seats + 5)
                ).all()
            )
            if not candidates:
                return promoted_total
            snap_starts_at = gym_class.starts_at
            snap_ends_at = gym_class.ends_at

        # Phase 2: external Membership eligibility checks OUTSIDE DB transaction.
        decisions: list[tuple[UUID, UUID, str, Eligibility | None, str | None]] = []
        hit_transient_outage = False
        eligible_found = 0
        for entry_id, member_id in candidates:
            try:
                entitlement = ensure_eligible(
                    member_id,
                    snap_starts_at,
                    correlation_id,
                    purpose="GROUP_CLASS",
                    until=snap_ends_at,
                )
                if not entitlement.allows_waitlist:
                    decisions.append((entry_id, member_id, "INELIGIBLE", None, "WAITLIST_NOT_INCLUDED"))
                    continue
                decisions.append((entry_id, member_id, "ELIGIBLE", entitlement, None))
                eligible_found += 1
                if eligible_found >= free_seats:
                    break
            except ApiError as exc:
                if exc.status == 503:
                    # Preserve FIFO fairness: do NOT drop member and do NOT skip ahead!
                    hit_transient_outage = True
                    break
                decisions.append((entry_id, member_id, "INELIGIBLE", None, exc.code))

        if not decisions:
            return promoted_total

        # Phase 3: lock candidate members in sorted UUID order BEFORE GymClass lock (deadlock-free!).
        progressed = False
        candidate_member_ids = sorted({mid for _, mid, _, _, _ in decisions}, key=str)
        with db.begin():
            for mid in candidate_member_ids:
                lock_member(db, mid)
            gym_class = db.scalar(select(GymClass).where(GymClass.id == class_id).with_for_update())
            if gym_class is None:
                return promoted_total
            now = db_now(db)
            expire_overdue_holds_for_class(db, class_id, now, correlation_id)
            if (
                gym_class.status != "SCHEDULED"
                or gym_class.starts_at != snap_starts_at
                or gym_class.ends_at != snap_ends_at
                or gym_class.starts_at <= now
            ):
                return promoted_total
            free_seats = max(0, gym_class.capacity - occupied_seat_count(db, class_id, now))
            ttl = timedelta(minutes=hold_ttl_minutes())

            for entry_id, member_id, decision, entitlement, skip_reason in decisions:
                entry = db.scalar(
                    select(ClassWaitlistEntry)
                    .where(ClassWaitlistEntry.id == entry_id, ClassWaitlistEntry.class_id == class_id)
                    .with_for_update()
                )
                if entry is None or entry.status != "WAITING":
                    continue
                if decision == "INELIGIBLE" or entitlement is None:
                    entry.status = "CANCELLED"
                    entry.closed_at = now
                    progressed = True
                    record_audit(
                        db,
                        actor_id=None,
                        actor_role="SYSTEM",
                        action="WAITLIST_ENTRY_INELIGIBLE",
                        resource_type="CLASS_WAITLIST",
                        resource_id=entry.id,
                        correlation_id=correlation_id,
                        reason=skip_reason,
                        after_state={"class_id": str(class_id), "member_id": str(member_id), "status": "CANCELLED"},
                    )
                    continue

                if free_seats <= 0:
                    break

                # Check restriction under member lock.
                if get_active_restriction(db, member_id, now, reconcile=True) is not None:
                    entry.status = "CANCELLED"
                    entry.closed_at = now
                    progressed = True
                    record_audit(
                        db,
                        actor_id=None,
                        actor_role="SYSTEM",
                        action="WAITLIST_ENTRY_RESTRICTED",
                        resource_type="CLASS_WAITLIST",
                        resource_id=entry.id,
                        correlation_id=correlation_id,
                        reason="BOOKING_RESTRICTED",
                        after_state={"class_id": str(class_id), "member_id": str(member_id), "status": "CANCELLED"},
                    )
                    continue

                # Re-check advance window at exact promotion time.
                try:
                    enforce_booking_advance_window(entitlement, gym_class.starts_at, now)
                except ApiError as exc:
                    entry.status = "CANCELLED"
                    entry.closed_at = now
                    progressed = True
                    record_audit(
                        db,
                        actor_id=None,
                        actor_role="SYSTEM",
                        action="WAITLIST_ENTRY_INELIGIBLE",
                        resource_type="CLASS_WAITLIST",
                        resource_id=entry.id,
                        correlation_id=correlation_id,
                        reason=exc.code,
                        after_state={"class_id": str(class_id), "member_id": str(member_id), "status": "CANCELLED"},
                    )
                    continue

                # Re-check future booking quota cap under member lock (never exceeds plan cap, zero strike).
                if entitlement.max_future_bookings is not None:
                    future_booked, future_holds = count_member_future_slots(db, member_id, now)
                    if (future_booked + future_holds) >= entitlement.max_future_bookings:
                        entry.status = "CANCELLED"
                        entry.closed_at = now
                        progressed = True
                        record_audit(
                            db,
                            actor_id=None,
                            actor_role="SYSTEM",
                            action="WAITLIST_ENTRY_QUOTA_FULL",
                            resource_type="CLASS_WAITLIST",
                            resource_id=entry.id,
                            correlation_id=correlation_id,
                            reason="FUTURE_BOOKING_LIMIT",
                            after_state={
                                "class_id": str(class_id),
                                "member_id": str(member_id),
                                "limit": entitlement.max_future_bookings,
                                "current": future_booked + future_holds,
                                "status": "CANCELLED",
                            },
                        )
                        continue

                # Skip/cancel if member already booked this class or now has an overlapping booked class.
                already_booked = (
                    db.scalar(
                        select(Booking.id).where(
                            Booking.class_id == class_id,
                            Booking.member_id == member_id,
                            Booking.status.in_(COUNTED_BOOKING_STATUSES),
                        )
                    )
                    is not None
                )
                if already_booked or _member_has_schedule_conflict(
                    db, member_id, gym_class.starts_at, gym_class.ends_at, exclude_class_id=class_id
                ):
                    entry.status = "CANCELLED"
                    entry.closed_at = now
                    progressed = True
                    record_audit(
                        db,
                        actor_id=None,
                        actor_role="SYSTEM",
                        action="WAITLIST_ENTRY_CONFLICT",
                        resource_type="CLASS_WAITLIST",
                        resource_id=entry.id,
                        correlation_id=correlation_id,
                        after_state={"class_id": str(class_id), "member_id": str(member_id), "status": "CANCELLED"},
                    )
                    enqueue_booking_event(
                        db,
                        event_type="booking.waitlist.closed",
                        dedup_key=f"wl:{entry.id}:CONFLICT",
                        correlation_id=correlation_id,
                        occurred_at=now,
                        data={
                            "member_id": str(member_id),
                            "class_id": str(class_id),
                            "class_name": gym_class.name,
                            "terminal_status": "CANCELLED",
                            "reason": "SCHEDULE_CONFLICT",
                        },
                    )
                    continue

                # GF206: Offer TTL = 10 min (configurable) capped at T-15 min cutoff; never create useless few-second offers.
                cutoff_at = gym_class.starts_at - timedelta(minutes=OFFER_CUTOFF_MINUTES)
                expires_at = min(now + ttl, cutoff_at)
                if (expires_at - now) < timedelta(minutes=MIN_OFFER_RESPONSE_MINUTES):
                    break
                entry.status = "OFFERED"
                entry.offered_at = now
                hold = BookingHold(
                    class_id=class_id,
                    waitlist_entry_id=entry.id,
                    member_id=member_id,
                    status="ACTIVE",
                    created_at=now,
                    expires_at=expires_at,
                )
                db.add(hold)
                db.flush()
                free_seats -= 1
                promoted_total += 1
                progressed = True
                record_audit(
                    db,
                    actor_id=None,
                    actor_role="SYSTEM",
                    action="WAITLIST_HOLD_OFFERED",
                    resource_type="BOOKING_HOLD",
                    resource_id=hold.id,
                    correlation_id=correlation_id,
                    after_state={
                        "class_id": str(class_id),
                        "member_id": str(member_id),
                        "expires_at": expires_at.isoformat(),
                    },
                )
                enqueue_booking_event(
                    db,
                    event_type="booking.waitlist.offered",
                    dedup_key=f"hold:{hold.id}:OFFERED",
                    correlation_id=correlation_id,
                    occurred_at=now,
                    data={
                        "member_id": str(member_id),
                        "class_id": str(class_id),
                        "class_name": gym_class.name,
                        "class_starts_at": gym_class.starts_at.isoformat(),
                        "hold_id": str(hold.id),
                        "expires_at": expires_at.isoformat(),
                    },
                )

            if hit_transient_outage or free_seats <= 0 or not progressed:
                break

    return promoted_total


@router.get("/{class_id}/waitlist/me")
def get_my_waitlist(class_id: UUID, db: Database, actor: Member, request: Request) -> WaitlistStatusView:
    with db.begin():
        gym_class = db.scalar(select(GymClass).where(GymClass.id == class_id))
        if gym_class is None:
            raise missing_resource()
        now = db_now(db)
        return _build_waitlist_status(db, class_id, actor.id, now)


@router.post("/{class_id}/waitlist/me", status_code=201)
def join_waitlist(
    class_id: UUID,
    db: Database,
    actor: Member,
    request: Request,
    _body: EmptyBody | None = None,
) -> WaitlistStatusView:
    with db.begin():
        snapshot = db.execute(
            select(GymClass.starts_at, GymClass.ends_at, GymClass.status).where(GymClass.id == class_id)
        ).one_or_none()
        now_pre = db_now(db)
    if snapshot is None:
        raise missing_resource()
    if snapshot.status != "SCHEDULED" or snapshot.starts_at <= now_pre:
        raise ApiError(409, "CLASS_UNAVAILABLE", "Lớp không còn khả dụng để vào danh sách chờ.")

    entitlement = ensure_eligible(
        actor.id,
        snapshot.starts_at,
        request.state.correlation_id,
        purpose="GROUP_CLASS",
        until=snapshot.ends_at,
    )
    if not entitlement.allows_waitlist:
        raise ApiError(403, "MEMBERSHIP_BENEFIT_REQUIRED", "Gói tập hiện tại không hỗ trợ danh sách chờ.")
    enforce_booking_advance_window(entitlement, snapshot.starts_at, now_pre)

    should_promote = False
    with db.begin():
        lock_member(db, actor.id)
        gym_class = db.scalar(select(GymClass).where(GymClass.id == class_id).with_for_update())
        if gym_class is None:
            raise missing_resource()
        now = db_now(db)
        if (
            gym_class.status != "SCHEDULED"
            or gym_class.starts_at != snapshot.starts_at
            or gym_class.ends_at != snapshot.ends_at
            or gym_class.starts_at <= now
        ):
            raise ApiError(409, "CLASS_UNAVAILABLE", "Lớp không còn khả dụng để vào danh sách chờ.")

        expire_overdue_holds_for_class(db, class_id, now, request.state.correlation_id)

        existing = db.scalar(
            select(ClassWaitlistEntry).where(
                ClassWaitlistEntry.class_id == class_id,
                ClassWaitlistEntry.member_id == actor.id,
                ClassWaitlistEntry.status.in_(("WAITING", "OFFERED")),
            )
        )
        if existing is not None:
            return _build_waitlist_status(db, class_id, actor.id, now)

        booked = db.scalar(
            select(Booking.id).where(
                Booking.class_id == class_id,
                Booking.member_id == actor.id,
                Booking.status.in_(COUNTED_BOOKING_STATUSES),
            )
        )
        if booked is not None:
            raise ApiError(409, "ALREADY_BOOKED", "Bạn đã đặt lớp này.")

        ensure_not_restricted(db, actor.id, now)
        enforce_booking_advance_window(entitlement, gym_class.starts_at, now)
        enforce_future_booking_limit(db, actor.id, entitlement, now)

        if _member_has_schedule_conflict(db, actor.id, gym_class.starts_at, gym_class.ends_at):
            raise ApiError(409, "MEMBER_SCHEDULE_CONFLICT", "Bạn đã đặt một lớp khác trong khung giờ này.")

        entry = ClassWaitlistEntry(
            class_id=class_id,
            member_id=actor.id,
            status="WAITING",
            enqueued_at=now,
        )
        db.add(entry)
        db.flush()
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="WAITLIST_JOINED",
            resource_type="CLASS_WAITLIST",
            resource_id=entry.id,
            correlation_id=request.state.correlation_id,
            after_state={"class_id": str(class_id), "member_id": str(actor.id)},
        )
        if occupied_seat_count(db, class_id, now) < gym_class.capacity:
            should_promote = True

    if should_promote:
        try:
            promote_waitlist_for_class(db, class_id, request.state.correlation_id)
        except Exception:
            pass

    with db.begin():
        return _build_waitlist_status(db, class_id, actor.id, db_now(db))


@router.delete("/{class_id}/waitlist/me", status_code=204)
def leave_waitlist(class_id: UUID, db: Database, actor: Member, request: Request) -> Response:
    released_hold = False
    with db.begin():
        lock_member(db, actor.id)
        gym_class = db.scalar(select(GymClass).where(GymClass.id == class_id).with_for_update())
        if gym_class is None:
            raise missing_resource()
        now = db_now(db)
        expire_overdue_holds_for_class(db, class_id, now, request.state.correlation_id)
        entry = db.scalar(
            select(ClassWaitlistEntry)
            .where(
                ClassWaitlistEntry.class_id == class_id,
                ClassWaitlistEntry.member_id == actor.id,
                ClassWaitlistEntry.status.in_(("WAITING", "OFFERED")),
            )
            .with_for_update()
        )
        if entry is None:
            return Response(status_code=204)
        was_offered = entry.status == "OFFERED"
        entry.status = "WITHDRAWN"
        entry.closed_at = now
        if was_offered:
            hold = db.scalar(
                select(BookingHold)
                .where(
                    BookingHold.waitlist_entry_id == entry.id,
                    BookingHold.status == "ACTIVE",
                )
                .with_for_update()
            )
            if hold is not None:
                hold.status = "CANCELLED"
                hold.resolved_at = now
                released_hold = True
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="WAITLIST_HOLD_DECLINED" if released_hold else "WAITLIST_WITHDRAWN",
            resource_type="CLASS_WAITLIST",
            resource_id=entry.id,
            correlation_id=request.state.correlation_id,
            after_state={"class_id": str(class_id), "status": "WITHDRAWN"},
        )

    if released_hold:
        try:
            promote_waitlist_for_class(db, class_id, request.state.correlation_id)
        except Exception:
            pass
    return Response(status_code=204)


@router.post("/{class_id}/holds/{hold_id}/accept")
def accept_hold(
    class_id: UUID,
    hold_id: UUID,
    db: Database,
    actor: Member,
    request: Request,
    _body: EmptyBody | None = None,
) -> BookingView:
    # Phase 1: pre-check ownership, idempotent replay, restriction, and expiration.
    expired_pre = False
    with db.begin():
        hold = db.scalar(
            select(BookingHold).where(BookingHold.id == hold_id, BookingHold.class_id == class_id)
        )
        if hold is None:
            raise missing_resource()
        if hold.member_id != actor.id:
            raise ApiError(403, "FORBIDDEN", "Lượt giữ chỗ này không thuộc về tài khoản của bạn.")
        if hold.status == "ACCEPTED" and hold.booking_id is not None:
            existing_booking = db.get(Booking, hold.booking_id)
            if existing_booking is not None:
                return BookingView.model_validate(existing_booking)

        now_pre = db_now(db)
        if hold.status == "CANCELLED":
            ensure_not_restricted(db, actor.id, now_pre)
            raise ApiError(409, "CLASS_UNAVAILABLE", "Lượt giữ chỗ không còn khả dụng.")
        if hold.status == "EXPIRED" or (hold.status == "ACTIVE" and hold.expires_at <= now_pre):
            expired_pre = True
        elif hold.status != "ACTIVE":
            raise ApiError(409, "CLASS_UNAVAILABLE", "Lượt giữ chỗ không còn khả dụng.")
        else:
            snapshot = db.execute(
                select(GymClass.starts_at, GymClass.ends_at, GymClass.status).where(GymClass.id == class_id)
            ).one_or_none()
            if snapshot is None:
                raise missing_resource()
            if snapshot.status != "SCHEDULED" or snapshot.starts_at <= now_pre:
                raise ApiError(409, "CLASS_UNAVAILABLE", "Lớp không còn khả dụng.")

    if expired_pre:
        try:
            promote_waitlist_for_class(db, class_id, request.state.correlation_id)
        except Exception:
            pass
        raise ApiError(409, "HOLD_EXPIRED", "Lượt giữ chỗ từ danh sách chờ đã hết hạn.")

    # Phase 2: live eligibility check OUTSIDE DB locks.
    # Transient 503 preserves the hold until its expiry so member can retry.
    # Definite 403 releases the hold and promotes the next waitlister!
    try:
        entitlement = ensure_eligible(
            actor.id,
            snapshot.starts_at,
            request.state.correlation_id,
            purpose="GROUP_CLASS",
            until=snapshot.ends_at,
        )
        enforce_booking_advance_window(entitlement, snapshot.starts_at, now_pre)
    except ApiError as exc:
        if exc.status == 403:
            released = False
            with db.begin():
                lock_member(db, actor.id)
                db.scalar(select(GymClass).where(GymClass.id == class_id).with_for_update())
                now_rel = db_now(db)
                h = db.scalar(
                    select(BookingHold)
                    .where(BookingHold.id == hold_id, BookingHold.class_id == class_id, BookingHold.status == "ACTIVE")
                    .with_for_update()
                )
                if h is not None:
                    h.status = "CANCELLED"
                    h.resolved_at = now_rel
                    entry = db.scalar(
                        select(ClassWaitlistEntry)
                        .where(ClassWaitlistEntry.id == h.waitlist_entry_id)
                        .with_for_update()
                    )
                    if entry is not None and entry.status == "OFFERED":
                        entry.status = "CANCELLED"
                        entry.closed_at = now_rel
                    released = True
                    record_audit(
                        db,
                        actor_id=actor.id,
                        actor_role=actor.role,
                        action="WAITLIST_HOLD_INELIGIBLE",
                        resource_type="BOOKING_HOLD",
                        resource_id=h.id,
                        correlation_id=request.state.correlation_id,
                        after_state={"reason": exc.code, "status": "CANCELLED"},
                    )
            if released:
                try:
                    promote_waitlist_for_class(db, class_id, request.state.correlation_id)
                except Exception:
                    pass
        raise

    # Phase 3: atomic accept under lock_member -> lock_class.
    expired_during_accept = False
    with db.begin():
        lock_member(db, actor.id)
        gym_class = db.scalar(select(GymClass).where(GymClass.id == class_id).with_for_update())
        if gym_class is None:
            raise missing_resource()
        hold = db.scalar(
            select(BookingHold)
            .where(BookingHold.id == hold_id, BookingHold.class_id == class_id)
            .with_for_update()
        )
        if hold is None:
            raise missing_resource()
        if hold.member_id != actor.id:
            raise ApiError(403, "FORBIDDEN", "Lượt giữ chỗ này không thuộc về tài khoản của bạn.")
        if hold.status == "ACCEPTED" and hold.booking_id is not None:
            existing_booking = db.get(Booking, hold.booking_id)
            if existing_booking is not None:
                return BookingView.model_validate(existing_booking)

        now = db_now(db)
        if hold.status == "CANCELLED":
            ensure_not_restricted(db, actor.id, now)
            raise ApiError(409, "CLASS_UNAVAILABLE", "Lượt giữ chỗ không còn khả dụng.")
        if hold.status == "EXPIRED" or (hold.status == "ACTIVE" and hold.expires_at <= now):
            if hold.status == "ACTIVE":
                hold.status = "EXPIRED"
                hold.resolved_at = now
                entry = db.scalar(
                    select(ClassWaitlistEntry)
                    .where(ClassWaitlistEntry.id == hold.waitlist_entry_id)
                    .with_for_update()
                )
                if entry is not None and entry.status == "OFFERED":
                    entry.status = "EXPIRED"
                    entry.closed_at = now
            expired_during_accept = True
        else:
            if (
                hold.status != "ACTIVE"
                or gym_class.status != "SCHEDULED"
                or gym_class.starts_at != snapshot.starts_at
                or gym_class.ends_at != snapshot.ends_at
                or gym_class.starts_at <= now
            ):
                raise ApiError(409, "CLASS_UNAVAILABLE", "Lớp hoặc lượt giữ chỗ không còn khả dụng.")

            ensure_not_restricted(db, actor.id, now)
            enforce_booking_advance_window(entitlement, gym_class.starts_at, now)
            # Exclude THIS active hold from the count so converting hold -> booking is NEVER double-counted!
            enforce_future_booking_limit(db, actor.id, entitlement, now, exclude_hold_id=hold.id)

            already = db.scalar(
                select(Booking.id).where(
                    Booking.class_id == class_id,
                    Booking.member_id == actor.id,
                    Booking.status.in_(COUNTED_BOOKING_STATUSES),
                )
            )
            if already is not None:
                raise ApiError(409, "ALREADY_BOOKED", "Bạn đã đặt lớp này.")

            if _member_has_schedule_conflict(db, actor.id, gym_class.starts_at, gym_class.ends_at):
                raise ApiError(409, "MEMBER_SCHEDULE_CONFLICT", "Bạn đã đặt một lớp khác trong khung giờ này.")

            booking = Booking(class_id=class_id, member_id=actor.id, booked_at=now)
            db.add(booking)
            db.flush()

            hold.status = "ACCEPTED"
            hold.resolved_at = now
            hold.booking_id = booking.id

            entry = db.scalar(
                select(ClassWaitlistEntry)
                .where(ClassWaitlistEntry.id == hold.waitlist_entry_id)
                .with_for_update()
            )
            if entry is not None:
                entry.status = "ACCEPTED"
                entry.accepted_at = now
                entry.closed_at = now

            record_audit(
                db,
                actor_id=actor.id,
                actor_role=actor.role,
                action="WAITLIST_HOLD_ACCEPTED",
                resource_type="BOOKING_HOLD",
                resource_id=hold.id,
                correlation_id=request.state.correlation_id,
                after_state={"booking_id": str(booking.id), "class_id": str(class_id)},
            )
            enqueue_booking_event(
                db,
                event_type="booking.confirmed",
                dedup_key=f"booking:{booking.id}:CONFIRMED",
                correlation_id=request.state.correlation_id,
                occurred_at=now,
                data={
                    "member_id": str(actor.id),
                    "booking_id": str(booking.id),
                    "class_id": str(class_id),
                    "class_name": gym_class.name,
                    "class_starts_at": gym_class.starts_at.isoformat(),
                    "from_waitlist": True,
                },
            )
            result_view = BookingView.model_validate(booking)

    if expired_during_accept:
        try:
            promote_waitlist_for_class(db, class_id, request.state.correlation_id)
        except Exception:
            pass
        raise ApiError(409, "HOLD_EXPIRED", "Lượt giữ chỗ từ danh sách chờ đã hết hạn.")

    return result_view


# --- GF206 Guarded On-site Standby Release (behind CLASS_STANDBY_RELEASE_ENABLED, default false) ---


@router.post("/{class_id}/standby/check-in")
def standby_check_in(
    class_id: UUID,
    body: StandbyCheckInRequest,
    db: Database,
    actor: Staff,
    request: Request,
) -> WaitlistStatusView:
    """Staff verifies a WAITING member is physically present at the room during [T-15m, T)."""
    with db.begin():
        lock_member(db, body.member_id)
        gym_class = db.scalar(select(GymClass).where(GymClass.id == class_id).with_for_update())
        if gym_class is None:
            raise missing_resource()
        now = db_now(db)
        if (
            gym_class.status != "SCHEDULED"
            or now < (gym_class.starts_at - timedelta(minutes=STANDBY_CHECKIN_EARLY_MINUTES))
            or now >= gym_class.starts_at
        ):
            raise ApiError(409, "CLASS_CHECKIN_WINDOW_CLOSED", "Chỉ xác nhận standby có mặt trong 15 phút trước giờ bắt đầu.")
        entry = db.scalar(
            select(ClassWaitlistEntry)
            .where(
                ClassWaitlistEntry.class_id == class_id,
                ClassWaitlistEntry.member_id == body.member_id,
                ClassWaitlistEntry.status == "WAITING",
            )
            .with_for_update()
        )
        if entry is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Hội viên không có trong danh sách chờ của lớp này.")
        entry.standby_checked_in_at = now
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="STANDBY_PRESENCE_CONFIRMED",
            resource_type="CLASS_WAITLIST",
            resource_id=entry.id,
            correlation_id=request.state.correlation_id,
            after_state={"class_id": str(class_id), "member_id": str(body.member_id), "standby_checked_in_at": now.isoformat()},
        )
        return _build_waitlist_status(db, class_id, body.member_id, now)


@router.post("/{class_id}/standby/release")
def release_unclaimed_for_standby(
    class_id: UUID,
    db: Database,
    actor: Staff,
    request: Request,
    body: StandbyReleaseRequest | None = None,
) -> dict:
    """Guarded T-5m standby release: releases unchecked-in BOOKED seats ONLY when feature flag is ON,
    no incident is reported, and physically present eligible standby members are waiting."""
    if not standby_release_enabled():
        raise ApiError(
            409,
            "STANDBY_RELEASE_DISABLED",
            "Tính năng giải phóng suất chưa điểm danh (standby release) hiện đang tắt theo chính sách vận hành.",
        )

    with db.begin():
        snap = db.scalar(select(GymClass).where(GymClass.id == class_id))
        if snap is None:
            raise missing_resource()
        now_pre = db_now(db)
        if (
            snap.status != "SCHEDULED"
            or snap.has_attendance_incident
            or now_pre < (snap.starts_at - timedelta(minutes=STANDBY_RELEASE_BEFORE_START_MINUTES))
            or now_pre >= snap.starts_at
        ):
            raise ApiError(
                409,
                "STANDBY_RELEASE_NOT_ALLOWED",
                "Chỉ được giải phóng suất trong 5 phút trước giờ học khi lớp không có sự cố điểm danh.",
            )
        standby_rows = list(
            db.execute(
                select(ClassWaitlistEntry.id, ClassWaitlistEntry.member_id)
                .where(
                    ClassWaitlistEntry.class_id == class_id,
                    ClassWaitlistEntry.status == "WAITING",
                    ClassWaitlistEntry.standby_checked_in_at.is_not(None),
                )
                .order_by(ClassWaitlistEntry.enqueued_at.asc(), ClassWaitlistEntry.id.asc())
            ).all()
        )
        if not standby_rows:
            return {"released_count": 0, "assigned_count": 0}
        snap_starts = snap.starts_at
        snap_ends = snap.ends_at

    # Verify live eligibility for present standby candidates OUTSIDE DB locks.
    eligible_standby: list[tuple[UUID, UUID, Eligibility]] = []
    for entry_id, mid in standby_rows:
        try:
            ent = ensure_eligible(mid, snap_starts, request.state.correlation_id, purpose="GROUP_CLASS", until=snap_ends)
            eligible_standby.append((entry_id, mid, ent))
        except ApiError:
            continue
    if not eligible_standby:
        return {"released_count": 0, "assigned_count": 0}

    # Gather potential member IDs to lock in strict sorted order BEFORE locking GymClass.
    with db.begin():
        unclaimed_mids = list(
            db.scalars(select(Booking.member_id).where(Booking.class_id == class_id, Booking.status == "BOOKED")).all()
        )
    all_mids = sorted(set(unclaimed_mids) | {mid for _, mid, _ in eligible_standby}, key=str)

    released_count = 0
    assigned_count = 0
    reason_text = (body.reason if body and body.reason else "UNCLAIMED_BEFORE_T_MINUS_5M")

    with db.begin():
        for mid in all_mids:
            lock_member(db, mid)
        gym_class = db.scalar(select(GymClass).where(GymClass.id == class_id).with_for_update())
        if gym_class is None:
            raise missing_resource()
        now = db_now(db)
        if (
            gym_class.status != "SCHEDULED"
            or gym_class.has_attendance_incident
            or now < (gym_class.starts_at - timedelta(minutes=STANDBY_RELEASE_BEFORE_START_MINUTES))
            or now >= gym_class.starts_at
        ):
            raise ApiError(409, "STANDBY_RELEASE_NOT_ALLOWED", "Không đủ điều kiện giải phóng suất standby.")
        expire_overdue_holds_for_class(db, class_id, now, request.state.correlation_id)

        unclaimed = list(
            db.scalars(
                select(Booking)
                .where(Booking.class_id == class_id, Booking.status == "BOOKED")
                .order_by(Booking.booked_at.desc(), Booking.id.desc())
                .with_for_update()
            )
        )
        for entry_id, mid, ent in eligible_standby:
            entry = db.scalar(
                select(ClassWaitlistEntry)
                .where(ClassWaitlistEntry.id == entry_id, ClassWaitlistEntry.status == "WAITING")
                .with_for_update()
            )
            if entry is None or entry.standby_checked_in_at is None:
                continue
            if get_active_restriction(db, mid, now, reconcile=True) is not None:
                continue
            if _member_has_schedule_conflict(db, mid, gym_class.starts_at, gym_class.ends_at, exclude_class_id=class_id):
                continue
            already = db.scalar(
                select(Booking.id).where(
                    Booking.class_id == class_id, Booking.member_id == mid, Booking.status.in_(COUNTED_BOOKING_STATUSES)
                )
            )
            if already is not None:
                continue
            if occupied_seat_count(db, class_id, now) >= gym_class.capacity:
                if not unclaimed:
                    break
                victim = unclaimed.pop(0)
                victim.status = "RELEASED_UNCLAIMED"
                victim.released_at = now
                victim.release_reason = reason_text
                released_count += 1
                record_audit(
                    db,
                    actor_id=actor.id,
                    actor_role=actor.role,
                    action="BOOKING_RELEASED_UNCLAIMED",
                    resource_type="BOOKING",
                    resource_id=victim.id,
                    correlation_id=request.state.correlation_id,
                    reason=reason_text,
                    after_state={"class_id": str(class_id), "member_id": str(victim.member_id), "status": "RELEASED_UNCLAIMED"},
                )
            new_booking = Booking(class_id=class_id, member_id=mid, booked_at=now)
            db.add(new_booking)
            db.flush()
            entry.status = "ACCEPTED"
            entry.accepted_at = now
            entry.closed_at = now
            assigned_count += 1
            record_audit(
                db,
                actor_id=actor.id,
                actor_role=actor.role,
                action="STANDBY_SEAT_ASSIGNED",
                resource_type="BOOKING",
                resource_id=new_booking.id,
                correlation_id=request.state.correlation_id,
                after_state={"class_id": str(class_id), "member_id": str(mid), "waitlist_entry_id": str(entry.id)},
            )
            enqueue_booking_event(
                db,
                event_type="booking.confirmed",
                dedup_key=f"booking:{new_booking.id}:CONFIRMED",
                correlation_id=request.state.correlation_id,
                occurred_at=now,
                data={
                    "member_id": str(mid),
                    "booking_id": str(new_booking.id),
                    "class_id": str(class_id),
                    "class_name": gym_class.name,
                    "class_starts_at": gym_class.starts_at.isoformat(),
                    "from_waitlist": True,
                },
            )
    return {"released_count": released_count, "assigned_count": assigned_count}


@router.post("/{class_id}/bookings/{booking_id}/reclaim")
def reclaim_released_booking(
    class_id: UUID,
    booking_id: UUID,
    body: ReclaimBookingRequest,
    db: Database,
    actor: Staff,
    request: Request,
) -> BookingView:
    """Staff reclaims a RELEASED_UNCLAIMED booking ONLY if a seat is still open (never overbooks or displaces)."""
    with db.begin():
        target_mid = db.scalar(
            select(Booking.member_id).where(Booking.id == booking_id, Booking.class_id == class_id)
        )
    if target_mid is None:
        raise missing_resource()
    with db.begin():
        lock_member(db, target_mid)
        gym_class = db.scalar(select(GymClass).where(GymClass.id == class_id).with_for_update())
        if gym_class is None:
            raise missing_resource()
        booking = db.scalar(
            select(Booking).where(Booking.id == booking_id, Booking.class_id == class_id).with_for_update()
        )
        if booking is None or booking.member_id != target_mid:
            raise missing_resource()
        now = db_now(db)
        if gym_class.status != "SCHEDULED" or now >= gym_class.ends_at:
            raise ApiError(409, "CLASS_UNAVAILABLE", "Lớp không còn khả dụng để khôi phục chỗ.")
        if booking.status != "RELEASED_UNCLAIMED":
            raise ApiError(409, "BOOKING_NOT_RECLAIMABLE", "Lượt đặt không ở trạng thái đã giải phóng.")
        if occupied_seat_count(db, class_id, now) >= gym_class.capacity:
            raise ApiError(409, "CLASS_FULL", "Lớp đã đủ sức chứa, không thể đẩy học viên đã được cấp chỗ.")
        booking.status = "BOOKED"
        booking.released_at = None
        booking.release_reason = None
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="BOOKING_RECLAIMED",
            resource_type="BOOKING",
            resource_id=booking.id,
            correlation_id=request.state.correlation_id,
            reason=body.reason,
            after_state={"class_id": str(class_id), "member_id": str(target_mid), "status": "BOOKED"},
        )
        return BookingView.model_validate(booking)
