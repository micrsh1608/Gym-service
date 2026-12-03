"""Exercise real CASH API and activation on the isolated local verification stack."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Barrier
from uuid import uuid4

from demo import Client, demo_config, test_member, wait_for_purchase


def verify(client: Client) -> None:
    member = test_member(client)
    other = test_member(client)
    staff = client.login("staff@gymflow.test")["access_token"]
    admin = client.login("admin@gymflow.test")["access_token"]
    token = member["access_token"]
    member_id = member["user"]["id"]
    plan = client.call("/api/plans")[1]["items"][0]
    amount = plan["amount_vnd"]
    purchase_path = f"/api/members/{member_id}/purchases"
    payload = {"plan_id": plan["id"], "payment_method": "CASH"}
    purchase_key = uuid4()

    client.call(purchase_path, method="POST", token=token, payload=payload, key=purchase_key, expected=403)
    purchase = client.call(purchase_path, method="POST", token=staff, payload=payload, key=purchase_key, expected=201)[1]
    replay = client.call(purchase_path, method="POST", token=staff, payload=payload, key=purchase_key, expected=200)[1]
    assert purchase["id"] == replay["id"] and purchase["payment_order_id"] == replay["payment_order_id"]
    assert purchase["status"] == "PENDING_PAYMENT" and purchase["starts_at"] is None
    order_id = purchase["payment_order_id"]
    order = f"/api/payments/{order_id}"
    queue = client.call(f"/api/payments/cash/pending?member_id={member_id}", token=staff)[1]
    assert queue["total"] == 1 and queue["items"][0]["id"] == order_id

    confirmation = f"{order}/cash/confirm"
    correct = {"received_amount_vnd": amount, "note": "GymFlow release verification fixture"}
    client.call(confirmation, method="POST", token=token, payload=correct, key=uuid4(), expected=403)
    client.call(confirmation, method="POST", token=staff, payload={"received_amount_vnd": amount + 1}, key=uuid4(), expected=(409, 422))
    assert client.call(order, token=token)[1]["status"] == "PENDING"
    client.call(f"{order}/receipt", token=other["access_token"], expected=404)
    print("PASS CASH creation, atomic rejection, self ownership, pending queue and replay")

    contenders = Barrier(2)

    def confirm(actor):
        key = uuid4()
        contenders.wait(timeout=5)
        status, result = client.call(confirmation, method="POST", token=actor, payload=correct, key=key,
            expected=(200, 201, 409))
        return key, actor, status, result

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(confirm, [staff, admin]))
    assert sorted(result[2] == 409 for result in results) == [False, True]
    key, actor, _, receipt = next(result for result in results if result[2] != 409)
    assert receipt["provider"] == "CASH" and receipt["amount_vnd"] == amount and receipt["receipt_no"]
    assert receipt["status"] == "PAID" and receipt["payment_order_id"] == order_id
    repeated = client.call(confirmation, method="POST", token=actor, payload=correct, key=key, expected=(200, 201))[1]
    assert repeated["receipt_no"] == receipt["receipt_no"]
    client.call(confirmation, method="POST", token=actor, payload={**correct, "received_amount_vnd": amount + 1},
        key=key, expected=409)
    assert client.call(f"{order}/receipt", token=token)[1]["receipt_no"] == receipt["receipt_no"]
    active = wait_for_purchase(client, token, purchase["id"], "ACTIVE")
    assert active["starts_at"] and active["ends_at"]
    assert client.call(f"/api/payments/cash/pending?member_id={member_id}", token=staff)[1]["total"] == 0
    print("PASS concurrent CASH confirmation, single receipt, replay and activation via RabbitMQ")

    cancellable = client.call("/api/subscriptions/purchases", method="POST", token=token, key=uuid4(),
        payload=payload, expected=201)[1]
    cancel_order = f"/api/payments/{cancellable['payment_order_id']}"
    client.call(f"{cancel_order}/cancel", method="POST", token=other["access_token"], expected=404)
    assert client.call(f"{cancel_order}/cancel", method="POST", token=token)[1]["status"] == "CANCELLED"
    cancelled = wait_for_purchase(client, token, cancellable["id"], "CANCELLED")
    assert cancelled["starts_at"] is None and cancelled["ends_at"] is None
    client.call(f"{cancel_order}/cash/confirm", method="POST", token=staff, payload=correct, key=uuid4(), expected=409)
    client.call(f"{order}/cancel", method="POST", token=token, expected=409)
    print("PASS safe CASH cancellation via RabbitMQ and preserved paid entitlement")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Loopback origin of an independent test project")
    args = parser.parse_args()
    config = demo_config()
    verify(Client(args.url, os.getenv("DEMO_PASSWORD") or config["DEMO_PASSWORD"]))
