import json
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
from sqlalchemy import func, select

from app.models import Plan, Subscription, User, as_utc, utc_now
from app.payment_events import PaymentSucceeded, PaymentSucceededData, activate_subscription
from app.seed import demo_id
from test_membership import ADMIN, MEMBER, NEW_MEMBER, STAFF, auth, context, error_code, jwt_files


def test_status_route_limits_credentials_and_fields(context):
    client, application = context
    account_id = demo_id(MEMBER)
    path = f"/internal/accounts/{account_id}/status"
    settings = application.state.settings
    for token in (settings.booking_membership_token, settings.payment_membership_token):
        response = client.get(path, headers={"X-Service-Token": token})
        assert response.json() == {
            "account_id": str(account_id), "is_active": True, "role": "MEMBER", "token_version": 1,
        }
    for token in ("", settings.membership_payment_token, "invalid"):
        response = client.get(path, headers={"X-Service-Token": token})
        assert response.status_code == 401 and error_code(response) == "INVALID_SERVICE_TOKEN"
    with application.state.sessions.begin() as database:
        account = database.get(User, account_id)
        account.is_active = False
        account.token_version = 2
    result = client.get(path, headers={"X-Service-Token": settings.payment_membership_token}).json()
    assert result["is_active"] is False and result["token_version"] == 2


def test_counter_purchase_cashes_only_and_fingerprints_actor(context):
    client, application = context
    cashier = auth(client, STAFF)
    admin = auth(client, ADMIN)
    member = auth(client, NEW_MEMBER)
    key = str(uuid4())
    order_id = str(uuid4())
    member_id, plan_id = str(demo_id(NEW_MEMBER)), str(demo_id("plan-basic"))
    path = f"/api/members/{member_id}/purchases"
    calls = []

    def payment(request):
        snapshot = json.loads(request.content)
        calls.append(snapshot)
        assert request.method == "POST" and request.url.path == "/internal/payment-orders"
        assert snapshot["provider"] == "CASH" and snapshot["amount_vnd"] == 300_000
        assert request.headers["Idempotency-Key"] == snapshot["subscription_id"]
        return httpx.Response(201, json={**snapshot, "id": order_id})

    with httpx.Client(base_url="http://payment.test", transport=httpx.MockTransport(payment)) as payment_client:
        application.state.payment_client = payment_client
        body = {"plan_id": plan_id}
        assert client.post(path, headers={**member, "Idempotency-Key": key}, json=body).status_code == 403
        assert client.post(path, headers={**cashier, "Idempotency-Key": key}, json={**body, "payment_method": "VNPAY"}).status_code == 422
        assert not calls
        created = client.post(path, headers={**cashier, "Idempotency-Key": key}, json=body)
        assert created.status_code == 201, created.text
        purchase = created.json()
        assert purchase["payment_order_id"] == order_id and purchase["payment_method"] == "CASH"
        assert purchase["payment_status"] == "PENDING_PAYMENT" and purchase["starts_at"] is None
        assert purchase["allows_gym_snapshot"] and not purchase["allows_classes_snapshot"]
        replay = client.post(path, headers={**cashier, "Idempotency-Key": key}, json=body)
        assert replay.status_code == 200 and replay.json() == purchase and len(calls) == 1
        different_actor = client.post(path, headers={**admin, "Idempotency-Key": key}, json=body)
        assert different_actor.status_code == 409 and error_code(different_actor) == "IDEMPOTENCY_CONFLICT"
        different_owner = client.post("/api/subscriptions/purchases", headers={**member, "Idempotency-Key": key}, json=body)
        assert different_owner.status_code == 409 and error_code(different_owner) == "IDEMPOTENCY_CONFLICT"
        assert client.get(f"/api/members/{member_id}/subscriptions", headers=cashier).json()["total"] == 1
        assert client.get(f"/api/members/{member_id}/subscriptions", headers=member).status_code == 403
    with application.state.sessions() as database:
        assert database.get(Subscription, UUID(purchase["id"])).created_by == demo_id(STAFF)


def test_self_purchase_defaults_cash_rejects_method_mismatch_and_handles_event_race(context):
    client, application = context
    member = auth(client, NEW_MEMBER)
    key = str(uuid4())
    order_id = uuid4()

    def payment(request):
        snapshot = json.loads(request.content)
        assert snapshot["provider"] == "CASH"
        now = utc_now()
        event = PaymentSucceeded(
            event_id=uuid4(), event_type="payment.succeeded", schema_version=1,
            occurred_at=now, correlation_id=uuid4(),
            data=PaymentSucceededData(**snapshot, payment_order_id=order_id, paid_at=now),
        )
        assert activate_subscription(application.state.sessions, event) == "activated"
        return httpx.Response(201, json={**snapshot, "id": str(order_id)})

    path = "/api/subscriptions/purchases"
    headers = {**member, "Idempotency-Key": key}
    body = {"plan_id": str(demo_id("plan-standard"))}
    with httpx.Client(base_url="http://payment.test", transport=httpx.MockTransport(payment)) as payment_client:
        application.state.payment_client = payment_client
        result = client.post(path, headers=headers, json=body)
        assert result.status_code == 201 and result.json()["status"] == "ACTIVE", result.text
        conflict = client.post(path, headers=headers, json={**body, "payment_method": "SEPAY"})
        assert conflict.status_code == 409 and error_code(conflict) == "IDEMPOTENCY_CONFLICT"
        vnpay_blocked = client.post(path, headers={**member, "Idempotency-Key": str(uuid4())}, json={**body, "payment_method": "VNPAY"})
        assert vnpay_blocked.status_code == 409 and error_code(vnpay_blocked) == "PAYMENT_PROVIDER_UNAVAILABLE"
        application.state.settings = replace(application.state.settings, app_env="production")
        disabled = client.post(path, headers={**member, "Idempotency-Key": str(uuid4())}, json={**body, "payment_method": "MOCK"})
        assert disabled.status_code == 409 and error_code(disabled) == "PAYMENT_PROVIDER_UNAVAILABLE"
    with application.state.sessions() as database:
        assert database.scalar(select(func.count()).where(Subscription.member_id == demo_id(NEW_MEMBER))) == 1


def test_unlinked_legacy_purchase_only_reads_existing_payment(context):
    client, application = context
    member = auth(client, NEW_MEMBER)
    key, order_id = uuid4(), uuid4()
    with application.state.sessions.begin() as database:
        plan = database.get(Plan, demo_id("plan-standard"))
        row = Subscription(
            member_id=demo_id(NEW_MEMBER), plan_id=plan.id, idempotency_key=key,
            plan_name_snapshot=plan.name, amount_vnd=plan.amount_vnd, duration_days=plan.duration_days,
        )
        database.add(row)
    known_order = {
        "subscription_id": str(row.id), "member_id": str(row.member_id), "plan_id": str(row.plan_id),
        "amount_vnd": row.amount_vnd, "currency": "VND", "provider": "VNPAY", "id": str(order_id),
    }
    found = False

    def payment(request):
        assert request.method == "GET" and request.url.path == f"/internal/payment-orders/by-subscription/{row.id}"
        return httpx.Response(200, json=known_order) if found else httpx.Response(404)

    headers = {**member, "Idempotency-Key": str(key)}
    path = "/api/subscriptions/purchases"
    body = {"plan_id": str(row.plan_id)}
    with httpx.Client(base_url="http://payment.test", transport=httpx.MockTransport(payment)) as payment_client:
        application.state.payment_client = payment_client
        blocked = client.post(path, headers=headers, json=body)
        assert blocked.status_code == 409 and error_code(blocked) == "LEGACY_PAYMENT_UNRESOLVED"
        found = True
        reconciled = client.post(path, headers=headers, json=body)
        assert reconciled.status_code == 200 and reconciled.json()["payment_method"] == "VNPAY"
        assert reconciled.json()["payment_order_id"] == str(order_id)
        assert client.post(path, headers=headers, json=body).json() == reconciled.json()


def test_group_class_requires_benefit_and_whole_window(context):
    client, application = context
    now = utc_now()
    with application.state.sessions.begin() as database:
        plan = database.get(Plan, demo_id("plan-basic"))
        booking_window = database.get(Subscription, demo_id(f"subscription/{MEMBER}"))
        last_hour = as_utc(booking_window.ends_at) - timedelta(hours=1)
        adjacent_start = as_utc(booking_window.ends_at)
        database.add(Subscription(
            member_id=booking_window.member_id, plan_id=booking_window.plan_id, idempotency_key=uuid4(),
            plan_name_snapshot=booking_window.plan_name_snapshot, amount_vnd=booking_window.amount_vnd,
            duration_days=booking_window.duration_days, payment_status="PAID", starts_at=adjacent_start,
            ends_at=adjacent_start + timedelta(days=booking_window.duration_days),
        ))
        database.add(Subscription(
            member_id=demo_id(NEW_MEMBER), plan_id=plan.id, idempotency_key=uuid4(),
            plan_name_snapshot=plan.name, amount_vnd=plan.amount_vnd, duration_days=plan.duration_days,
            payment_status="PAID", starts_at=now - timedelta(days=1), ends_at=now + timedelta(days=29),
            allows_classes_snapshot=False,
        ))

    def eligibility(email, at, until=None, purpose="GYM_ACCESS"):
        params = {"at": at.isoformat(), "purpose": purpose}
        if until is not None:
            params["until"] = until.isoformat()
        return client.get(f"/internal/members/{demo_id(email)}/eligibility", params=params,
                          headers={"X-Service-Token": application.state.settings.booking_membership_token})

    basic = eligibility(NEW_MEMBER, now).json()
    assert basic["eligible"] and basic["allows_gym"] and not basic["allows_group_classes"]
    assert eligibility(NEW_MEMBER, now, now + timedelta(hours=1), "GROUP_CLASS").json()["reason"] == "BENEFIT_DENIED"
    assert eligibility(MEMBER, last_hour, last_hour + timedelta(hours=1), "GROUP_CLASS").json()["eligible"]
    assert eligibility(MEMBER, last_hour, last_hour + timedelta(hours=1, seconds=1), "GROUP_CLASS").json()["reason"] == "NO_VALID_SUBSCRIPTION"
    assert eligibility(MEMBER, last_hour, purpose="GROUP_CLASS").status_code == 422
    assert eligibility(MEMBER, last_hour + timedelta(hours=1)).json()["eligible"]
