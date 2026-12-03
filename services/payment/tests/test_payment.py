import asyncio
import hashlib
import hmac
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID, uuid4

import jwt
import httpx
import pytest
from aio_pika import DeliveryMode
from aio_pika.exceptions import PublishError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pamqp.commands import Basic
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.gateways import Callback, VNPayGateway, canonical_query, signed_query
from app.main import create_app
from app.models import Base, CashReceipt, OutboxEvent, PaymentAttempt, PaymentOrder, PaymentReviewRecord
from app.schemas import Snapshot
from app.worker import publish_one

SERVICE_TOKEN = "gymflow-payment-test-service"
ACCOUNT_TOKEN = "gymflow-payment-test-account"
MERCHANT_CODE = "DEMO1234"
PAYMENT_SECRET = "gymflow-payment-test-secret"
WEB_ORIGIN = "http://localhost:8080"


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key_path = tmp_path_factory.mktemp("keys") / "public.pem"
    public_key_path.write_bytes(
        private_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    return private_key, public_key_path


@pytest.fixture
def environment(keys):
    private_key, public_key_path = keys
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False, "autocommit": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    settings = Settings(
        database_url="sqlite://",
        jwt_public_key_file=public_key_path,
        membership_payment_token=SERVICE_TOKEN,
        payment_membership_token=ACCOUNT_TOKEN,
        app_env="test",
        payment_provider="MOCK",
        payment_vnpay_enabled=True,
        app_web_base_url=WEB_ORIGIN,
        vnpay_tmn_code=MERCHANT_CODE,
        vnpay_hash_secret=PAYMENT_SECRET,
        vnpay_return_url="https://callback.example.org/api/payments/vnpay/return",
    )
    yield sessions, settings, private_key
    engine.dispose()


def token(private_key, subject, *, role="MEMBER", audience="gymflow-api", issuer="gymflow-membership", expires=None):
    return jwt.encode(
        {
            "iss": issuer,
            "aud": audience,
            "sub": subject,
            "role": role,
            "exp": expires if expires is not None else datetime.now(UTC) + timedelta(minutes=30),
        },
        private_key,
        algorithm="RS256",
    )


def member_headers(private_key, subject, **kwargs):
    return {"Authorization": f"Bearer {token(private_key, subject, **kwargs)}"}


def client_for(settings, sessions, accounts=None, vnpay_handler=None):
    accounts = accounts or {}

    def lookup(request):
        assert request.headers["X-Service-Token"] == ACCOUNT_TOKEN
        assert request.url.path.startswith("/internal/accounts/") and request.url.path.endswith("/status")
        account_id = request.url.path.split("/")[-2]
        values = accounts.get(account_id, {"role": "MEMBER", "is_active": True, "token_version": 1})
        if isinstance(values, int):
            return httpx.Response(values)
        return httpx.Response(200, json={"account_id": account_id, **values})

    membership = httpx.Client(base_url="http://membership.test", transport=httpx.MockTransport(lookup))
    vnpay = (
        httpx.Client(transport=httpx.MockTransport(vnpay_handler))
        if vnpay_handler is not None
        else None
    )
    return TestClient(create_app(settings, sessions, membership, vnpay))


def snapshot():
    return {
        "subscription_id": str(uuid4()),
        "member_id": str(uuid4()),
        "plan_id": str(uuid4()),
        "amount_vnd": 300000,
        "currency": "VND",
    }


def create_order(client, data, key=None, provider="MOCK"):
    return client.post(
        "/internal/payment-orders",
        json={**data, "provider": provider},
        headers={"X-Service-Token": SERVICE_TOKEN, "Idempotency-Key": key or data["subscription_id"]},
    )


def count(sessions, model):
    with sessions() as session:
        return session.scalar(select(func.count()).select_from(model))


def test_internal_auth_and_idempotency(environment):
    sessions, settings, key = environment
    client = client_for(settings, sessions)
    data = snapshot()
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200
    invalid = client.post("/internal/payment-orders", json=data, headers=member_headers(key, data["member_id"]))
    assert invalid.status_code == 401
    assert invalid.json()["error"]["code"] == "INVALID_SERVICE_TOKEN"
    duplicate_token = client.post(
        "/internal/payment-orders",
        json=data,
        headers=[("X-Service-Token", SERVICE_TOKEN), ("X-Service-Token", SERVICE_TOKEN)],
    )
    assert duplicate_token.status_code == 401
    missing_key = client.post("/internal/payment-orders", json=data, headers={"X-Service-Token": SERVICE_TOKEN})
    assert missing_key.status_code == 400
    assert create_order(client, {**data, "amount_vnd": "300000"}).status_code == 422

    created = create_order(client, data)
    assert created.status_code == 201
    replay = create_order(client, data)
    assert replay.status_code == 200
    assert replay.json() == created.json()
    mismatch = create_order(client, {**data, "amount_vnd": 1})
    assert (mismatch.status_code, mismatch.json()["error"]["code"]) == (409, "IDEMPOTENCY_CONFLICT")
    second_key = create_order(client, data, key=str(uuid4()))
    assert (second_key.status_code, second_key.json()["error"]["code"]) == (409, "ORDER_ALREADY_EXISTS")
    assert count(sessions, PaymentOrder) == 1


def test_methods_and_legacy_order_replay(environment):
    sessions, settings, _ = environment
    client = client_for(settings, sessions)
    assert client.get("/api/payments/methods").json() == {"methods": ["CASH", "VNPAY", "MOCK"]}
    constrained = client_for(replace(settings, vnpay_hash_secret="", payment_mock_enabled=False), sessions)
    assert constrained.get("/api/payments/methods").json() == {"methods": ["CASH"]}
    data = snapshot()
    assert create_order(constrained, data, provider="VNPAY").status_code == 503
    assert create_order(client, data, provider=None).status_code == 422
    assert count(sessions, PaymentOrder) == 0

    snap = Snapshot.model_validate(data)
    with sessions.begin() as session:
        session.add(PaymentOrder(
            **snap.model_dump(), provider="VNPAY", status="PENDING", idempotency_key=snap.subscription_id,
            request_fingerprint=hashlib.sha256(snap.model_dump_json().encode()).hexdigest(),
            correlation_id=uuid4(), created_at=datetime.now(UTC),
        ))
    replay = create_order(constrained, data, provider=None)
    assert replay.status_code == 200 and replay.json()["provider"] == "VNPAY"
    assert create_order(client, data, provider="MOCK").status_code == 409
    path = f"/internal/payment-orders/by-subscription/{data['subscription_id']}"
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"X-Service-Token": SERVICE_TOKEN}).json() == replay.json()


def test_cash_confirmation_is_atomic_idempotent_and_scoped(environment):
    sessions, settings, key = environment
    staff_id = str(uuid4())
    client = client_for(settings, sessions, {staff_id: {"role": "STAFF", "is_active": True, "token_version": 1}})
    data = snapshot()
    order = create_order(client, data, provider="CASH").json()
    order_path = f"/api/payments/{order['id']}"
    owner = member_headers(key, data["member_id"])
    staff = {**member_headers(key, staff_id, role="STAFF"), "Idempotency-Key": str(uuid4())}
    body = {"received_amount_vnd": data["amount_vnd"], "note": "Cash received at the desk"}

    assert client.get(f"/api/payments/cash/pending?member_id={data['member_id']}", headers=staff).json()["total"] == 1
    assert client.post(f"{order_path}/cash/confirm", headers=owner, json=body).status_code == 403
    assert client.post(f"{order_path}/checkout", headers=owner).status_code == 409
    assert client.post(f"{order_path}/cash/confirm", headers=staff, json={**body, "received_amount_vnd": 1}).status_code == 409
    assert count(sessions, CashReceipt) == count(sessions, OutboxEvent) == count(sessions, PaymentAttempt) == 0

    created = client.post(f"{order_path}/cash/confirm", headers=staff, json=body)
    assert created.status_code == 201
    receipt = created.json()
    assert receipt["provider"] == "CASH" and receipt["received_by"] == staff_id and receipt["receipt_no"]
    replay = client.post(f"{order_path}/cash/confirm", headers=staff, json=body)
    assert replay.status_code == 200 and replay.json() == receipt
    assert client.post(f"{order_path}/cash/confirm", headers=staff, json={**body, "note": "Different"}).status_code == 409
    assert client.get(f"{order_path}/receipt", headers=owner).json() == receipt
    assert client.get(f"{order_path}/receipt", headers=member_headers(key, str(uuid4()))).status_code == 404
    assert client.get("/api/payments/cash/pending", headers=staff).json()["total"] == 0
    assert count(sessions, CashReceipt) == count(sessions, OutboxEvent) == 1
    assert count(sessions, PaymentAttempt) == 0
    with sessions() as session:
        payload = session.scalar(select(OutboxEvent.payload))
        assert payload["event_type"] == "payment.succeeded" and payload["data"]["provider"] == "CASH"


def test_cash_write_rolls_back_when_order_commit_fails(environment):
    sessions, settings, key = environment
    staff_id = str(uuid4())
    client = client_for(settings, sessions, {staff_id: {"role": "STAFF", "is_active": True, "token_version": 1}})
    data = snapshot()
    order = create_order(client, data, provider="CASH").json()

    def fail_commit(session):
        if not session.in_nested_transaction():
            raise SQLAlchemyError("test transaction failure")

    event.listen(sessions, "before_commit", fail_commit)
    try:
        response = client.post(
            f"/api/payments/{order['id']}/cash/confirm",
            headers={**member_headers(key, staff_id, role="STAFF"), "Idempotency-Key": str(uuid4())},
            json={"received_amount_vnd": data["amount_vnd"]},
        )
        assert response.status_code == 503
    finally:
        event.remove(sessions, "before_commit", fail_commit)
    assert count(sessions, CashReceipt) == count(sessions, OutboxEvent) == 0
    assert client.get(f"/api/payments/{order['id']}", headers=member_headers(key, data["member_id"])).json()["status"] == "PENDING"


def test_member_order_ownership_and_mock_payment_replay(environment):
    sessions, settings, key = environment
    client = client_for(settings, sessions)
    data = snapshot()
    order = create_order(client, data).json()
    order_path = f"/api/payments/{order['id']}"
    owner = member_headers(key, data["member_id"])
    other = member_headers(key, str(uuid4()))
    assert client.get(order_path, headers=other).status_code == 404
    assert client.get(order_path, headers=member_headers(key, data["member_id"], audience="other")).status_code == 401
    assert client.get(order_path, headers=member_headers(key, data["member_id"], role="STAFF")).status_code == 403
    assert client.get("/api/payments/me", headers=other).json()["total"] == 0
    assert client.get("/api/payments/me", headers=owner).json()["total"] == 1
    assert client.post(f"{order_path}/checkout", headers=owner, json={"amount_vnd": 1}).status_code == 422
    assert client.post(f"{order_path}/mock/confirm", headers=owner, json={"outcome": "SUCCESS"}).status_code == 409

    checkout = client.post(f"{order_path}/checkout", headers=owner)
    assert checkout.status_code == 200
    assert checkout.json()["checkout_url"] == f"{WEB_ORIGIN}/payments/{order['id']}/mock"
    assert client.post(f"{order_path}/checkout", headers=owner).json() == checkout.json()
    assert count(sessions, PaymentAttempt) == 1
    assert client.post(f"{order_path}/mock/confirm", headers=other, json={"outcome": "SUCCESS"}).status_code == 404
    assert client.post(f"{order_path}/mock/confirm", headers=owner, json={"outcome": "TIMEOUT"}).json()["status"] == "REVIEW"
    assert client.post(f"{order_path}/retry", headers=owner).status_code == 409
    assert client.post(f"{order_path}/cancel", headers=owner).status_code == 409
    assert count(sessions, OutboxEvent) == 0

    payment = client.post(f"{order_path}/mock/confirm", headers=owner, json={"outcome": "SUCCESS"}).json()
    assert payment["status"] == "PAID"
    assert client.get("/api/payments/me", headers=owner).json()["items"] == [payment]
    assert client.post(f"{order_path}/mock/confirm", headers=owner, json={"outcome": "FAILURE"}).json() == payment
    assert client.post(f"{order_path}/checkout", headers=owner).status_code == 409
    with sessions() as session:
        event = session.scalar(select(OutboxEvent))
        assert event.event_type == "payment.succeeded"
        assert event.payload["data"] == {**data, "payment_order_id": order["id"], "provider": "MOCK", "paid_at": event.payload["occurred_at"]}
        assert count(sessions, OutboxEvent) == 1


def test_member_credential_requires_exact_audience_issuer_and_one_header(environment, tmp_path):
    sessions, settings, key = environment
    client = client_for(settings, sessions)
    data = snapshot()
    order = create_order(client, data).json()
    path = f"/api/payments/{order['id']}"

    for options in (
        {"audience": ["gymflow-api", "other"]},
        {"issuer": "other"},
        {"expires": datetime.now(UTC) - timedelta(seconds=30)},
    ):
        response = client.get(path, headers=member_headers(key, data["member_id"], **options))
        assert (response.status_code, response.json()["error"]["code"]) == (401, "INVALID_TOKEN")

    headers = member_headers(key, data["member_id"])
    assert client.get(path, headers=list(headers.items()) * 2).status_code == 401
    invalid_pem = tmp_path / "invalid.pem"
    invalid_pem.write_text("invalid public key")
    bad_configuration = client_for(replace(settings, jwt_public_key_file=invalid_pem), sessions)
    assert bad_configuration.get(path, headers=headers).status_code == 503

    for values in ({"is_active": False}, {"token_version": 2}, {"role": "STAFF"}):
        live = client_for(settings, sessions, {data["member_id"]: {
            "role": "MEMBER", "is_active": True, "token_version": 1, **values,
        }})
        assert live.post(f"{path}/checkout", headers=headers).status_code == 401
    unavailable = client_for(settings, sessions, {data["member_id"]: 503})
    assert unavailable.post(f"{path}/checkout", headers=headers).status_code == 503
    assert count(sessions, PaymentAttempt) == 0


def test_mock_failure_and_disabled_route(environment):
    sessions, settings, key = environment
    client = client_for(settings, sessions)
    data = snapshot()
    order = create_order(client, data).json()
    order_path = f"/api/payments/{order['id']}"
    owner = member_headers(key, data["member_id"])
    assert client.post(f"{order_path}/checkout", headers=owner).status_code == 200

    production = client_for(replace(settings, app_env="production"), sessions)
    assert production.post(f"{order_path}/mock/confirm", headers=owner, json={"outcome": "SUCCESS"}).status_code == 404
    assert production.post(f"{order_path}/checkout", headers=owner).status_code == 503

    failed = client.post(f"{order_path}/mock/confirm", headers=owner, json={"outcome": "FAILURE"})
    assert failed.json()["status"] == "FAILED"
    assert failed.json()["paid_at"] is None
    with sessions() as session:
        payload = session.scalar(select(OutboxEvent.payload))
        assert payload["event_type"] == "payment.failed"
        assert payload["data"]["failed_at"] == payload["occurred_at"]
        assert payload["data"]["reason"] == "PAYMENT_DECLINED"


def callback_fields(reference):
    return {
        "vnp_TmnCode": MERCHANT_CODE,
        "vnp_TxnRef": reference,
        "vnp_Amount": "30000000",
        "vnp_BankCode": "NCB",
        "vnp_OrderInfo": "GymFlow test order",
        "vnp_ResponseCode": "00",
        "vnp_TransactionStatus": "00",
        "vnp_TransactionNo": "12345",
    }


def callback_url(path, fields):
    payload = urlencode(sorted(fields.items()))
    digest = hmac.new(PAYMENT_SECRET.encode(), payload.encode(), hashlib.sha512).hexdigest()
    return f"/api/payments/vnpay/{path}?{payload}&vnp_SecureHash={digest}"


def test_vnpay_return_is_read_only_and_ipn_is_idempotent(environment):
    sessions, settings, key = environment
    settings = replace(settings, payment_provider="VNPAY")
    client = client_for(settings, sessions)
    data = snapshot()
    order = create_order(client, data, provider="VNPAY").json()
    order_path = f"/api/payments/{order['id']}"
    owner = member_headers(key, data["member_id"])
    checkout = client.post(f"{order_path}/checkout", headers=owner).json()
    query = parse_qs(urlsplit(checkout["checkout_url"]).query)
    assert query["vnp_Amount"] == ["30000000"]
    assert len(query["vnp_ExpireDate"][0]) == 14
    signature = query.pop("vnp_SecureHash")[0]
    canonical = urlencode(sorted((field, values[0]) for field, values in query.items()))
    assert signature == hmac.new(PAYMENT_SECRET.encode(), canonical.encode(), hashlib.sha512).hexdigest()
    fields = callback_fields(query["vnp_TxnRef"][0])

    returned = client.get(callback_url("return", fields), follow_redirects=False)
    assert returned.status_code == 303
    assert returned.headers["location"] == f"{WEB_ORIGIN}/payments/{order['id']}/result"
    assert returned.headers["cache-control"] == "no-store"
    assert returned.headers["referrer-policy"] == "no-referrer"
    assert client.get(order_path, headers=owner).json()["status"] == "PENDING"
    assert count(sessions, OutboxEvent) == 0

    wrong_merchant = {**fields, "vnp_TmnCode": "OTHER123"}
    wrong_amount = {**fields, "vnp_Amount": "1"}
    unknown_ref = {**fields, "vnp_TxnRef": uuid4().hex}
    missing_status = {name: value for name, value in fields.items() if name != "vnp_TransactionStatus"}
    for payload, code in [(wrong_merchant, "97"), (wrong_amount, "04"), (unknown_ref, "01"), (missing_status, "99")]:
        assert client.get(callback_url("ipn", payload)).json()["RspCode"] == code
    assert client.get(f"{callback_url('ipn', fields)}&vnp_Amount=30000000").json()["RspCode"] == "97"
    changed_without_resigning = callback_url("ipn", fields).replace("vnp_Amount=30000000", "vnp_Amount=30000001")
    rejected = client.get(changed_without_resigning)
    assert rejected.json()["RspCode"] == "97"
    assert rejected.headers["cache-control"] == "no-store"
    assert rejected.headers["referrer-policy"] == "no-referrer"
    pending = {**fields, "vnp_ResponseCode": "07", "vnp_TransactionStatus": "02"}
    assert client.get(callback_url("ipn", pending)).json()["RspCode"] == "99"
    assert client.get(order_path, headers=owner).json()["status"] == "REVIEW"
    with sessions() as session:
        attempt = session.scalar(select(PaymentAttempt))
        assert attempt.review_reason == "UNCONFIRMED_PROVIDER_STATUS"
        assert attempt.last_callback_at is not None
        assert attempt.last_callback_transaction_no == "12345"
        assert attempt.provider_response_code == "07"
        assert attempt.provider_transaction_status == "02"
        assert attempt.provider_transaction_no is None
        assert count(sessions, PaymentReviewRecord) == 1

    assert client.get(callback_url("ipn", fields)).json()["RspCode"] == "00"
    assert client.get(callback_url("ipn", fields)).json()["RspCode"] == "02"
    late_decline = {**fields, "vnp_ResponseCode": "24", "vnp_TransactionStatus": "02"}
    assert client.get(callback_url("ipn", late_decline)).json()["RspCode"] == "02"
    assert client.get(order_path, headers=owner).json()["status"] == "PAID"
    assert count(sessions, OutboxEvent) == 1
    with sessions() as session:
        attempt = session.scalar(select(PaymentAttempt))
        assert attempt.review_reason is None
        assert attempt.provider_transaction_no == "12345"
        assert attempt.provider_response_code == "00"


def test_vnpay_decline_does_not_publish(environment):
    sessions, settings, key = environment
    client = client_for(replace(settings, payment_provider="VNPAY"), sessions)
    data = snapshot()
    order = create_order(client, data, provider="VNPAY").json()
    order_path = f"/api/payments/{order['id']}"
    owner = member_headers(key, data["member_id"])
    checkout = client.post(f"{order_path}/checkout", headers=owner).json()
    ref = parse_qs(urlsplit(checkout["checkout_url"]).query)["vnp_TxnRef"][0]
    fields = {**callback_fields(ref), "vnp_ResponseCode": "24", "vnp_TransactionStatus": "02", "vnp_TransactionNo": "0"}
    assert client.get(callback_url("ipn", fields)).json()["RspCode"] == "00"
    assert client.get(order_path, headers=owner).json()["status"] == "PENDING"
    assert count(sessions, OutboxEvent) == 0
    with sessions() as session:
        assert session.scalar(select(PaymentAttempt.status)) == "FAILED"

    retried = client.post(f"{order_path}/retry", headers=owner).json()
    new_ref = parse_qs(urlsplit(retried["checkout_url"]).query)["vnp_TxnRef"][0]
    assert ref != new_ref and count(sessions, PaymentAttempt) == 2
    assert client.post(f"{order_path}/retry", headers=owner).json() == retried
    assert client.get(callback_url("ipn", callback_fields(new_ref))).json()["RspCode"] == "00"

    late_callback = {**callback_fields(ref), "vnp_TransactionNo": "12346"}
    for _ in range(2):
        assert client.get(callback_url("ipn", late_callback)).json()["RspCode"] == "02"
    assert client.get(order_path, headers=owner).json()["status"] == "PAID"
    assert count(sessions, OutboxEvent) == count(sessions, PaymentReviewRecord) == 1
    with sessions() as session:
        evidence = session.scalar(select(PaymentReviewRecord))
        assert evidence.reason == "SUCCESS_AFTER_ORDER_CLOSED" and evidence.provider_transaction_no == "12346"


def test_expired_attempt_blocks_actions_and_cancel_emits_only_for_safe_order(environment):
    sessions, settings, key = environment
    client = client_for(settings, sessions)
    data = snapshot()
    order = create_order(client, data, provider="VNPAY").json()
    order_path = f"/api/payments/{order['id']}"
    owner = member_headers(key, data["member_id"])
    assert client.post(f"{order_path}/checkout", headers=owner).status_code == 200
    assert client.post(f"{order_path}/cancel", headers=owner).status_code == 409
    with sessions.begin() as session:
        attempt = session.scalar(select(PaymentAttempt))
        attempt.created_at -= timedelta(hours=1)
        attempt.expires_at -= timedelta(hours=1)
    assert client.get(order_path, headers=owner).json()["status"] == "REVIEW"
    assert client.post(f"{order_path}/retry", headers=owner).json()["error"]["code"] == "PAYMENT_REVIEW_REQUIRED"
    assert client.post(f"{order_path}/cancel", headers=owner).status_code == 409
    assert count(sessions, OutboxEvent) == 0
    with sessions() as session:
        assert session.scalar(select(PaymentAttempt.status)) == "REVIEW"
        assert session.scalar(select(PaymentOrder.status)) == "REVIEW"

    unstarted = create_order(client, {**snapshot(), "member_id": data["member_id"]}, provider="CASH").json()
    path = f"/api/payments/{unstarted['id']}/cancel"
    assert client.post(path, headers=member_headers(key, str(uuid4()))).status_code == 404
    for _ in range(2):
        assert client.post(path, headers=owner).json()["status"] == "CANCELLED"
    assert count(sessions, OutboxEvent) == 1
    with sessions() as session:
        payload = session.scalar(select(OutboxEvent.payload))
        assert payload["event_type"] == "payment.cancelled"
        assert payload["data"]["cancelled_at"] == payload["occurred_at"]


def test_checkout_fails_closed_if_sandbox_configuration_is_invalid(environment):
    sessions, settings, key = environment
    data = snapshot()
    settings = replace(settings, payment_provider="VNPAY")
    order = create_order(client_for(settings, sessions), data, provider="VNPAY").json()
    for invalid_settings in (
        {"vnpay_hash_secret": ""},
        {"vnpay_payment_url": "https://provider.example.org/payment"},
        {"vnpay_return_url": "https://username:password@callback.example.org/return"},
        {"vnpay_return_url": "https://callback.example.org:wrong/return"},
    ):
        client = client_for(replace(settings, **invalid_settings), sessions)
        checkout = client.post(f"/api/payments/{order['id']}/checkout", headers=member_headers(key, data["member_id"]))
        assert (checkout.status_code, checkout.json()["error"]["code"]) == (503, "PAYMENT_UNAVAILABLE")
    assert count(sessions, PaymentAttempt) == 0


@pytest.mark.parametrize("response,status", [("75", "02"), ("99", "02"), ("09", "01"), ("00", "04")])
def test_unclear_provider_codes_require_review(response, status):
    callback = Callback("ATTEMPT1", 30000000, response, status, "12345")
    assert callback.outcome == "PENDING"


def test_canonical_query_orders_and_escapes_fields():
    input_fields = {
        "vnp_TxnRef": "EXAMPLE",
        "vnp_OrderInfo": "Gym + Flow",
        "vnp_SecureHash": "skip",
        "vnp_SecureHashType": "skip",
    }
    expected = "vnp_OrderInfo=Gym+%2B+Flow&vnp_TxnRef=EXAMPLE"
    assert canonical_query(input_fields) == expected
    digest = hmac.new(PAYMENT_SECRET.encode(), expected.encode(), hashlib.sha512).hexdigest()
    assert signed_query(input_fields, PAYMENT_SECRET) == f"{expected}&vnp_SecureHash={digest}"


def test_checkout_fixed_pay_210_vector(environment):
    _, settings, _ = environment
    created = datetime(2026, 11, 26, 12, 15, tzinfo=UTC)
    url = VNPayGateway(settings).checkout_url(
        UUID("00000000-0000-4000-8000-000000000001"), "a" * 32, 900000, created,
        created + timedelta(minutes=15), "127.0.0.1",
    )
    canonical = (
        "vnp_Amount=90000000&vnp_Command=pay&vnp_CreateDate=20261126191500&vnp_CurrCode=VND"
        "&vnp_ExpireDate=20261126193000&vnp_IpAddr=127.0.0.1&vnp_Locale=vn"
        "&vnp_OrderInfo=GymFlow+00000000000040008000000000000001&vnp_OrderType=other"
        "&vnp_ReturnUrl=https%3A%2F%2Fcallback.example.org%2Fapi%2Fpayments%2Fvnpay%2Freturn"
        "&vnp_TmnCode=DEMO1234&vnp_TxnRef=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa&vnp_Version=2.1.0"
    )
    # Computed independently against the PAY 2.1.0 canonical query with .NET HMACSHA512.
    digest = (
        "385fd26745e3056e5fcd7708ee8d93da66016756c79bba20425e3a6db3dda63608"
        "d4d97584f53c5bcadb6b6554b73469530fa8f56cb4d2e637c5bdc770fa1f2d"
    )
    assert urlsplit(url).query == f"{canonical}&vnp_SecureHash={digest}"


def test_finance_is_admin_only_and_separates_confirmed_amounts_by_provider(environment):
    sessions, settings, key = environment
    admin_id = str(uuid4())
    client = client_for(settings, sessions, {admin_id: {"role": "ADMIN", "is_active": True, "token_version": 1}})
    admin = member_headers(key, admin_id, role="ADMIN")
    staff = member_headers(key, str(uuid4()), role="STAFF")
    start = datetime.now(UTC).replace(hour=17, minute=0, second=0, microsecond=0) - timedelta(days=7)
    end = start + timedelta(days=1)

    def sample_order(provider, status, amount, created, paid=None):
        return PaymentOrder(
            id=uuid4(), subscription_id=uuid4(), member_id=uuid4(), plan_id=uuid4(), currency="VND",
            amount_vnd=amount, provider=provider, status=status, created_at=created, paid_at=paid,
            idempotency_key=uuid4(), request_fingerprint="test", correlation_id=uuid4(),
        )

    cash = sample_order("CASH", "PAID", 900000, start - timedelta(days=1), start)
    sandbox = sample_order("VNPAY", "PAID", 300000, start, start + timedelta(hours=1))
    mock = sample_order("MOCK", "PAID", 1000, start, start + timedelta(hours=2))
    paid_outside = sample_order("CASH", "PAID", 765432, start, end)
    pending = sample_order("CASH", "PENDING", 110000, start)
    review = sample_order("VNPAY", "PENDING", 220000, start)
    failed = sample_order("MOCK", "FAILED", 330000, start)
    cancelled = sample_order("CASH", "CANCELLED", 440000, start)
    accepted = PaymentAttempt(
        id=uuid4(), payment_order_id=sandbox.id, provider="VNPAY", txn_ref=uuid4().hex, status="PAID",
        provider_transaction_no="20", checkout_url="https://example.test/signed-checkout", created_at=start,
        expires_at=start + timedelta(minutes=15), confirmed_at=start + timedelta(minutes=10),
    )
    expired = PaymentAttempt(
        payment_order_id=review.id, provider="VNPAY", txn_ref=uuid4().hex, status="PENDING",
        checkout_url="https://example.test/signed-checkout", created_at=start, expires_at=start + timedelta(minutes=15),
    )
    conflict = PaymentReviewRecord(
        payment_order_id=sandbox.id, payment_attempt_id=accepted.id, amount_vnd=sandbox.amount_vnd,
        reason="SUCCESS_AFTER_ORDER_CLOSED", provider_transaction_no="21", provider_response_code="00",
        provider_transaction_status="00", observed_at=start + timedelta(hours=2), evidence_fingerprint="test",
    )
    with sessions.begin() as session:
        session.add_all([cash, sandbox, mock, paid_outside, pending, review, failed, cancelled])
        session.flush()
        session.add_all([accepted, expired])
        session.flush()
        session.add(conflict)

    base = "/api/payments/admin"
    window = {"from_at": start.isoformat(), "to_at": end.isoformat()}
    assert client.get(f"{base}/stats", headers=staff).status_code == 403
    assert client.get(f"{base}/orders", headers=member_headers(key, str(uuid4()))).status_code == 403
    assert client.get(f"{base}/stats", headers=admin, params={"from_at": end.isoformat()}).status_code == 422
    assert client.get(f"{base}/stats", headers=admin, params={"from_at": end.isoformat(), "to_at": start.isoformat()}).status_code == 422
    stats_response = client.get(f"{base}/stats", headers=admin, params=window)
    assert stats_response.status_code == 200
    assert stats_response.json() == {
        "from_at": start.isoformat().replace("+00:00", "Z"),
        "to_at": end.isoformat().replace("+00:00", "Z"),
        "timezone": "Asia/Ho_Chi_Minh",
        "cash_paid_amount_vnd": 900000, "sepay_test_paid_amount_vnd": 0, "vnpay_sandbox_paid_amount_vnd": 300000, "mock_paid_amount_vnd": 1000,
        "paid_count": 3, "pending_count": 1, "review_count": 1, "failed_count": 1, "cancelled_count": 1,
        "created_orders_count": 7, "review_backlog_count": 2, "unresolved_late_success_count": 1,
    }
    found = client.get(f"{base}/orders", headers=admin, params={**window, "provider": "VNPAY", "needs_review": True}).json()
    assert found["total"] == 2
    assert {item["id"] for item in found["items"]} == {str(sandbox.id), str(review.id)}
    filtered = client.get(f"{base}/orders", headers=admin, params={**window, "status": "PAID", "provider": "CASH"}).json()
    assert filtered["total"] == 1 and filtered["items"][0]["id"] == str(cash.id)
    detail = client.get(f"{base}/orders/{sandbox.id}", headers=admin).json()
    assert detail["status"] == "PAID" and detail["receipt"]["provider_transaction_no"] == "20"
    assert detail["review_records"][0]["provider_transaction_no"] == "21"
    assert "checkout_url" not in detail["attempts"][0]
    unresolved = client.get(f"{base}/orders/{review.id}", headers=admin).json()
    assert unresolved["attempts"][0]["status"] == "REVIEW"
    assert unresolved["attempts"][0]["review_reason"] == "ATTEMPT_EXPIRED"


def test_outbox_marks_published_only_after_confirm(environment):
    sessions, settings, key = environment
    client = client_for(settings, sessions)
    data = snapshot()
    order = create_order(client, data).json()
    order_path = f"/api/payments/{order['id']}"
    owner = member_headers(key, data["member_id"])
    client.post(f"{order_path}/checkout", headers=owner)
    client.post(f"{order_path}/mock/confirm", headers=owner, json={"outcome": "SUCCESS"})

    class TestExchange:
        def __init__(self):
            self.messages = []
            basic_return = Basic.Return(reply_code=312, reply_text="NO_ROUTE", routing_key="payment.succeeded")
            self.results = iter(
                [
                    TimeoutError(),
                    PublishError(SimpleNamespace(delivery=basic_return), basic_return),
                    Basic.Nack(delivery_tag=3),
                    Basic.Ack(delivery_tag=4),
                ]
            )

        async def publish(self, message, **kwargs):
            assert kwargs["routing_key"] == "payment.succeeded"
            assert kwargs["mandatory"]
            assert message.message_id == json.loads(message.body)["event_id"]
            assert message.delivery_mode == DeliveryMode.PERSISTENT
            self.messages.append(message.message_id)
            result = next(self.results)
            if isinstance(result, Exception):
                raise result
            return result

    exchange = TestExchange()
    assert asyncio.run(publish_one(sessions, exchange))
    for attempt_count in range(1, 4):
        assert not asyncio.run(publish_one(sessions, exchange))
        with sessions.begin() as session:
            event = session.scalar(select(OutboxEvent))
            assert event.attempts == attempt_count
            assert event.published_at is None
            event.next_retry_at = datetime.now(UTC) - timedelta(seconds=1)

        if attempt_count == 1:
            with pytest.raises(PublishError):
                asyncio.run(publish_one(sessions, exchange))
        else:
            assert asyncio.run(publish_one(sessions, exchange))

    assert not asyncio.run(publish_one(sessions, exchange))
    assert len(exchange.messages) == 4
    assert len(set(exchange.messages)) == 1
    with sessions() as session:
        event = session.scalar(select(OutboxEvent))
        assert event.attempts == 4
        assert event.published_at is not None
