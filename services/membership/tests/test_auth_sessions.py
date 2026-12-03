from dataclasses import replace
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
import jwt
import pytest
from sqlalchemy import select

from app.auth import JWT_AUDIENCE, JWT_ISSUER, PASS_QR_AUDIENCE
from app.auth_email import OutboundEmail
from app.auth_sessions import REFRESH_COOKIE_NAME
from app.google_auth import VerifiedGoogleClaims
from app.models import AuthActionToken, AuthRefreshToken, AuthSession, GoogleAuthChallenge, User, utc_now
from app.seed import demo_id
from test_membership import ADMIN, DEMO_PASSWORD, MEMBER, STAFF, auth, context, error_code, jwt_files


ORIGIN_HEADERS = {"Origin": "http://testserver"}


class CaptureEmailSender:
    def __init__(self) -> None:
        self.sent: list[OutboundEmail] = []

    def send(self, email: OutboundEmail) -> bool:
        self.sent.append(email)
        return True

    def latest_token(self, purpose: str) -> str:
        matching = [item for item in self.sent if item.purpose == purpose]
        assert matching, f"Expected outbound email for {purpose}"
        query = parse_qs(urlsplit(matching[-1].action_url).query)
        return query["token"][0]


class FakeGoogleVerifier:
    def __init__(self) -> None:
        self.key = generate_private_key(public_exponent=65537, key_size=2048)

    def mint(self, claims: dict) -> str:
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "test-google-kid"})

    def verify(self, credential: str, client_id: str) -> VerifiedGoogleClaims:
        try:
            decoded = jwt.decode(
                credential,
                self.key.public_key(),
                algorithms=["RS256"],
                audience=client_id,
                options={"require": ["iss", "aud", "sub", "exp", "iat", "email", "nonce"], "strict_aud": True},
            )
            if decoded["iss"] not in ("https://accounts.google.com", "accounts.google.com"):
                raise ValueError("bad issuer")
            return VerifiedGoogleClaims(
                subject=str(decoded["sub"]),
                email=str(decoded["email"]).lower(),
                email_verified=bool(decoded.get("email_verified")),
                display_name=str(decoded.get("name", "Google Member")),
                hosted_domain=decoded.get("hd"),
                nonce=str(decoded["nonce"]),
            )
        except Exception as exc:
            from app.errors import ApiError

            raise ApiError(401, "INVALID_GOOGLE_TOKEN", "Invalid Google token") from exc


def test_register_verify_resend_and_password_reset_lifecycle(context):
    client, app = context
    mailer = CaptureEmailSender()
    app.state.email_sender = mailer

    email = "newbie.g1@example.org"
    reg = client.post("/api/auth/register", json={
        "email": email, "password": DEMO_PASSWORD, "display_name": "Hội viên G1",
    })
    assert reg.status_code == 201
    assert reg.json()["email_verified"] is False
    assert reg.json()["email_verification_required"] is True
    token1 = mailer.latest_token("EMAIL_VERIFY")

    # Wrong password still returns 401 (no account verification leakage before password check).
    assert client.post("/api/auth/login", json={"email": email, "password": "wrong"}).status_code == 401
    # Correct password blocked until email verified.
    unverified = client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert unverified.status_code == 403 and error_code(unverified) == "EMAIL_NOT_VERIFIED"

    # Anti-enumeration resend: both existing and unknown emails return 202.
    assert client.post("/api/auth/email/resend", json={"email": "unknown@example.org"}).status_code == 202
    assert client.post("/api/auth/email/resend", json={"email": email}).status_code == 202
    token2 = mailer.latest_token("EMAIL_VERIFY")
    assert token2 != token1

    # Old token invalidated on resend; only latest works, and only once.
    assert client.post("/api/auth/email/verify", json={"token": token1}).status_code == 400
    assert client.post("/api/auth/email/verify", json={"token": token2}).status_code == 204
    assert client.post("/api/auth/email/verify", json={"token": token2}).status_code == 400

    # Verified account now signs in with 15-min access JWT + HttpOnly refresh cookie.
    login_res = client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert login_res.status_code == 200
    body = login_res.json()
    assert body["expires_in"] == 900 and body["session_id"]
    assert body["user"]["email_verified"] is True
    assert REFRESH_COOKIE_NAME in login_res.cookies
    old_access = body["access_token"]

    # Forgot password (anti-enumeration 202) -> reset revokes all sessions & increments token_version.
    assert client.post("/api/auth/password/forgot", json={"email": "nobody@example.org"}).status_code == 202
    assert client.post("/api/auth/password/forgot", json={"email": email}).status_code == 202
    reset_token = mailer.latest_token("PASSWORD_RESET")

    new_pw = "NewStrongPass#2026!"
    assert client.post("/api/auth/password/reset", json={"token": reset_token, "new_password": new_pw}).status_code == 204
    # Single-use reset token cannot be reused.
    assert client.post("/api/auth/password/reset", json={"token": reset_token, "new_password": "AnotherPass#2026!"}).status_code == 400
    # Old access token and refresh cookie are both invalidated immediately!
    assert client.get("/api/profile/me", headers={"Authorization": f"Bearer {old_access}"}).status_code == 401
    assert client.post("/api/auth/refresh", headers=ORIGIN_HEADERS).status_code == 401
    assert client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD}).status_code == 401
    assert client.post("/api/auth/login", json={"email": email, "password": new_pw}).status_code == 200


def test_action_token_expiry_and_rate_limit(context):
    client, app = context
    mailer = CaptureEmailSender()
    app.state.email_sender = mailer
    app.state.settings = replace(app.state.settings, login_rate_limit_max_attempts=2, login_rate_limit_cooldown_seconds=60)

    assert client.post("/api/auth/password/forgot", json={"email": MEMBER}).status_code == 202
    token = mailer.latest_token("PASSWORD_RESET")
    with app.state.sessions.begin() as db:
        row = db.scalar(select(AuthActionToken))
        row.expires_at = utc_now() - timedelta(seconds=1)
    assert client.post("/api/auth/password/reset", json={"token": token, "new_password": "ExpiredPass#2026!"}).status_code == 400

    # Second call hits limit -> third call returns 429 RATE_LIMITED.
    assert client.post("/api/auth/password/forgot", json={"email": MEMBER}).status_code == 202
    blocked = client.post("/api/auth/password/forgot", json={"email": MEMBER})
    assert blocked.status_code == 429 and error_code(blocked) == "RATE_LIMITED"


def test_refresh_rotation_reuse_detection_csrf_sessions_and_internal_status(context):
    client, app = context
    # Login creates session 1 + refresh cookie R1.
    r1_res = client.post("/api/auth/login", json={"email": MEMBER, "password": DEMO_PASSWORD})
    assert r1_res.status_code == 200
    s1_id = r1_res.json()["session_id"]
    a1 = r1_res.json()["access_token"]
    r1_cookie = r1_res.cookies[REFRESH_COOKIE_NAME]

    # CSRF protection: wrong Origin or missing Origin rejected on cookie-based refresh.
    assert client.post("/api/auth/refresh", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/auth/refresh").status_code == 403
    assert client.post("/api/auth/refresh", headers={"Origin": "http://testserver", "Sec-Fetch-Site": "cross-site"}).status_code == 403

    # Valid refresh rotates R1 -> R2.
    r2_res = client.post("/api/auth/refresh", headers=ORIGIN_HEADERS)
    assert r2_res.status_code == 200
    r2_cookie = r2_res.cookies[REFRESH_COOKIE_NAME]
    a2 = r2_res.json()["access_token"]
    assert r2_cookie != r1_cookie and r2_res.json()["session_id"] == s1_id

    # Internal status endpoint checks sid!
    svc_headers = {"X-Service-Token": app.state.settings.payment_membership_token}
    status_ok = client.get(f"/internal/accounts/{demo_id(MEMBER)}/status", params={"sid": s1_id}, headers=svc_headers)
    assert status_ok.status_code == 200 and status_ok.json()["session_active"] is True

    # Replaying R1 triggers reuse detection -> revokes ENTIRE family & invalidates A2 and R2!
    client.cookies.set(REFRESH_COOKIE_NAME, r1_cookie)
    replay = client.post("/api/auth/refresh", headers=ORIGIN_HEADERS)
    assert replay.status_code == 401
    # A2 is now dead across Membership and internal status endpoint!
    assert client.get("/api/profile/me", headers={"Authorization": f"Bearer {a2}"}).status_code == 401
    status_dead = client.get(f"/internal/accounts/{demo_id(MEMBER)}/status", params={"sid": s1_id}, headers=svc_headers)
    assert status_dead.status_code == 200 and status_dead.json()["session_active"] is False
    # R2 is also dead!
    client.cookies.set(REFRESH_COOKIE_NAME, r2_cookie)
    assert client.post("/api/auth/refresh", headers=ORIGIN_HEADERS).status_code == 401

    # Multi-session listing & targeted revocation.
    dev_a = client.post("/api/auth/login", json={"email": MEMBER, "password": DEMO_PASSWORD}, headers={"User-Agent": "DeviceA"})
    dev_b = client.post("/api/auth/login", json={"email": MEMBER, "password": DEMO_PASSWORD}, headers={"User-Agent": "DeviceB"})
    sid_a, tok_a = dev_a.json()["session_id"], dev_a.json()["access_token"]
    sid_b, tok_b = dev_b.json()["session_id"], dev_b.json()["access_token"]

    sessions = client.get("/api/auth/sessions", headers={"Authorization": f"Bearer {tok_b}"}).json()
    assert len(sessions) == 2
    assert any(s["id"] == sid_b and s["is_current"] for s in sessions)
    # Member cannot revoke another user's session (404).
    other_headers = auth(client, STAFF)
    assert client.delete(f"/api/auth/sessions/{sid_a}", headers=other_headers).status_code == 404
    # Revoke DeviceA from DeviceB -> DeviceA invalidated, DeviceB still valid!
    assert client.delete(f"/api/auth/sessions/{sid_a}", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 204
    assert client.get("/api/profile/me", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 401
    assert client.get("/api/profile/me", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 200

    # Logout-all revokes DeviceB too.
    assert client.post("/api/auth/logout-all", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 204
    assert client.get("/api/profile/me", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 401

    # QR-audience JWT must NEVER be accepted as a normal API access token!
    now = utc_now()
    qr_token = jwt.encode(
        {
            "iss": JWT_ISSUER, "aud": PASS_QR_AUDIENCE, "sub": str(demo_id(MEMBER)),
            "role": "MEMBER", "jti": str(uuid4()), "purpose": "GYM_ACCESS",
            "iat": now, "exp": now + timedelta(seconds=30),
        },
        app.state.keys.private,
        algorithm="RS256",
    )
    assert client.get("/api/profile/me", headers={"Authorization": f"Bearer {qr_token}"}).status_code == 401


def test_google_gis_authoritative_third_party_conflict_and_explicit_link(context):
    client, app = context
    mailer = CaptureEmailSender()
    verifier = FakeGoogleVerifier()
    app.state.email_sender = mailer
    app.state.google_verifier = verifier
    app.state.settings = replace(app.state.settings, google_client_id="gymflow-test-google-client.apps.googleusercontent.com")
    cid = app.state.settings.google_client_id
    now = utc_now()

    def get_nonce():
        res = client.post("/api/auth/google/challenge", headers=ORIGIN_HEADERS)
        assert res.status_code == 200
        return res.json()["nonce"]

    # 1. Authoritative @gmail.com creates verified Google-only MEMBER (password_hash=None).
    n1 = get_nonce()
    tok1 = verifier.mint({
        "iss": "https://accounts.google.com", "aud": cid, "sub": "google-sub-gmail-1",
        "email": "athlete.g1@gmail.com", "email_verified": True, "name": "Minh Google",
        "nonce": n1, "iat": now, "exp": now + timedelta(minutes=5),
    })
    res1 = client.post("/api/auth/google", json={"credential": tok1}, headers=ORIGIN_HEADERS)
    assert res1.status_code == 200
    assert res1.json()["user"]["role"] == "MEMBER"
    assert res1.json()["user"]["email_verified"] is True
    assert res1.json()["user"]["has_password"] is False
    # Reusing the same nonce/token is rejected!
    assert client.post("/api/auth/google", json={"credential": tok1}, headers=ORIGIN_HEADERS).status_code == 401
    # Google-only account cannot log in with empty or random password!
    assert client.post("/api/auth/login", json={"email": "athlete.g1@gmail.com", "password": "anything"}).status_code == 401

    # 2. Wrong audience or expired token rejected!
    n2 = get_nonce()
    bad_aud = verifier.mint({
        "iss": "https://accounts.google.com", "aud": "wrong-client-id", "sub": "google-sub-bad",
        "email": "bad@gmail.com", "email_verified": True, "nonce": n2, "iat": now, "exp": now + timedelta(minutes=5),
    })
    assert client.post("/api/auth/google", json={"credential": bad_aud}, headers=ORIGIN_HEADERS).status_code == 401

    # 3. Third-party email without Workspace hd requires GymFlow email verification (202, no session)!
    n3 = get_nonce()
    third_party = verifier.mint({
        "iss": "https://accounts.google.com", "aud": cid, "sub": "google-sub-yahoo-1",
        "email": "user@yahoo.example", "email_verified": True, "name": "Third Party",
        "nonce": n3, "iat": now, "exp": now + timedelta(minutes=5),
    })
    res3 = client.post("/api/auth/google", json={"credential": third_party}, headers=ORIGIN_HEADERS)
    assert res3.status_code == 202 and res3.json()["status"] == "EMAIL_VERIFICATION_REQUIRED"
    assert "access_token" not in res3.json()
    # Second sign-in before verifying returns 403 EMAIL_NOT_VERIFIED.
    n3b = get_nonce()
    third_party_b = verifier.mint({
        "iss": "https://accounts.google.com", "aud": cid, "sub": "google-sub-yahoo-1",
        "email": "user@yahoo.example", "email_verified": True, "name": "Third Party",
        "nonce": n3b, "iat": now, "exp": now + timedelta(minutes=5),
    })
    assert client.post("/api/auth/google", json={"credential": third_party_b}, headers=ORIGIN_HEADERS).status_code == 403
    # Verify via GymFlow email -> now Google sign-in succeeds!
    verify_tok = mailer.latest_token("EMAIL_VERIFY")
    assert client.post("/api/auth/email/verify", json={"token": verify_tok}).status_code == 204
    n3c = get_nonce()
    third_party_c = verifier.mint({
        "iss": "https://accounts.google.com", "aud": cid, "sub": "google-sub-yahoo-1",
        "email": "user@yahoo.example", "email_verified": True, "name": "Third Party",
        "nonce": n3c, "iat": now, "exp": now + timedelta(minutes=5),
    })
    assert client.post("/api/auth/google", json={"credential": third_party_c}, headers=ORIGIN_HEADERS).status_code == 200

    # 4. Collision with existing ADMIN/STAFF/MEMBER account NEVER auto-links!
    for existing_email in (ADMIN, STAFF, MEMBER):
        n_col = get_nonce()
        col_tok = verifier.mint({
            "iss": "https://accounts.google.com", "aud": cid, "sub": f"sub-{existing_email}",
            "email": existing_email, "email_verified": True, "hd": "gymflow.test",
            "nonce": n_col, "iat": now, "exp": now + timedelta(minutes=5),
        })
        col_res = client.post("/api/auth/google", json={"credential": col_tok}, headers=ORIGIN_HEADERS)
        assert col_res.status_code == 409 and error_code(col_res) == "GOOGLE_ACCOUNT_LINK_REQUIRED"

    # 5. Deliberate linking after signing in & proving password works!
    member_headers = auth(client, MEMBER)
    n_link = get_nonce()
    link_tok = verifier.mint({
        "iss": "https://accounts.google.com", "aud": cid, "sub": "sub-member1-linked",
        "email": MEMBER, "email_verified": True, "hd": "gymflow.test",
        "nonce": n_link, "iat": now, "exp": now + timedelta(minutes=5),
    })
    # Wrong password rejected.
    bad_pw = client.post(
        "/api/auth/google/link",
        json={"credential": link_tok, "password": "wrong"},
        headers={**member_headers, **ORIGIN_HEADERS},
    )
    assert bad_pw.status_code == 401
    # Correct password links cleanly.
    linked = client.post(
        "/api/auth/google/link",
        json={"credential": link_tok, "password": DEMO_PASSWORD},
        headers={**member_headers, **ORIGIN_HEADERS},
    )
    assert linked.status_code == 200 and "google" in linked.json()["linked_providers"]
    # Now signing in with that linked Google account logs into MEMBER!
    n_post = get_nonce()
    post_tok = verifier.mint({
        "iss": "https://accounts.google.com", "aud": cid, "sub": "sub-member1-linked",
        "email": MEMBER, "email_verified": True, "hd": "gymflow.test",
        "nonce": n_post, "iat": now, "exp": now + timedelta(minutes=5),
    })
    signed = client.post("/api/auth/google", json={"credential": post_tok}, headers=ORIGIN_HEADERS)
    assert signed.status_code == 200 and signed.json()["user"]["email"] == MEMBER


def test_digital_membership_pass_and_dynamic_qr(context):
    client, app = context
    member_hdr = auth(client, MEMBER)
    expired_hdr = auth(client, "expired@gymflow.test")
    staff_hdr = auth(client, STAFF)

    # Pass is Member-only; Cache-Control: no-store enforced.
    assert client.get("/api/profile/me/pass", headers=staff_hdr).status_code == 403
    pass_res = client.get("/api/profile/me/pass", headers=member_hdr)
    assert pass_res.status_code == 200
    assert pass_res.headers.get("cache-control") == "no-store"
    assert pass_res.json()["plan_status"] == "ACTIVE"
    assert pass_res.json()["allows_gym"] is True

    # Mint GYM_ACCESS Dynamic QR -> aud=gymflow-kiosk-qr, 30s TTL, zero PII, SVG returned!
    qr_res = client.post("/api/profile/me/pass/qr", headers=member_hdr, json={"purpose": "GYM_ACCESS"})
    assert qr_res.status_code == 200
    assert qr_res.headers.get("cache-control") == "no-store"
    qr_body = qr_res.json()
    assert "<svg" in qr_body["qr_svg"]
    claims = jwt.decode(
        qr_body["qr_token"], app.state.keys.public, algorithms=["RS256"],
        audience=PASS_QR_AUDIENCE, issuer=JWT_ISSUER,
    )
    assert claims["sub"] == str(demo_id(MEMBER))
    assert claims["purpose"] == "GYM_ACCESS"
    assert claims["exp"] - claims["iat"] == 30
    assert not ({"email", "phone", "avatar_url", "member_code", "role"} & set(claims))

    # QR token MUST NOT work as a normal API bearer token!
    assert client.get("/api/profile/me", headers={"Authorization": f"Bearer {qr_body['qr_token']}"}).status_code == 401

    # Expired member can still open pass & mint QR (to check out of an open gym session!).
    exp_pass = client.get("/api/profile/me/pass", headers=expired_hdr)
    assert exp_pass.status_code == 200 and exp_pass.json()["plan_status"] == "EXPIRED"
    assert client.post("/api/profile/me/pass/qr", headers=expired_hdr, json={"purpose": "GYM_ACCESS"}).status_code == 200

    # GROUP_CLASS requires class_id!
    assert client.post("/api/profile/me/pass/qr", headers=member_hdr, json={"purpose": "GROUP_CLASS"}).status_code == 422
    cid = str(uuid4())
    cls_qr = client.post("/api/profile/me/pass/qr", headers=member_hdr, json={"purpose": "GROUP_CLASS", "class_id": cid})
    assert cls_qr.status_code == 200 and cls_qr.json()["class_id"] == cid
