"""PostgreSQL tests for G3 Digital Pass QR and Gym/Class Kiosk scanning."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

import jwt
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import Base, session
from app.main import app
from app.models import Attendance, Booking, ConsumedQrJti, KioskDevice
from test_booking import isolated_postgresql
from test_operations import Entitlement, LiveActorContract


ORIGIN = {"Origin": "http://testserver"}


@unittest.skipUnless(os.environ.get("BOOKING_TEST_DATABASE_URL"), "needs PostgreSQL test connection")
class KioskAccessTests(LiveActorContract):
    def setUp(self) -> None:
        super().setUp()
        self.engine = isolated_postgresql(self)
        Base.metadata.create_all(self.engine)

        def test_session():
            with Session(self.engine, expire_on_commit=False) as db:
                yield db

        app.dependency_overrides[session] = test_session
        self.addCleanup(app.dependency_overrides.pop, session)
        self.admin_id = uuid4()
        self.membership.accounts[self.admin_id] = ("ADMIN", True, 1)
        self.admin = self.authorization("ADMIN", self.admin_id)
        self.give_entitlement(self.member_id)

    def give_entitlement(self, member_id: UUID, *, active: bool = True, classes: bool = True) -> None:
        now = datetime.now(UTC)
        self.membership.entitlements[member_id] = Entitlement(
            uuid4(),
            now - timedelta(days=5),
            now + timedelta(days=30) if active else now - timedelta(seconds=1),
            classes,
        )

    def mint_qr(
        self,
        member_id: UUID,
        *,
        purpose: str = "GYM_ACCESS",
        class_id: UUID | None = None,
        jti: str | None = None,
        exp_delta: timedelta = timedelta(seconds=30),
        aud: str = "gymflow-kiosk-qr",
    ) -> str:
        now = datetime.now(UTC)
        claims: dict[str, object] = {
            "iss": "gymflow-membership",
            "aud": aud,
            "sub": str(member_id),
            "jti": jti or str(uuid4()),
            "iat": now,
            "exp": now + exp_delta,
            "purpose": purpose,
        }
        if class_id is not None:
            claims["class_id"] = str(class_id)
        return jwt.encode(claims, self.key, algorithm="RS256")

    def activate_kiosk(
        self,
        name: str,
        scope: str,
        assigned_class_id: str | None = None,
        access_mode: str | None = None,
    ) -> tuple[str, str]:
        payload: dict[str, object] = {"name": name, "scope": scope, "assigned_class_id": assigned_class_id}
        if access_mode is not None:
            payload["access_mode"] = access_mode
        created = self.client.post(
            "/api/kiosk/devices",
            headers=self.admin,
            json=payload,
        )
        self.assertEqual(created.status_code, 201, created.text)
        device_id = created.json()["id"]
        code_res = self.client.post(f"/api/kiosk/devices/{device_id}/activation", headers=self.admin)
        self.assertEqual(code_res.status_code, 201, code_res.text)
        code = code_res.json()["activation_code"]

        act_res = self.client.post("/api/kiosk/activate", headers=ORIGIN, json={"activation_code": code})
        self.assertEqual(act_res.status_code, 200, act_res.text)
        cookie_val = act_res.cookies["gymflow_kiosk_device"]
        # Activation code is single-use.
        self.assertEqual(self.client.post("/api/kiosk/activate", headers=ORIGIN, json={"activation_code": code}).status_code, 401)
        return device_id, cookie_val

    def test_gym_kiosk_lifecycle_debounce_expired_checkout_idempotency_and_concurrent_jti(self) -> None:
        dev1_id, cookie1 = self.activate_kiosk("Cổng chính 1", "GYM")
        dev2_id, cookie2 = self.activate_kiosk("Cổng chính 2", "GYM")

        # QR with wrong audience / expired / wrong purpose rejected cleanly.
        bad_aud = self.mint_qr(self.member_id, aud="gymflow-api")
        expired_qr = self.mint_qr(self.member_id, exp_delta=timedelta(seconds=-5))
        wrong_purpose = self.mint_qr(self.member_id, purpose="GROUP_CLASS", class_id=uuid4())
        for tok, expected in ((bad_aud, 401), (expired_qr, 401), (wrong_purpose, 409)):
            res = self.client.post(
                "/api/kiosk/gym/scan",
                headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
                cookies={"gymflow_kiosk_device": cookie1},
                json={"qr_token": tok},
            )
            self.assertEqual(res.status_code, expected, res.text)

        # Two devices concurrently scanning the EXACT SAME QR -> exactly ONE check-in and ONE QR_ALREADY_USED!
        shared_qr = self.mint_qr(self.member_id)
        barrier = Barrier(2)

        def scan_on(cookie: str):
            barrier.wait(timeout=5)
            return self.client.post(
                "/api/kiosk/gym/scan",
                headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
                cookies={"gymflow_kiosk_device": cookie},
                json={"qr_token": shared_qr},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(scan_on, cookie1)
            f2 = pool.submit(scan_on, cookie2)
            r1, r2 = f1.result(), f2.result()

        self.assertCountEqual([r1.status_code, r2.status_code], [200, 409])
        ok_res = r1 if r1.status_code == 200 else r2
        self.assertEqual(ok_res.json()["outcome"], "CHECKED_IN")

        # Fresh QR scanned immediately (within 10s debounce) does NOT flip check-in to check-out!
        fresh_qr_fast = self.mint_qr(self.member_id)
        debounced = self.client.post(
            "/api/kiosk/gym/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": cookie1},
            json={"qr_token": fresh_qr_fast},
        )
        self.assertEqual(debounced.status_code, 409, debounced.text)
        self.assertEqual(debounced.json()["error"]["code"], "SCAN_DEBOUNCED")

        # Plan expires WHILE member is inside gym -> check-out after debounce window STILL SUCCEEDS!
        self.give_entitlement(self.member_id, active=False)
        checkout_key = str(uuid4())
        checkout_qr = self.mint_qr(self.member_id)
        later = datetime.now(UTC) + timedelta(seconds=15)
        with patch("app.kiosk.now_utc", return_value=later):
            out_res = self.client.post(
                "/api/kiosk/gym/scan",
                headers={**ORIGIN, "Idempotency-Key": checkout_key},
                cookies={"gymflow_kiosk_device": cookie1},
                json={"qr_token": checkout_qr},
            )
        self.assertEqual(out_res.status_code, 200, out_res.text)
        self.assertEqual(out_res.json()["outcome"], "CHECKED_OUT")

        # Idempotent retry with SAME key returns committed result EVEN AFTER QR has expired!
        way_later = datetime.now(UTC) + timedelta(minutes=5)
        with patch("app.kiosk.now_utc", return_value=way_later):
            replay = self.client.post(
                "/api/kiosk/gym/scan",
                headers={**ORIGIN, "Idempotency-Key": checkout_key},
                cookies={"gymflow_kiosk_device": cookie1},
                json={"qr_token": checkout_qr},
            )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json(), out_res.json())

        # Same idempotency key with DIFFERENT QR payload -> 409 IDEMPOTENCY_CONFLICT!
        conflict = self.client.post(
            "/api/kiosk/gym/scan",
            headers={**ORIGIN, "Idempotency-Key": checkout_key},
            cookies={"gymflow_kiosk_device": cookie1},
            json={"qr_token": self.mint_qr(self.member_id)},
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")

        # Revoking device immediately rejects subsequent scans!
        self.assertEqual(self.client.post(f"/api/kiosk/devices/{dev1_id}/revoke", headers=self.admin).status_code, 200)
        revoked_scan = self.client.post(
            "/api/kiosk/gym/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": cookie1},
            json={"qr_token": self.mint_qr(self.member_id)},
        )
        self.assertEqual(revoked_scan.status_code, 401)

    def test_class_kiosk_attendance_window_scope_and_no_auto_booking(self) -> None:
        trainer = self.client.post("/api/trainers", headers=self.admin, json={"full_name": "HLV Kiosk", "specialization": "HIIT"}).json()["id"]
        room = self.client.post("/api/rooms", headers=self.admin, json={"name": "Studio Kiosk", "capacity": 10}).json()["id"]
        starts = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=10)
        ends = starts + timedelta(hours=1)
        gym_class = self.client.post(
            "/api/classes",
            headers=self.staff,
            json={"name": "HIIT Kiosk", "trainer_id": trainer, "room_id": room, "starts_at": starts.isoformat(), "ends_at": ends.isoformat(), "capacity": 5},
        ).json()
        class_id = UUID(gym_class["id"])

        _, class_cookie = self.activate_kiosk("Studio Kiosk Tab", "CLASS", assigned_class_id=str(class_id))
        _, gym_cookie = self.activate_kiosk("Gym Only", "GYM")

        # GYM device cannot call /api/kiosk/class/scan (403).
        wrong_dev = self.client.post(
            "/api/kiosk/class/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": gym_cookie},
            json={"qr_token": self.mint_qr(self.member_id, purpose="GROUP_CLASS", class_id=class_id)},
        )
        self.assertEqual(wrong_dev.status_code, 403)

        # Member has NOT booked class yet -> 404 BOOKING_NOT_FOUND (never auto-creates seat!).
        unbooked = self.client.post(
            "/api/kiosk/class/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": class_cookie},
            json={"qr_token": self.mint_qr(self.member_id, purpose="GROUP_CLASS", class_id=class_id)},
        )
        self.assertEqual(unbooked.status_code, 404, unbooked.text)
        self.assertEqual(unbooked.json()["error"]["code"], "BOOKING_NOT_FOUND")

        # Member books class -> Class Kiosk scan inside [starts - 15m, ends) marks ATTENDED!
        self.assertEqual(self.client.post(f"/api/classes/{class_id}/book", headers=self.member).status_code, 201)
        attended = self.client.post(
            "/api/kiosk/class/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": class_cookie},
            json={"qr_token": self.mint_qr(self.member_id, purpose="GROUP_CLASS", class_id=class_id)},
        )
        self.assertEqual(attended.status_code, 200, attended.text)
        self.assertEqual(attended.json()["outcome"], "CLASS_ATTENDED")

        # Fresh QR scanned again for already-attended booking returns ALREADY_ATTENDED cleanly!
        again = self.client.post(
            "/api/kiosk/class/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": class_cookie},
            json={"qr_token": self.mint_qr(self.member_id, purpose="GROUP_CLASS", class_id=class_id)},
        )
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["outcome"], "ALREADY_ATTENDED")

        with Session(self.engine) as db:
            booking = db.scalar(select(Booking).where(Booking.class_id == class_id, Booking.member_id == self.member_id))
            self.assertEqual(booking.status, "ATTENDED")
            self.assertEqual(booking.attendance_source, "KIOSK")
            self.assertIsNotNone(booking.attendance_device_id)
            self.assertIsNone(booking.marked_by)

    def test_member_scan_status_reports_checkin_checkout_class_and_isolates_members(self) -> None:
        _, gym_cookie = self.activate_kiosk("Cổng chính", "GYM")
        other_member_id = uuid4()
        self.membership.accounts[other_member_id] = ("MEMBER", True, 1)
        other_member = self.authorization("MEMBER", other_member_id)

        # Before scanning: PENDING and no open visit.
        in_jti = str(uuid4())
        pending = self.client.get(f"/api/attendance/me/scan-status?jti={in_jti}", headers=self.member)
        self.assertEqual(pending.status_code, 200, pending.text)
        self.assertEqual(pending.json()["qr_status"], "PENDING")
        self.assertIsNone(pending.json()["open_gym_visit"])

        # Kiosk checks member in -> member immediately sees CONSUMED + CHECKED_IN + open_gym_visit.
        scan_in = self.client.post(
            "/api/kiosk/gym/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": gym_cookie},
            json={"qr_token": self.mint_qr(self.member_id, jti=in_jti)},
        )
        self.assertEqual(scan_in.status_code, 200, scan_in.text)

        after_in = self.client.get(f"/api/attendance/me/scan-status?jti={in_jti}", headers=self.member)
        self.assertEqual(after_in.status_code, 200, after_in.text)
        body_in = after_in.json()
        self.assertEqual(body_in["qr_status"], "CONSUMED")
        self.assertEqual(body_in["outcome"], "CHECKED_IN")
        self.assertEqual(body_in["device_name"], "Cổng chính")
        self.assertIsNotNone(body_in["open_gym_visit"])

        # Another member CANNOT inspect this member's JTI.
        isolated = self.client.get(f"/api/attendance/me/scan-status?jti={in_jti}", headers=other_member)
        self.assertEqual(isolated.status_code, 200)
        self.assertEqual(isolated.json()["qr_status"], "PENDING")
        self.assertIsNone(isolated.json()["open_gym_visit"])

        # Debounced scan consumes JTI without creating check-out -> reported as REJECTED, not CHECKED_OUT!
        debounce_jti = str(uuid4())
        debounced = self.client.post(
            "/api/kiosk/gym/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": gym_cookie},
            json={"qr_token": self.mint_qr(self.member_id, jti=debounce_jti)},
        )
        self.assertEqual(debounced.status_code, 409)
        after_debounce = self.client.get(f"/api/attendance/me/scan-status?jti={debounce_jti}", headers=self.member)
        self.assertEqual(after_debounce.json()["qr_status"], "CONSUMED")
        self.assertEqual(after_debounce.json()["outcome"], "REJECTED")

        # After debounce window, check-out -> CONSUMED + CHECKED_OUT + open_gym_visit is None.
        out_jti = str(uuid4())
        later = datetime.now(UTC) + timedelta(seconds=15)
        with patch("app.kiosk.now_utc", return_value=later):
            scan_out = self.client.post(
                "/api/kiosk/gym/scan",
                headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
                cookies={"gymflow_kiosk_device": gym_cookie},
                json={"qr_token": self.mint_qr(self.member_id, jti=out_jti)},
            )
        self.assertEqual(scan_out.status_code, 200, scan_out.text)
        after_out = self.client.get(f"/api/attendance/me/scan-status?jti={out_jti}", headers=self.member)
        body_out = after_out.json()
        self.assertEqual(body_out["qr_status"], "CONSUMED")
        self.assertEqual(body_out["outcome"], "CHECKED_OUT")
        self.assertIsNone(body_out["open_gym_visit"])

        # Class attendance scan -> CONSUMED + CLASS_ATTENDED + class_name.
        trainer = self.client.post("/api/trainers", headers=self.admin, json={"full_name": "HLV Scan", "specialization": "Yoga"}).json()["id"]
        room = self.client.post("/api/rooms", headers=self.admin, json={"name": "Studio S", "capacity": 10}).json()["id"]
        starts = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=10)
        ends = starts + timedelta(hours=1)
        gym_class = self.client.post(
            "/api/classes",
            headers=self.staff,
            json={"name": "Yoga Chiều", "trainer_id": trainer, "room_id": room, "starts_at": starts.isoformat(), "ends_at": ends.isoformat(), "capacity": 5},
        ).json()
        class_id = UUID(gym_class["id"])
        _, class_cookie = self.activate_kiosk("Kiosk Yoga", "CLASS", assigned_class_id=str(class_id))
        self.assertEqual(self.client.post(f"/api/classes/{class_id}/book", headers=self.member).status_code, 201)

        cls_jti = str(uuid4())
        cls_scan = self.client.post(
            "/api/kiosk/class/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": class_cookie},
            json={"qr_token": self.mint_qr(self.member_id, purpose="GROUP_CLASS", class_id=class_id, jti=cls_jti)},
        )
        self.assertEqual(cls_scan.status_code, 200, cls_scan.text)
        after_cls = self.client.get(f"/api/attendance/me/scan-status?jti={cls_jti}", headers=self.member)
        body_cls = after_cls.json()
        self.assertEqual(body_cls["qr_status"], "CONSUMED")
        self.assertEqual(body_cls["outcome"], "CLASS_ATTENDED")
        self.assertEqual(body_cls["class_name"], "Yoga Chiều")
        self.assertEqual(body_cls["device_name"], "Kiosk Yoga")

    def test_kiosk_entry_exit_modes_prevent_wrong_direction_and_safe_egress(self) -> None:
        """KSK-01 & KSK-03: ENTRY never checks out, EXIT never checks in, expired plan exits, Membership outage guides Staff fallback."""
        # CLASS scope must reject access_mode (422).
        bad_cls = self.client.post(
            "/api/kiosk/devices",
            headers=self.admin,
            json={"name": "Bad Class", "scope": "CLASS", "access_mode": "ENTRY"},
        )
        self.assertEqual(bad_cls.status_code, 422)

        entry_id, entry_cookie = self.activate_kiosk("Cổng VÀO 1", "GYM", access_mode="ENTRY")
        exit_id, exit_cookie = self.activate_kiosk("Cổng RA 1", "GYM", access_mode="EXIT")
        me_entry = self.client.get("/api/kiosk/me", cookies={"gymflow_kiosk_device": entry_cookie}).json()
        me_exit = self.client.get("/api/kiosk/me", cookies={"gymflow_kiosk_device": exit_cookie}).json()
        self.assertEqual((me_entry["access_mode"], me_exit["access_mode"]), ("ENTRY", "EXIT"))

        # 1) EXIT without an open session MUST return 409 NO_OPEN_SESSION and NEVER create a check-in!
        exit_empty = self.client.post(
            "/api/kiosk/gym/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": exit_cookie},
            json={"qr_token": self.mint_qr(self.member_id)},
        )
        self.assertEqual(exit_empty.status_code, 409, exit_empty.text)
        self.assertEqual(exit_empty.json()["error"]["code"], "NO_OPEN_SESSION")

        # 2) ENTRY checks in cleanly.
        enter1 = self.client.post(
            "/api/kiosk/gym/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": entry_cookie},
            json={"qr_token": self.mint_qr(self.member_id)},
        )
        self.assertEqual(enter1.status_code, 200, enter1.text)
        self.assertEqual(enter1.json()["outcome"], "CHECKED_IN")

        # 3) Repeated ENTRY scan with fresh QR even AFTER 15s MUST return 409 ALREADY_CHECKED_IN (NEVER flips to checkout!).
        later = datetime.now(UTC) + timedelta(seconds=15)
        with patch("app.kiosk.now_utc", return_value=later):
            enter2 = self.client.post(
                "/api/kiosk/gym/scan",
                headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
                cookies={"gymflow_kiosk_device": entry_cookie},
                json={"qr_token": self.mint_qr(self.member_id)},
            )
        self.assertEqual(enter2.status_code, 409, enter2.text)
        self.assertEqual(enter2.json()["error"]["code"], "ALREADY_CHECKED_IN")

        # 4) Plan expires during workout -> EXIT STILL succeeds cleanly!
        self.give_entitlement(self.member_id, active=False)
        with patch("app.kiosk.now_utc", return_value=later + timedelta(seconds=5)):
            exit_ok = self.client.post(
                "/api/kiosk/gym/scan",
                headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
                cookies={"gymflow_kiosk_device": exit_cookie},
                json={"qr_token": self.mint_qr(self.member_id)},
            )
        self.assertEqual(exit_ok.status_code, 200, exit_ok.text)
        self.assertEqual(exit_ok.json()["outcome"], "CHECKED_OUT")

        # 5) Repeated EXIT returns 409 NO_OPEN_SESSION and leaves 0 open sessions!
        with patch("app.kiosk.now_utc", return_value=later + timedelta(seconds=20)):
            exit_again = self.client.post(
                "/api/kiosk/gym/scan",
                headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
                cookies={"gymflow_kiosk_device": exit_cookie},
                json={"qr_token": self.mint_qr(self.member_id)},
            )
        self.assertEqual(exit_again.status_code, 409, exit_again.text)
        self.assertEqual(exit_again.json()["error"]["code"], "NO_OPEN_SESSION")

        # 6) KSK-03: Staff fallback check-in & check-out with reason, and safe physical egress message on Membership outage.
        self.give_entitlement(self.member_id, active=True)
        staff_in = self.client.post(
            "/api/attendance/check-in",
            headers=self.staff,
            json={"member_id": str(self.member_id), "reason": "Điện thoại hội viên hết pin"},
        )
        self.assertEqual(staff_in.status_code, 201, staff_in.text)
        visit_id = staff_in.json()["id"]

        self.membership.status_offline = True
        offline_exit = self.client.post(
            "/api/kiosk/gym/scan",
            headers={**ORIGIN, "Idempotency-Key": str(uuid4())},
            cookies={"gymflow_kiosk_device": exit_cookie},
            json={"qr_token": self.mint_qr(self.member_id)},
        )
        self.assertEqual(offline_exit.status_code, 503)
        self.assertIn("Lối thoát vật lý", offline_exit.json()["error"]["message"])
        self.membership.status_offline = False

        staff_out = self.client.post(
            f"/api/attendance/{visit_id}/check-out",
            headers=self.staff,
            json={"reason": "Hỗ trợ check-out thủ công tại quầy"},
        )
        self.assertEqual(staff_out.status_code, 200, staff_out.text)
        self.assertEqual(staff_out.json()["status"], "CLOSED")
