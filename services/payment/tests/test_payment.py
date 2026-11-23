import asyncio
import hashlib
import hmac
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import jwt
import pytest
from aio_pika import DeliveryMode
from aio_pika.exceptions import PublishError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pamqp.commands import Basic
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.gateways import Callback, canonical_query, signed_query
from app.main import create_app
from app.models import Base, OutboxEvent, PaymentAttempt, PaymentOrder
from app.worker import publish_one

SERVICE_TOKEN = "gymflow-payment-test-service"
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
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    settings = Settings(
        database_url="sqlite://",
        jwt_public_key_file=public_key_path,
        membership_payment_token=SERVICE_TOKEN,
        app_env="test",
        payment_provider="MOCK",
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


def snapshot():
    return {
        "subscription_id": str(uuid4()),
        "member_id": str(uuid4()),
        "plan_id": str(uuid4()),
        "amount_vnd": 300000,
        "currency": "VND",
    }


def create_order(client, data, key=None):
    return client.post(
        "/internal/payment-orders",
        json=data,
        headers={"X-Service-Token": SERVICE_TOKEN, "Idempotency-Key": key or data["subscription_id"]},
    )


def count(sessions, model):
    with sessions() as session:
        return session.scalar(select(func.count()).select_from(model))


def test_internal_auth_and_idempotency(environment):
    sessions, settings, key = environment
    client = TestClient(create_app(settings, sessions))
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


def test_member_order_ownership_and_mock_payment_replay(environment):
    sessions, settings, key = environment
    client = TestClient(create_app(settings, sessions))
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
    assert client.post(f"{order_path}/mock/confirm", headers=owner, json={"outcome": "TIMEOUT"}).json()["status"] == "PENDING"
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
    client = TestClient(create_app(settings, sessions))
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
    bad_configuration = TestClient(create_app(replace(settings, jwt_public_key_file=invalid_pem), sessions))
    assert bad_configuration.get(path, headers=headers).status_code == 503


def test_mock_failure_and_disabled_route(environment):
    sessions, settings, key = environment
    client = TestClient(create_app(settings, sessions))
    data = snapshot()
    order = create_order(client, data).json()
    order_path = f"/api/payments/{order['id']}"
    owner = member_headers(key, data["member_id"])
    assert client.post(f"{order_path}/checkout", headers=owner).status_code == 200

    production = TestClient(create_app(replace(settings, app_env="production"), sessions))
    assert production.post(f"{order_path}/mock/confirm", headers=owner, json={"outcome": "SUCCESS"}).status_code == 404
    assert production.post(f"{order_path}/checkout", headers=owner).status_code == 503

    failed = client.post(f"{order_path}/mock/confirm", headers=owner, json={"outcome": "FAILURE"})
    assert failed.json()["status"] == "FAILED"
    assert failed.json()["paid_at"] is None
    assert count(sessions, OutboxEvent) == 0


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
    client = TestClient(create_app(settings, sessions))
    data = snapshot()
    order = create_order(client, data).json()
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
    assert client.get(order_path, headers=owner).json()["status"] == "PENDING"
    with sessions() as session:
        attempt = session.scalar(select(PaymentAttempt))
        assert attempt.review_reason == "UNCONFIRMED_PROVIDER_STATUS"
        assert attempt.last_callback_at is not None
        assert attempt.last_callback_transaction_no == "12345"
        assert attempt.provider_response_code == "07"
        assert attempt.provider_transaction_status == "02"
        assert attempt.provider_transaction_no is None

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
    client = TestClient(create_app(replace(settings, payment_provider="VNPAY"), sessions))
    data = snapshot()
    order = create_order(client, data).json()
    order_path = f"/api/payments/{order['id']}"
    owner = member_headers(key, data["member_id"])
    checkout = client.post(f"{order_path}/checkout", headers=owner).json()
    ref = parse_qs(urlsplit(checkout["checkout_url"]).query)["vnp_TxnRef"][0]
    fields = {**callback_fields(ref), "vnp_ResponseCode": "24", "vnp_TransactionStatus": "02", "vnp_TransactionNo": "0"}
    assert client.get(callback_url("ipn", fields)).json()["RspCode"] == "00"
    assert client.get(order_path, headers=owner).json()["status"] == "FAILED"
    assert count(sessions, OutboxEvent) == 0


def test_checkout_fails_closed_if_sandbox_configuration_is_invalid(environment):
    sessions, settings, key = environment
    data = snapshot()
    settings = replace(settings, payment_provider="VNPAY")
    order = create_order(TestClient(create_app(settings, sessions)), data).json()
    for invalid_settings in (
        {"vnpay_hash_secret": ""},
        {"vnpay_payment_url": "https://provider.example.org/payment"},
        {"vnpay_return_url": "https://username:password@callback.example.org/return"},
        {"vnpay_return_url": "https://callback.example.org:wrong/return"},
    ):
        client = TestClient(create_app(replace(settings, **invalid_settings), sessions))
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


def test_outbox_marks_published_only_after_confirm(environment):
    sessions, settings, key = environment
    client = TestClient(create_app(settings, sessions))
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
