"""Notification Center, idempotent Booking/Payment event inbox, subscription expiry reminders, and non-blocking SMTP delivery."""

from datetime import datetime, timedelta
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from .auth import SignedIn, require_role
from .auth_email import OutboundEmail, SmtpEmailSender, is_reserved_test_email
from .config import Settings
from .database import Database, Limit, Offset, paginate
from .errors import ApiError
from .models import Notification, NotificationDelivery, Subscription, User, as_utc, utc_now
from .schemas import Page, VIETNAM_TIMEZONE


logger = logging.getLogger("uvicorn.error")
router = APIRouter(prefix="/api/notifications", tags=["Notifications"])

MAX_EMAIL_ATTEMPTS = 3
EMAIL_RETRY_BACKOFF_SECONDS = (60, 300, 900)
EXPIRY_REMINDER_BUCKETS = (
    ("7D", timedelta(days=6), timedelta(days=7)),
    ("3D", timedelta(days=2), timedelta(days=3)),
    ("1D", timedelta(hours=2), timedelta(days=1)),
)
BOOKING_ROUTING_PATTERNS = ("booking.*",)


class NotificationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    notification_type: str
    title: str
    body: str
    action_route: str | None = None
    expires_at: datetime | None = None
    read_at: datetime | None = None
    created_at: datetime
    is_expired: bool = False

    @classmethod
    def from_model(cls, row: Notification, now: datetime) -> "NotificationView":
        exp = as_utc(row.expires_at) if row.expires_at is not None else None
        return cls(
            id=row.id,
            notification_type=row.notification_type,
            title=row.title,
            body=row.body,
            action_route=row.action_route,
            expires_at=exp,
            read_at=as_utc(row.read_at) if row.read_at is not None else None,
            created_at=as_utc(row.created_at),
            is_expired=bool(exp is not None and exp <= now),
        )


class UnreadCountView(BaseModel):
    unread_count: int


def _safe_route(route: str | None) -> str | None:
    if not route:
        return None
    cleaned = route.strip()
    if not cleaned.startswith("/") or cleaned.startswith("//"):
        return None
    return cleaned[:200]


def _fmt_vn(iso_or_dt: str | datetime | None) -> str:
    if iso_or_dt is None:
        return ""
    if isinstance(iso_or_dt, str):
        try:
            dt = datetime.fromisoformat(iso_or_dt)
        except ValueError:
            return iso_or_dt
    else:
        dt = iso_or_dt
    local = as_utc(dt).astimezone(VIETNAM_TIMEZONE)
    return local.strftime("%H:%M %d/%m/%Y")


def create_notification(
    database: Session,
    *,
    member_id: UUID,
    notification_type: str,
    title: str,
    body: str,
    dedup_key: str,
    action_route: str | None = None,
    expires_at: datetime | None = None,
    enqueue_email: bool = False,
) -> tuple[Notification | None, bool]:
    """Create a deduplicated in-app notification (and optional EMAIL delivery row) inside current session."""
    key = dedup_key[:160]
    existing = database.scalar(select(Notification).where(Notification.dedup_key == key))
    if existing is not None:
        return existing, False

    if database.scalar(select(User.id).where(User.id == member_id)) is None:
        return None, False

    now = utc_now()
    note = Notification(
        member_id=member_id,
        notification_type=notification_type[:64],
        title=title[:200],
        body=body,
        action_route=_safe_route(action_route),
        dedup_key=key,
        expires_at=expires_at,
        created_at=now,
    )
    try:
        with database.begin_nested():
            database.add(note)
            database.flush()
            database.add(
                NotificationDelivery(
                    notification_id=note.id,
                    channel="IN_APP",
                    status="SENT",
                    attempts=1,
                    sent_at=now,
                    created_at=now,
                )
            )
            if enqueue_email and (expires_at is None or as_utc(expires_at) > now):
                database.add(
                    NotificationDelivery(
                        notification_id=note.id,
                        channel="EMAIL",
                        status="PENDING",
                        attempts=0,
                        next_retry_at=now,
                        created_at=now,
                    )
                )
            database.flush()
        return note, True
    except IntegrityError:
        existing = database.scalar(select(Notification).where(Notification.dedup_key == key))
        return existing, False


def ingest_booking_event(sessions: sessionmaker, envelope: dict[str, Any]) -> str:
    """Translate a Booking RabbitMQ event envelope into a deduplicated notification."""
    event_type = str(envelope.get("event_type", "")).strip()
    dedup_key = str(envelope.get("dedup_key") or envelope.get("event_id") or "").strip()
    data = envelope.get("data")
    if not event_type or not dedup_key or not isinstance(data, dict):
        return "ignored"

    if event_type == "booking.class.needs_review":
        cls_id = str(data.get("class_id") or "").strip()
        cls_name = str(data.get("class_name") or "Lớp nhóm")
        starts_txt = _fmt_vn(data.get("starts_at") or data.get("class_starts_at"))
        reason_code = str(data.get("review_reason") or "NO_ATTENDANCE_EVIDENCE")
        reason_label = (
            "có báo cáo sự cố điểm danh"
            if reason_code == "INCIDENT_REPORTED"
            else "chưa có lượt điểm danh nào (hệ thống không tự phạt vắng mặt)"
        )
        pending_count = int(data.get("pending_count") or 0)
        route = f"/classes/{cls_id}/roster" if cls_id else "/classes"
        title = f"Lớp cần rà soát chốt buổi: {cls_name}"
        body = (
            f"Lớp {cls_name} ({starts_txt}) đã kết thúc và chuyển sang hàng đợi rà soát vì {reason_label}. "
            f"Còn {pending_count} lượt đặt chưa chốt — vui lòng kiểm tra và hoàn tất lớp thủ công."
        )
        created_any = False
        with sessions.begin() as database:
            operator_ids = list(
                database.scalars(
                    select(User.id).where(User.role.in_(("ADMIN", "STAFF")), User.is_active.is_(True))
                ).all()
            )
            for operator_id in operator_ids:
                _, created = create_notification(
                    database,
                    member_id=operator_id,
                    notification_type=event_type,
                    title=title,
                    body=body,
                    dedup_key=f"evt:{dedup_key}:{operator_id}",
                    action_route=route,
                    enqueue_email=False,
                )
                created_any = created_any or created
        return "created" if created_any else "duplicate"

    raw_member = data.get("member_id")
    if not raw_member:
        return "ignored"
    try:
        member_id = UUID(str(raw_member))
    except ValueError:
        return "ignored"

    title = ""
    body = ""
    route = "/classes"
    expires_at: datetime | None = None
    send_email = False

    cls_name = str(data.get("class_name") or "Lớp nhóm")
    starts_txt = _fmt_vn(data.get("class_starts_at") or data.get("starts_at"))

    if event_type == "booking.waitlist.offered":
        exp_raw = data.get("expires_at")
        if exp_raw:
            try:
                expires_at = as_utc(datetime.fromisoformat(str(exp_raw)))
            except ValueError:
                expires_at = None
        exp_txt = _fmt_vn(expires_at)
        title = f"Có suất trống lớp {cls_name} — xác nhận ngay!"
        body = (
            f"Bạn được giữ chỗ ưu tiên từ danh sách chờ cho lớp {cls_name} ({starts_txt}). "
            f"Hạn xác nhận đến {exp_txt}. Nếu hết hạn, chỗ sẽ tự chuyển cho người tiếp theo mà không phạt."
        )
        route = "/classes"
        send_email = True
    elif event_type == "booking.waitlist.closed":
        reason = str(data.get("reason") or "")
        title = f"Cập nhật danh sách chờ lớp {cls_name}"
        if reason == "HOLD_EXPIRED":
            body = f"Lượt giữ chỗ lớp {cls_name} đã hết hạn và được chuyển cho hội viên tiếp theo (không tính vi phạm)."
        elif reason == "SCHEDULE_CONFLICT":
            body = f"Yêu cầu danh sách chờ lớp {cls_name} đã đóng do trùng lịch với lớp khác bạn đã đặt."
        else:
            body = f"Yêu cầu danh sách chờ lớp {cls_name} đã được đóng ({reason or 'cập nhật hệ thống'})."
        route = "/classes"
    elif event_type == "booking.confirmed":
        title = f"Đặt chỗ thành công: {cls_name}"
        body = f"Bạn đã xác nhận suất tập lớp {cls_name} lúc {starts_txt}. Hủy miễn phí trước giờ học tối thiểu 4 giờ."
        route = "/history/bookings"
    elif event_type == "booking.cancelled":
        is_late = bool(data.get("is_late"))
        title = f"Đã hủy đặt chỗ lớp {cls_name}"
        body = (
            f"Bạn đã hủy lớp {cls_name} ({starts_txt}) trong khung hủy muộn (<4 giờ) nên hệ thống ghi nhận 1 điểm vi phạm (30 ngày)."
            if is_late
            else f"Bạn đã hủy đặt chỗ lớp {cls_name} ({starts_txt}) đúng hạn, không bị tính vi phạm."
        )
        route = "/history/bookings"
    elif event_type == "booking.class.cancelled":
        reason = str(data.get("reason") or "Lý do vận hành")
        title = f"Phòng tập hủy lớp {cls_name}"
        body = f"Lớp {cls_name} ({starts_txt}) đã bị hủy bởi phòng tập ({reason}). Bạn không bị phạt vi phạm; vui lòng chọn khung giờ khác."
        route = "/classes"
        send_email = True
    elif event_type == "booking.class.rescheduled":
        title = f"Lịch lớp {cls_name} vừa thay đổi"
        body = f"Lớp {cls_name} đã cập nhật thời gian/phòng mới ({starts_txt}). Vui lòng kiểm tra lại lịch tập của bạn."
        route = "/history/bookings"
        send_email = True
    elif event_type == "booking.class.reminder":
        rtype = str(data.get("reminder_type") or "REMINDER_24H")
        late_h = int(data.get("late_cancellation_hours") or 4)
        if rtype == "REMINDER_BEFORE_CUTOFF":
            title = f"Sắp hết hạn hủy miễn phí: {cls_name}"
            body = f"Lớp {cls_name} diễn ra lúc {starts_txt}. Bạn còn khoảng 1 giờ trước mốc hủy miễn phí ({late_h} giờ trước lớp)."
        else:
            title = f"Nhắc lịch tập ngày mai: {cls_name}"
            body = f"Bạn có lịch lớp {cls_name} vào lúc {starts_txt}. Nhớ mang thẻ QR hội viên để điểm danh trước giờ học 15 phút."
        route = "/history/bookings"
        send_email = True
    elif event_type == "booking.strike.recorded":
        stype = "Hủy muộn (<4h)" if data.get("strike_type") == "LATE_CANCELLATION" else "Vắng không điểm danh"
        title = f"Ghi nhận 1 vi phạm đặt lớp ({stype})"
        body = f"Hệ thống ghi nhận 1 điểm vi phạm ({stype}, hiệu lực 30 ngày). Đạt 3 vi phạm trong 30 ngày sẽ tạm hạn chế đặt lớp 7 ngày."
        route = "/history/bookings"
    elif event_type == "booking.restriction.created":
        until_txt = _fmt_vn(data.get("ends_at"))
        title = "Tạm hạn chế đặt lớp mới trong 7 ngày"
        body = (
            f"Do đạt 3 điểm vi phạm đặt lớp trong 30 ngày, quyền đặt lớp mới tạm hạn chế đến {until_txt}. "
            f"Bạn vẫn vào phòng tập gym tự do, xem/hủy lớp đã đặt và điểm danh các lớp đã xác nhận bình thường."
        )
        route = "/history/bookings"
        send_email = True
    elif event_type == "booking.restriction.revoked":
        title = "Đã gỡ hạn chế đặt lớp mới"
        body = "Quản trị viên đã điều chỉnh điểm danh và gỡ đợt hạn chế đặt lớp của bạn. Bạn có thể đặt lớp trở lại ngay."
        route = "/classes"
    else:
        return "ignored"

    with sessions.begin() as database:
        _, created = create_notification(
            database,
            member_id=member_id,
            notification_type=event_type,
            title=title,
            body=body,
            dedup_key=f"evt:{dedup_key}",
            action_route=route,
            expires_at=expires_at,
            enqueue_email=send_email,
        )
    return "created" if created else "duplicate"


def sweep_expiry_reminders(sessions: sessionmaker, *, now: datetime | None = None) -> int:
    """Create idempotent 7d / 3d / 1d subscription expiry reminders (skipping members who already renewed)."""
    ref_now = now or utc_now()
    created_total = 0
    with sessions.begin() as database:
        for bucket, low_delta, high_delta in EXPIRY_REMINDER_BUCKETS:
            subs = list(
                database.scalars(
                    select(Subscription)
                    .where(
                        Subscription.payment_status == "PAID",
                        Subscription.fulfillment_status == "FULFILLED",
                        Subscription.upgrade_target_subscription_id.is_(None),
                        Subscription.ends_at > ref_now + low_delta,
                        Subscription.ends_at <= ref_now + high_delta,
                    )
                    .limit(100)
                ).all()
            )
            for sub in subs:
                # Skip if member already has a later paid primary renewal scheduled.
                has_renewal = (
                    database.scalar(
                        select(Subscription.id)
                        .where(
                            Subscription.member_id == sub.member_id,
                            Subscription.payment_status == "PAID",
                            Subscription.fulfillment_status == "FULFILLED",
                            Subscription.upgrade_target_subscription_id.is_(None),
                            Subscription.ends_at > sub.ends_at,
                        )
                        .limit(1)
                    )
                    is not None
                )
                if has_renewal:
                    continue
                days_label = {"7D": "7 ngày", "3D": "3 ngày", "1D": "24 giờ"}[bucket]
                end_txt = _fmt_vn(sub.ends_at)
                _, created = create_notification(
                    database,
                    member_id=sub.member_id,
                    notification_type=f"subscription.expiring.{bucket.lower()}",
                    title=f"Gói {sub.plan_name_snapshot} sắp hết hạn (còn {days_label})",
                    body=(
                        f"Gói tập {sub.plan_name_snapshot} của bạn sẽ hết hạn vào lúc {end_txt}. "
                        f"Bạn có thể chủ động gia hạn nối tiếp bất cứ lúc nào (hệ thống không tự động trừ tiền)."
                    ),
                    dedup_key=f"sub-expiry:{sub.id}:{bucket}",
                    action_route="/plans",
                    expires_at=as_utc(sub.ends_at) if sub.ends_at else None,
                    enqueue_email=True,
                )
                if created:
                    created_total += 1
    return created_total


def deliver_pending_emails(
    sessions: sessionmaker,
    settings: Settings,
    sender: SmtpEmailSender,
    *,
    batch_size: int = 20,
    now: datetime | None = None,
) -> dict[str, int]:
    """Process pending EMAIL notification deliveries OUTSIDE long DB locks with sanitized errors and retry backoff."""
    ref_now = now or utc_now()
    stats = {"sent": 0, "skipped": 0, "failed": 0}
    with sessions() as database:
        rows = database.execute(
            select(NotificationDelivery, Notification, User)
            .join(Notification, Notification.id == NotificationDelivery.notification_id)
            .join(User, User.id == Notification.member_id)
            .where(
                NotificationDelivery.channel == "EMAIL",
                NotificationDelivery.status == "PENDING",
                (NotificationDelivery.next_retry_at.is_(None)) | (NotificationDelivery.next_retry_at <= ref_now),
            )
            .order_by(NotificationDelivery.created_at.asc(), NotificationDelivery.id.asc())
            .limit(batch_size)
        ).all()
        work = [
            (
                d.id,
                u.email,
                u.display_name,
                u.is_active,
                u.email_verified_at is not None,
                bool(u.email_notifications_enabled),
                n.notification_type,
                n.title,
                n.body,
                n.action_route,
                as_utc(n.expires_at) if n.expires_at else None,
            )
            for d, n, u in rows
        ]

    for (
        delivery_id,
        recipient,
        display_name,
        is_active,
        email_verified,
        email_enabled,
        ntype,
        title,
        body,
        action_route,
        expires_at,
    ) in work:
        skip_reason: str | None = None
        if not is_active:
            skip_reason = "MEMBER_INACTIVE"
        elif not email_enabled:
            skip_reason = "OPTED_OUT"
        elif not email_verified:
            skip_reason = "EMAIL_UNVERIFIED"
        elif expires_at is not None and expires_at <= ref_now:
            skip_reason = "EXPIRED_BEFORE_SEND"
        elif not settings.smtp_configured:
            skip_reason = "SMTP_NOT_CONFIGURED"
        elif is_reserved_test_email(recipient):
            skip_reason = "RESERVED_TEST_DOMAIN"

        if skip_reason is not None:
            with sessions.begin() as database:
                row = database.get(NotificationDelivery, delivery_id, with_for_update=True)
                if row is not None and row.status == "PENDING":
                    row.status = "SKIPPED"
                    row.error_code = skip_reason
                    stats["skipped"] += 1
            continue

        link_url = f"{settings.app_web_base_url}{action_route or '/notifications'}"
        email_body = (
            f"Xin chào {display_name},\n\n"
            f"{body}\n\n"
            f"Mở GymFlow để xem chi tiết: {link_url}\n\n"
            f"Lưu ý: GymFlow không bao giờ gửi mã QR hay tự xác nhận đặt lớp qua liên kết trong email. "
            f"Bạn có thể tắt thông báo email bất cứ lúc nào tại mục Hồ sơ."
        )
        ok = sender.send(
            OutboundEmail(
                recipient=recipient,
                subject=f"GymFlow — {title}",
                body_text=email_body,
                purpose=f"NOTIFY:{ntype}",
                action_url=link_url,
            )
        )
        done_now = utc_now()
        with sessions.begin() as database:
            row = database.get(NotificationDelivery, delivery_id, with_for_update=True)
            if row is None or row.status != "PENDING":
                continue
            row.attempts += 1
            if ok:
                row.status = "SENT"
                row.sent_at = done_now
                row.error_code = None
                stats["sent"] += 1
            else:
                if row.attempts >= MAX_EMAIL_ATTEMPTS:
                    row.status = "FAILED"
                    row.error_code = "SMTP_DELIVERY_FAILED"
                    stats["failed"] += 1
                else:
                    delay = EMAIL_RETRY_BACKOFF_SECONDS[min(row.attempts - 1, len(EMAIL_RETRY_BACKOFF_SECONDS) - 1)]
                    row.next_retry_at = done_now + timedelta(seconds=delay)
                    row.error_code = "SMTP_RETRY_SCHEDULED"
    return stats


# --- Member-scoped Notification APIs (strictly owned by current user, zero IDOR) ---


@router.get("/me")
def list_my_notifications(
    principal: SignedIn,
    database: Database,
    unread_only: bool = False,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[NotificationView]:
    require_role(principal, "MEMBER", "STAFF", "ADMIN")
    statement = select(Notification).where(Notification.member_id == principal.user_id)
    if unread_only:
        statement = statement.where(Notification.read_at.is_(None))
    statement = statement.order_by(Notification.created_at.desc(), Notification.id.desc())
    rows, total = paginate(database, statement, limit, offset)
    now = utc_now()
    return Page(
        items=[NotificationView.from_model(row, now) for row in rows],
        limit=limit,
        offset=offset,
        total=total,
    )


@router.get("/me/unread-count")
def my_unread_count(principal: SignedIn, database: Database) -> UnreadCountView:
    require_role(principal, "MEMBER", "STAFF", "ADMIN")
    count = (
        database.scalar(
            select(func.count(Notification.id)).where(
                Notification.member_id == principal.user_id,
                Notification.read_at.is_(None),
            )
        )
        or 0
    )
    return UnreadCountView(unread_count=int(count))


@router.post("/{notification_id}/read")
def mark_notification_read(notification_id: UUID, principal: SignedIn, database: Database) -> NotificationView:
    require_role(principal, "MEMBER", "STAFF", "ADMIN")
    row = database.scalar(
        select(Notification)
        .where(Notification.id == notification_id, Notification.member_id == principal.user_id)
        .with_for_update()
    )
    if row is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy thông báo.")
    now = utc_now()
    if row.read_at is None:
        row.read_at = now
        database.commit()
    return NotificationView.from_model(row, now)


@router.post("/me/read-all")
def mark_all_notifications_read(principal: SignedIn, database: Database) -> UnreadCountView:
    require_role(principal, "MEMBER", "STAFF", "ADMIN")
    now = utc_now()
    database.execute(
        update(Notification)
        .where(Notification.member_id == principal.user_id, Notification.read_at.is_(None))
        .values(read_at=now)
    )
    database.commit()
    return UnreadCountView(unread_count=0)
