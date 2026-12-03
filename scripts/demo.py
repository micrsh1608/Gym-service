"""Seed demonstration classes or smoke-test a local GymFlow stack."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from http.client import HTTPResponse
import json
import os
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
VIETNAM = timezone(timedelta(hours=7))


def demo_config() -> dict[str, str]:
    lines = (ROOT / ".env").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#") and "=" in line)


class Client:
    def __init__(self, base_url: str, password: str):
        origin = urlsplit(base_url)
        if origin.scheme != "http" or origin.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Use the HTTP origin of a local GymFlow stack.")
        if origin.username or origin.password or origin.path not in {"", "/"} or origin.query or origin.fragment:
            raise ValueError("Expected a base URL without a path or credentials.")
        self.base_url = base_url.rstrip("/")
        self.password = password

    def call(self, path, *, method="GET", token=None, payload=None, key=None, expected=200):
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if key:
            headers["Idempotency-Key"] = str(key)
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        request = Request(self.base_url + path, data=body, method=method, headers=headers)
        response: HTTPResponse | HTTPError
        try:
            response = build_opener(ProxyHandler({})).open(request, timeout=8)
        except HTTPError as error:
            response = error
        with response:
            status = response.code
            content = response.read()
        allowed = (expected,) if isinstance(expected, int) else expected
        if status not in allowed:
            raise RuntimeError(f"{method} {path}: expected {allowed}, got {status}: {content[:350]!r}")
        try:
            return status, json.loads(content)
        except ValueError:
            return status, content

    def login(self, email, password=None):
        return self.call("/api/auth/login", method="POST", payload={
            "email": email, "password": password or self.password,
        })[1]


def test_member(client: Client):
    email = f"smoke-{uuid4().hex[:12]}@example.org"
    staff_token = client.login("staff@gymflow.test")["access_token"]
    temp_password = f"Tmp!{uuid4().hex[:12]}"
    client.call("/api/members", method="POST", token=staff_token, payload={
        "email": email, "password": temp_password, "display_name": "GymFlow smoke test",
    }, expected=201)
    limited = client.login(email, temp_password)
    client.call("/api/auth/change-password", method="POST", token=limited["access_token"], payload={
        "old_password": temp_password, "new_password": client.password,
    }, expected=204)
    return client.login(email)


def wait_until(check, description: str, timeout: float = 40):
    deadline = monotonic() + timeout
    while True:
        result = check()
        if result:
            return result
        if monotonic() >= deadline:
            raise RuntimeError(f"Timed out waiting for {description}")
        sleep(0.5)


def get_purchase(client: Client, token: str, purchase_id: str):
    return client.call(f"/api/subscriptions/me/{purchase_id}", token=token)[1]


def wait_for_purchase(client: Client, token: str, purchase_id: str, status: str):
    def check():
        purchase = get_purchase(client, token, purchase_id)
        return purchase if purchase["status"] == status else None

    return wait_until(check, f"purchase {purchase_id} status {status}")


def prepare_purchase(client: Client, token: str, plan_id: str):
    purchase = client.call("/api/subscriptions/purchases", method="POST", token=token,
        payload={"plan_id": plan_id, "payment_method": "MOCK"}, key=uuid4(), expected=201)[1]
    payment = f"/api/payments/{purchase['payment_order_id']}"
    checkout = client.call(f"{payment}/checkout", method="POST", token=token)[1]
    assert checkout["provider"] == "MOCK"
    return purchase, payment


def complete_mock(client: Client, token: str, payment: str, outcome: str):
    return client.call(f"{payment}/mock/confirm", method="POST", token=token,
        payload={"outcome": outcome})[1]


def group_class_plan(plans):
    return next(plan for plan in plans if plan.get("allows_group_classes", True))


def trainer_for(client: Client, admin_token: str, name: str, specialization: str = "Lớp tập nhóm") -> str:
    offset = 0
    while True:
        query = urlencode({"q": name, "limit": 100, "offset": offset})
        page = client.call(f"/api/trainers?{query}", token=admin_token)[1]
        match = next((item for item in page["items"] if item["full_name"] == name), None)
        if match:
            return match["id"]
        offset += len(page["items"])
        if not page["items"] or offset >= page["total"]:
            break
    return client.call("/api/trainers", method="POST", token=admin_token, expected=201,
        payload={"full_name": name, "specialization": specialization})[1]["id"]


def room_for(client: Client, admin_token: str, name: str, capacity: int = 20) -> str:
    offset = 0
    while True:
        query = urlencode({"q": name, "limit": 100, "offset": offset})
        page = client.call(f"/api/rooms?{query}", token=admin_token)[1]
        match = next((item for item in page["items"] if item["name"].lower() == name.lower()), None)
        if match:
            return match["id"]
        offset += len(page["items"])
        if not page["items"] or offset >= page["total"]:
            break
    return client.call("/api/rooms", method="POST", token=admin_token, expected=201,
        payload={"name": name, "capacity": capacity, "description": "Phòng tập nhóm GymFlow"})[1]["id"]


def schedule_payload(name: str, trainer_id: str, room_id: str, start: datetime, capacity: int):
    return {
        "name": name,
        "trainer_id": trainer_id,
        "room_id": room_id,
        "starts_at": start.isoformat(),
        "ends_at": (start + timedelta(minutes=55)).isoformat(),
        "capacity": capacity,
    }


def seed_classes(client: Client) -> None:
    admin = client.login("admin@gymflow.test")["access_token"]
    tomorrow = datetime.now(VIETNAM).date() + timedelta(days=1)
    beginning = datetime.combine(tomorrow, time(), VIETNAM)
    query = urlencode({"from": beginning.isoformat(), "to": (beginning + timedelta(days=1)).isoformat(), "limit": 100})
    classes = client.call(f"/api/classes?{query}")[1]["items"]
    names = {item["name"] for item in classes}
    for name, coach, specialty, room_name, hour, capacity in (
        ("Yoga phục hồi", "Minh Anh", "Yoga", "Studio A", 8, 12),
        ("Strength Foundation", "Hoàng Nam", "Sức mạnh", "Studio B", 17, 8),
        ("HIIT toàn thân", "Thu Hà", "HIIT", "Studio A", 19, 1),
    ):
        if name not in names:
            trainer_id = trainer_for(client, admin, coach, specialty)
            room_id = room_for(client, admin, room_name, max(20, capacity))
            payload = schedule_payload(name, trainer_id, room_id, beginning.replace(hour=hour), capacity)
            client.call("/api/classes", method="POST", payload=payload, token=admin, expected=201)
    print("Demo classes are ready.")


def smoke(client: Client, callback: Client) -> None:
    client.call("/health")
    assert b"GymFlow" in client.call("/login")[1]
    with build_opener(ProxyHandler({})).open(client.base_url + "/login", timeout=8) as page:
        assert page.headers["X-Content-Type-Options"] == "nosniff"
        assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
    with build_opener(ProxyHandler({})).open(client.base_url + "/api/plans", timeout=8) as plans_response:
        assert plans_response.headers["Cache-Control"] == "no-store"
    client.call("/internal/payment-orders", method="POST", payload={}, expected=404)
    for path in ("/api/plans", "/api/staff", "/api/trainers", "/docs", "/internal/accounts/any/status"):
        callback.call(path, expected=404)
    callback.call("/api/payments/vnpay/ipn", method="POST", expected=404)
    print("PASS gateway routing, SPA fallback and callback-only listener")

    staff = client.login("staff@gymflow.test")["access_token"]
    admin = client.login("admin@gymflow.test")["access_token"]
    member1 = client.login("member1@gymflow.test")
    member2 = client.login("member2@gymflow.test")
    expired = client.login("expired@gymflow.test")
    new_member = test_member(client)
    member = new_member["access_token"]
    plans = client.call("/api/plans")[1]["items"]
    plan = group_class_plan(plans)
    client.call("/api/plans", method="POST", payload={"name": "Forbidden plan", "amount_vnd": 1,
        "duration_days": 1, "is_active": True}, token=member, expected=403)
    print("PASS account registration, sign-in and role protection")

    key = uuid4()
    purchases = "/api/subscriptions/purchases"
    params = {"method": "POST", "token": member,
        "payload": {"plan_id": plan["id"], "payment_method": "MOCK"}, "key": key}
    created = client.call(purchases, expected=201, **params)[1]
    replay = client.call(purchases, **params)[1]
    assert created["id"] == replay["id"] and created["payment_order_id"] == replay["payment_order_id"]
    another = next(item for item in plans if item["id"] != plan["id"])
    conflict = client.call(purchases, expected=409, **(params | {
        "payload": {"plan_id": another["id"], "payment_method": "MOCK"}}))[1]
    assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    client.call(f"/api/subscriptions/me/{created['id']}", token=member1["access_token"], expected=404)
    payment = f"/api/payments/{created['payment_order_id']}"
    client.call(payment, token=member1["access_token"], expected=404)
    snapshot = client.call(payment, token=member)[1]
    assert snapshot["amount_vnd"] == plan["amount_vnd"] and snapshot["status"] == "PENDING"
    assert client.call(f"{payment}/checkout", method="POST", token=member)[1]["provider"] == "MOCK"
    pending = complete_mock(client, member, payment, "TIMEOUT")
    assert pending["status"] == "REVIEW"
    client.call(f"{payment}/retry", method="POST", token=member, expected=409)
    client.call(f"{payment}/cancel", method="POST", token=member, expected=409)
    assert get_purchase(client, member, created["id"])["status"] == "PENDING_PAYMENT"
    print("PASS price snapshot, idempotent purchase, ownership and Mock timeout")

    trainer_id = trainer_for(client, admin, "GymFlow QA")
    room_id = room_for(client, admin, "QA Studio", 10)
    payload = schedule_payload(f"Smoke {uuid4().hex[:8]}", trainer_id, room_id, datetime.now(VIETNAM) + timedelta(hours=2), 1)
    class_id = client.call("/api/classes", method="POST", token=staff, payload=payload, expected=201)[1]["id"]
    path = f"/api/classes/{class_id}/book"
    try:
        client.call(path, method="POST", token=member, expected=403)
        client.call(path, method="POST", token=expired["access_token"], expected=403)
        for ineligible in (new_member, expired):
            denied = client.call("/api/attendance/check-in", method="POST", token=staff,
                payload={"member_id": ineligible["user"]["id"]}, expected=403)[1]
            assert denied["error"]["code"] == "MEMBERSHIP_REQUIRED"
        assert complete_mock(client, member, payment, "SUCCESS")["status"] == "PAID"
        active = wait_for_purchase(client, member, created["id"], "ACTIVE")
        client.call(path, method="POST", token=member, expected=201)
        history = client.call("/api/bookings/me", token=member)[1]["items"]
        assert history[0]["gym_class"]["name"] == payload["name"]
        client.call(path, method="DELETE", token=member, expected=204)
        print("PASS Mock -> RabbitMQ -> active subscription -> booking and history")

        def book(token):
            return client.call(path, method="POST", token=token, expected=(201, 409))[0]
        tokens = [member1["access_token"], member2["access_token"]]
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(book, tokens))
        assert sorted(statuses) == [201, 409], statuses
        winner = statuses.index(201)
        client.call(path, method="DELETE", token=tokens[1 - winner], expected=404)
        client.call(path, method="DELETE", token=tokens[winner], expected=204)
        client.call(path, method="POST", token=tokens[1 - winner], expected=201)
    finally:
        client.call(f"/api/classes/{class_id}", method="DELETE", token=staff, expected=204)
    print("PASS eligibility, one remaining seat, cancellation and released seat")

    check_in = {"method": "POST", "token": staff, "payload": {"member_id": new_member["user"]["id"]}}
    client.call("/api/attendance/check-in", expected=201, **check_in)
    duplicate = client.call("/api/attendance/check-in", expected=409, **check_in)[1]
    assert duplicate["error"]["code"] == "ALREADY_CHECKED_IN"
    assert client.call("/api/attendance/me", token=member)[1]["total"] == 1
    print("PASS staff check-in, duplicate protection and member history")

    renewal, renewal_payment = prepare_purchase(client, member, plan["id"])
    assert complete_mock(client, member, renewal_payment, "SUCCESS")["status"] == "PAID"
    scheduled = wait_for_purchase(client, member, renewal["id"], "SCHEDULED")
    renewal_start = datetime.fromisoformat(scheduled["starts_at"].replace("Z", "+00:00"))
    renewal_end = datetime.fromisoformat(scheduled["ends_at"].replace("Z", "+00:00"))
    assert renewal_start == datetime.fromisoformat(active["ends_at"].replace("Z", "+00:00"))
    assert renewal_end - renewal_start == timedelta(days=plan["duration_days"])
    declined, declined_payment = prepare_purchase(client, member, plan["id"])
    assert complete_mock(client, member, declined_payment, "FAILURE")["status"] == "FAILED"
    failed = wait_for_purchase(client, member, declined["id"], "PAYMENT_FAILED")
    assert failed["starts_at"] is None and failed["ends_at"] is None
    print("PASS consecutive renewal, preserved duration and failed payment without activation")

    stats = client.call("/api/classes/stats", token=admin)[1]
    assert stats["scheduled_class_count"] >= 0 and stats["booked_count"] >= 0
    client.call("/api/classes/stats", token=member, expected=403)
    print("PASS dashboard live stats and role protection")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("seed-classes", "smoke"))
    parser.add_argument("--url")
    parser.add_argument("--callback-url")
    args = parser.parse_args()
    config = demo_config()
    password = os.getenv("DEMO_PASSWORD") or config["DEMO_PASSWORD"]
    port = os.getenv("GATEWAY_PORT") or config.get("GATEWAY_PORT", "8080")
    callback_port = os.getenv("CALLBACK_PORT") or config.get("CALLBACK_PORT", "8081")
    client = Client(args.url or f"http://127.0.0.1:{port}", password)
    if args.action == "seed-classes":
        seed_classes(client)
    else:
        smoke(client, Client(args.callback_url or f"http://127.0.0.1:{callback_port}", password))


if __name__ == "__main__":
    main()
