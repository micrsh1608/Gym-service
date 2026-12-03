import hashlib
import hmac
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
from sqlalchemy import func, select

from app.config import VNPAY_SANDBOX_QUERYDR_URL
from app.gateways import (
    QUERYDR_REQUEST_CHECKSUM_FIELDS,
    QUERYDR_RESPONSE_CHECKSUM_FIELDS,
    VNPayGateway,
    pipe_checksum_data,
    sign_pipe_fields,
)
from app.models import OutboxEvent, PaymentAttempt, PaymentAuditLog, PaymentOrder, PaymentReviewRecord
from test_payment import (
    MERCHANT_CODE,
    PAYMENT_SECRET,
    callback_fields,
    callback_url,
    client_for,
    count,
    create_order,
    environment,
    keys,
    member_headers,
    snapshot,
)


def signed_querydr_response(fields: dict[str, object], secret: str = PAYMENT_SECRET) -> dict[str, object]:
    payload = {
        "vnp_ResponseId": uuid4().hex[:24],
        "vnp_Command": "querydr",
        "vnp_ResponseCode": "00",
        "vnp_Message": "Querydr Success",
        "vnp_TmnCode": MERCHANT_CODE,
        "vnp_TxnRef": "",
        "vnp_Amount": "30000000",
        "vnp_BankCode": "NCB",
        "vnp_PayDate": "20261127153000",
        "vnp_TransactionNo": "98765432",
        "vnp_TransactionType": "01",
        "vnp_TransactionStatus": "00",
        "vnp_OrderInfo": "GymFlow test",
        "vnp_PromotionCode": "",
        "vnp_PromotionAmount": "",
        **fields,
    }
    payload["vnp_SecureHash"] = sign_pipe_fields(payload, QUERYDR_RESPONSE_CHECKSUM_FIELDS, secret)
    return payload


def setup_vnpay_attempt(sessions, settings, key, *, expired: bool = False):
    admin_id = str(uuid4())
    staff_id = str(uuid4())
    accounts = {
        admin_id: {"role": "ADMIN", "is_active": True, "token_version": 1},
        staff_id: {"role": "STAFF", "is_active": True, "token_version": 1},
    }
    data = snapshot()
    client = client_for(settings, sessions, accounts)
    order = create_order(client, data, provider="VNPAY").json()
    owner = member_headers(key, data["member_id"])
    checkout = client.post(f"/api/payments/{order['id']}/checkout", headers=owner).json()
    txn_ref = parse_qs(urlsplit(checkout["checkout_url"]).query)["vnp_TxnRef"][0]
    if expired:
        with sessions.begin() as session:
            attempt = session.scalar(select(PaymentAttempt).where(PaymentAttempt.txn_ref == txn_ref))
            attempt.created_at -= timedelta(hours=1)
            attempt.expires_at -= timedelta(hours=1)
    return order, txn_ref, owner, member_headers(key, admin_id, role="ADMIN"), member_headers(key, staff_id, role="STAFF"), accounts


def test_querydr_request_and_response_fixed_pipe_vectors(environment):
    _, settings, _ = environment
    gateway = VNPayGateway(settings)
    created = datetime(2026, 11, 27, 8, 30, 15, tzinfo=UTC)  # 15:30:15 GMT+7
    payload = gateway.build_querydr_payload(
        request_id="REQ202611270001",
        txn_ref="ORDERREF123456",
        transaction_date="20261127151500",
        order_info="Query GymFlow Order 1",
        created_at=created,
        ip="127.0.0.1",
    )
    expected_raw = (
        "REQ202611270001|2.1.0|querydr|DEMO1234|ORDERREF123456|"
        "20261127151500|20261127153015|127.0.0.1|Query GymFlow Order 1"
    )
    assert pipe_checksum_data(payload, QUERYDR_REQUEST_CHECKSUM_FIELDS) == expected_raw
    expected_sig = hmac.new(PAYMENT_SECRET.encode(), expected_raw.encode(), hashlib.sha512).hexdigest()
    assert payload["vnp_SecureHash"] == expected_sig

    raw_response = {
        "vnp_ResponseId": "RESP202611270001",
        "vnp_Command": "querydr",
        "vnp_ResponseCode": "00",
        "vnp_Message": "Success",
        "vnp_TmnCode": MERCHANT_CODE,
        "vnp_TxnRef": "ORDERREF123456",
        "vnp_Amount": "30000000",
        "vnp_BankCode": "NCB",
        "vnp_PayDate": "20261127151600",
        "vnp_TransactionNo": "14455667",
        "vnp_TransactionType": "01",
        "vnp_TransactionStatus": "00",
        "vnp_OrderInfo": "GymFlow order",
        "vnp_PromotionCode": "",
        "vnp_PromotionAmount": "",
    }
    resp_raw = (
        "RESP202611270001|querydr|00|Success|DEMO1234|ORDERREF123456|30000000|"
        "NCB|20261127151600|14455667|01|00|GymFlow order||"
    )
    assert pipe_checksum_data(raw_response, QUERYDR_RESPONSE_CHECKSUM_FIELDS) == resp_raw
    raw_response["vnp_SecureHash"] = hmac.new(PAYMENT_SECRET.encode(), resp_raw.encode(), hashlib.sha512).hexdigest()
    verified = gateway.verify_querydr_response(raw_response, expected_txn_ref="ORDERREF123456", expected_amount_vnd=300000)
    assert verified.response_code == "00" and verified.transaction_status == "00" and verified.transaction_no == "14455667"


def test_querydr_rejects_tampered_and_unavailable_responses_without_opening_retry(environment):
    sessions, settings, key = environment
    settings = replace(settings, reconcile_cooldown_seconds=0)
    order, txn_ref, owner, admin, staff, accounts = setup_vnpay_attempt(sessions, settings, key, expired=True)
    reconcile_path = f"/api/payments/admin/orders/{order['id']}/reconcile"

    # RBAC + forbidden caller-supplied outcome check.
    base_client = client_for(settings, sessions, accounts)
    assert base_client.post(reconcile_path, headers=owner).status_code == 403
    assert base_client.post(reconcile_path, headers=staff).status_code == 403
    assert base_client.post(reconcile_path, headers=admin, json={"outcome": "PAID"}).status_code == 422

    scenarios = [
        ("bad_signature", lambda req: httpx.Response(200, json={**signed_querydr_response({"vnp_TxnRef": txn_ref}), "vnp_SecureHash": "0" * 128}), "PROVIDER_UNAVAILABLE"),
        ("wrong_merchant", lambda req: httpx.Response(200, json=signed_querydr_response({"vnp_TxnRef": txn_ref, "vnp_TmnCode": "OTHER999"})), "CONFLICT"),
        ("wrong_ref", lambda req: httpx.Response(200, json=signed_querydr_response({"vnp_TxnRef": "WRONGREF"})), "CONFLICT"),
        ("wrong_amount", lambda req: httpx.Response(200, json=signed_querydr_response({"vnp_TxnRef": txn_ref, "vnp_Amount": "100"})), "CONFLICT"),
        ("missing_status", lambda req: httpx.Response(200, json=signed_querydr_response({"vnp_TxnRef": txn_ref, "vnp_TransactionStatus": ""})), "PROVIDER_UNAVAILABLE"),
        ("http_500", lambda req: httpx.Response(500, text="gateway error"), "PROVIDER_UNAVAILABLE"),
        ("timeout", lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("timeout", request=req)), "PROVIDER_UNAVAILABLE"),
        ("not_found_91", lambda req: httpx.Response(200, json=signed_querydr_response({"vnp_TxnRef": txn_ref, "vnp_ResponseCode": "91", "vnp_TransactionStatus": ""})), "STILL_UNKNOWN"),
        ("incomplete_01", lambda req: httpx.Response(200, json=signed_querydr_response({"vnp_TxnRef": txn_ref, "vnp_TransactionStatus": "01"})), "STILL_UNKNOWN"),
        ("reversal_04", lambda req: httpx.Response(200, json=signed_querydr_response({"vnp_TxnRef": txn_ref, "vnp_TransactionStatus": "04"})), "CONFLICT"),
    ]

    for label, handler, expected_outcome in scenarios:
        client = client_for(settings, sessions, accounts, vnpay_handler=handler)
        res = client.post(reconcile_path, headers=admin)
        assert res.status_code == 200, (label, res.text)
        body = res.json()
        assert body["outcome"] == expected_outcome, (label, body)
        assert body["order_status"] == "REVIEW", (label, body)
        assert body["can_retry"] is False, (label, body)
        assert "vnp_SecureHash" not in json.dumps(body)
        assert client.post(f"/api/payments/{order['id']}/retry", headers=owner).status_code == 409
        assert count(sessions, OutboxEvent) == 0


def test_querydr_confirmed_not_paid_reopens_retry_then_confirmed_paid_publishes_once(environment):
    sessions, settings, key = environment
    settings = replace(settings, reconcile_cooldown_seconds=0)
    order, first_ref, owner, admin, _, accounts = setup_vnpay_attempt(sessions, settings, key, expired=True)
    reconcile_path = f"/api/payments/admin/orders/{order['id']}/reconcile"
    assert client_for(settings, sessions, accounts).get(f"/api/payments/{order['id']}", headers=owner).json()["status"] == "REVIEW"

    # QueryDR confirms definitive failure (02) -> attempt FAILED, order back to PENDING, safe retry allowed.
    def fail_handler(req):
        assert str(req.url) == VNPAY_SANDBOX_QUERYDR_URL
        body = json.loads(req.content)
        assert body["vnp_Command"] == "querydr" and body["vnp_TxnRef"] == first_ref
        return httpx.Response(200, json=signed_querydr_response({
            "vnp_TxnRef": first_ref, "vnp_TransactionStatus": "02", "vnp_TransactionNo": "0",
        }))

    client = client_for(settings, sessions, accounts, vnpay_handler=fail_handler)
    res = client.post(reconcile_path, headers=admin)
    assert res.status_code == 200
    assert res.json()["outcome"] == "CONFIRMED_NOT_PAID"
    assert res.json()["order_status"] == "PENDING"
    assert res.json()["attempt_status"] == "FAILED"
    assert res.json()["can_retry"] is True
    assert count(sessions, OutboxEvent) == 0

    # Member retries safely and receives a distinct TxnRef.
    retried = client.post(f"/api/payments/{order['id']}/retry", headers=owner)
    assert retried.status_code == 200
    second_ref = parse_qs(urlsplit(retried.json()["checkout_url"]).query)["vnp_TxnRef"][0]
    assert second_ref != first_ref

    # QueryDR confirms PAID (00/00) -> PAID + single OutboxEvent, idempotent on replay.
    def paid_handler(req):
        body = json.loads(req.content)
        assert body["vnp_TxnRef"] == second_ref
        return httpx.Response(200, json=signed_querydr_response({
            "vnp_TxnRef": second_ref, "vnp_TransactionStatus": "00", "vnp_TransactionNo": "55566677",
        }))

    paid_client = client_for(settings, sessions, accounts, vnpay_handler=paid_handler)
    first_paid = paid_client.post(reconcile_path, headers=admin)
    assert first_paid.status_code == 200
    assert first_paid.json()["outcome"] == "CONFIRMED_PAID"
    assert first_paid.json()["order_status"] == "PAID"
    assert count(sessions, OutboxEvent) == 1

    # Replay reconcile on same attempt is idempotent and does not duplicate Outbox.
    replay_paid = paid_client.post(reconcile_path, headers=admin)
    assert replay_paid.status_code == 200 and replay_paid.json()["outcome"] == "CONFIRMED_PAID"
    assert count(sessions, OutboxEvent) == 1

    # Late success reported via QueryDR on the OLD failed attempt records conflict evidence without mutating PAID.
    with sessions() as session:
        first_attempt_id = str(session.scalar(select(PaymentAttempt.id).where(PaymentAttempt.txn_ref == first_ref)))

    def late_paid_handler(req):
        body = json.loads(req.content)
        assert body["vnp_TxnRef"] == first_ref
        return httpx.Response(200, json=signed_querydr_response({
            "vnp_TxnRef": first_ref, "vnp_TransactionStatus": "00", "vnp_TransactionNo": "99988877",
        }))

    conflict_res = client_for(settings, sessions, accounts, vnpay_handler=late_paid_handler).post(
        reconcile_path, headers=admin, json={"attempt_id": first_attempt_id},
    )
    assert conflict_res.status_code == 200 and conflict_res.json()["outcome"] == "CONFLICT"
    assert conflict_res.json()["order_status"] == "PAID"
    assert count(sessions, OutboxEvent) == 1
    assert count(sessions, PaymentReviewRecord) == 1
    with sessions() as session:
        rec = session.scalar(select(PaymentReviewRecord))
        assert rec.reason == "SUCCESS_AFTER_ORDER_CLOSED" and rec.source == "QUERYDR"


def test_reconcile_rate_limit_review_resolution_and_all_time_backlog(environment):
    sessions, settings, key = environment
    settings = replace(settings, reconcile_cooldown_seconds=30)
    order, txn_ref, owner, admin, staff, accounts = setup_vnpay_attempt(sessions, settings, key, expired=True)
    reconcile_path = f"/api/payments/admin/orders/{order['id']}/reconcile"

    def unknown_handler(req):
        return httpx.Response(200, json=signed_querydr_response({
            "vnp_TxnRef": txn_ref, "vnp_ResponseCode": "91", "vnp_TransactionStatus": "",
        }))

    client = client_for(settings, sessions, accounts, vnpay_handler=unknown_handler)
    assert client.post(reconcile_path, headers=admin).status_code == 200
    limited = client.post(reconcile_path, headers=admin)
    assert limited.status_code == 429 and limited.json()["error"]["code"] == "RECONCILE_RATE_LIMITED"
    assert int(limited.headers["Retry-After"]) >= 1

    # Move this REVIEW order to yesterday -> today's finance stats MUST still include it in review_backlog_count!
    with sessions.begin() as session:
        db_order = session.get(PaymentOrder, UUID(order["id"]))
        db_order.created_at -= timedelta(days=2)
        review_record = session.scalar(select(PaymentReviewRecord))
        record_id = str(review_record.id)

    today_stats = client.get("/api/payments/admin/stats", headers=admin).json()
    assert today_stats["review_count"] == 0
    assert today_stats["review_backlog_count"] == 1

    # While order is in REVIEW, RESOLVED_WITH_EVIDENCE is rejected (cannot hide unresolved REVIEW from backlog).
    res_path = f"/api/payments/admin/orders/{order['id']}/review-records/{record_id}/resolution"
    blocked = client.post(res_path, headers=admin, json={
        "resolution_status": "RESOLVED_WITH_EVIDENCE", "note": "Attempted early close", "evidence_ref": "VNP-001",
    })
    assert blocked.status_code == 409
    ack = client.post(res_path, headers=admin, json={
        "resolution_status": "ACKNOWLEDGED", "note": "Admin reviewed; waiting for bank statement.",
    })
    assert ack.status_code == 200 and ack.json()["resolution_status"] == "ACKNOWLEDGED"
    assert client.get("/api/payments/admin/stats", headers=admin).json()["review_backlog_count"] == 1

    # Now confirm PAID via IPN and trigger a late duplicate success on another TxnRef -> test RESOLVED_WITH_EVIDENCE!
    assert client.get(callback_url("ipn", callback_fields(txn_ref))).json()["RspCode"] == "00"
    assert client.get(callback_url("ipn", {**callback_fields(txn_ref), "vnp_TransactionNo": "99999"})).json()["RspCode"] == "02"
    detail = client.get(f"/api/payments/admin/orders/{order['id']}", headers=admin).json()
    late_rec = next(item for item in detail["review_records"] if item["reason"] == "SUCCESS_AFTER_ORDER_CLOSED")
    assert client.get("/api/payments/admin/stats", headers=admin).json()["review_backlog_count"] == 1
    assert client.get("/api/payments/admin/stats", headers=admin).json()["unresolved_late_success_count"] == 1

    # Missing evidence_ref fails 422.
    late_path = f"/api/payments/admin/orders/{order['id']}/review-records/{late_rec['id']}/resolution"
    assert client.post(late_path, headers=admin, json={
        "resolution_status": "RESOLVED_WITH_EVIDENCE", "note": "Bank confirmed refund",
    }).status_code == 422
    resolved = client.post(late_path, headers=admin, json={
        "resolution_status": "RESOLVED_WITH_EVIDENCE", "note": "Bank refund confirmed", "evidence_ref": "BANK-REF-2026-01",
    })
    assert resolved.status_code == 200 and resolved.json()["resolution_status"] == "RESOLVED_WITH_EVIDENCE"
    after_stats = client.get("/api/payments/admin/stats", headers=admin).json()
    assert after_stats["review_backlog_count"] == 0 and after_stats["unresolved_late_success_count"] == 0

    # Audit log is Admin-only and contains reconciled + resolution actions without secrets.
    assert client.get("/api/payments/admin/audit-logs", headers=staff).status_code == 403
    logs = client.get("/api/payments/admin/audit-logs", headers=admin).json()
    assert logs["total"] >= 3
    actions = {item["action"] for item in logs["items"]}
    assert {"PAYMENT_RECONCILED", "REVIEW_RECORD_UPDATED"} <= actions
    assert PAYMENT_SECRET not in json.dumps(logs)


def test_cash_by_staff_summary_and_audit(environment):
    sessions, settings, key = environment
    admin_id, staff_id = str(uuid4()), str(uuid4())
    accounts = {
        admin_id: {"role": "ADMIN", "is_active": True, "token_version": 1},
        staff_id: {"role": "STAFF", "is_active": True, "token_version": 1},
    }
    client = client_for(settings, sessions, accounts)
    admin = member_headers(key, admin_id, role="ADMIN")
    staff = member_headers(key, staff_id, role="STAFF")

    for amount in (350_000, 900_000):
        data = {**snapshot(), "amount_vnd": amount}
        order = create_order(client, data, provider="CASH").json()
        res = client.post(
            f"/api/payments/{order['id']}/cash/confirm",
            headers={**staff, "Idempotency-Key": str(uuid4())},
            json={"received_amount_vnd": amount, "note": "Counter cash"},
        )
        assert res.status_code == 201

    assert client.get("/api/payments/admin/cash-by-staff", headers=staff).status_code == 403
    summary = client.get("/api/payments/admin/cash-by-staff", headers=admin).json()
    assert summary["total_receipt_count"] == 2
    assert summary["total_amount_vnd"] == 1_250_000
    assert summary["items"] == [{"staff_id": staff_id, "receipt_count": 2, "total_amount_vnd": 1_250_000}]
    assert count(sessions, PaymentAuditLog) == 2
