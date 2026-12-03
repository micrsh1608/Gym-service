"""Verify visits and token revocation across the isolated local GymFlow stack."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import os
import secrets
from threading import Barrier
import time
from uuid import uuid4

from demo import Client, demo_config, test_member, wait_for_purchase


def verify(client: Client) -> None:
    member = test_member(client)
    member_id = member["user"]["id"]
    old_token = member["access_token"]
    email = member["user"]["email"]
    staff = client.login("staff@gymflow.test")["access_token"]
    admin = client.login("admin@gymflow.test")["access_token"]
    plans = client.call("/api/plans")[1]["items"]
    plan = next(item for item in plans if item["allows_gym"])
    purchase = client.call(f"/api/members/{member_id}/purchases", method="POST", token=staff,
        payload={"plan_id": plan["id"], "payment_method": "CASH"}, key=uuid4(), expected=201)[1]
    client.call(f"/api/payments/{purchase['payment_order_id']}/cash/confirm", method="POST", token=staff,
        payload={"received_amount_vnd": plan["amount_vnd"]}, key=uuid4(), expected=201)
    wait_for_purchase(client, old_token, purchase["id"], "ACTIVE")

    ready = Barrier(2)

    def check_in(_):
        ready.wait(timeout=5)
        return client.call("/api/attendance/check-in", method="POST", token=staff,
            payload={"member_id": member_id}, expected=(201, 409))

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(check_in, range(2)))
    assert sorted(status for status, _ in outcomes) == [201, 409]
    visit = next(visit for status, visit in outcomes if status == 201)
    assert visit["checked_out_at"] is None and not visit["legacy_record"]
    opened = client.call(f"/api/attendance/open?member_id={member_id}", token=staff)[1]
    assert opened["total"] == 1 and opened["items"][0]["id"] == visit["id"]
    print("PASS concurrent check-in and single open visit")

    account = f"/api/members/{member_id}"
    client.call(account, method="PATCH", token=admin, payload={"is_active": False})
    for path in ("/api/profile/me", "/api/payments/me", "/api/bookings/me"):
        client.call(path, token=old_token, expected=401)
    checkout = f"/api/attendance/{visit['id']}/check-out"
    closed = client.call(checkout, method="POST", token=staff)[1]
    assert closed["checked_out_at"] and closed["duration_seconds"] >= 0
    repeated = client.call(checkout, method="POST", token=staff, expected=(200, 409))
    if repeated[0] == 200:
        assert repeated[1]["checked_out_at"] == closed["checked_out_at"]
    assert client.call(f"/api/attendance/open?member_id={member_id}", token=staff)[1]["total"] == 0
    client.call("/api/attendance/check-in", method="POST", token=staff, payload={"member_id": member_id}, expected=403)
    client.call(account, method="PATCH", token=admin, payload={"is_active": True})
    client.call("/api/payments/me", token=old_token, expected=401)
    signed_in = client.login(email)["access_token"]
    again = client.call("/api/attendance/check-in", method="POST", token=staff,
        payload={"member_id": member_id}, expected=201)[1]
    assert again["id"] != visit["id"] and again["local_date"] == visit["local_date"]
    history = client.call("/api/attendance/me", token=signed_in)[1]
    assert history["total"] == 2
    print("PASS checkout of a locked member, safe repeat, reentry and role-protected history")

    updated_password = secrets.token_urlsafe(24)
    client.call("/api/auth/change-password", method="POST", token=signed_in, expected=204,
        payload={"old_password": client.password, "new_password": updated_password})
    for path in ("/api/profile/me", "/api/payments/me", "/api/bookings/me"):
        client.call(path, token=signed_in, expected=401)
    valid = client.login(email, updated_password)["access_token"]
    client.call("/api/profile/me", token=valid)
    client.call("/api/payments/me", token=valid)
    client.call("/api/bookings/me", token=valid)
    print("PASS password change revoked the prior JWT across all three services")

    registration_ready = Barrier(2)
    address = f"register-{uuid4().hex[:10]}@example.org"

    def register(_):
        registration_ready.wait(timeout=5)
        return client.call("/api/auth/register", method="POST", payload={
            "email": address, "password": client.password, "display_name": "GymFlow concurrent registration",
        }, expected=(201, 202, 409))

    with ThreadPoolExecutor(max_workers=2) as pool:
        registrations = list(pool.map(register, range(2)))
        independent = list(pool.map(lambda _: test_member(client)["user"]["member_code"], range(2)))
    statuses = sorted(status for status, _ in registrations)
    assert statuses in ([201, 409], [202, 409]), f"Unexpected concurrent registration statuses: {statuses}"
    assert len(set(independent)) == 2 and all(value and value.startswith("GF") for value in independent)
    print("PASS concurrent registration protects both unique email and allocated member codes")

    def create_renewal(_):
        return client.call(f"/api/members/{member_id}/purchases", method="POST", token=staff,
            payload={"plan_id": plan["id"], "payment_method": "CASH"}, key=uuid4(), expected=201)[1]

    renewals_ready = Barrier(2)

    def confirm_renewal(renewal):
        renewals_ready.wait(timeout=5)
        client.call(f"/api/payments/{renewal['payment_order_id']}/cash/confirm", method="POST", token=staff,
            payload={"received_amount_vnd": plan["amount_vnd"]}, key=uuid4(), expected=201)
        return wait_for_purchase(client, valid, renewal["id"], "SCHEDULED")

    with ThreadPoolExecutor(max_workers=2) as pool:
        renewals = list(pool.map(create_renewal, range(2)))
        result = sorted(pool.map(confirm_renewal, renewals), key=lambda item: item["starts_at"])
    base = client.call(f"/api/subscriptions/me/{purchase['id']}", token=valid)[1]
    assert base["ends_at"] == result[0]["starts_at"] and result[0]["ends_at"] == result[1]["starts_at"]
    print("PASS simultaneous paid renewals allocate contiguous non-overlapping benefit periods")

    # v2.0.1 Cross-service E2E: Policy Consent, Booking Outbox -> RabbitMQ -> Membership Notifications, Smart Kiosk Modes
    policy_doc = client.call("/api/policies/current")[1]
    assert policy_doc["version"] == "2026.11.v1" and policy_doc["is_demo_notice"] is True
    consent_before = client.call("/api/policies/me/consent", token=valid)[1]
    assert consent_before["accepted"] is False
    consent_after = client.call(
        "/api/policies/me/consent",
        method="POST",
        token=valid,
        payload={"policy_version": "2026.11.v1", "source": "POLICY_PAGE"},
    )[1]
    assert consent_after["accepted"] is True

    # Ensure member has class-eligible plan and book a future class to trigger Booking Outbox -> RabbitMQ -> Notification
    class_plan = next(item for item in plans if item.get("allows_group_classes"))
    if not plan.get("allows_group_classes"):
        cls_purchase = client.call(
            f"/api/members/{member_id}/purchases",
            method="POST",
            token=staff,
            payload={"plan_id": class_plan["id"], "payment_method": "CASH"},
            key=uuid4(),
            expected=201,
        )[1]
        client.call(
            f"/api/payments/{cls_purchase['payment_order_id']}/cash/confirm",
            method="POST",
            token=staff,
            payload={"received_amount_vnd": class_plan["amount_vnd"]},
            key=uuid4(),
            expected=201,
        )
        wait_for_purchase(client, valid, cls_purchase["id"], "SCHEDULED")
    # Create a dedicated class starting 2 days from now using an active trainer & room
    trainers = client.call("/api/trainers?limit=20", token=admin)[1]["items"]
    trainer_id = next(t["id"] for t in trainers if t["is_active"])
    rooms = client.call("/api/rooms?limit=20", token=admin)[1]["items"]
    room_id = next(r["id"] for r in rooms if r["is_active"])
    starts = (datetime.now(UTC) + timedelta(days=2, hours=3)).replace(minute=0, second=0, microsecond=0)
    ends = starts + timedelta(hours=1)
    created_class = client.call(
        "/api/classes",
        method="POST",
        token=admin,
        payload={
            "name": f"Notification E2E {uuid4().hex[:6]}",
            "trainer_id": trainer_id,
            "room_id": room_id,
            "starts_at": starts.isoformat(),
            "ends_at": ends.isoformat(),
            "capacity": 5,
        },
        expected=201,
    )[1]
    # Use seeded active class-eligible member1 to book so entitlement covers starts..ends
    m1 = client.login("member1@gymflow.test")["access_token"]
    client.call(
        f"/api/classes/{created_class['id']}/book",
        method="POST",
        token=m1,
        expected=201,
    )
    delivered = None
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        notifs = client.call("/api/notifications/me?limit=20", token=m1)[1]["items"]
        delivered = next(
            (n for n in notifs if n["notification_type"] == "booking.confirmed" and created_class["name"] in n["body"]),
            None,
        )
        if delivered:
            break
        time.sleep(0.5)
    assert delivered is not None, "Booking Outbox -> RabbitMQ -> Membership notification was not delivered in 25s"
    # Verify IDOR protection: another member cannot read/mark member1's notification
    client.call(f"/api/notifications/{delivered['id']}/read", method="POST", token=valid, expected=404)
    marked = client.call(f"/api/notifications/{delivered['id']}/read", method="POST", token=m1)[1]
    assert marked["read_at"] is not None

    # Verify Smart Kiosk ENTRY -> EXIT mode persistence
    kiosk_dev = client.call(
        "/api/kiosk/devices",
        method="POST",
        token=admin,
        payload={"name": f"Gate-{uuid4().hex[:5]}", "scope": "GYM", "access_mode": "ENTRY"},
        expected=201,
    )[1]
    assert kiosk_dev["access_mode"] == "ENTRY"
    kiosk_patched = client.call(
        f"/api/kiosk/devices/{kiosk_dev['id']}",
        method="PATCH",
        token=admin,
        payload={"access_mode": "EXIT"},
    )[1]
    assert kiosk_patched["access_mode"] == "EXIT"
    print("PASS v2.0.1 cross-service E2E: policy consent, Booking Outbox -> RabbitMQ -> Notifications (IDOR-safe), and Smart Kiosk modes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Loopback origin of an independent test project")
    args = parser.parse_args()
    verify(Client(args.url, os.getenv("DEMO_PASSWORD") or demo_config()["DEMO_PASSWORD"]))
