"""Hardening acceptance tests for Booking: stale sessions, admin closure, rooms, attendance correction, and audit."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import Base, session
from app.main import app
from app.models import Attendance, BookingAuditLog, GymClass
from test_booking import isolated_postgresql
from test_operations import Entitlement, LiveActorContract


@unittest.skipUnless(os.environ.get("BOOKING_TEST_DATABASE_URL"), "needs PostgreSQL test connection")
class BookingHardeningTests(LiveActorContract):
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
        self.class_starts = datetime.now(UTC).replace(microsecond=0) + timedelta(days=2)
        self.class_ends = self.class_starts + timedelta(hours=1)

    def create_trainer(self, name="Minh") -> str:
        res = self.client.post("/api/trainers", headers=self.admin, json={
            "full_name": name, "specialization": "Strength", "phone": "0912 345 678",
        })
        self.assertEqual(res.status_code, 201, res.text)
        self.assertEqual(res.json()["phone"], "+84912345678")
        return res.json()["id"]

    def create_room(self, name=None, capacity=10) -> str:
        res = self.client.post("/api/rooms", headers=self.admin, json={
            "name": name or f"Studio {uuid4().hex[:6]}", "capacity": capacity, "description": "Tầng 2",
        })
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()["id"]

    def give_entitlement(self, member_id=None) -> None:
        member_id = member_id or self.member_id
        self.membership.entitlements[member_id] = Entitlement(
            uuid4(), datetime.now(UTC) - timedelta(days=5), datetime.now(UTC) + timedelta(days=30), True,
        )

    def test_fix06_stale_session_detection_admin_closure_and_fail_closed_outage(self) -> None:
        self.give_entitlement()
        ten_hours_ago = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=10)
        with patch("app.attendance.now_utc", return_value=ten_hours_ago):
            opened = self.client.post("/api/attendance/check-in", headers=self.staff, json={"member_id": str(self.member_id)})
        self.assertEqual(opened.status_code, 201, opened.text)
        visit_id = opened.json()["id"]

        # Stale warning appears without auto-closing.
        stale = self.client.get("/api/attendance/open", params={"stale_only": "true"}, headers=self.staff).json()
        self.assertEqual(stale["total"], 1)
        self.assertTrue(stale["items"][0]["is_stale"])
        self.assertEqual(stale["items"][0]["status"], "OPEN")

        # Full Membership outage MUST fail closed (503) on check-out as documented.
        self.membership.status_offline = True
        outage = self.client.post(f"/api/attendance/{visit_id}/check-out", headers=self.staff)
        self.assertEqual(outage.status_code, 503, outage.text)
        self.membership.status_offline = False

        # Invalid actual checkout time before check-in rejected (422).
        bad_time = self.client.post(f"/api/attendance/{visit_id}/close", headers=self.staff, json={
            "reason": "Quên check-out", "actual_checked_out_at": (ten_hours_ago - timedelta(minutes=5)).isoformat(),
        })
        self.assertEqual(bad_time.status_code, 422)

        # Admin closure with UNKNOWN checkout time MUST NOT fabricate checked_out_at or duration_seconds!
        closed = self.client.post(f"/api/attendance/{visit_id}/close", headers=self.staff, json={
            "reason": "Hội viên quên check-out ca tối",
        })
        self.assertEqual(closed.status_code, 200, closed.text)
        body = closed.json()
        self.assertEqual(body["status"], "CLOSED")
        self.assertEqual(body["closure_kind"], "ADMIN_UNKNOWN_TIME")
        self.assertIsNone(body["checked_out_at"])
        self.assertIsNone(body["duration_seconds"])
        self.assertIsNotNone(body["closed_at"])
        self.assertEqual(body["closure_reason"], "Hội viên quên check-out ca tối")

        # Normal check-out on admin-closed session returns 409 without overwriting!
        self.assertEqual(self.client.post(f"/api/attendance/{visit_id}/check-out", headers=self.staff).status_code, 409)

        # Member can now check in again cleanly and close with known time!
        now = datetime.now(UTC).replace(microsecond=0)
        with patch("app.attendance.now_utc", return_value=now - timedelta(hours=2)):
            second = self.client.post("/api/attendance/check-in", headers=self.staff, json={"member_id": str(self.member_id)})
        self.assertEqual(second.status_code, 201)
        known = self.client.post(f"/api/attendance/{second.json()['id']}/close", headers=self.staff, json={
            "reason": "Xác nhận camera giờ ra", "actual_checked_out_at": (now - timedelta(hours=1)).isoformat(),
        })
        self.assertEqual(known.status_code, 200)
        self.assertEqual(known.json()["closure_kind"], "ADMIN_KNOWN_TIME")
        self.assertEqual(known.json()["duration_seconds"], 3600)

        # Audit log recorded both administrative closures.
        logs = self.client.get("/api/audit/booking", params={"action": "ATTENDANCE_ADMIN_CLOSED"}, headers=self.admin).json()
        self.assertEqual(logs["total"], 2)

    def test_fix06_race_normal_checkout_vs_admin_closure(self) -> None:
        self.give_entitlement()
        start = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
        with patch("app.attendance.now_utc", return_value=start):
            visit_id = self.client.post("/api/attendance/check-in", headers=self.staff, json={"member_id": str(self.member_id)}).json()["id"]

        barrier = Barrier(2)

        def normal_out():
            barrier.wait(timeout=5)
            return TestClient(app).post(f"/api/attendance/{visit_id}/check-out", headers=self.staff).status_code

        def admin_out():
            barrier.wait(timeout=5)
            return TestClient(app).post(f"/api/attendance/{visit_id}/close", headers=self.staff, json={"reason": "Đóng cuối ca"}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(normal_out)
            f2 = pool.submit(admin_out)
            statuses = sorted([f1.result(), f2.result()])
        self.assertEqual(statuses, [200, 409])

    def test_fix10_room_concurrency_capacity_inactive_adjacent_and_cancel(self) -> None:
        room = self.create_room("Studio A", capacity=6)
        t1, t2 = self.create_trainer("HLV 1"), self.create_trainer("HLV 2")

        # Duplicate room name rejected (409); Staff cannot create room (403).
        self.assertEqual(self.client.post("/api/rooms", headers=self.admin, json={"name": "studio a", "capacity": 5}).status_code, 409)
        self.assertEqual(self.client.post("/api/rooms", headers=self.staff, json={"name": "Studio B", "capacity": 5}).status_code, 403)

        # Exceeding room capacity rejected (409).
        over = self.client.post("/api/classes", headers=self.staff, json={
            "name": "HIIT", "trainer_id": t1, "room_id": room,
            "starts_at": self.class_starts.isoformat(), "ends_at": self.class_ends.isoformat(), "capacity": 7,
        })
        self.assertEqual(over.status_code, 409)
        self.assertEqual(over.json()["error"]["code"], "ROOM_CAPACITY_CONFLICT")

        # Two different trainers concurrently booking the SAME room for the SAME time -> [201, 409]!
        gate = Barrier(2)

        def schedule(trainer_id):
            gate.wait(timeout=5)
            return TestClient(app).post("/api/classes", headers=self.staff, json={
                "name": "Yoga", "trainer_id": trainer_id, "room_id": room,
                "starts_at": self.class_starts.isoformat(), "ends_at": self.class_ends.isoformat(), "capacity": 6,
            })

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(schedule, (t1, t2)))
        self.assertEqual(sorted(r.status_code for r in responses), [201, 409])
        created_class_id = next(r.json()["id"] for r in responses if r.status_code == 201)

        # Adjacent class [ends_at, ends_at + 1h) in same room succeeds!
        adjacent = self.client.post("/api/classes", headers=self.staff, json={
            "name": "Pilates", "trainer_id": t2, "room_id": room,
            "starts_at": self.class_ends.isoformat(), "ends_at": (self.class_ends + timedelta(hours=1)).isoformat(), "capacity": 5,
        })
        self.assertEqual(adjacent.status_code, 201, adjacent.text)

        # Shrinking room capacity below scheduled class (6) or deactivating room is blocked (409).
        self.assertEqual(self.client.patch(f"/api/rooms/{room}", headers=self.admin, json={"capacity": 5}).status_code, 409)
        self.assertEqual(self.client.patch(f"/api/rooms/{room}", headers=self.admin, json={"is_active": False}).status_code, 409)

        # Cancelling the first class frees the room slot!
        self.assertEqual(self.client.post(f"/api/classes/{created_class_id}/cancel", headers=self.staff, json={"reason": "Đổi phòng"}).status_code, 200)
        reused = self.client.post("/api/classes", headers=self.staff, json={
            "name": "Boxing", "trainer_id": t2, "room_id": room,
            "starts_at": self.class_starts.isoformat(), "ends_at": self.class_ends.isoformat(), "capacity": 5,
        })
        self.assertEqual(reused.status_code, 201, reused.text)

    def test_fix11_admin_attendance_correction_audit_and_guards(self) -> None:
        self.give_entitlement()
        other_member = uuid4()
        self.membership.accounts[other_member] = ("MEMBER", True, 1)
        self.give_entitlement(other_member)

        trainer = self.create_trainer("HLV Điểm danh")
        room = self.create_room("Studio C", capacity=5)
        cls = self.client.post("/api/classes", headers=self.staff, json={
            "name": "Core", "trainer_id": trainer, "room_id": room,
            "starts_at": self.class_starts.isoformat(), "ends_at": self.class_ends.isoformat(), "capacity": 5,
        }).json()
        route = f"/api/classes/{cls['id']}"
        b1 = self.client.post(f"{route}/book", headers=self.member).json()
        b2 = self.client.post(f"{route}/book", headers=self.authorization("MEMBER", other_member)).json()
        self.assertEqual(self.client.delete(f"{route}/book", headers=self.authorization("MEMBER", other_member)).status_code, 204)

        # Complete class -> b1 becomes NO_SHOW, b2 stays CANCELLED.
        with patch("app.class_attendance.now_utc", return_value=self.class_ends + timedelta(minutes=2)):
            self.assertEqual(self.client.post(f"{route}/complete", headers=self.staff).status_code, 200)

        corr_url = f"{route}/bookings/{b1['id']}/attendance/correction"
        # Staff & Member forbidden (403); Admin cannot resurrect CANCELLED booking (409).
        self.assertEqual(self.client.post(corr_url, headers=self.staff, json={"status": "ATTENDED", "reason": "Nhầm"}).status_code, 403)
        self.assertEqual(self.client.post(corr_url, headers=self.member, json={"status": "ATTENDED", "reason": "Nhầm"}).status_code, 403)
        self.assertEqual(self.client.post(
            f"{route}/bookings/{b2['id']}/attendance/correction", headers=self.admin, json={"status": "ATTENDED", "reason": "Thử khôi phục"},
        ).status_code, 409)

        # Admin corrects NO_SHOW -> ATTENDED and back -> ATTENDED -> NO_SHOW with audit; idempotent repeat does not duplicate audit.
        c1 = self.client.post(corr_url, headers=self.admin, json={"status": "ATTENDED", "reason": "Hội viên có mặt nhưng nhân viên quên tick"})
        self.assertEqual(c1.status_code, 200)
        self.assertEqual(c1.json()["status"], "ATTENDED")
        self.assertIsNotNone(c1.json()["attended_at"])
        c1_repeat = self.client.post(corr_url, headers=self.admin, json={"status": "ATTENDED", "reason": "Lặp lại"})
        self.assertEqual(c1_repeat.status_code, 200)

        c2 = self.client.post(corr_url, headers=self.admin, json={"status": "NO_SHOW", "reason": "Xác minh lại nhầm người"})
        self.assertEqual(c2.status_code, 200)
        self.assertEqual(c2.json()["status"], "NO_SHOW")
        self.assertIsNone(c2.json()["attended_at"])

        logs = self.client.get("/api/audit/booking", params={"action": "CLASS_ATTENDANCE_CORRECTED"}, headers=self.admin).json()
        self.assertEqual(logs["total"], 2)
        self.assertEqual(self.client.get("/api/audit/booking", headers=self.staff).status_code, 403)


if __name__ == "__main__":
    unittest.main()
