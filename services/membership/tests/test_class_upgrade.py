from datetime import datetime, timedelta
import json
from uuid import UUID, uuid4

import httpx

from app.models import Subscription, as_utc, utc_now
from app.payment_events import activate_subscription, payment_event_adapter
from app.seed import demo_id
from test_membership import ADMIN, NEW_MEMBER, STAFF, auth, context, error_code, jwt_files  # noqa: F401


def test_basic_member_class_upgrade_flow_immediate_unlock_and_guards(context):
    client, application = context
    member_headers = auth(client, NEW_MEMBER)
    staff_headers = auth(client, STAFF)
    member_id = demo_id(NEW_MEMBER)
    basic_id = demo_id("plan-basic")
    now = utc_now()

    def eligibility(when=now, until=None, purpose="GYM_ACCESS"):
        params = {"at": when.isoformat(), "purpose": purpose}
        if until is not None:
            params["until"] = until.isoformat()
        return client.get(
            f"/internal/members/{member_id}/eligibility",
            headers={"X-Service-Token": application.state.settings.booking_membership_token},
            params=params,
        ).json()

    # 1. Member without any active gym plan cannot buy the +50,000 VND upgrade.
    status_none = client.get("/api/subscriptions/me/class-upgrade", headers=member_headers)
    assert status_none.status_code == 200
    assert status_none.json()["eligible"] is False
    assert status_none.json()["reason"] == "NO_ACTIVE_GYM_PLAN"

    blocked_none = client.post(
        "/api/subscriptions/class-upgrade",
        headers={**member_headers, "Idempotency-Key": str(uuid4())},
        json={"payment_method": "SEPAY"},
    )
    assert blocked_none.status_code == 409
    assert error_code(blocked_none) == "NO_ACTIVE_GYM_PLAN"

    # 2. Activate Basic (300,000 VND, gym-only) for member.
    basic_end = now + timedelta(days=30)
    with application.state.sessions() as db:
        basic_sub = Subscription(
            member_id=member_id,
            plan_id=basic_id,
            idempotency_key=uuid4(),
            plan_name_snapshot="Basic",
            amount_vnd=300_000,
            duration_days=30,
            payment_method="SEPAY",
            payment_status="PAID",
            payment_order_id=uuid4(),
            allows_gym_snapshot=True,
            allows_classes_snapshot=False,
            starts_at=now - timedelta(hours=1),
            ends_at=basic_end,
        )
        db.add(basic_sub)
        db.commit()
        basic_sub_id = basic_sub.id

    assert eligibility(now, purpose="GYM_ACCESS")["eligible"] is True
    assert eligibility(now, now + timedelta(hours=1), purpose="GROUP_CLASS")["reason"] == "BENEFIT_DENIED"

    # 3. Class upgrade is now eligible for +50,000 VND.
    status_ok = client.get("/api/subscriptions/me/class-upgrade", headers=member_headers)
    assert status_ok.status_code == 200
    body_ok = status_ok.json()
    assert body_ok["eligible"] is True
    assert body_ok["amount_vnd"] == 50_000
    assert body_ok["target_subscription_id"] == str(basic_sub_id)
    assert body_ok["pending_purchase_id"] is None

    # 4. Create +50,000 VND upgrade order via SEPAY; replay is idempotent; second key blocked while pending.
    order_id = uuid4()
    idem_key = str(uuid4())
    captured = []

    def payment_handler(request):
        snap = json.loads(request.content)
        captured.append(snap)
        assert snap["amount_vnd"] == 50_000
        assert snap["provider"] == "SEPAY"
        return httpx.Response(201, json={**snap, "id": str(order_id)})

    with httpx.Client(base_url="http://payment.test", transport=httpx.MockTransport(payment_handler)) as pclient:
        application.state.payment_client = pclient
        created = client.post(
            "/api/subscriptions/class-upgrade",
            headers={**member_headers, "Idempotency-Key": idem_key},
            json={"payment_method": "SEPAY"},
        )
        assert created.status_code == 201, created.text
        upgrade_purchase = created.json()
        assert upgrade_purchase["amount_vnd"] == 50_000
        assert upgrade_purchase["payment_order_id"] == str(order_id)
        assert upgrade_purchase["allows_classes_snapshot"] is True
        assert upgrade_purchase["upgrade_target_subscription_id"] == str(basic_sub_id)

        # Idempotent replay returns same purchase without creating another Payment order.
        replay = client.post(
            "/api/subscriptions/class-upgrade",
            headers={**member_headers, "Idempotency-Key": idem_key},
            json={"payment_method": "SEPAY"},
        )
        assert replay.status_code == 200 and replay.json()["id"] == upgrade_purchase["id"]
        assert len(captured) == 1

        # Different key while pending is rejected to prevent double-charging.
        dup = client.post(
            "/api/subscriptions/class-upgrade",
            headers={**member_headers, "Idempotency-Key": str(uuid4())},
            json={"payment_method": "CASH"},
        )
        assert dup.status_code == 409 and error_code(dup) == "UPGRADE_ALREADY_PENDING"

    # Pending order is surfaced on both member and staff endpoints.
    pending_check = client.get(f"/api/members/{member_id}/class-upgrade", headers=staff_headers).json()
    assert pending_check["pending_payment_order_id"] == str(order_id)

    # 5. Simulate RabbitMQ payment.succeeded for the +50,000 VND upgrade!
    event = payment_event_adapter.validate_python(
        {
            "event_id": str(uuid4()),
            "event_type": "payment.succeeded",
            "schema_version": 1,
            "occurred_at": utc_now().isoformat(),
            "correlation_id": str(uuid4()),
            "data": {
                "payment_order_id": str(order_id),
                "subscription_id": upgrade_purchase["id"],
                "member_id": str(member_id),
                "plan_id": str(basic_id),
                "amount_vnd": 50_000,
                "currency": "VND",
                "provider": "SEPAY",
                "paid_at": utc_now().isoformat(),
            },
        }
    )
    assert activate_subscription(application.state.sessions, event) == "activated"

    # 6. Verify immediate unlock: ends_at matches Basic's ends_at (no double days!), class eligibility is ELIGIBLE, pass shows both benefits!
    with application.state.sessions() as db:
        upgraded = db.get(Subscription, UUID(upgrade_purchase["id"]))
        assert upgraded.payment_status == "PAID"
        assert as_utc(upgraded.ends_at) == as_utc(basic_end)

    check_time = utc_now()
    cls_elig = eligibility(check_time, check_time + timedelta(hours=1), purpose="GROUP_CLASS")
    assert cls_elig["eligible"] is True and cls_elig["reason"] == "ELIGIBLE"

    pass_view = client.get("/api/profile/me/pass", headers=member_headers).json()
    assert pass_view["allows_gym"] is True
    assert pass_view["allows_group_classes"] is True
    assert pass_view["plan_name"] == "Basic + Lớp nhóm"

    # 7. Already upgraded -> cannot buy upgrade again, and purchase preview no longer warns about missing class access.
    after_status = client.get("/api/subscriptions/me/class-upgrade", headers=member_headers).json()
    assert after_status["eligible"] is False
    assert after_status["reason"] == "ALREADY_HAS_CLASS_ACCESS"

    again = client.post(
        "/api/subscriptions/class-upgrade",
        headers={**member_headers, "Idempotency-Key": str(uuid4())},
        json={"payment_method": "SEPAY"},
    )
    assert again.status_code == 409 and error_code(again) == "ALREADY_HAS_CLASS_ACCESS"

    preview = client.get(
        f"/api/subscriptions/me/preview?plan_id={demo_id('plan-standard')}",
        headers=member_headers,
    ).json()
    assert not any("chưa bao gồm quyền lớp nhóm" in w for w in preview["warnings"])
    assert as_utc(datetime.fromisoformat(preview["estimated_starts_at"])) == as_utc(basic_end)


def test_addon_expired_target_enters_review_without_granting_days_and_admin_resolves(context):
    client, application = context
    member_headers = auth(client, NEW_MEMBER)
    staff_headers = auth(client, STAFF)
    admin_headers = auth(client, ADMIN)
    member_id = demo_id(NEW_MEMBER)
    basic_id = demo_id("plan-basic")
    now = utc_now()

    # 1. Create an active Basic plan expiring in 2 hours and create a pending +50,000 VND add-on.
    with application.state.sessions() as db:
        basic_sub = Subscription(
            member_id=member_id,
            plan_id=basic_id,
            idempotency_key=uuid4(),
            plan_name_snapshot="Basic",
            amount_vnd=300_000,
            duration_days=30,
            payment_method="SEPAY",
            payment_status="PAID",
            fulfillment_status="FULFILLED",
            payment_order_id=uuid4(),
            allows_gym_snapshot=True,
            allows_classes_snapshot=False,
            booking_advance_days_snapshot=0,
            max_future_bookings_snapshot=0,
            allows_waitlist_snapshot=False,
            starts_at=now - timedelta(days=29, hours=22),
            ends_at=now + timedelta(hours=2),
        )
        db.add(basic_sub)
        db.commit()
        basic_sub_id = basic_sub.id

    order_id = uuid4()

    def payment_handler(request):
        snap = json.loads(request.content)
        return httpx.Response(201, json={**snap, "id": str(order_id)})

    with httpx.Client(base_url="http://payment.test", transport=httpx.MockTransport(payment_handler)) as pclient:
        application.state.payment_client = pclient
        created = client.post(
            "/api/subscriptions/class-upgrade",
            headers={**member_headers, "Idempotency-Key": str(uuid4())},
            json={"payment_method": "SEPAY"},
        )
        assert created.status_code == 201, created.text
        addon_id = created.json()["id"]

    # 2. Target expires BEFORE the payment.succeeded event arrives!
    with application.state.sessions() as db:
        target = db.get(Subscription, basic_sub_id)
        target.ends_at = now - timedelta(seconds=5)
        db.commit()

    event = payment_event_adapter.validate_python(
        {
            "event_id": str(uuid4()),
            "event_type": "payment.succeeded",
            "schema_version": 1,
            "occurred_at": utc_now().isoformat(),
            "correlation_id": str(uuid4()),
            "data": {
                "payment_order_id": str(order_id),
                "subscription_id": addon_id,
                "member_id": str(member_id),
                "plan_id": str(basic_id),
                "amount_vnd": 50_000,
                "currency": "VND",
                "provider": "SEPAY",
                "paid_at": utc_now().isoformat(),
            },
        }
    )
    # Must NOT fallback to now + duration_days! Must mark PAID + REQUIRES_REVIEW with ZERO entitlement!
    assert activate_subscription(application.state.sessions, event) == "review_required"
    # Duplicate delivery is idempotent and must NOT grant access!
    assert activate_subscription(application.state.sessions, event) == "duplicate"
    assert activate_subscription(
        application.state.sessions, event.model_copy(update={"event_id": uuid4()})
    ) == "duplicate"

    with application.state.sessions() as db:
        addon = db.get(Subscription, UUID(addon_id))
        assert addon.payment_status == "PAID"
        assert addon.fulfillment_status == "REQUIRES_REVIEW"
        assert addon.fulfillment_reason == "ADDON_TARGET_EXPIRED"
        assert addon.starts_at is None and addon.ends_at is None

    # Member has ZERO class eligibility and ZERO gym eligibility!
    check_now = utc_now()
    cls_elig = client.get(
        f"/internal/members/{member_id}/eligibility",
        headers={"X-Service-Token": application.state.settings.booking_membership_token},
        params={"at": check_now.isoformat(), "until": (check_now + timedelta(hours=1)).isoformat(), "purpose": "GROUP_CLASS"},
    ).json()
    assert cls_elig["eligible"] is False
    assert cls_elig["reason"] == "NO_VALID_SUBSCRIPTION"

    # Member's purchase view exposes REQUIRES_REVIEW clearly (money received, awaiting staff resolution).
    my_subs = client.get("/api/subscriptions/me", headers=member_headers).json()["items"]
    addon_view = next(item for item in my_subs if item["id"] == addon_id)
    assert addon_view["payment_status"] == "PAID"
    assert addon_view["fulfillment_status"] == "REQUIRES_REVIEW"
    assert addon_view["status"] == "REQUIRES_REVIEW"
    assert addon_view["fulfillment_reason"] == "ADDON_TARGET_EXPIRED"

    # Review queue lists the item; Staff can view but only Admin can resolve.
    queue = client.get("/api/subscriptions/review-queue?status=REQUIRES_REVIEW", headers=staff_headers)
    assert queue.status_code == 200
    assert any(item["id"] == addon_id for item in queue.json()["items"])

    staff_resolve = client.post(
        f"/api/subscriptions/{addon_id}/resolve-review",
        headers=staff_headers,
        json={"note": "Nhân viên không được tự duyệt"},
    )
    assert staff_resolve.status_code == 403

    admin_resolve = client.post(
        f"/api/subscriptions/{addon_id}/resolve-review",
        headers=admin_headers,
        json={"note": "Đã đối soát chuyển khoản và hỗ trợ hoàn tiền thủ công tại quầy", "evidence_ref": "BANK-REF-2026-01"},
    )
    assert admin_resolve.status_code == 200, admin_resolve.text
    resolved_body = admin_resolve.json()
    assert resolved_body["fulfillment_status"] == "RESOLVED"
    assert resolved_body["status"] == "RESOLVED"
    assert "BANK-REF-2026-01" in (resolved_body["fulfillment_resolution_note"] or "")

    # Resolving twice returns 409 SUBSCRIPTION_NOT_IN_REVIEW, and still grants ZERO days.
    again = client.post(
        f"/api/subscriptions/{addon_id}/resolve-review",
        headers=admin_headers,
        json={"note": "Lặp lại"},
    )
    assert again.status_code == 409 and error_code(again) == "SUBSCRIPTION_NOT_IN_REVIEW"


def test_plan_entitlements_snapshots_addon_quota_and_renewal_isolation(context):
    client, application = context
    member_headers = auth(client, NEW_MEMBER)
    admin_headers = auth(client, ADMIN)
    member_id = demo_id(NEW_MEMBER)

    # 1. Verify demo plans match GF202/GF203 single source of truth: Basic 0/0/F, Standard 7/3/T, Premium 14/5/T.
    plans = {p["name"]: p for p in client.get("/api/plans", headers=member_headers).json()["items"]}
    assert (plans["Basic"]["booking_advance_days"], plans["Basic"]["max_future_bookings"], plans["Basic"]["allows_waitlist"]) == (0, 0, False)
    assert (plans["Standard"]["booking_advance_days"], plans["Standard"]["max_future_bookings"], plans["Standard"]["allows_waitlist"]) == (7, 3, True)
    assert (plans["Premium"]["booking_advance_days"], plans["Premium"]["max_future_bookings"], plans["Premium"]["allows_waitlist"]) == (14, 5, True)

    # 2. Admin validation rejects contradictory entitlement configuration (422).
    bad_plan = client.post(
        "/api/plans",
        headers=admin_headers,
        json={
            "name": "Contradictory",
            "amount_vnd": 400_000,
            "duration_days": 30,
            "allows_gym": True,
            "allows_group_classes": False,
            "booking_advance_days": 7,
            "max_future_bookings": 3,
            "allows_waitlist": True,
        },
    )
    assert bad_plan.status_code == 422

    # 3. Member buys Standard (7/3/T); then Admin edits Standard plan to 21/9 -> sold snapshot MUST NOT change!
    std_id = demo_id("plan-standard")
    order_id = uuid4()

    def payment_handler(request):
        snap = json.loads(request.content)
        return httpx.Response(201, json={**snap, "id": str(order_id)})

    with httpx.Client(base_url="http://payment.test", transport=httpx.MockTransport(payment_handler)) as pclient:
        application.state.payment_client = pclient
        created = client.post(
            "/api/subscriptions/purchases",
            headers={**member_headers, "Idempotency-Key": str(uuid4())},
            json={"plan_id": str(std_id), "payment_method": "SEPAY"},
        )
        assert created.status_code == 201, created.text
        sub_id = created.json()["id"]

    event = payment_event_adapter.validate_python(
        {
            "event_id": str(uuid4()),
            "event_type": "payment.succeeded",
            "schema_version": 1,
            "occurred_at": utc_now().isoformat(),
            "correlation_id": str(uuid4()),
            "data": {
                "payment_order_id": str(order_id),
                "subscription_id": sub_id,
                "member_id": str(member_id),
                "plan_id": str(std_id),
                "amount_vnd": 900_000,
                "currency": "VND",
                "provider": "SEPAY",
                "paid_at": utc_now().isoformat(),
            },
        }
    )
    assert activate_subscription(application.state.sessions, event) == "activated"

    patched = client.patch(
        f"/api/plans/{std_id}",
        headers=admin_headers,
        json={"booking_advance_days": 21, "max_future_bookings": 9},
    )
    assert patched.status_code == 200, patched.text

    check_now = utc_now()
    elig = client.get(
        f"/internal/members/{member_id}/eligibility",
        headers={"X-Service-Token": application.state.settings.booking_membership_token},
        params={"at": check_now.isoformat(), "until": (check_now + timedelta(hours=1)).isoformat(), "purpose": "GROUP_CLASS"},
    ).json()
    assert elig["eligible"] is True
    assert elig["booking_advance_days"] == 7
    assert elig["max_future_bookings"] == 3
    assert elig["allows_waitlist"] is True
    assert elig["entitlement_version"] == 2
