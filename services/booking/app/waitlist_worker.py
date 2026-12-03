"""Safe repeatable background worker for waitlist promotion, automatic class finalization, class reminders, and outbox publishing."""

from datetime import datetime, timedelta
import logging
import os
import signal
import time
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from .class_attendance import finalize_class_completion
from .database import engine
from .models import Booking, BookingHold, BookingRestriction, ClassWaitlistEntry, GymClass
from .outbox import enqueue_booking_event, publish_due_booking_events
from .strikes import db_now, late_cancellation_hours, release_restricted_member_holds_and_waitlist
from .waitlist import promote_waitlist_for_class


logger = logging.getLogger("gymflow.waitlist_worker")
POLL_INTERVAL_SECONDS = float(os.environ.get("WAITLIST_WORKER_INTERVAL_SECONDS", "5"))
COMPLETION_BATCH_LIMIT = int(os.environ.get("CLASS_COMPLETION_BATCH_LIMIT", "20"))


def find_candidate_class_ids(db: Session) -> list[UUID]:
    now = db_now(db)
    overdue_classes = set(
        db.scalars(
            select(BookingHold.class_id)
            .where(BookingHold.status == "ACTIVE", BookingHold.expires_at <= now)
            .distinct()
        ).all()
    )
    waiting_classes = set(
        db.scalars(
            select(ClassWaitlistEntry.class_id)
            .join(GymClass, GymClass.id == ClassWaitlistEntry.class_id)
            .where(
                ClassWaitlistEntry.status == "WAITING",
                GymClass.status == "SCHEDULED",
                GymClass.starts_at > now,
            )
            .distinct()
        ).all()
    )
    return sorted(overdue_classes | waiting_classes, key=str)


def find_due_completion_class_ids(
    db: Session,
    *,
    now: datetime | None = None,
    batch_limit: int = COMPLETION_BATCH_LIMIT,
) -> list[UUID]:
    ref_now = now if now is not None else db_now(db)
    return list(
        db.scalars(
            select(GymClass.id)
            .where(
                GymClass.status == "SCHEDULED",
                GymClass.finalization_status == "PENDING",
                GymClass.ends_at <= ref_now,
            )
            .order_by(GymClass.ends_at.asc(), GymClass.id.asc())
            .limit(max(1, batch_limit))
        ).all()
    )


def find_restricted_members_with_active_holds(db: Session, *, now: datetime | None = None) -> list[UUID]:
    ref_now = now if now is not None else db_now(db)
    restricted_subq = select(BookingRestriction.member_id).where(
        BookingRestriction.status == "ACTIVE",
        BookingRestriction.ends_at > ref_now,
    )
    hold_members = set(
        db.scalars(
            select(BookingHold.member_id)
            .where(BookingHold.status == "ACTIVE", BookingHold.member_id.in_(restricted_subq))
            .distinct()
        ).all()
    )
    wl_members = set(
        db.scalars(
            select(ClassWaitlistEntry.member_id)
            .where(
                ClassWaitlistEntry.status.in_(("WAITING", "OFFERED")),
                ClassWaitlistEntry.member_id.in_(restricted_subq),
            )
            .distinct()
        ).all()
    )
    return sorted(hold_members | wl_members, key=str)


def enqueue_due_class_reminders(db: Session, now: datetime) -> int:
    """Enqueue idempotent 24h and pre-cancellation-cutoff reminders for upcoming BOOKED classes."""
    late_hours = late_cancellation_hours()
    # 24h reminder: classes starting in (23h, 24h]; cutoff reminder: (late_hours + 15m, late_hours + 1h15m]
    windows = (
        ("REMINDER_24H", now + timedelta(hours=23), now + timedelta(hours=24)),
        (
            "REMINDER_BEFORE_CUTOFF",
            now + timedelta(hours=late_hours, minutes=15),
            now + timedelta(hours=late_hours + 1, minutes=15),
        ),
    )
    queued = 0
    for reminder_type, lower, upper in windows:
        rows = db.execute(
            select(Booking.id, Booking.member_id, GymClass.id, GymClass.name, GymClass.starts_at, GymClass.schedule_version)
            .join(GymClass, Booking.class_id == GymClass.id)
            .where(
                Booking.status == "BOOKED",
                GymClass.status == "SCHEDULED",
                GymClass.starts_at > lower,
                GymClass.starts_at <= upper,
            )
            .limit(100)
        ).all()
        for booking_id, member_id, class_id, class_name, starts_at, sched_ver in rows:
            enqueue_booking_event(
                db,
                event_type="booking.class.reminder",
                dedup_key=f"reminder:{booking_id}:v{sched_ver}:{reminder_type}",
                correlation_id=f"reminder-{booking_id.hex[:12]}",
                occurred_at=now,
                data={
                    "member_id": str(member_id),
                    "booking_id": str(booking_id),
                    "class_id": str(class_id),
                    "class_name": class_name,
                    "class_starts_at": starts_at.isoformat(),
                    "schedule_version": sched_ver,
                    "reminder_type": reminder_type,
                    "late_cancellation_hours": late_hours,
                },
            )
            queued += 1
    return queued


def run_sweep(db_engine=None, *, now_override: datetime | None = None) -> dict[str, int]:
    target_engine = db_engine or engine()
    metrics = {
        "promoted": 0,
        "completed": 0,
        "needs_review": 0,
        "released_restricted": 0,
        "reminders_queued": 0,
        "outbox_published": 0,
    }

    with Session(target_engine, expire_on_commit=False) as db:
        with db.begin():
            ref_now = now_override if now_override is not None else db_now(db)
            restricted_members = find_restricted_members_with_active_holds(db, now=ref_now)
            due_class_ids = find_due_completion_class_ids(db, now=ref_now)
            waitlist_class_ids = find_candidate_class_ids(db)
            metrics["reminders_queued"] = enqueue_due_class_reminders(db, ref_now)

    # 1. Catch-up release of active holds / waitlist entries for restricted members.
    for member_id in restricted_members:
        cid = f"restriction-cleanup-{uuid4().hex[:12]}"
        try:
            with Session(target_engine, expire_on_commit=False) as db:
                released = release_restricted_member_holds_and_waitlist(db, member_id, cid)
                metrics["released_restricted"] += len(released)
        except Exception as exc:
            logger.warning("restricted_cleanup_failed member_id=%s error=%s", member_id, type(exc).__name__)

    # 2. Automatic class lifecycle completion (with incident/attendance-evidence guard).
    for class_id in due_class_ids:
        cid = f"class-lifecycle-{uuid4().hex[:12]}"
        try:
            with Session(target_engine, expire_on_commit=False) as db:
                _, _, outcome = finalize_class_completion(
                    db,
                    class_id,
                    actor_id=None,
                    actor_role="SYSTEM",
                    correlation_id=cid,
                    allow_auto_review_guard=True,
                    now_override=ref_now,
                )
                if outcome == "COMPLETED":
                    metrics["completed"] += 1
                elif outcome == "NEEDS_REVIEW":
                    metrics["needs_review"] += 1
        except Exception as exc:
            logger.warning("class_completion_failed class_id=%s error=%s", class_id, type(exc).__name__)

    # 3. Expire overdue waitlist holds and promote FIFO waitlisters.
    for class_id in waitlist_class_ids:
        cid = f"waitlist-worker-{uuid4().hex[:12]}"
        try:
            with Session(target_engine, expire_on_commit=False) as db:
                metrics["promoted"] += promote_waitlist_for_class(db, class_id, cid)
        except Exception as exc:
            logger.warning("waitlist_sweep_failed class_id=%s error=%s", class_id, type(exc).__name__)

    # 4. Publish pending booking notification events to RabbitMQ (non-blocking, backoff on outage).
    rabbitmq_url = os.environ.get("RABBITMQ_URL", "").strip()
    if rabbitmq_url:
        try:
            metrics["outbox_published"] = publish_due_booking_events(target_engine, rabbitmq_url)
        except Exception as exc:
            logger.warning("booking_outbox_sweep_failed error=%s", type(exc).__name__)

    return metrics


def run_once(db_engine=None) -> int:
    return run_sweep(db_engine)["promoted"]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    stop = False

    def handle_stop(*_args) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)

    logger.info("Starting GymFlow booking worker (interval=%.1fs)", POLL_INTERVAL_SECONDS)
    while not stop:
        try:
            metrics = run_sweep()
            if any(metrics.values()):
                logger.info(
                    "booking_worker_sweep promoted=%d completed=%d needs_review=%d released_restricted=%d reminders=%d outbox_published=%d",
                    metrics["promoted"],
                    metrics["completed"],
                    metrics["needs_review"],
                    metrics["released_restricted"],
                    metrics["reminders_queued"],
                    metrics["outbox_published"],
                )
        except Exception as exc:
            logger.warning("booking_worker_loop_error=%s", type(exc).__name__)
        for _ in range(max(1, int(POLL_INTERVAL_SECONDS * 2))):
            if stop:
                break
            time.sleep(0.5)
    logger.info("GymFlow booking worker stopped cleanly.")


if __name__ == "__main__":
    main()
