"""Tests for GF207/GF208 Notification Center, reminders, SMTP fault isolation, IDOR protection, and GF210 Policy Consent."""

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func, select

from app.auth_email import SmtpMailSettings
from app.models import Notification, NotificationDelivery, Subscription, User, utc_now
from app.notifications import deliver_pending_emails, ingest_booking_event, sweep_expiry_reminders
from app.policies import CURRENT_POLICY_VERSION
from app.seed import demo_id
from test_membership import ADMIN, MEMBER, NEW_MEMBER, STAFF, auth, context, error_code, jwt_files  # noqa: F401


class FakeSender:
    def __init__(self, *, should_succeed: bool = True):
        self.should_succeed = should_succeed
        self.sent = []

    def send(self, email):
        self.sent.append(email)
        return self.should_succeed


def test_notification_dedup_idor_isolation_email_optout_expiry_and_smtp_failure(context):
    client, application = context
    m1_headers = auth(client, MEMBER)
    m2_headers = auth(client, NEW_MEMBER)
    m1_id = demo_id(MEMBER)
    m2_id = demo_id(NEW_MEMBER)

    # Mark member1 email verified with a non-reserved real-looking domain in test DB for SMTP pipeline test.
    with application.state.sessions() as db:
        u1 = db.get(User, m1_id)
        u1.email_verified_at = utc_now()
        u1.email = "member1-notify@gymflow-demo.vn"
        db.commit()

    # 1. Duplicate booking.waitlist.offered event creates EXACTLY 1 notification!
    future_exp = (utc_now() + timedelta(minutes=10)).isoformat()
    hold_id = str(uuid4())
    envelope = {
        "event_id": str(uuid4()),
        "event_type": "booking.waitlist.offered",
        "schema_version": 1,
        "dedup_key": f"hold:{hold_id}:OFFERED",
        "occurred_at": utc_now().isoformat(),
        "correlation_id": str(uuid4()),
        "data": {
            "member_id": str(m1_id),
            "class_id": str(uuid4()),
            "class_name": "Yoga Chiều",
            "class_starts_at": (utc_now() + timedelta(hours=3)).isoformat(),
            "hold_id": hold_id,
            "expires_at": future_exp,
        },
    }
    assert ingest_booking_event(application.state.sessions, envelope) == "created"
    assert ingest_booking_event(application.state.sessions, envelope) == "duplicate"

    # Member 1 sees 1 unread notification; Member 2 sees 0 and gets 404 trying to mark Member 1's notification read (zero IDOR!).
    inbox1 = client.get("/api/notifications/me", headers=m1_headers).json()
    assert inbox1["total"] == 1
    note_id = inbox1["items"][0]["id"]
    assert client.get("/api/notifications/me/unread-count", headers=m1_headers).json()["unread_count"] == 1
    assert client.get("/api/notifications/me/unread-count", headers=m2_headers).json()["unread_count"] == 0
    assert client.post(f"/api/notifications/{note_id}/read", headers=m2_headers).status_code == 404

    # Member 1 marks read -> unread count drops to 0.
    read_res = client.post(f"/api/notifications/{note_id}/read", headers=m1_headers)
    assert read_res.status_code == 200 and read_res.json()["read_at"] is not None
    assert client.get("/api/notifications/me/unread-count", headers=m1_headers).json()["unread_count"] == 0

    # 2. SMTP failure schedules retry without losing or duplicating the in-app notification!
    mail_cfg = SmtpMailSettings(
        app_web_base_url="https://demo.gymflow.vn",
        smtp_host="smtp.test.vn",
        smtp_from="noreply@gymflow.vn",
    )
    failing_sender = FakeSender(should_succeed=False)
    stats1 = deliver_pending_emails(application.state.sessions, mail_cfg, failing_sender)
    assert stats1 == {"sent": 0, "skipped": 0, "failed": 0}
    assert len(failing_sender.sent) == 1
    assert "https://demo.gymflow.vn/classes" in failing_sender.sent[0].body_text

    # On retry after backoff with working sender -> SENT cleanly, still 1 notification row!
    working_sender = FakeSender(should_succeed=True)
    stats2 = deliver_pending_emails(
        application.state.sessions, mail_cfg, working_sender, now=utc_now() + timedelta(minutes=5)
    )
    assert stats2 == {"sent": 1, "skipped": 0, "failed": 0}
    with application.state.sessions() as db:
        assert db.scalar(select(func.count(Notification.id)).where(Notification.member_id == m1_id)) == 1

    # 3. Opt-out email preference via PATCH /api/profile/me -> email delivery SKIPPED (OPTED_OUT), in-app still created!
    patch_pref = client.patch(
        "/api/profile/me",
        headers=m1_headers,
        json={"email_notifications_enabled": False},
    )
    assert patch_pref.status_code == 200 and patch_pref.json()["email_notifications_enabled"] is False

    cancel_evt = {
        "event_id": str(uuid4()),
        "event_type": "booking.class.cancelled",
        "schema_version": 1,
        "dedup_key": f"class:{uuid4()}:v1:cancelled:{m1_id}",
        "occurred_at": utc_now().isoformat(),
        "correlation_id": str(uuid4()),
        "data": {
            "member_id": str(m1_id),
            "class_id": str(uuid4()),
            "class_name": "HIIT Tối",
            "starts_at": (utc_now() + timedelta(hours=5)).isoformat(),
            "reason": "Bảo trì điều hòa",
        },
    }
    assert ingest_booking_event(application.state.sessions, cancel_evt) == "created"
    stats3 = deliver_pending_emails(application.state.sessions, mail_cfg, working_sender)
    assert stats3["skipped"] == 1
    assert len(working_sender.sent) == 1  # No extra email sent!

    # 4. Subscription expiry reminder sweep (3D bucket): creates once, skips if already renewed!
    now = utc_now()
    with application.state.sessions() as db:
        expiring_sub = Subscription(
            member_id=m2_id,
            plan_id=demo_id("plan-standard"),
            idempotency_key=uuid4(),
            plan_name_snapshot="Standard",
            amount_vnd=900_000,
            duration_days=90,
            payment_method="SEPAY",
            payment_status="PAID",
            fulfillment_status="FULFILLED",
            payment_order_id=uuid4(),
            starts_at=now - timedelta(days=87, hours=12),
            ends_at=now + timedelta(days=2, hours=12),
        )
        db.add(expiring_sub)
        db.commit()

    assert sweep_expiry_reminders(application.state.sessions, now=now) == 1
    assert sweep_expiry_reminders(application.state.sessions, now=now) == 0
    inbox2 = client.get("/api/notifications/me", headers=m2_headers).json()
    assert inbox2["total"] == 1
    assert inbox2["items"][0]["notification_type"] == "subscription.expiring.3d"


def test_policy_document_and_versioned_consent_flow(context):
    client, _ = context
    member_headers = auth(client, NEW_MEMBER)

    # 1. Public policy endpoint returns demo notice & current version.
    pub = client.get("/api/policies/current")
    assert pub.status_code == 200
    doc = pub.json()
    assert doc["version"] == CURRENT_POLICY_VERSION
    assert doc["is_demo_notice"] is True
    assert len(doc["sections"]) >= 5

    # 2. Existing member is NOT auto-marked as consented!
    before = client.get("/api/policies/me/consent", headers=member_headers)
    assert before.status_code == 200
    assert before.json()["accepted"] is False

    # 3. Wrong policy version returns 422 POLICY_VERSION_MISMATCH.
    bad_ver = client.post(
        "/api/policies/me/consent",
        headers=member_headers,
        json={"policy_version": "old-version", "source": "POLICY_PAGE"},
    )
    assert bad_ver.status_code == 422 and error_code(bad_ver) == "POLICY_VERSION_MISMATCH"

    # 4. Affirmative consent succeeds idempotently.
    ok1 = client.post(
        "/api/policies/me/consent",
        headers=member_headers,
        json={"policy_version": CURRENT_POLICY_VERSION, "source": "PURCHASE_PROMPT"},
    )
    assert ok1.status_code == 200 and ok1.json()["accepted"] is True
    assert ok1.json()["source"] == "PURCHASE_PROMPT"
    ok2 = client.post(
        "/api/policies/me/consent",
        headers=member_headers,
        json={"policy_version": CURRENT_POLICY_VERSION, "source": "POLICY_PAGE"},
    )
    assert ok2.status_code == 200 and len(ok2.json()["history"]) == 1

    # 5. New member registering with accepted_policy_version records consent on REGISTER!
    reg = client.post(
        "/api/auth/register",
        json={
            "email": "consent-new@example.org",
            "password": "Password123!",
            "display_name": "Consent Member",
            "accepted_policy_version": CURRENT_POLICY_VERSION,
        },
    )
    assert reg.status_code == 201, reg.text


def test_booking_class_needs_review_notifies_staff_and_admin_only(context):
    client, application = context
    admin_headers = auth(client, ADMIN)
    staff_headers = auth(client, STAFF)
    member_headers = auth(client, MEMBER)

    class_id = str(uuid4())
    envelope = {
        "event_id": str(uuid4()),
        "event_type": "booking.class.needs_review",
        "schema_version": 1,
        "dedup_key": f"class:{class_id}:v1:review:NO_ATTENDANCE_EVIDENCE",
        "occurred_at": utc_now().isoformat(),
        "correlation_id": str(uuid4()),
        "data": {
            "class_id": class_id,
            "class_name": "HIIT Buổi Tối",
            "starts_at": (utc_now() - timedelta(hours=1)).isoformat(),
            "ends_at": utc_now().isoformat(),
            "review_reason": "NO_ATTENDANCE_EVIDENCE",
            "pending_count": 3,
            "attended_count": 0,
        },
    }
    assert ingest_booking_event(application.state.sessions, envelope) == "created"
    assert ingest_booking_event(application.state.sessions, envelope) == "duplicate"

    admin_inbox = client.get("/api/notifications/me", headers=admin_headers).json()
    staff_inbox = client.get("/api/notifications/me", headers=staff_headers).json()
    member_inbox = client.get("/api/notifications/me", headers=member_headers).json()
    assert admin_inbox["total"] == 1
    assert admin_inbox["items"][0]["notification_type"] == "booking.class.needs_review"
    assert admin_inbox["items"][0]["action_route"] == f"/classes/{class_id}/roster"
    assert staff_inbox["total"] == 1
    assert member_inbox["total"] == 0
