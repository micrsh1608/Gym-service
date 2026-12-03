import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.auth import JWT_AUDIENCE, JWT_ISSUER
from app.config import Settings
from app.main import create_app
from app.models import Plan, Subscription, User, utc_now
from app.seed import DEMO_PLANS, DEMO_USERS, demo_id, seed_demo


DEMO_PASSWORD = "GymFlowDemo123!"
MEMBER = "member1@gymflow.test"
NEW_MEMBER = "newmember@gymflow.test"
ADMIN = "admin@gymflow.test"
STAFF = "staff@gymflow.test"


@pytest.fixture(scope="session")
def jwt_files(tmp_path_factory):
    folder = tmp_path_factory.mktemp("membership-keys")
    private_path = folder / "private.pem"
    public_path = folder / "public.pem"
    private = generate_private_key(public_exponent=65537, key_size=2048)
    private_path.write_bytes(private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    public_path.write_bytes(private.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
    return private_path, public_path


@pytest.fixture()
def context(tmp_path, jwt_files, monkeypatch):
    private_file, public_file = jwt_files
    settings = Settings(
        database_url=f"sqlite+pysqlite:///{(tmp_path / 'membership.db').as_posix()}",
        jwt_public_key_file=public_file,
        jwt_private_key_file=private_file,
        membership_payment_token="integration-payment-token",
        booking_membership_token="integration-booking-token",
        payment_base_url="http://payment.test",
        payment_membership_token="integration-cashier-status-token",
        app_env="test",
        payment_mock_enabled=True,
    )
    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
    application = create_app(settings)
    with TestClient(application) as client:
        with application.state.sessions.begin() as database:
            seed_demo(database, DEMO_PASSWORD)
        yield client, application


def auth(client, email):
    response = client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def error_code(response):
    return response.json()["error"]["code"]


def test_migrations_health_and_idempotent_seed(context):
    client, application = context
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200
    with application.state.sessions.begin() as database:
        before = database.get(Subscription, demo_id(f"subscription/{MEMBER}")).ends_at
        seed_demo(database, "different-password")
        assert database.scalar(select(func.count()).select_from(User)) == len(DEMO_USERS)
        assert database.scalar(select(func.count()).select_from(Plan)) == len(DEMO_PLANS)
        assert database.scalar(select(func.count()).select_from(Subscription)) == 3
        assert database.get(Subscription, demo_id(f"subscription/{MEMBER}")).ends_at == before
    assert auth(client, MEMBER)


def test_registration_login_rbac_and_validation(context):
    client, application = context
    body = {"email": "MyMember@EXAMPLE.ORG", "password": DEMO_PASSWORD, "display_name": "Hội viên mới"}
    response = client.post("/api/auth/register", json={**body, "role": "ADMIN"})
    assert response.status_code == 422 and error_code(response) == "VALIDATION_ERROR"
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 201
    user = response.json()
    assert user["email"] == "mymember@example.org" and user["role"] == "MEMBER"
    assert user["email_verified"] is False and user["email_verification_required"] is True
    assert "password_hash" not in user
    duplicate = client.post("/api/auth/register", json={**body, "email": user["email"]})
    assert duplicate.status_code == 409 and error_code(duplicate) == "EMAIL_TAKEN"

    # Public self-registered accounts must verify email before getting a full session.
    unverified_login = client.post("/api/auth/login", json={"email": body["email"], "password": DEMO_PASSWORD})
    assert unverified_login.status_code == 403 and error_code(unverified_login) == "EMAIL_NOT_VERIFIED"
    with application.state.sessions.begin() as database:
        stored = database.scalar(select(User).where(User.email == user["email"]))
        stored.email_verified_at = utc_now()
        stored.email_verification_required = False

    headers = auth(client, body["email"])
    token = headers["Authorization"].split(" ", 1)[1]
    claims = jwt.decode(token, application.state.keys.public, algorithms=["RS256"], audience=JWT_AUDIENCE, issuer=JWT_ISSUER)
    assert claims["sub"] == user["id"] and claims["role"] == "MEMBER" and claims["sid"]
    assert claims["exp"] - claims["iat"] == 900
    assert client.get("/api/profile/me", headers=headers).json()["id"] == user["id"]
    assert client.patch("/api/profile/me", headers=headers, json={"display_name": "Tên mới"}).json()["display_name"] == "Tên mới"
    assert client.get("/api/members", headers=headers).status_code == 403
    assert client.get("/api/profile/me").status_code == 401

    wrong_password = client.post("/api/auth/login", json={"email": body["email"], "password": "incorrect"})
    assert wrong_password.status_code == 401 and error_code(wrong_password) == "INVALID_CREDENTIALS"
    with application.state.sessions() as database:
        stored = database.scalar(select(User).where(User.email == user["email"]))
        assert stored.password_hash.startswith("$argon2id$")


def test_jwt_requires_current_expiry_issuer_and_audience(context):
    client, application = context
    keys = application.state.keys
    valid = auth(client, MEMBER)["Authorization"].split(" ", 1)[1]
    claims = jwt.decode(valid, keys.public, algorithms=["RS256"], audience=JWT_AUDIENCE, issuer=JWT_ISSUER)
    for invalid_claim in (
        {"exp": utc_now() - timedelta(seconds=1)},
        {"iss": "another-issuer"},
        {"aud": "another-api"},
    ):
        invalid = jwt.encode({**claims, **invalid_claim}, keys.private, algorithm="RS256")
        rejected = client.get("/api/profile/me", headers={"Authorization": f"Bearer {invalid}"})
        assert rejected.status_code == 401 and error_code(rejected) == "INVALID_TOKEN"


def test_admin_plans_and_staff_member_search(context):
    client, _ = context
    admin_headers = auth(client, ADMIN)
    staff_headers = auth(client, STAFF)
    post = {"name": "Gói kiểm thử", "amount_vnd": 100_000, "duration_days": 7, "is_active": True}
    assert client.post("/api/plans", headers=staff_headers, json=post).status_code == 403
    invalid = client.post("/api/plans", headers=admin_headers, json={**post, "amount_vnd": -1})
    assert invalid.status_code == 422 and error_code(invalid) == "VALIDATION_ERROR"
    created = client.post("/api/plans", headers=admin_headers, json=post)
    assert created.status_code == 201
    href = f"/api/plans/{created.json()['id']}"
    assert client.patch(href, headers=admin_headers, json={"amount_vnd": 200_000}).json()["amount_vnd"] == 200_000
    assert client.delete(href, headers=admin_headers).status_code == 204
    assert client.get("/api/plans").json()["total"] == len(DEMO_PLANS)
    assert client.get("/api/plans?include_inactive=true", headers=admin_headers).json()["total"] == len(DEMO_PLANS) + 1
    assert client.get("/api/plans?include_inactive=true", headers=staff_headers).status_code == 403

    members = client.get("/api/members", headers=staff_headers, params={"q": "member1", "limit": 1}).json()
    assert members["total"] == 1 and members["items"][0]["email"] == MEMBER
    member_id = members["items"][0]["id"]
    href = f"/api/members/{member_id}"
    assert client.patch(href, headers=staff_headers, json={"is_active": False}).status_code == 403
    assert client.patch(href, headers=admin_headers, json={"is_active": False}).status_code == 200
    assert client.post("/api/auth/login", json={"email": MEMBER, "password": DEMO_PASSWORD}).status_code == 401


def test_purchase_timeout_then_retry_only_uses_original_snapshot(context):
    client, application = context
    member_headers = auth(client, NEW_MEMBER)
    admin_headers = auth(client, ADMIN)
    correlation = str(uuid4())
    order_id = str(uuid4())
    key = str(uuid4())
    plan_id = str(demo_id("plan-basic"))
    body = {"plan_id": plan_id, "payment_method": "MOCK"}
    calls = []

    def payment_handler(request):
        assert request.url.path == "/internal/payment-orders"
        assert request.headers["X-Service-Token"] == application.state.settings.membership_payment_token
        assert request.headers["X-Correlation-ID"] == correlation
        snapshot = json.loads(request.content)
        assert snapshot["provider"] == "MOCK"
        assert request.headers["Idempotency-Key"] == snapshot["subscription_id"]
        calls.append(snapshot)
        if len(calls) == 1:
            raise httpx.ReadTimeout("Simulated timeout", request=request)
        return httpx.Response(200, json={"id": order_id, **snapshot})

    with httpx.Client(base_url="http://payment.test", transport=httpx.MockTransport(payment_handler)) as payment_client:
        application.state.payment_client = payment_client
        headers = {**member_headers, "X-Correlation-ID": correlation, "Idempotency-Key": key}
        url = "/api/subscriptions/purchases"
        assert client.post(url, headers=member_headers, json=body).status_code == 400
        assert client.post(url, headers=headers, json={**body, "amount_vnd": 1}).status_code == 422
        failed = client.post(url, headers=headers, json=body)
        assert failed.status_code == 503 and error_code(failed) == "PAYMENT_UNAVAILABLE"
        assert failed.json()["error"]["correlation_id"] == failed.headers["X-Correlation-ID"] == correlation
        purchases = client.get("/api/subscriptions/me", headers=member_headers).json()
        assert purchases["total"] == 1 and purchases["items"][0]["payment_order_id"] is None

        assert client.patch(f"/api/plans/{plan_id}", headers=admin_headers,
                            json={"amount_vnd": 900_000, "allows_group_classes": True}).status_code == 200
        retry = client.post(url, headers=headers, json=body)
        assert retry.status_code == 200
        assert retry.json()["payment_order_id"] == order_id
        assert retry.json()["amount_vnd"] == 300_000
        assert retry.json()["allows_classes_snapshot"] is False
        assert calls[0] == calls[1]
        assert client.post(url, headers=headers, json=body).json() == retry.json()
        assert len(calls) == 2
        conflict = client.post(url, headers=headers, json={**body, "plan_id": str(demo_id('plan-standard'))})
        assert conflict.status_code == 409 and error_code(conflict) == "IDEMPOTENCY_CONFLICT"


def test_eligibility_uses_service_token_and_requested_time(context):
    client, application = context
    now = utc_now()
    headers = {"X-Service-Token": application.state.settings.booking_membership_token}

    def eligibility(email, when=now, request_headers=headers):
        url = f"/internal/members/{demo_id(email)}/eligibility"
        return client.get(url, headers=request_headers, params={"at": when.isoformat()})

    unauthorized = eligibility(MEMBER, request_headers=auth(client, MEMBER))
    assert unauthorized.status_code == 401 and error_code(unauthorized) == "INVALID_SERVICE_TOKEN"
    eligible = eligibility(MEMBER).json()
    assert eligible["eligible"] and eligible["reason"] == "ELIGIBLE"
    assert eligibility(MEMBER, now + timedelta(days=100)).json()["reason"] == "NO_VALID_SUBSCRIPTION"
    assert eligibility(NEW_MEMBER).json()["reason"] == "NO_VALID_SUBSCRIPTION"
    assert eligibility("expired@gymflow.test").json()["reason"] == "NO_VALID_SUBSCRIPTION"
    assert eligibility(ADMIN).json()["reason"] == "MEMBER_NOT_FOUND"


def test_purchase_detail_is_owner_scoped(context):
    client, _ = context
    url = f"/api/subscriptions/me/{demo_id(f'subscription/{MEMBER}')}"
    owner = client.get(url, headers=auth(client, MEMBER))
    assert owner.status_code == 200 and owner.json()["status"] == "ACTIVE"
    other = client.get(url, headers=auth(client, NEW_MEMBER))
    assert other.status_code == 404 and error_code(other) == "RESOURCE_NOT_FOUND"
    assert client.get(url, headers=auth(client, STAFF)).status_code == 403
