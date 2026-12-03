from datetime import timedelta
from uuid import uuid4

import jwt
import pytest

from app.auth import JWT_AUDIENCE, JWT_ISSUER, PASSWORD_CHANGE_AUDIENCE
from app.models import Plan, Subscription, User, utc_now
from app.seed import DEMO_USERS, demo_id
from test_membership import ADMIN, DEMO_PASSWORD, MEMBER, NEW_MEMBER, STAFF, auth, context, error_code, jwt_files


STARTER_PASSWORD = "StarterForTest123!"
CHANGED_PASSWORD = "DistinctTestPass123!"


def login(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def bearer(access_token):
    return {"Authorization": f"Bearer {access_token}"}


@pytest.mark.parametrize(("path", "creator", "role"), [
    ("/api/members", STAFF, "MEMBER"), ("/api/staff", ADMIN, "STAFF"),
])
def test_counter_accounts_must_change_password_before_getting_full_token(context, path, creator, role):
    client, application = context
    email = "New-Account@Example.ORG"
    creator_headers = auth(client, creator)
    body = {
        "email": email, "display_name": "Tài khoản thử", "password": STARTER_PASSWORD,
        "phone": "090-123-4567", "date_of_birth": "2000-03-02",
    }
    assert client.post(path, headers=auth(client, MEMBER), json=body).status_code == 403
    assert client.post(path, headers=creator_headers, json={**body, "role": "ADMIN"}).status_code == 422
    assert client.post(path, headers=creator_headers, json={**body, "password": "TooShort"}).status_code == 422

    created = client.post(path, headers=creator_headers, json=body)
    assert created.status_code == 201, created.text
    account = created.json()
    assert account["email"] == email.lower() and account["role"] == role and account["must_change_password"]
    assert account["phone"] == "+84901234567" and account["date_of_birth"] == "2000-03-02"
    assert (account["member_code"] is not None) == (role == "MEMBER")
    assert not {"password", "password_hash", "token_version"} & set(account)
    duplicate = client.post(path, headers=creator_headers, json=body)
    assert duplicate.status_code == 409 and error_code(duplicate) == "EMAIL_TAKEN"

    limited = login(client, email, STARTER_PASSWORD).json()
    token = limited["access_token"]
    assert limited["user"]["must_change_password"] and limited["expires_in"] == 600
    key = application.state.keys.public
    claims = jwt.decode(token, key, algorithms=["RS256"], audience=PASSWORD_CHANGE_AUDIENCE, issuer=JWT_ISSUER)
    assert claims["token_version"] == 1
    with pytest.raises(jwt.InvalidAudienceError):
        jwt.decode(token, key, algorithms=["RS256"], audience=JWT_AUDIENCE, issuer=JWT_ISSUER)
    assert client.get("/api/profile/me", headers=bearer(token)).status_code == 401
    assert client.get("/api/members", headers=bearer(token)).status_code == 401

    change_path = "/api/auth/change-password"
    wrong = client.post(change_path, headers=bearer(token), json={"old_password": "wrong", "new_password": CHANGED_PASSWORD})
    assert wrong.status_code == 400 and error_code(wrong) == "INVALID_CURRENT_PASSWORD"
    change_body = {"old_password": STARTER_PASSWORD, "new_password": CHANGED_PASSWORD}
    assert client.post(change_path, headers=bearer(token), json=change_body).status_code == 204
    assert client.post(change_path, headers=bearer(token), json=change_body).status_code == 401
    assert login(client, email, STARTER_PASSWORD).status_code == 401

    normal = login(client, email, CHANGED_PASSWORD).json()
    full_claims = jwt.decode(normal["access_token"], key, algorithms=["RS256"], audience=JWT_AUDIENCE, issuer=JWT_ISSUER)
    assert full_claims["token_version"] == 2 and not normal["user"]["must_change_password"]
    assert client.get("/api/profile/me", headers=bearer(normal["access_token"])).status_code == 200


def test_profile_fields_validate_normalize_search_and_clear(context):
    client, _ = context
    member, staff = auth(client, MEMBER), auth(client, STAFF)
    profile = "/api/profile/me"
    first = client.get(profile, headers=member).json()
    for payload in ({}, {"display_name": None}, {"is_active": False}, {"phone": "hello"}, {"date_of_birth": "2999-01-01"}):
        assert client.patch(profile, headers=member, json=payload).status_code == 422
    saved = client.patch(profile, headers=member, json={"phone": "(090) 555.1234", "date_of_birth": "1998-01-05"})
    assert saved.status_code == 200 and saved.json()["phone"] == "+84905551234"
    assert saved.json()["date_of_birth"] == "1998-01-05"
    for query in ("(090) 555.1234", first["member_code"], MEMBER):
        matches = client.get("/api/members", headers=staff, params={"q": query}).json()
        assert matches["total"] == 1 and matches["items"][0]["id"] == first["id"]
    cleared = client.patch(profile, headers=member, json={"phone": None, "date_of_birth": None}).json()
    assert cleared["phone"] is None and cleared["date_of_birth"] is None
    assert cleared["member_code"] == first["member_code"]


def test_lock_unlock_role_and_password_changes_revoke_protected_actions(context):
    client, application = context
    member, admin = auth(client, MEMBER), auth(client, ADMIN)
    token = member["Authorization"].split()[1]
    keys = application.state.keys
    claims = jwt.decode(token, keys.public, algorithms=["RS256"], audience=JWT_AUDIENCE, issuer=JWT_ISSUER)
    assert claims.pop("token_version") == 1
    legacy_headers = bearer(jwt.encode(claims, keys.private, algorithm="RS256"))
    wrong_role = bearer(jwt.encode({**claims, "role": "STAFF"}, keys.private, algorithm="RS256"))
    assert client.get("/api/profile/me", headers=legacy_headers).status_code == 200
    assert client.get("/api/profile/me", headers=wrong_role).status_code == 401

    path = f"/api/members/{demo_id(MEMBER)}"
    assert client.patch(path, headers=admin, json={"is_active": False}).status_code == 200
    assert client.get("/api/profile/me", headers=member).status_code == 401
    assert client.get("/api/subscriptions/me", headers=legacy_headers).status_code == 401
    assert client.patch(path, headers=admin, json={"is_active": False}).status_code == 200
    assert client.patch(path, headers=admin, json={"is_active": True}).status_code == 200
    assert client.get("/api/profile/me", headers=member).status_code == 401
    new_headers = auth(client, MEMBER)
    assert client.get("/api/subscriptions/me", headers=new_headers).status_code == 200
    with application.state.sessions() as database:
        assert database.get(User, demo_id(MEMBER)).token_version == 3

    change = client.post("/api/auth/change-password", headers=new_headers, json={
        "old_password": DEMO_PASSWORD, "new_password": CHANGED_PASSWORD,
    })
    assert change.status_code == 204
    assert client.get("/api/profile/me/avatar", headers=new_headers).status_code == 401


def test_staff_management_is_admin_only_and_cannot_modify_admins(context):
    client, application = context
    admin, staff = auth(client, ADMIN), auth(client, STAFF)
    assert client.get("/api/staff", headers=staff).status_code == 403
    assert client.get("/api/staff", headers=admin).json()["total"] == 1
    for email in (ADMIN, MEMBER):
        assert client.patch(f"/api/staff/{demo_id(email)}", headers=admin, json={"is_active": False}).status_code == 404
    target = f"/api/staff/{demo_id(STAFF)}"
    assert client.patch(target, headers=admin, json={"role": "ADMIN"}).status_code == 422
    response = client.patch(target, headers=admin, json={"display_name": "Tên mới", "is_active": False})
    assert response.status_code == 200 and response.json()["role"] == "STAFF"
    assert client.get("/api/members", headers=staff).status_code == 401
    with application.state.sessions() as database:
        assert database.get(User, demo_id(STAFF)).token_version == 2
        assert database.get(User, demo_id(ADMIN)).is_active


def test_admin_member_stats_uses_distinct_active_memberships(context):
    client, application = context
    now = utc_now()
    with application.state.sessions.begin() as database:
        database.get(User, demo_id("member2@gymflow.test")).is_active = False
        plan = database.get(Plan, demo_id("plan-standard"))
        for start, end in ((now - timedelta(days=89), now + timedelta(days=1)),
                           (now + timedelta(days=1), now + timedelta(days=91)),
                           (now + timedelta(days=91), now + timedelta(days=181))):
            database.add(Subscription(
                member_id=demo_id(NEW_MEMBER), plan_id=plan.id, idempotency_key=uuid4(),
                plan_name_snapshot=plan.name, amount_vnd=plan.amount_vnd, duration_days=plan.duration_days,
                payment_status="PAID", starts_at=start, ends_at=end,
            ))
    path = "/api/members/stats"
    assert client.get(path, headers=auth(client, STAFF)).status_code == 403
    assert client.get(path, headers=auth(client, ADMIN)).json() == {
        "total_members": sum(role == "MEMBER" for _, _, role in DEMO_USERS),
        "active_members": 2, "scheduled_members": 1, "expiring_members": 1, "expiring_within_days": 7,
    }
