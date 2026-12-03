import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import make_engine
from app.models import LoginRateLimit, MembershipAuditLog, Plan, Subscription, User, as_utc, utc_now
from app.payment_events import PaymentSucceeded, PaymentSucceededData, activate_subscription
from app.seed import demo_id
from test_membership import ADMIN, DEMO_PASSWORD, MEMBER, NEW_MEMBER, STAFF, auth, context, error_code, jwt_files


def test_fix04_active_plan_requires_gym_benefit_at_api_and_db_and_preserves_old_snapshots(context):
    client, application = context
    admin = auth(client, ADMIN)
    member = auth(client, NEW_MEMBER)

    # Active plan with allows_gym=False is rejected (422).
    bad_create = client.post("/api/plans", headers=admin, json={
        "name": "Gói rỗng", "amount_vnd": 100_000, "duration_days": 30,
        "is_active": True, "allows_gym": False, "allows_group_classes": False,
    })
    assert bad_create.status_code == 422

    # Inactive draft with allows_gym=False is allowed.
    draft = client.post("/api/plans", headers=admin, json={
        "name": "Gói nháp", "amount_vnd": 100_000, "duration_days": 30,
        "is_active": False, "allows_gym": False, "allows_group_classes": False,
    })
    assert draft.status_code == 201
    draft_id = draft.json()["id"]

    # Activating draft without enabling allows_gym is rejected (422).
    assert client.patch(f"/api/plans/{draft_id}", headers=admin, json={"is_active": True}).status_code == 422

    # Purchasing inactive/no-benefit plan is rejected (409).
    buy_draft = client.post(
        "/api/subscriptions/purchases",
        headers={**member, "Idempotency-Key": str(uuid4())},
        json={"plan_id": draft_id, "payment_method": "CASH"},
    )
    assert buy_draft.status_code == 409 and error_code(buy_draft) == "PLAN_UNAVAILABLE"

    # Enabling both allows_gym + is_active succeeds, then removing allows_gym while active fails (422).
    activated = client.patch(f"/api/plans/{draft_id}", headers=admin, json={"is_active": True, "allows_gym": True})
    assert activated.status_code == 200 and activated.json()["is_active"] and activated.json()["allows_gym"]
    assert client.patch(f"/api/plans/{draft_id}", headers=admin, json={"allows_gym": False}).status_code == 422

    # Direct DB constraint ck_plans_active_benefits rejects raw insert.
    with application.state.sessions() as db:
        db.add(Plan(name="Direct Bad", amount_vnd=50_000, duration_days=10, is_active=True, allows_gym=False, allows_group_classes=False))
        with pytest.raises(IntegrityError, match="ck_plans_active_benefits"):
            db.commit()
        db.rollback()

    # Existing purchased snapshots are unchanged after editing plan price/benefits.
    with application.state.sessions() as db:
        before = db.get(Subscription, demo_id(f"subscription/{MEMBER}"))
        before_snapshot = (before.amount_vnd, before.allows_gym_snapshot, before.allows_classes_snapshot)
    assert client.patch(
        f"/api/plans/{demo_id('plan-standard')}",
        headers=admin,
        json={"amount_vnd": 1_200_000, "allows_group_classes": False},
    ).status_code == 200
    with application.state.sessions() as db:
        after = db.get(Subscription, demo_id(f"subscription/{MEMBER}"))
        assert (after.amount_vnd, after.allows_gym_snapshot, after.allows_classes_snapshot) == before_snapshot


def test_fix04_migration_0004_deactivates_legacy_active_no_benefit_plan(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'mig0004.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "0003_plan_benefits_and_purchase")

    engine = make_engine(url)
    bad_plan_id = uuid4()
    good_plan_id = uuid4()
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO membership_plans (id, name, amount_vnd, duration_days, is_active, allows_gym, allows_group_classes)
            VALUES (:bad, 'Bad Legacy', 100000, 30, true, false, false),
                   (:good, 'Good Legacy', 350000, 30, true, true, false)
        """), {"bad": bad_plan_id.hex, "good": good_plan_id.hex})

    command.upgrade(config, "head")
    with Session(engine) as db:
        assert db.get(Plan, bad_plan_id).is_active is False
        assert db.get(Plan, good_plan_id).is_active is True
    engine.dispose()


def test_fix03_resume_unlinked_purchase_handles_timeout_disabled_provider_rbac_and_event_race(context):
    client, application = context
    member = auth(client, NEW_MEMBER)
    other = auth(client, MEMBER)
    staff = auth(client, STAFF)
    plan_id = str(demo_id("plan-basic"))
    order_id = str(uuid4())
    calls = []
    remote_orders = {}

    def payment_handler(request):
        calls.append((request.method, request.url.path))
        if request.method == "GET" and request.url.path.startswith("/internal/payment-orders/by-subscription/"):
            sub_id = request.url.path.rsplit("/", 1)[-1]
            if sub_id in remote_orders:
                return httpx.Response(200, json=remote_orders[sub_id])
            return httpx.Response(404)
        snapshot = json.loads(request.content)
        # First POST simulates remote commit + lost response!
        if len(calls) == 1:
            remote_orders[snapshot["subscription_id"]] = {**snapshot, "id": order_id}
            raise httpx.ReadTimeout("timeout after remote commit", request=request)
        remote_orders[snapshot["subscription_id"]] = {**snapshot, "id": order_id}
        return httpx.Response(201, json=remote_orders[snapshot["subscription_id"]])

    with httpx.Client(base_url="http://payment.test", transport=httpx.MockTransport(payment_handler)) as pclient:
        application.state.payment_client = pclient
        failed = client.post(
            "/api/subscriptions/purchases",
            headers={**member, "Idempotency-Key": str(uuid4())},
            json={"plan_id": plan_id, "payment_method": "SEPAY"},
        )
        assert failed.status_code == 503
        listed = client.get("/api/subscriptions/me", headers=member).json()
        assert listed["total"] == 1 and listed["items"][0]["payment_order_id"] is None
        purchase_id = listed["items"][0]["id"]

        # Cross-member resume is denied (404); Staff cannot resume member's VNPAY purchase (403)!
        assert client.post(f"/api/subscriptions/me/{purchase_id}/resume", headers=other).status_code == 404
        assert client.post(
            f"/api/members/{demo_id(NEW_MEMBER)}/subscriptions/{purchase_id}/resume", headers=staff,
        ).status_code == 403

        # Member resumes WITHOUT needing original frontend Idempotency-Key -> remote GET finds committed order!
        resumed = client.post(f"/api/subscriptions/me/{purchase_id}/resume", headers=member)
        assert resumed.status_code == 200 and resumed.json()["payment_order_id"] == order_id
        # Second resume is a pure idempotent read without extra Payment calls.
        before_calls = len(calls)
        again = client.post(f"/api/subscriptions/me/{purchase_id}/resume", headers=member)
        assert again.status_code == 200 and again.json()["payment_order_id"] == order_id
        assert len(calls) == before_calls

    # Test Staff resuming an unlinked CASH purchase AND event arriving before resume.
    cash_order_id = uuid4()
    with application.state.sessions.begin() as db:
        plan = db.get(Plan, demo_id("plan-basic"))
        cash_sub = Subscription(
            member_id=demo_id(NEW_MEMBER), plan_id=plan.id, idempotency_key=uuid4(),
            plan_name_snapshot=plan.name, amount_vnd=plan.amount_vnd, duration_days=plan.duration_days,
            payment_method="CASH", allows_gym_snapshot=True, allows_classes_snapshot=False, created_by=demo_id(STAFF),
        )
        db.add(cash_sub)
    # Event arrives before link_order!
    now = utc_now()
    event = PaymentSucceeded(
        event_id=uuid4(), event_type="payment.succeeded", schema_version=1, occurred_at=now, correlation_id=uuid4(),
        data=PaymentSucceededData(
            payment_order_id=cash_order_id, subscription_id=cash_sub.id, member_id=cash_sub.member_id,
            plan_id=cash_sub.plan_id, amount_vnd=cash_sub.amount_vnd, currency="VND", provider="CASH", paid_at=now,
        ),
    )
    assert activate_subscription(application.state.sessions, event) == "activated"
    resumed_paid = client.post(
        f"/api/members/{demo_id(NEW_MEMBER)}/subscriptions/{cash_sub.id}/resume", headers=staff,
    )
    assert resumed_paid.status_code == 200 and resumed_paid.json()["status"] == "ACTIVE"
    assert resumed_paid.json()["payment_order_id"] == str(cash_order_id)


def test_fix05_purchase_preview_shows_stacking_and_basic_to_standard_warning(context):
    client, application = context
    member = auth(client, NEW_MEMBER)
    staff = auth(client, STAFF)
    now = utc_now()
    basic_id = demo_id("plan-basic")
    standard_id = demo_id("plan-standard")

    # No active plan yet -> starts immediately, no renewal warning.
    fresh = client.get(f"/api/subscriptions/me/preview?plan_id={basic_id}", headers=member)
    assert fresh.status_code == 200
    assert fresh.json()["is_renewal"] is False and fresh.json()["warnings"] == []

    # Give active Basic (gym only) -> previewing Standard warns about stacking and no instant class upgrade.
    with application.state.sessions.begin() as db:
        plan = db.get(Plan, basic_id)
        db.add(Subscription(
            member_id=demo_id(NEW_MEMBER), plan_id=plan.id, idempotency_key=uuid4(),
            plan_name_snapshot=plan.name, amount_vnd=plan.amount_vnd, duration_days=plan.duration_days,
            payment_method="CASH", allows_gym_snapshot=True, allows_classes_snapshot=False,
            payment_status="PAID", starts_at=now - timedelta(days=5), ends_at=now + timedelta(days=25),
        ))

    renewal = client.get(f"/api/subscriptions/me/preview?plan_id={standard_id}", headers=member)
    assert renewal.status_code == 200
    body = renewal.json()
    assert body["is_renewal"] is True
    assert body["current_active_plan_name"] == "Basic"
    assert len(body["warnings"]) >= 2
    assert any("không nâng cấp tức thời" in w for w in body["warnings"])
    assert client.get(
        f"/api/members/{demo_id(NEW_MEMBER)}/subscriptions/preview?plan_id={standard_id}", headers=staff,
    ).status_code == 200


def test_fix08_and_fix09_login_rate_limit_admin_password_reset_and_audit(context):
    client, application = context
    application.state.settings = replace(
        application.state.settings,
        login_rate_limit_max_attempts=3,
        login_rate_limit_cooldown_seconds=60,
        login_rate_limit_window_seconds=60,
    )
    # 3 failed attempts for an existing account AND a non-existent account both throttle identically (no enumeration).
    for email in (MEMBER, "nobody-exists@gymflow.test"):
        for _ in range(3):
            res = client.post("/api/auth/login", json={"email": email, "password": "wrong-password"})
            assert res.status_code == 401
        # Spoofed X-Forwarded-For cannot bypass rate limiting!
        blocked = client.post(
            "/api/auth/login",
            json={"email": email, "password": DEMO_PASSWORD},
            headers={"X-Forwarded-For": "203.0.113.99"},
        )
        assert blocked.status_code == 429 and error_code(blocked) == "RATE_LIMITED"
        assert int(blocked.headers["Retry-After"]) >= 1

    # Cooldown expiry restores valid sign-in and clears bucket.
    with application.state.sessions.begin() as db:
        for row in db.scalars(select(LoginRateLimit)):
            row.blocked_until = utc_now() - timedelta(seconds=1)
    ok = client.post("/api/auth/login", json={"email": MEMBER, "password": DEMO_PASSWORD})
    assert ok.status_code == 200
    old_member_headers = {"Authorization": f"Bearer {ok.json()['access_token']}"}

    # Admin password reset forces must_change_password, revokes old JWT, and writes redacted audit log.
    admin = auth(client, ADMIN)
    staff = auth(client, STAFF)
    temp_pw = "TempResetPass#2026!"
    reset_path = f"/api/members/{demo_id(MEMBER)}/reset-password"
    assert client.post(reset_path, headers=staff, json={"temporary_password": temp_pw, "reason": "Test"}).status_code == 403
    reset = client.post(reset_path, headers=admin, json={"temporary_password": temp_pw, "reason": "Hội viên quên mật khẩu tại quầy"})
    assert reset.status_code == 200 and reset.json()["must_change_password"] is True
    assert client.get("/api/profile/me", headers=old_member_headers).status_code == 401

    # Audit endpoint is Admin-only and never leaks passwords or tokens.
    assert client.get("/api/audit/membership", headers=staff).status_code == 403
    logs = client.get("/api/audit/membership", headers=admin).json()
    actions = {item["action"] for item in logs["items"]}
    assert {"LOGIN_RATE_LIMITED", "PASSWORD_RESET"} <= actions
    serialized = json.dumps(logs)
    assert temp_pw not in serialized and DEMO_PASSWORD not in serialized
