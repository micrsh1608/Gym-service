"""Verify broker and Membership recovery in a named local test project."""

import argparse
from datetime import datetime, timedelta
import json
import os
import re
import subprocess
from uuid import UUID, uuid4

from demo import (
    ROOT, VIETNAM, Client, complete_mock, demo_config, get_purchase, group_class_plan, prepare_purchase,
    room_for, schedule_payload, test_member, trainer_for, wait_for_purchase, wait_until,
)


PROJECT = "gymflow-mvp-verify"
GATEWAY_PORT = os.getenv("GATEWAY_PORT", "18080")
CALLBACK_PORT = os.getenv("CALLBACK_PORT", "18081")
BASE_URL = f"http://127.0.0.1:{GATEWAY_PORT}"
QUEUE = "membership.payment-succeeded"

PUBLISH_FIXTURE = """
import asyncio
import json
import sys
from uuid import UUID, uuid4

import aio_pika

from app.config import Settings
from app.db import make_session_factory
from app.models import OutboxEvent
from app.worker import declare_topology

async def main():
    settings = Settings.from_env()
    with make_session_factory(settings.database_url)() as database:
        payload = database.get(OutboxEvent, UUID(sys.argv[1])).payload
    if sys.argv[2] == 'mismatch':
        payload['event_id'] = str(uuid4())
        payload['data']['amount_vnd'] += 1
    async with await aio_pika.connect(settings.rabbitmq_url, timeout=5) as connection:
        channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
        exchange = await declare_topology(channel)
        message = aio_pika.Message(
            json.dumps(payload).encode('utf-8'),
            content_type='application/json',
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=payload['event_id'],
        )
        await exchange.publish(message, routing_key='payment.succeeded', mandatory=True, timeout=5)

asyncio.run(main())
"""


def compose(*args: str, stdin: str | None = None) -> str:
    environment = os.environ | {
        "GATEWAY_PORT": GATEWAY_PORT, "CALLBACK_PORT": CALLBACK_PORT,
        "APP_WEB_BASE_URL": BASE_URL, "APP_ENV": "test", "PAYMENT_MOCK_ENABLED": "true",
    }
    return subprocess.run(
        ["docker", "compose", "-p", PROJECT, *args], cwd=ROOT, env=environment,
        input=stdin, capture_output=True, check=True, text=True, encoding="utf-8", timeout=40,
    ).stdout.strip()


def query(database: str, statement: str):
    return json.loads(compose("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", database,
        "-At", "-v", "ON_ERROR_STOP=1", "-c", statement))


def outbox(order_id: str):
    return query("gym_payment", "SELECT json_build_object('event_id', event_id, 'attempts', attempts, "
        "'published', published_at IS NOT NULL) FROM outbox_events "
        f"WHERE payment_order_id = '{UUID(order_id)}'")


def wait_for_outbox(order_id: str):
    def confirmed():
        event = outbox(order_id)
        return event if event["published"] else None

    return wait_until(confirmed, "outbox publisher confirm")


def processed(event_id: str):
    return query("gym_membership", "SELECT count(*) FROM processed_events "
        f"WHERE event_id = '{UUID(event_id)}'")


def queue_size(name: str) -> int:
    listing = compose("exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_queues",
        "name", "messages_ready", "messages_unacknowledged")
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == name:
            return int(parts[1]) + int(parts[2])
    raise RuntimeError(f"Missing queue {name}")


def recover_consumer(client: Client, token: str, plan_id: str):
    purchase, payment = prepare_purchase(client, token, plan_id)
    compose("stop", "membership-consumer")
    try:
        assert complete_mock(client, token, payment, "SUCCESS")["status"] == "PAID"
        before = wait_for_outbox(purchase["payment_order_id"])
        assert queue_size(QUEUE) >= 1 and processed(before["event_id"]) == 0
        assert get_purchase(client, token, purchase["id"])["status"] == "PENDING_PAYMENT"
        print(f"Consumer offline: event={before['event_id']} queued, processed=0", flush=True)
    finally:
        compose("start", "membership-consumer")
    active = wait_for_purchase(client, token, purchase["id"], "ACTIVE")
    assert processed(before["event_id"]) == 1
    print(f"PASS consumer recovery: event={before['event_id']} processed=1", flush=True)
    return purchase, active, before["event_id"]


def recover_broker(client: Client, token: str, plan_id: str, previous):
    purchase, payment = prepare_purchase(client, token, plan_id)
    compose("stop", "rabbitmq")
    try:
        assert complete_mock(client, token, payment, "SUCCESS")["status"] == "PAID"
        before = outbox(purchase["payment_order_id"])
        assert not before["published"] and processed(before["event_id"]) == 0
        assert get_purchase(client, token, purchase["id"])["status"] == "PENDING_PAYMENT"
        print(f"RabbitMQ offline: event={before['event_id']} saved, published=false", flush=True)
    finally:
        compose("start", "rabbitmq")
    renewal = wait_for_purchase(client, token, purchase["id"], "SCHEDULED")
    after = wait_for_outbox(purchase["payment_order_id"])
    assert after["event_id"] == before["event_id"] and processed(after["event_id"]) == 1
    assert renewal["starts_at"] == previous["ends_at"]
    print(f"PASS RabbitMQ recovery: event={after['event_id']} published=true processed=1 attempts={after['attempts']}", flush=True)


def verify_replay(client: Client, token: str, purchase, active, event_id: str):
    before = queue_size(f"{QUEUE}.dlq")
    compose("exec", "-T", "payment", "python", "-", event_id, "replay", stdin=PUBLISH_FIXTURE)
    wait_until(lambda: queue_size(QUEUE) == 0, "replayed event consumed")
    attributes = get_purchase(client, token, purchase["id"])
    assert attributes["starts_at"] == active["starts_at"] and attributes["ends_at"] == active["ends_at"]
    assert processed(event_id) == 1 and queue_size(f"{QUEUE}.dlq") == before
    compose("exec", "-T", "payment", "python", "-", event_id, "mismatch", stdin=PUBLISH_FIXTURE)
    wait_until(lambda: queue_size(f"{QUEUE}.dlq") == before + 1, "mismatched event in DLQ")
    assert get_purchase(client, token, purchase["id"]) == attributes
    print(f"PASS replay and DLQ: event={event_id} processed=1, invalid snapshot -> DLQ (+1)", flush=True)


def verify_membership_outage(client: Client, member):
    token = member["access_token"]
    member_id = UUID(member["user"]["id"])
    staff = client.login("staff@gymflow.test")["access_token"]
    admin = client.login("admin@gymflow.test")["access_token"]
    trainer_id = trainer_for(client, admin, "GymFlow QA")
    room_id = room_for(client, admin, "QA Recovery Studio", 10)
    payload = schedule_payload(f"Recovery {uuid4().hex[:8]}", trainer_id, room_id, datetime.now(VIETNAM) + timedelta(hours=2), 2)
    class_id = UUID(client.call("/api/classes", method="POST", token=staff, payload=payload, expected=201)[1]["id"])
    class_route = f"/api/classes/{class_id}"
    try:
        compose("stop", "membership")
        try:
            booking = client.call(f"{class_route}/book", method="POST", token=token, expected=503)[1]
            attendance = client.call("/api/attendance/check-in", method="POST", token=staff,
                payload={"member_id": str(member_id)}, expected=503)[1]
            assert booking["error"]["code"] == "MEMBERSHIP_UNAVAILABLE"
            assert attendance["error"]["code"] == "MEMBERSHIP_UNAVAILABLE"
            assert query("gym_booking", f"SELECT count(*) FROM bookings WHERE class_id = '{class_id}'") == 0
            assert query("gym_booking", f"SELECT count(*) FROM attendance_records WHERE member_id = '{member_id}'") == 0
            print("Membership API offline: booking=503 check-in=503 and DB rows=0", flush=True)
        finally:
            compose("start", "membership")
        wait_until(lambda: client.call("/api/plans", expected=(200, 502, 503))[0] == 200, "Membership API ready")
        client.call(f"{class_route}/book", method="POST", token=token, expected=201)
        client.call("/api/attendance/check-in", method="POST", token=staff, payload={"member_id": str(member_id)}, expected=201)
        print("PASS Membership API recovery: booking=201 check-in=201", flush=True)
    finally:
        client.call(class_route, method="DELETE", token=staff, expected=204)


def main():
    global PROJECT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default=PROJECT)
    PROJECT = parser.parse_args().project
    if not re.fullmatch(r"gymflow-(?:mvp-verify|rc-verify|final-verify(?:-[0-9a-f]{8})?)", PROJECT):
        parser.error("A named GymFlow verification project is required.")
    client = Client(BASE_URL, os.getenv("DEMO_PASSWORD") or demo_config()["DEMO_PASSWORD"])
    services = set(compose("ps", "--status", "running", "--services").splitlines())
    expected = {"membership", "membership-consumer", "payment", "payment-outbox-worker", "rabbitmq", "postgres", "gateway", "booking"}
    if not expected <= services:
        raise SystemExit(f"Start and seed isolated project {PROJECT} first")
    member = test_member(client)
    token = member["access_token"]
    plan_id = group_class_plan(client.call("/api/plans")[1]["items"])["id"]
    purchase, active, event_id = recover_consumer(client, token, plan_id)
    recover_broker(client, token, plan_id, active)
    verify_replay(client, token, purchase, active, event_id)
    verify_membership_outage(client, member)


if __name__ == "__main__":
    main()
