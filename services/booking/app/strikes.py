"""Booking strike and 7-day restriction rules (GF201): 4h late cancel, no-show, rolling 30d window, and Admin correction sync."""

from datetime import UTC, datetime, timedelta
import os
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .attendance import lock_member
from .audit import record_audit
from .errors import ApiError, missing_resource
from .models import (
    Booking,
    BookingHold,
    BookingRestriction,
    BookingRestrictionStrike,
    BookingStrike,
    ClassWaitlistEntry,
    GymClass,
)
from .outbox import enqueue_booking_event
from .query import Database
from .schemas import (
    BookingRestrictionView,
    BookingStrikeView,
    MemberStrikesView,
    StrikeReverseRequest,
    StrikeReverseView,
)
from .security import Admin, Member, Staff


STRIKE_WINDOW_DAYS = 30
STRIKE_RESTRICTION_THRESHOLD = 3
RESTRICTION_DAYS = 7
DEFAULT_LATE_CANCELLATION_HOURS = 4

StrikeType = Literal["LATE_CANCELLATION", "NO_SHOW"]

router = APIRouter(prefix="/api/bookings", tags=["Booking strikes"])
member_strikes_router = APIRouter(prefix="/api/members", tags=["Booking strikes"])


def late_cancellation_hours() -> int:
    raw = os.environ.get("LATE_CANCELLATION_HOURS", "").strip()
    if not raw:
        return DEFAULT_LATE_CANCELLATION_HOURS
    try:
        return max(1, min(72, int(raw)))
    except ValueError:
        return DEFAULT_LATE_CANCELLATION_HOURS


def db_now(db: Session) -> datetime:
    value = db.scalar(select(func.now()))
    assert value is not None
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def reconcile_expired_restrictions(db: Session, member_id: UUID, now: datetime) -> int:
    """Transition expired ACTIVE restrictions to EXPIRED inside an active transaction."""
    expired_rows = list(
        db.scalars(
            select(BookingRestriction)
            .where(
                BookingRestriction.member_id == member_id,
                BookingRestriction.status == "ACTIVE",
                BookingRestriction.ends_at <= now,
            )
            .with_for_update()
        )
    )
    for row in expired_rows:
        row.status = "EXPIRED"
    return len(expired_rows)


def get_active_restriction(
    db: Session, member_id: UUID, now: datetime, *, reconcile: bool = True
) -> BookingRestriction | None:
    if reconcile:
        reconcile_expired_restrictions(db, member_id, now)
    return db.scalar(
        select(BookingRestriction)
        .where(
            BookingRestriction.member_id == member_id,
            BookingRestriction.status == "ACTIVE",
            BookingRestriction.ends_at > now,
        )
        .order_by(BookingRestriction.ends_at.desc(), BookingRestriction.id.desc())
        .limit(1)
    )


def ensure_not_restricted(db: Session, member_id: UUID, now: datetime) -> None:
    restriction = get_active_restriction(db, member_id, now, reconcile=True)
    if restriction is not None:
        raise ApiError(
            409,
            "BOOKING_RESTRICTED",
            "Tài khoản đang bị tạm hạn chế đặt lớp 7 ngày do đạt 3 lần vi phạm trong 30 ngày.",
            data={
                "restriction_id": str(restriction.id),
                "restricted_until": restriction.ends_at.isoformat(),
                "reason": restriction.reason,
            },
        )


def active_strike_count(db: Session, member_id: UUID, now: datetime) -> int:
    return (
        db.scalar(
            select(func.count(BookingStrike.id)).where(
                BookingStrike.member_id == member_id,
                BookingStrike.is_active.is_(True),
                BookingStrike.expires_at > now,
            )
        )
        or 0
    )


def _unconsumed_active_strikes(db: Session, member_id: UUID, now: datetime) -> list[BookingStrike]:
    consumed_subq = select(BookingRestrictionStrike.strike_id).where(
        BookingRestrictionStrike.released_at.is_(None)
    )
    return list(
        db.scalars(
            select(BookingStrike)
            .where(
                BookingStrike.member_id == member_id,
                BookingStrike.is_active.is_(True),
                BookingStrike.expires_at > now,
                BookingStrike.id.not_in(consumed_subq),
            )
            .order_by(BookingStrike.occurred_at.asc(), BookingStrike.id.asc())
            .with_for_update()
        )
    )


def record_strike(
    db: Session,
    *,
    booking_id: UUID,
    member_id: UUID,
    strike_type: StrikeType,
    occurred_at: datetime,
    decision_now: datetime | None = None,
    evaluate_restriction: bool = True,
    correlation_id: str | None = None,
) -> tuple[BookingStrike, BookingRestriction | None]:
    """Record a strike idempotently under lock_member(db, member_id).

    When evaluate_restriction=True and the member is not already in an ACTIVE restriction,
    if there are >= 3 active, unexpired, unconsumed strikes in the rolling 30-day window,
    consumes the oldest 3 strikes and creates a 7-day BookingRestriction starting at decision_now.
    """
    eval_now = decision_now or occurred_at

    # Never create two active strikes of different types on the same booking.
    opposite = db.scalar(
        select(BookingStrike)
        .where(
            BookingStrike.booking_id == booking_id,
            BookingStrike.strike_type != strike_type,
            BookingStrike.is_active.is_(True),
        )
        .with_for_update()
    )
    if opposite is not None:
        return opposite, None

    existing = db.scalar(
        select(BookingStrike)
        .where(BookingStrike.booking_id == booking_id, BookingStrike.strike_type == strike_type)
        .with_for_update()
    )
    if existing is not None:
        if not existing.is_active:
            existing.is_active = True
            existing.reversed_at = None
            existing.reversed_by = None
            existing.reversal_reason = None
        strike = existing
    else:
        strike = BookingStrike(
            booking_id=booking_id,
            member_id=member_id,
            strike_type=strike_type,
            occurred_at=occurred_at,
            expires_at=occurred_at + timedelta(days=STRIKE_WINDOW_DAYS),
            is_active=True,
        )
        db.add(strike)
        db.flush()
        enqueue_booking_event(
            db,
            event_type="booking.strike.recorded",
            dedup_key=f"strike:{strike.id}:RECORDED",
            correlation_id=correlation_id or f"strike-{strike.id.hex[:12]}",
            occurred_at=eval_now,
            data={
                "member_id": str(member_id),
                "strike_id": str(strike.id),
                "booking_id": str(booking_id),
                "strike_type": strike_type,
                "expires_at": strike.expires_at.isoformat(),
            },
        )

    created_restriction: BookingRestriction | None = None
    if evaluate_restriction and strike.expires_at > eval_now:
        active_restriction = get_active_restriction(db, member_id, eval_now, reconcile=True)
        # If member is already restricted, keep new strike unconsumed without extending current restriction.
        if active_restriction is None:
            eligible_batch = _unconsumed_active_strikes(db, member_id, eval_now)
            if len(eligible_batch) >= STRIKE_RESTRICTION_THRESHOLD:
                consumed = eligible_batch[:STRIKE_RESTRICTION_THRESHOLD]
                starts_at = eval_now
                ends_at = starts_at + timedelta(days=RESTRICTION_DAYS)
                created_restriction = BookingRestriction(
                    member_id=member_id,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    trigger_strike_id=strike.id,
                    status="ACTIVE",
                    reason="THREE_ACTIVE_STRIKES_IN_30_DAYS",
                )
                db.add(created_restriction)
                db.flush()
                for item in consumed:
                    db.add(
                        BookingRestrictionStrike(
                            restriction_id=created_restriction.id,
                            strike_id=item.id,
                            released_at=None,
                        )
                    )
                db.flush()
                record_audit(
                    db,
                    actor_id=None,
                    actor_role="SYSTEM",
                    action="BOOKING_RESTRICTION_CREATED",
                    resource_type="BOOKING_RESTRICTION",
                    resource_id=created_restriction.id,
                    correlation_id=correlation_id or f"restriction-{created_restriction.id.hex[:12]}",
                    reason=created_restriction.reason,
                    after_state={
                        "member_id": str(member_id),
                        "starts_at": starts_at.isoformat(),
                        "ends_at": ends_at.isoformat(),
                        "trigger_strike_id": str(strike.id),
                        "consumed_strike_ids": [str(item.id) for item in consumed],
                    },
                )
                enqueue_booking_event(
                    db,
                    event_type="booking.restriction.created",
                    dedup_key=f"restriction:{created_restriction.id}:CREATED",
                    correlation_id=correlation_id or f"restriction-{created_restriction.id.hex[:12]}",
                    occurred_at=starts_at,
                    data={
                        "member_id": str(member_id),
                        "restriction_id": str(created_restriction.id),
                        "starts_at": starts_at.isoformat(),
                        "ends_at": ends_at.isoformat(),
                        "reason": created_restriction.reason,
                    },
                )

    return strike, created_restriction


def release_restricted_member_holds_and_waitlist(
    db: Session,
    member_id: UUID,
    correlation_id: str,
) -> list[UUID]:
    """Release ACTIVE holds and close WAITING/OFFERED waitlist entries for a restricted member.

    Runs in its own transaction acquiring locks strictly in lock_member -> sorted GymClass order,
    then triggers waitlist promotion for every class where an active hold was released.
    """
    with db.begin():
        now_pre = db_now(db)
        active = get_active_restriction(db, member_id, now_pre, reconcile=False)
        if active is None:
            return []
        hold_cids = set(
            db.scalars(
                select(BookingHold.class_id).where(
                    BookingHold.member_id == member_id,
                    BookingHold.status == "ACTIVE",
                )
            ).all()
        )
        wl_cids = set(
            db.scalars(
                select(ClassWaitlistEntry.class_id).where(
                    ClassWaitlistEntry.member_id == member_id,
                    ClassWaitlistEntry.status.in_(("WAITING", "OFFERED")),
                )
            ).all()
        )
        target_class_ids = sorted(hold_cids | wl_cids, key=str)

    if not target_class_ids:
        return []

    promoted_candidates: list[UUID] = []
    with db.begin():
        lock_member(db, member_id)
        for cid in target_class_ids:
            db.scalar(select(GymClass.id).where(GymClass.id == cid).with_for_update())
        now = db_now(db)
        if get_active_restriction(db, member_id, now, reconcile=True) is None:
            return []

        holds = list(
            db.scalars(
                select(BookingHold)
                .where(
                    BookingHold.member_id == member_id,
                    BookingHold.class_id.in_(target_class_ids),
                    BookingHold.status == "ACTIVE",
                )
                .with_for_update()
            )
        )
        for hold in holds:
            hold.status = "CANCELLED"
            hold.resolved_at = now
            if hold.class_id not in promoted_candidates:
                promoted_candidates.append(hold.class_id)
            record_audit(
                db,
                actor_id=None,
                actor_role="SYSTEM",
                action="RESTRICTED_MEMBER_HOLD_RELEASED",
                resource_type="BOOKING_HOLD",
                resource_id=hold.id,
                correlation_id=correlation_id,
                reason="BOOKING_RESTRICTED",
                after_state={"class_id": str(hold.class_id), "member_id": str(member_id), "status": "CANCELLED"},
            )

        entries = list(
            db.scalars(
                select(ClassWaitlistEntry)
                .where(
                    ClassWaitlistEntry.member_id == member_id,
                    ClassWaitlistEntry.class_id.in_(target_class_ids),
                    ClassWaitlistEntry.status.in_(("WAITING", "OFFERED")),
                )
                .with_for_update()
            )
        )
        for entry in entries:
            entry.status = "CANCELLED"
            entry.closed_at = now
            record_audit(
                db,
                actor_id=None,
                actor_role="SYSTEM",
                action="RESTRICTED_MEMBER_WAITLIST_CLOSED",
                resource_type="CLASS_WAITLIST",
                resource_id=entry.id,
                correlation_id=correlation_id,
                reason="BOOKING_RESTRICTED",
                after_state={"class_id": str(entry.class_id), "member_id": str(member_id), "status": "CANCELLED"},
            )

    if promoted_candidates:
        from .waitlist import promote_waitlist_for_class

        for cid in promoted_candidates:
            try:
                promote_waitlist_for_class(db, cid, correlation_id)
            except Exception:
                pass
    return promoted_candidates


def reverse_strike(
    db: Session,
    *,
    booking_id: UUID,
    strike_type: StrikeType,
    reversed_by: UUID,
    reason: str,
    now: datetime,
    correlation_id: str | None = None,
) -> tuple[BookingStrike | None, BookingRestriction | None]:
    """Reverse a strike and revoke any currently ACTIVE restriction whose triggering set included it."""
    existing = db.scalar(
        select(BookingStrike)
        .where(BookingStrike.booking_id == booking_id, BookingStrike.strike_type == strike_type)
        .with_for_update()
    )
    if existing is None or not existing.is_active:
        return existing, None

    existing.is_active = False
    existing.reversed_at = now
    existing.reversed_by = reversed_by
    existing.reversal_reason = reason

    reconcile_expired_restrictions(db, existing.member_id, now)

    # Check if this strike belongs to an ACTIVE restriction; if so, revoke it cleanly without pulling in another strike.
    revoked_restriction: BookingRestriction | None = None
    mapping = db.scalar(
        select(BookingRestrictionStrike)
        .join(BookingRestriction, BookingRestriction.id == BookingRestrictionStrike.restriction_id)
        .where(
            BookingRestrictionStrike.strike_id == existing.id,
            BookingRestrictionStrike.released_at.is_(None),
            BookingRestriction.status == "ACTIVE",
        )
        .with_for_update()
    )
    if mapping is not None:
        restriction = db.scalar(
            select(BookingRestriction)
            .where(BookingRestriction.id == mapping.restriction_id)
            .with_for_update()
        )
        if restriction is not None and restriction.status == "ACTIVE":
            restriction.status = "REVOKED"
            restriction.revoked_at = now
            restriction.revoked_by = reversed_by
            restriction.reversal_reason = reason
            all_links = list(
                db.scalars(
                    select(BookingRestrictionStrike)
                    .where(
                        BookingRestrictionStrike.restriction_id == restriction.id,
                        BookingRestrictionStrike.released_at.is_(None),
                    )
                    .with_for_update()
                )
            )
            for link in all_links:
                link.released_at = now
            revoked_restriction = restriction
            record_audit(
                db,
                actor_id=reversed_by,
                actor_role="ADMIN",
                action="BOOKING_RESTRICTION_REVOKED",
                resource_type="BOOKING_RESTRICTION",
                resource_id=restriction.id,
                correlation_id=correlation_id or f"revoke-{restriction.id.hex[:12]}",
                reason=reason,
                before_state={"status": "ACTIVE", "ends_at": restriction.ends_at.isoformat()},
                after_state={
                    "status": "REVOKED",
                    "revoked_at": now.isoformat(),
                    "reversed_strike_id": str(existing.id),
                },
            )
            enqueue_booking_event(
                db,
                event_type="booking.restriction.revoked",
                dedup_key=f"restriction:{restriction.id}:REVOKED",
                correlation_id=correlation_id or f"revoke-{restriction.id.hex[:12]}",
                occurred_at=now,
                data={
                    "member_id": str(existing.member_id),
                    "restriction_id": str(restriction.id),
                    "reason": reason,
                },
            )
    return existing, revoked_restriction


def sync_strike_on_attendance_correction(
    db: Session,
    *,
    booking: Booking,
    gym_class: GymClass,
    new_status: Literal["ATTENDED", "NO_SHOW"],
    actor_id: UUID,
    reason: str,
    now: datetime,
    correlation_id: str | None = None,
) -> None:
    if new_status == "ATTENDED":
        reverse_strike(
            db,
            booking_id=booking.id,
            strike_type="NO_SHOW",
            reversed_by=actor_id,
            reason=reason,
            now=now,
            correlation_id=correlation_id,
        )
    elif new_status == "NO_SHOW":
        # Anchor expiry on original class ends_at and do NOT fabricate a retroactive 7-day restriction on Admin correction.
        record_strike(
            db,
            booking_id=booking.id,
            member_id=booking.member_id,
            strike_type="NO_SHOW",
            occurred_at=gym_class.ends_at,
            decision_now=now,
            evaluate_restriction=False,
            correlation_id=correlation_id,
        )


def _build_member_strikes_view(db: Session, member_id: UUID) -> MemberStrikesView:
    now = db_now(db)
    rows = db.execute(
        select(BookingStrike, Booking.class_id, GymClass.name, GymClass.starts_at)
        .join(Booking, Booking.id == BookingStrike.booking_id)
        .join(GymClass, GymClass.id == Booking.class_id)
        .where(BookingStrike.member_id == member_id)
        .order_by(BookingStrike.occurred_at.desc(), BookingStrike.id)
    ).all()

    restrictions = list(
        db.scalars(
            select(BookingRestriction)
            .where(BookingRestriction.member_id == member_id)
            .order_by(BookingRestriction.starts_at.desc(), BookingRestriction.id.desc())
        )
    )
    restriction_ids = [r.id for r in restrictions]
    links_by_restriction: dict[UUID, list[UUID]] = {rid: [] for rid in restriction_ids}
    consumed_strike_map: dict[UUID, UUID] = {}
    if restriction_ids:
        link_rows = db.scalars(
            select(BookingRestrictionStrike).where(BookingRestrictionStrike.restriction_id.in_(restriction_ids))
        ).all()
        for link in link_rows:
            links_by_restriction.setdefault(link.restriction_id, []).append(link.strike_id)
            if link.released_at is None:
                consumed_strike_map[link.strike_id] = link.restriction_id

    restriction_views: list[BookingRestrictionView] = []
    active_restriction_view: BookingRestrictionView | None = None
    for r in restrictions:
        effective_status = "EXPIRED" if (r.status == "ACTIVE" and r.ends_at <= now) else r.status
        view = BookingRestrictionView(
            id=r.id,
            starts_at=r.starts_at,
            ends_at=r.ends_at,
            status=effective_status,
            reason=r.reason,
            trigger_strike_id=r.trigger_strike_id,
            revoked_at=r.revoked_at,
            reversal_reason=r.reversal_reason,
            strike_ids=links_by_restriction.get(r.id, []),
        )
        restriction_views.append(view)
        if effective_status == "ACTIVE" and active_restriction_view is None:
            active_restriction_view = view

    active_count = 0
    eligible_unconsumed_count = 0
    items: list[BookingStrikeView] = []
    for strike, class_id, class_name, class_starts_at in rows:
        currently_active = bool(strike.is_active and strike.expires_at > now)
        consumed_by = consumed_strike_map.get(strike.id)
        is_consumed = consumed_by is not None
        if currently_active:
            active_count += 1
            if not is_consumed:
                eligible_unconsumed_count += 1
        items.append(
            BookingStrikeView(
                id=strike.id,
                booking_id=strike.booking_id,
                class_id=class_id,
                class_name=class_name,
                class_starts_at=class_starts_at,
                strike_type=strike.strike_type,
                occurred_at=strike.occurred_at,
                expires_at=strike.expires_at,
                is_active=strike.is_active,
                is_currently_active=currently_active,
                is_consumed=is_consumed,
                consumed_by_restriction_id=consumed_by,
                reversed_at=strike.reversed_at,
                reversal_reason=strike.reversal_reason,
            )
        )

    return MemberStrikesView(
        active_count=active_count,
        eligible_unconsumed_count=eligible_unconsumed_count,
        restriction_threshold=STRIKE_RESTRICTION_THRESHOLD,
        restriction_days=RESTRICTION_DAYS,
        late_cancellation_hours=late_cancellation_hours(),
        is_restricted=active_restriction_view is not None,
        restricted_until=active_restriction_view.ends_at if active_restriction_view is not None else None,
        restriction_reason=active_restriction_view.reason if active_restriction_view is not None else None,
        active_restriction=active_restriction_view,
        restriction_history=restriction_views,
        items=items,
    )


@router.get("/me/strikes")
def my_strikes(db: Database, actor: Member) -> MemberStrikesView:
    return _build_member_strikes_view(db, actor.id)


@member_strikes_router.get("/{member_id}/strikes")
def member_strikes(member_id: UUID, db: Database, _actor: Staff) -> MemberStrikesView:
    return _build_member_strikes_view(db, member_id)


@router.post("/strikes/{strike_id}/reverse")
def reverse_strike_by_id(
    strike_id: UUID,
    body: StrikeReverseRequest,
    db: Database,
    actor: Admin,
    request: Request,
) -> StrikeReverseView:
    with db.begin():
        target = db.execute(
            select(BookingStrike.member_id, BookingStrike.booking_id, BookingStrike.strike_type).where(
                BookingStrike.id == strike_id
            )
        ).one_or_none()
    if target is None:
        raise missing_resource()
    target_member_id, target_booking_id, target_strike_type = target

    with db.begin():
        # Consistent global lock order: member lock before any strike/restriction row lock.
        lock_member(db, target_member_id)
        strike_row = db.scalar(select(BookingStrike).where(BookingStrike.id == strike_id).with_for_update())
        if strike_row is None:
            raise missing_resource()
        if not strike_row.is_active:
            raise ApiError(409, "STRIKE_ALREADY_REVERSED", "Điểm vi phạm này đã được gỡ trước đó.")

        now = db_now(db)
        before_state = {
            "is_active": strike_row.is_active,
            "strike_type": strike_row.strike_type,
            "member_id": str(strike_row.member_id),
            "booking_id": str(strike_row.booking_id),
        }
        updated_strike, revoked = reverse_strike(
            db,
            booking_id=target_booking_id,
            strike_type=target_strike_type,
            reversed_by=actor.id,
            reason=body.reason,
            now=now,
            correlation_id=request.state.correlation_id,
        )
        assert updated_strike is not None
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="BOOKING_STRIKE_REVERSED",
            resource_type="BOOKING_STRIKE",
            resource_id=updated_strike.id,
            correlation_id=request.state.correlation_id,
            reason=body.reason,
            before_state=before_state,
            after_state={
                "is_active": updated_strike.is_active,
                "reversed_at": updated_strike.reversed_at.isoformat() if updated_strike.reversed_at else None,
                "revoked_restriction_id": str(revoked.id) if revoked is not None else None,
            },
        )
        class_info = db.execute(
            select(Booking.class_id, GymClass.name, GymClass.starts_at)
            .join(GymClass, GymClass.id == Booking.class_id)
            .where(Booking.id == updated_strike.booking_id)
        ).one()
        revoked_strike_ids: list[UUID] = []
        if revoked is not None:
            revoked_strike_ids = list(
                db.scalars(
                    select(BookingRestrictionStrike.strike_id).where(
                        BookingRestrictionStrike.restriction_id == revoked.id
                    )
                ).all()
            )
        strike_view = BookingStrikeView(
            id=updated_strike.id,
            booking_id=updated_strike.booking_id,
            class_id=class_info[0],
            class_name=class_info[1],
            class_starts_at=class_info[2],
            strike_type=updated_strike.strike_type,
            occurred_at=updated_strike.occurred_at,
            expires_at=updated_strike.expires_at,
            is_active=updated_strike.is_active,
            is_currently_active=False,
            is_consumed=False,
            consumed_by_restriction_id=None,
            reversed_at=updated_strike.reversed_at,
            reversal_reason=updated_strike.reversal_reason,
        )
        revoked_view = (
            BookingRestrictionView(
                id=revoked.id,
                starts_at=revoked.starts_at,
                ends_at=revoked.ends_at,
                status=revoked.status,
                reason=revoked.reason,
                trigger_strike_id=revoked.trigger_strike_id,
                revoked_at=revoked.revoked_at,
                reversal_reason=revoked.reversal_reason,
                strike_ids=revoked_strike_ids,
            )
            if revoked is not None
            else None
        )
    return StrikeReverseView(strike=strike_view, revoked_restriction=revoked_view)
