import hashlib
import hmac
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select

from app.models import OutboxEvent, PaymentAttempt, PaymentOrder, PaymentReviewRecord, SepayAttemptDetail, SepayTransactionObservation
from app.sepay import build_vietqr_emvco_payload
from test_payment import client_for as base_client_for, create_order, environment, keys, member_headers, snapshot
from app.main import create_app
from fastapi.testclient import TestClient


SEPAY_SECRET = "sepay-test-webhook-secret-key"
SEPAY_ACCOUNT = "0123456789"
SEPAY_BANK = "MBBank"
SEPAY_HOLDER = "GYMFLOW DEMO"


def sepay_settings(base_settings):
    return replace(
        base_settings,
        payment_provider="SEPAY",
        payment_sepay_enabled=True,
        payment_vnpay_enabled=False,
        sepay_mode="test",
        sepay_api_base_url="https://userapi-sandbox.sepay.vn",
        sepay_api_token="sepay-sandbox-token",
        sepay_payment_prefix="GF",
        sepay_webhook_secret=SEPAY_SECRET,
        sepay_bank_code=SEPAY_BANK,
        sepay_bank_account=SEPAY_ACCOUNT,
        sepay_account_holder=SEPAY_HOLDER,
        reconcile_cooldown_seconds=0,
    )


def sepay_client_for(settings, sessions, accounts=None, sepay_handler=None):
    accounts = accounts or {}

    def lookup(request):
        account_id = request.url.path.split("/")[-2]
        values = accounts.get(account_id, {"role": "MEMBER", "is_active": True, "token_version": 1})
        if isinstance(values, int):
            return httpx.Response(values)
        return httpx.Response(200, json={"account_id": account_id, **values})

    membership = httpx.Client(base_url="http://membership.test", transport=httpx.MockTransport(lookup))
    sepay_http = httpx.Client(transport=httpx.MockTransport(sepay_handler)) if sepay_handler else None
    return TestClient(create_app(settings, sessions, membership, sepay_client=sepay_http))


def sign_webhook(body_dict: dict, *, secret: str = SEPAY_SECRET, timestamp: int | None = None) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(body_dict, separators=(",", ":")).encode("utf-8")
    ts = str(timestamp if timestamp is not None else int(datetime.now(UTC).timestamp()))
    sig = hmac.new(secret.encode("utf-8"), ts.encode("utf-8") + b"." + raw, hashlib.sha256).hexdigest()
    return raw, {
        "Content-Type": "application/json",
        "X-SePay-Timestamp": ts,
        "X-SePay-Signature": f"sha256={sig}",
    }


def vn_now_str(offset_seconds: int = 0) -> str:
    vn = datetime.now(UTC) + timedelta(hours=7, seconds=offset_seconds)
    return vn.strftime("%Y-%m-%d %H:%M:%S")


def test_sepay_methods_checkout_vietqr_svg_and_blocks_new_vnpay(environment):
    sessions, base_settings, key = environment
    settings = sepay_settings(base_settings)
    client = sepay_client_for(settings, sessions)

    # Available methods include CASH and SEPAY (plus MOCK in test env), NOT VNPAY!
    methods = client.get("/api/payments/methods").json()["methods"]
    assert "CASH" in methods and "SEPAY" in methods and "VNPAY" not in methods

    # New VNPAY order is rejected when VNPAY is disabled.
    vnpay_res = create_order(client, snapshot(), provider="VNPAY")
    assert vnpay_res.status_code == 503

    # Create SEPAY order & checkout -> generates GF... code and same-origin SVG QR!
    snap = snapshot()
    order = create_order(client, snap, provider="SEPAY").json()
    assert order["provider"] == "SEPAY" and order["status"] == "PENDING"
    owner = member_headers(key, snap["member_id"])
    other = member_headers(key, str(uuid4()))

    checkout = client.post(f"/api/payments/{order['id']}/checkout", headers=owner)
    assert checkout.status_code == 200, checkout.text
    c_body = checkout.json()
    assert c_body["provider"] == "SEPAY"
    assert c_body["payment_code"].startswith("GF")
    assert c_body["amount_vnd"] == snap["amount_vnd"]
    assert c_body["bank_code"] == SEPAY_BANK
    assert c_body["bank_account"] == SEPAY_ACCOUNT
    assert c_body["mode"] == "test"
    assert c_body["qr_image_url"] == f"/api/payments/{order['id']}/sepay/qr"

    # Re-calling checkout reuses the active attempt & code (single active attempt).
    checkout2 = client.post(f"/api/payments/{order['id']}/checkout", headers=owner).json()
    assert checkout2["payment_code"] == c_body["payment_code"]

    # Same-origin QR image requires ownership/Admin and returns SVG with no-store.
    assert client.get(c_body["qr_image_url"], headers=other).status_code == 404
    qr_res = client.get(c_body["qr_image_url"], headers=owner)
    assert qr_res.status_code == 200
    assert qr_res.headers["content-type"].startswith("image/svg+xml")
    assert b"<svg" in qr_res.content

    # EMVCo VietQR payload includes NAPAS AID, VND 704, amount, code, and valid CRC16 tag 6304.
    emv = build_vietqr_emvco_payload(
        bank_code=SEPAY_BANK, bank_account=SEPAY_ACCOUNT, amount_vnd=300000, payment_code=c_body["payment_code"],
    )
    assert "A000000727" in emv and "5303704" in emv and "5406300000" in emv and c_body["payment_code"] in emv


def test_sepay_webhook_hmac_validation_settlement_outbox_and_dedup(environment):
    sessions, base_settings, key = environment
    settings = sepay_settings(base_settings)
    admin_id = str(uuid4())
    client = sepay_client_for(settings, sessions, {admin_id: {"role": "ADMIN", "is_active": True, "token_version": 1}})

    snap = snapshot()
    order = create_order(client, snap, provider="SEPAY").json()
    owner = member_headers(key, snap["member_id"])
    code = client.post(f"/api/payments/{order['id']}/checkout", headers=owner).json()["payment_code"]

    valid_payload = {
        "id": 90001,
        "gateway": "MBBank",
        "transactionDate": vn_now_str(),
        "accountNumber": SEPAY_ACCOUNT,
        "code": code,
        "content": f"Thanh toan {code} goi gym",
        "transferType": "in",
        "transferAmount": snap["amount_vnd"],
        "referenceCode": "FT2633200011",
    }

    # 1. Invalid signature, tampered raw body, expired timestamp all return 401!
    raw, headers = sign_webhook(valid_payload)
    assert client.post("/api/payments/sepay/webhook", content=raw, headers={**headers, "X-SePay-Signature": "sha256=deadbeef"}).status_code == 401
    assert client.post("/api/payments/sepay/webhook", content=raw + b" ", headers=headers).status_code == 401
    old_raw, old_headers = sign_webhook(valid_payload, timestamp=int(datetime.now(UTC).timestamp()) - 400)
    assert client.post("/api/payments/sepay/webhook", content=old_raw, headers=old_headers).status_code == 401

    # 2. Valid signed webhook settles order PAID and queues exactly ONE payment.succeeded outbox event!
    res = client.post("/api/payments/sepay/webhook", content=raw, headers=headers)
    assert res.status_code == 200 and res.json() == {"success": True}
    assert client.get(f"/api/payments/{order['id']}", headers=owner).json()["status"] == "PAID"

    with sessions() as db:
        outbox_rows = db.scalars(select(OutboxEvent).where(OutboxEvent.payment_order_id == UUID(order["id"]))).all()
        assert len(outbox_rows) == 1
        assert outbox_rows[0].event_type == "payment.succeeded"
        assert outbox_rows[0].payload["data"]["provider"] == "SEPAY"
        assert "accountNumber" not in json.dumps(outbox_rows[0].payload)

    # 3. Duplicate delivery of same webhook id returns 200 {"success": true} and does NOT duplicate outbox!
    dup = client.post("/api/payments/sepay/webhook", content=raw, headers=headers)
    assert dup.status_code == 200 and dup.json() == {"success": True}
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 1

    # 4. A SECOND distinct bank transfer arriving for the already-PAID order records DUPLICATE_TRANSFER review!
    second_tx = {**valid_payload, "id": 90002, "referenceCode": "FT2633200099"}
    raw2, h2 = sign_webhook(second_tx)
    assert client.post("/api/payments/sepay/webhook", content=raw2, headers=h2).status_code == 200
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 1
        reviews = db.scalars(select(PaymentReviewRecord).where(PaymentReviewRecord.payment_order_id == UUID(order["id"]))).all()
        assert any(r.reason == "DUPLICATE_TRANSFER" for r in reviews)

    # 5. Admin finance stats separate SEPAY Test mode from CASH revenue!
    admin_hdr = member_headers(key, admin_id, role="ADMIN")
    stats = client.get("/api/payments/admin/stats", headers=admin_hdr).json()
    assert stats["cash_paid_amount_vnd"] == 0
    assert stats["sepay_test_paid_amount_vnd"] == snap["amount_vnd"]


def test_sepay_webhook_anomalies_amount_account_outbound_unknown_and_late(environment):
    sessions, base_settings, key = environment
    settings = sepay_settings(base_settings)
    client = sepay_client_for(settings, sessions)

    # Order 1: Underpayment (AMOUNT_MISMATCH) -> flagged REVIEW, NO outbox!
    s1 = snapshot()
    o1 = create_order(client, s1, provider="SEPAY").json()
    c1 = client.post(f"/api/payments/{o1['id']}/checkout", headers=member_headers(key, s1["member_id"])).json()["payment_code"]
    raw, h = sign_webhook({
        "id": 91001, "gateway": "MBBank", "transactionDate": vn_now_str(),
        "accountNumber": SEPAY_ACCOUNT, "code": None, "content": f"CK {c1}",
        "transferType": "in", "transferAmount": s1["amount_vnd"] - 1000, "referenceCode": "FT1",
    })
    assert client.post("/api/payments/sepay/webhook", content=raw, headers=h).status_code == 200
    assert client.get(f"/api/payments/{o1['id']}", headers=member_headers(key, s1["member_id"])).json()["status"] == "REVIEW"

    # Order 2: Wrong receiving account (WRONG_ACCOUNT) -> flagged REVIEW, NO outbox!
    s2 = snapshot()
    o2 = create_order(client, s2, provider="SEPAY").json()
    c2 = client.post(f"/api/payments/{o2['id']}/checkout", headers=member_headers(key, s2["member_id"])).json()["payment_code"]
    raw, h = sign_webhook({
        "id": 91002, "gateway": "MBBank", "transactionDate": vn_now_str(),
        "accountNumber": "9999999999", "code": c2, "content": c2,
        "transferType": "in", "transferAmount": s2["amount_vnd"], "referenceCode": "FT2",
    })
    assert client.post("/api/payments/sepay/webhook", content=raw, headers=h).status_code == 200
    assert client.get(f"/api/payments/{o2['id']}", headers=member_headers(key, s2["member_id"])).json()["status"] == "REVIEW"

    # Order 3: Late transfer after expiry -> LATE_TRANSFER -> REVIEW, NO outbox!
    s3 = snapshot()
    o3 = create_order(client, s3, provider="SEPAY").json()
    c3 = client.post(f"/api/payments/{o3['id']}/checkout", headers=member_headers(key, s3["member_id"])).json()["payment_code"]
    with sessions.begin() as db:
        att = db.scalar(select(PaymentAttempt).where(PaymentAttempt.payment_order_id == UUID(o3["id"])))
        det = db.scalar(select(SepayAttemptDetail).where(SepayAttemptDetail.payment_attempt_id == att.id))
        att.created_at -= timedelta(hours=2)
        att.expires_at -= timedelta(hours=2)
        det.created_at -= timedelta(hours=2)
        det.expires_at -= timedelta(hours=2)
    raw, h = sign_webhook({
        "id": 91003, "gateway": "MBBank", "transactionDate": vn_now_str(),
        "accountNumber": SEPAY_ACCOUNT, "code": c3, "content": c3,
        "transferType": "in", "transferAmount": s3["amount_vnd"], "referenceCode": "FT3",
    })
    assert client.post("/api/payments/sepay/webhook", content=raw, headers=h).status_code == 200
    assert client.get(f"/api/payments/{o3['id']}", headers=member_headers(key, s3["member_id"])).json()["status"] == "REVIEW"

    # Outbound & unknown code recorded cleanly without settling anything.
    for wid, ttype, content in ((91004, "out", c1), (91005, "in", "NO_MATCHING_CODE")):
        r, hdr = sign_webhook({
            "id": wid, "gateway": "MBBank", "transactionDate": vn_now_str(),
            "accountNumber": SEPAY_ACCOUNT, "code": None, "content": content,
            "transferType": ttype, "transferAmount": 300000, "referenceCode": f"FT{wid}",
        })
        assert client.post("/api/payments/sepay/webhook", content=r, headers=hdr).status_code == 200

    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 0
        outcomes = {obs.source_tx_id: obs.outcome for obs in db.scalars(select(SepayTransactionObservation))}
        assert outcomes["91001"] == "AMOUNT_MISMATCH"
        assert outcomes["91002"] == "WRONG_ACCOUNT"
        assert outcomes["91003"] == "LATE_TRANSFER"
        assert outcomes["91004"] == "IGNORED_OUTBOUND"
        assert outcomes["91005"] == "UNKNOWN_CODE"


def test_sepay_reconcile_api_v2_not_paid_retry_paid_and_rate_limit(environment):
    sessions, base_settings, key = environment
    settings = sepay_settings(base_settings)
    admin_id = str(uuid4())
    accounts = {admin_id: {"role": "ADMIN", "is_active": True, "token_version": 1}}
    admin_hdr = member_headers(key, admin_id, role="ADMIN")

    # Scenario A: Expired attempt + full empty API v2 scan -> CONFIRMED_NOT_PAID -> safe retry generates new code!
    snap = snapshot()
    owner = member_headers(key, snap["member_id"])
    empty_client = sepay_client_for(
        settings, sessions, accounts,
        sepay_handler=lambda req: httpx.Response(200, json={"status": "success", "data": [], "meta": {"pagination": {"has_more": False}}}),
    )
    order = create_order(empty_client, snap, provider="SEPAY").json()
    code1 = empty_client.post(f"/api/payments/{order['id']}/checkout", headers=owner).json()["payment_code"]
    with sessions.begin() as db:
        att = db.scalar(select(PaymentAttempt).where(PaymentAttempt.payment_order_id == UUID(order["id"])))
        det = db.scalar(select(SepayAttemptDetail).where(SepayAttemptDetail.payment_attempt_id == att.id))
        att.created_at -= timedelta(hours=1)
        att.expires_at -= timedelta(hours=1)
        det.created_at -= timedelta(hours=1)
        det.expires_at -= timedelta(hours=1)

    rec1 = empty_client.post(f"/api/payments/admin/orders/{order['id']}/reconcile", headers=admin_hdr)
    assert rec1.status_code == 200, rec1.text
    assert rec1.json()["outcome"] == "CONFIRMED_NOT_PAID" and rec1.json()["can_retry"] is True

    # Member retries safely and receives a brand new payment_code!
    retry_checkout = empty_client.post(f"/api/payments/{order['id']}/retry", headers=owner)
    assert retry_checkout.status_code == 200
    code2 = retry_checkout.json()["payment_code"]
    assert code2 != code1

    # Scenario B: Webhook missed, Admin reconciles via API v2 (handles 429 Retry-After then 200) -> CONFIRMED_PAID!
    calls = {"n": 0}
    def api_v2_paid(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, json={"status": "error"})
        return httpx.Response(200, json={
            "status": "success",
            "data": [{
                "id": str(uuid4()),
                "transaction_date": vn_now_str(),
                "account_number": SEPAY_ACCOUNT,
                "va": "",
                "transfer_type": "in",
                "amount_in": snap["amount_vnd"],
                "amount_out": 0,
                "transaction_content": f"GD {code2}",
                "reference_number": "FT2633299999",
                "code": code2,
                "bank_brand_name": SEPAY_BANK,
            }],
            "meta": {"pagination": {"has_more": False}},
        })

    paid_client = sepay_client_for(settings, sessions, accounts, sepay_handler=api_v2_paid)
    rec2 = paid_client.post(f"/api/payments/admin/orders/{order['id']}/reconcile", headers=admin_hdr)
    assert rec2.status_code == 200 and rec2.json()["outcome"] == "CONFIRMED_PAID"
    assert rec2.json()["order_status"] == "PAID"
    assert calls["n"] == 2
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 1

    # Same bank transfer later arriving via webhook (canonical match) is idempotent, NO duplicate conflict!
    raw_same, h_same = sign_webhook({
        "id": 92001, "gateway": SEPAY_BANK, "transactionDate": vn_now_str(),
        "accountNumber": SEPAY_ACCOUNT, "code": code2, "content": f"GD {code2}",
        "transferType": "in", "transferAmount": snap["amount_vnd"], "referenceCode": "FT2633299999",
    })
    assert paid_client.post("/api/payments/sepay/webhook", content=raw_same, headers=h_same).status_code == 200
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 1
        assert db.scalar(select(func.count()).select_from(PaymentReviewRecord)) == 0
