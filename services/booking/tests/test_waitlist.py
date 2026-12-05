"""PostgreSQL acceptance tests for G4 Smart Booking: FIFO waitlist, timed holds, worker, late cancel, no-show, strikes."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.database import Base, session
from app.main import app
from app.models import Booking, BookingAuditLog, BookingHold, BookingOutboxEvent, BookingRestriction, BookingStrike, ClassWaitlistEntry, GymClass
from app.waitlist_worker import run_once as waitlist_worker_run_once, run_sweep as booking_worker_run_sweep
from test_booking import isolated_postgresql
from test_operations import Entitlement, LiveActorContract


@unittest.skipUnless(os.environ.get("BOOKING_TEST_DATABASE_URL"), "needs PostgreSQL test connection")
class SmartBookingWaitlistStrikeTests(LiveActorContract):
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
        self.trainer_id = self.create_trainer()
        self.room_id = self.create_room()

    def make_member(
        self,
        *,
        active: bool = True,
        allows_classes: bool = True,
        until: datetime | None = None,
        booking_advance_days: int | None = None,
        max_future_bookings: int | None = None,
        allows_waitlist: bool = True,
        plan_name: str = "Standard",
    ) -> tuple[UUID, dict[str, str]]:
        uid = uuid4()
        self.membership.accounts[uid] = ("MEMBER", active, 1)
        now = datetime.now(UTC)
        self.membership.entitlements[uid] = Entitlement(
            uuid4(),
            now - timedelta(days=5),
            until or (now + timedelta(days=30)),
            allows_classes,
            booking_advance_days=booking_advance_days,
            max_future_bookings=max_future_bookings,
            allows_waitlist=allows_waitlist,
            plan_name=plan_name,
        )
        return uid, self.authorization("MEMBER", uid)

    def create_trainer(self) -> str:
        res = self.client.post("/api/trainers", headers=self.admin, json={
            "full_name": "HLV Smart", "specialization": "HIIT", "phone": "0901234567",
        })
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()["id"]

    def create_room(self, capacity: int = 10) -> str:
        res = self.client.post("/api/rooms", headers=self.admin, json={
            "name": f"Studio {uuid4().hex[:6]}", "capacity": capacity,
        })
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()["id"]

    def create_class(
        self,
        *,
        starts_in: timedelta = timedelta(hours=6),
        duration: timedelta = timedelta(hours=1),
        capacity: int = 1,
        name: str = "HIIT",
        trainer_id: str | None = None,
        room_id: str | None = None,
    ) -> dict:
        start = datetime.now(UTC).replace(microsecond=0) + starts_in
        end = start + duration
        res = self.client.post("/api/classes", headers=self.staff, json={
            "name": name,
            "trainer_id": trainer_id or self.trainer_id,
            "room_id": room_id or self.room_id,
            "starts_at": start.isoformat(),
            "ends_at": end.isoformat(),
            "capacity": capacity,
        })
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()

    def test_fifo_waitlist_hold_expiry_worker_outage_priority_and_accept_idempotency(self) -> None:
        m1_id, m1 = self.make_member()
        m2_id, m2 = self.make_member()
        m3_id, m3 = self.make_member()
        m4_id, m4 = self.make_member()
        cls = self.create_class(starts_in=timedelta(hours=5), capacity=1)
        cid = cls["id"]

        # m1 books the single seat; m2 gets 409 CLASS_FULL on direct book.
        self.assertEqual(self.client.post(f"/api/classes/{cid}/book", headers=m1).status_code, 201)
        full = self.client.post(f"/api/classes/{cid}/book", headers=m2)
        self.assertEqual(full.status_code, 409)
        self.assertEqual(full.json()["error"]["code"], "CLASS_FULL")

        # m2 and m3 join FIFO waitlist -> positions 1 and 2.
        w2 = self.client.post(f"/api/classes/{cid}/waitlist/me", headers=m2)
        self.assertEqual(w2.status_code, 201, w2.text)
        self.assertEqual((w2.json()["state"], w2.json()["position"]), ("WAITING", 1))
        w3 = self.client.post(f"/api/classes/{cid}/waitlist/me", headers=m3)
        self.assertEqual(w3.status_code, 201, w3.text)
        self.assertEqual((w3.json()["state"], w3.json()["position"]), ("WAITING", 2))

        # Simulate transient Membership outage while m1 cancels -> m2 MUST stay in waitlist,
        # AND direct booker m4 MUST get 409 WAITLIST_PRIORITY (cannot jump queue!).
        self.membership.eligibility_offline = True
        self.assertEqual(self.client.delete(f"/api/classes/{cid}/book", headers=m1).status_code, 204)
        self.membership.eligibility_offline = False

        # Before worker runs, m2 is still WAITING and m4 cannot jump ahead via direct book!
        jump = self.client.post(f"/api/classes/{cid}/book", headers=m4)
        self.assertEqual(jump.status_code, 409, jump.text)
        self.assertEqual(jump.json()["error"]["code"], "WAITLIST_PRIORITY")

        # Waitlist worker runs cleanly -> promotes m2 (FIFO #1) to OFFERED with 15-min hold!
        promoted = waitlist_worker_run_once(self.engine)
        self.assertEqual(promoted, 1)

        s2 = self.client.get(f"/api/classes/{cid}/waitlist/me", headers=m2).json()
        self.assertEqual(s2["state"], "OFFERED")
        self.assertIsNotNone(s2["hold_id"])
        hold2_id = s2["hold_id"]

        # While hold is active, class cannot be rescheduled or shrunk below booked+held (1).
        self.assertEqual(
            self.client.patch(
                f"/api/classes/{cid}",
                headers=self.staff,
                json={"starts_at": (datetime.fromisoformat(cls["starts_at"]) + timedelta(minutes=30)).isoformat()},
            ).status_code,
            409,
        )

        # Transient Membership 503 on accept MUST keep the hold alive until expiry!
        self.membership.eligibility_offline = True
        temp_fail = self.client.post(f"/api/classes/{cid}/holds/{hold2_id}/accept", headers=m2)
        self.assertEqual(temp_fail.status_code, 503, temp_fail.text)
        self.membership.eligibility_offline = False
        self.assertEqual(self.client.get(f"/api/classes/{cid}/waitlist/me", headers=m2).json()["state"], "OFFERED")

        # Expire m2's hold in DB -> m2 trying accept gets 409 HOLD_EXPIRED and m3 gets promoted!
        with Session(self.engine) as db:
            past_now = datetime.now(UTC)
            db.execute(
                update(BookingHold)
                .where(BookingHold.id == UUID(hold2_id))
                .values(
                    created_at=past_now - timedelta(minutes=16),
                    expires_at=past_now - timedelta(seconds=5),
                )
            )
            db.commit()

        exp_res = self.client.post(f"/api/classes/{cid}/holds/{hold2_id}/accept", headers=m2)
        self.assertEqual(exp_res.status_code, 409, exp_res.text)
        self.assertEqual(exp_res.json()["error"]["code"], "HOLD_EXPIRED")

        # m3 is now OFFERED!
        s3 = self.client.get(f"/api/classes/{cid}/waitlist/me", headers=m3).json()
        self.assertEqual(s3["state"], "OFFERED")
        hold3_id = s3["hold_id"]

        # m4 cannot accept m3's hold (403).
        self.assertEqual(self.client.post(f"/api/classes/{cid}/holds/{hold3_id}/accept", headers=m4).status_code, 403)

        # m3 accepts hold -> booking created; repeated accept returns EXACT SAME booking idempotently!
        acc1 = self.client.post(f"/api/classes/{cid}/holds/{hold3_id}/accept", headers=m3)
        self.assertEqual(acc1.status_code, 200, acc1.text)
        acc2 = self.client.post(f"/api/classes/{cid}/holds/{hold3_id}/accept", headers=m3)
        self.assertEqual(acc2.status_code, 200, acc2.text)
        self.assertEqual(acc1.json()["id"], acc2.json()["id"])

        # Class view now shows booked=1, held=0, seats_remaining=0.
        cls_view = self.client.get(f"/api/classes/{cid}", headers=m3).json()
        self.assertEqual((cls_view["booked_count"], cls_view["held_count"], cls_view["seats_remaining"]), (1, 0, 0))
        # Expired hold / normal cancel produced ZERO strikes!
        for hdr in (m1, m2, m3):
            self.assertEqual(self.client.get("/api/bookings/me/strikes", headers=hdr).json()["active_count"], 0)

    def test_concurrent_last_seat_race_and_class_cancel_zero_strikes(self) -> None:
        members = [self.make_member() for _ in range(4)]
        cls = self.create_class(starts_in=timedelta(hours=8), capacity=1)
        cid = cls["id"]

        # 4 members concurrently race for the last 1 seat -> exactly 1 succeeds (201), 3 get 409 CLASS_FULL!
        gate = Barrier(4)

        def try_book(hdr):
            gate.wait(timeout=5)
            return TestClient(app).post(f"/api/classes/{cid}/book", headers=hdr).status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = sorted(pool.map(try_book, [h for _, h in members]))
        self.assertEqual(statuses, [201, 409, 409, 409])

        # Remaining 3 join waitlist, then Staff cancels the class -> bookings + waitlist cancelled, 0 strikes!
        for _, hdr in members:
            self.client.post(f"/api/classes/{cid}/waitlist/me", headers=hdr)
        self.assertEqual(
            self.client.post(f"/api/classes/{cid}/cancel", headers=self.staff, json={"reason": "Mất điện"}).status_code,
            200,
        )
        with Session(self.engine) as db:
            active_wl = db.scalar(
                select(func.count(ClassWaitlistEntry.id)).where(
                    ClassWaitlistEntry.class_id == UUID(cid),
                    ClassWaitlistEntry.status.in_(("WAITING", "OFFERED")),
                )
            )
            self.assertEqual(active_wl, 0)
            self.assertEqual(db.scalar(select(func.count(BookingStrike.id))), 0)

    def test_late_cancel_boundary_noshow_strikes_admin_correction_and_three_strike_restriction(self) -> None:
        m_id, m_hdr = self.make_member()
        other_id, other_hdr = self.make_member()
        third_id, third_hdr = self.make_member()

        # 1) STR-05: Exact 4h boundary (0 strikes) vs 3h59m59s (1 strike)!
        c_early = self.create_class(starts_in=timedelta(hours=4, minutes=15), capacity=2, name="Exact 4h")
        c_early_start = datetime.fromisoformat(c_early["starts_at"])
        self.assertEqual(self.client.post(f"/api/classes/{c_early['id']}/book", headers=m_hdr).status_code, 201)
        with patch("app.classes.db_now", return_value=c_early_start - timedelta(hours=4)):
            self.assertEqual(self.client.delete(f"/api/classes/{c_early['id']}/book", headers=m_hdr).status_code, 204)
        self.assertEqual(self.client.get("/api/bookings/me/strikes", headers=m_hdr).json()["active_count"], 0)

        # 2) STR-05: Exact 3h59m59s (< 4h by 1 second!) -> LATE_CANCELLATION, Strike #1!
        c_late1 = self.create_class(starts_in=timedelta(hours=3, minutes=10), capacity=2, name="Late 3h59m59s")
        c_late1_start = datetime.fromisoformat(c_late1["starts_at"])
        self.assertEqual(self.client.post(f"/api/classes/{c_late1['id']}/book", headers=m_hdr).status_code, 201)
        with patch("app.classes.db_now", return_value=c_late1_start - timedelta(hours=3, minutes=59, seconds=59)):
            self.assertEqual(self.client.delete(f"/api/classes/{c_late1['id']}/book", headers=m_hdr).status_code, 204)
        strikes = self.client.get("/api/bookings/me/strikes", headers=m_hdr).json()
        self.assertEqual(strikes["active_count"], 1)
        self.assertEqual(strikes["eligible_unconsumed_count"], 1)
        self.assertEqual(strikes["late_cancellation_hours"], 4)
        self.assertEqual(strikes["restriction_days"], 7)
        self.assertFalse(strikes["is_restricted"])
        self.assertEqual(strikes["items"][0]["strike_type"], "LATE_CANCELLATION")

        # 3) STR-01: NO_SHOW on class complete -> Strike #2! Repeated complete adds ZERO extra strikes! Still NOT restricted.
        c_ns1 = self.create_class(starts_in=timedelta(hours=6), capacity=2, name="NoShow 1")
        b_ns1 = self.client.post(f"/api/classes/{c_ns1['id']}/book", headers=m_hdr).json()
        ends1 = datetime.fromisoformat(c_ns1["ends_at"])
        with patch("app.class_attendance.now_utc", return_value=ends1 + timedelta(minutes=2)):
            self.assertEqual(self.client.post(f"/api/classes/{c_ns1['id']}/complete", headers=self.staff).status_code, 200)
            self.assertEqual(self.client.post(f"/api/classes/{c_ns1['id']}/complete", headers=self.staff).status_code, 200)
        strikes2 = self.client.get("/api/bookings/me/strikes", headers=m_hdr).json()
        self.assertEqual((strikes2["active_count"], strikes2["is_restricted"]), (2, False))

        # 4) Set up a future class where m_id has an OFFERED hold and third_id is waiting behind them BEFORE Strike #3!
        c_hold = self.create_class(starts_in=timedelta(hours=10), capacity=1, name="Hold Target")
        self.assertEqual(self.client.post(f"/api/classes/{c_hold['id']}/book", headers=other_hdr).status_code, 201)
        self.assertEqual(self.client.post(f"/api/classes/{c_hold['id']}/waitlist/me", headers=m_hdr).status_code, 201)
        self.assertEqual(self.client.post(f"/api/classes/{c_hold['id']}/waitlist/me", headers=third_hdr).status_code, 201)
        self.assertEqual(self.client.delete(f"/api/classes/{c_hold['id']}/book", headers=other_hdr).status_code, 204)
        hold_info = self.client.get(f"/api/classes/{c_hold['id']}/waitlist/me", headers=m_hdr).json()
        self.assertEqual(hold_info["state"], "OFFERED")
        hold_id = hold_info["hold_id"]

        # Also keep one existing booking on another class to verify member can still view/cancel when restricted!
        c_existing = self.create_class(starts_in=timedelta(hours=14), capacity=2, name="Existing Book")
        self.assertEqual(self.client.post(f"/api/classes/{c_existing['id']}/book", headers=m_hdr).status_code, 201)

        # 5) STR-02: Strike #3 via another NO_SHOW -> creates EXACT 7-day restriction (NOT 30-day strike expiry!)
        c_ns2 = self.create_class(starts_in=timedelta(hours=8), capacity=2, name="NoShow 2")
        self.assertEqual(self.client.post(f"/api/classes/{c_ns2['id']}/book", headers=m_hdr).status_code, 201)
        ends2 = datetime.fromisoformat(c_ns2["ends_at"])
        decision_time = ends2 + timedelta(minutes=2)
        with patch("app.class_attendance.now_utc", return_value=decision_time):
            self.assertEqual(self.client.post(f"/api/classes/{c_ns2['id']}/complete", headers=self.staff).status_code, 200)

        strikes3 = self.client.get("/api/bookings/me/strikes", headers=m_hdr).json()
        self.assertEqual(strikes3["active_count"], 3)
        self.assertEqual(strikes3["eligible_unconsumed_count"], 0)
        self.assertTrue(strikes3["is_restricted"])
        self.assertEqual(
            datetime.fromisoformat(strikes3["restricted_until"]),
            decision_time + timedelta(days=7),
        )

        # Active hold on c_hold was automatically released and promoted to third_id (0 extra strikes on m_id)!
        third_wl = self.client.get(f"/api/classes/{c_hold['id']}/waitlist/me", headers=third_hdr).json()
        self.assertEqual(third_wl["state"], "OFFERED")
        self.assertEqual(self.client.get("/api/bookings/me/strikes", headers=m_hdr).json()["active_count"], 3)

        # Restricted member is BLOCKED (409 BOOKING_RESTRICTED) on new book, waitlist join, AND stale hold accept!
        c_new = self.create_class(starts_in=timedelta(hours=18), capacity=2, name="Blocked Target")
        blocked_book = self.client.post(f"/api/classes/{c_new['id']}/book", headers=m_hdr)
        self.assertEqual(blocked_book.status_code, 409, blocked_book.text)
        self.assertEqual(blocked_book.json()["error"]["code"], "BOOKING_RESTRICTED")
        self.assertEqual(
            datetime.fromisoformat(blocked_book.json()["error"]["data"]["restricted_until"]),
            decision_time + timedelta(days=7),
        )

        blocked_hold = self.client.post(f"/api/classes/{c_hold['id']}/holds/{hold_id}/accept", headers=m_hdr)
        self.assertEqual(blocked_hold.status_code, 409, blocked_hold.text)
        self.assertEqual(blocked_hold.json()["error"]["code"], "BOOKING_RESTRICTED")

        # Restricted member CAN still access gym (Staff check-in), view bookings, and cancel existing booking!
        gym_in = self.client.post("/api/attendance/check-in", headers=self.staff, json={"member_id": str(m_id)})
        self.assertEqual(gym_in.status_code, 201, gym_in.text)
        self.assertEqual(self.client.get("/api/bookings/me", headers=m_hdr).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/classes/{c_existing['id']}/book", headers=m_hdr).status_code, 204)

        # 6) STR-04: Admin corrects NoShow 1 -> ATTENDED -> Strike reversed & active restriction REVOKED!
        corr = self.client.post(
            f"/api/classes/{c_ns1['id']}/bookings/{b_ns1['id']}/attendance/correction",
            headers=self.admin,
            json={"status": "ATTENDED", "reason": "Hội viên đã có mặt nhưng quên quét QR"},
        )
        self.assertEqual(corr.status_code, 200, corr.text)
        strikes_after_corr = self.client.get("/api/bookings/me/strikes", headers=m_hdr).json()
        self.assertEqual(strikes_after_corr["active_count"], 2)
        self.assertEqual(strikes_after_corr["eligible_unconsumed_count"], 2)
        self.assertFalse(strikes_after_corr["is_restricted"])
        self.assertEqual(strikes_after_corr["restriction_history"][0]["status"], "REVOKED")

        # Now member can book c_new cleanly!
        self.assertEqual(self.client.post(f"/api/classes/{c_new['id']}/book", headers=m_hdr).status_code, 201)

        # GF201 rule 5: Admin corrects back ATTENDED -> NO_SHOW -> Strike reactivated with ORIGINAL ends_at,
        # WITHOUT fabricating a retroactive restriction immediately!
        corr_back = self.client.post(
            f"/api/classes/{c_ns1['id']}/bookings/{b_ns1['id']}/attendance/correction",
            headers=self.admin,
            json={"status": "NO_SHOW", "reason": "Kiểm tra lại camera không thấy"},
        )
        self.assertEqual(corr_back.status_code, 200, corr_back.text)
        strikes_reactivated = self.client.get("/api/bookings/me/strikes", headers=m_hdr).json()
        self.assertEqual(strikes_reactivated["active_count"], 3)
        self.assertFalse(strikes_reactivated["is_restricted"])
        matching = [item for item in strikes_reactivated["items"] if item["booking_id"] == b_ns1["id"]][0]
        self.assertEqual(datetime.fromisoformat(matching["occurred_at"]), ends1)
        self.assertEqual(datetime.fromisoformat(matching["expires_at"]), ends1 + timedelta(days=30))

    def test_seven_day_restriction_exact_boundary_no_reuse_and_no_extension_while_restricted(self) -> None:
        """STR-03 & STR-06: 7-day exact expiry unlocks booking even while 3 consumed strikes stay within 30 days."""
        m_id, m_hdr = self.make_member()

        # Book 4 short-notice classes (< 4h away, non-overlapping) and cancel 3 -> triggers 7-day restriction.
        classes = []
        base = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=30)
        for i in range(4):
            start = base + timedelta(minutes=i * 35)
            end = start + timedelta(minutes=30)
            res = self.client.post("/api/classes", headers=self.staff, json={
                "name": f"Sprint {i}",
                "trainer_id": self.trainer_id,
                "room_id": self.room_id,
                "starts_at": start.isoformat(),
                "ends_at": end.isoformat(),
                "capacity": 3,
            })
            self.assertEqual(res.status_code, 201, res.text)
            c = res.json()
            classes.append(c)
            self.assertEqual(self.client.post(f"/api/classes/{c['id']}/book", headers=m_hdr).status_code, 201)

        # Cancel 3 -> creates ACTIVE 7-day restriction!
        for c in classes[:3]:
            self.assertEqual(self.client.delete(f"/api/classes/{c['id']}/book", headers=m_hdr).status_code, 204)

        s3 = self.client.get("/api/bookings/me/strikes", headers=m_hdr).json()
        self.assertTrue(s3["is_restricted"])
        self.assertEqual((s3["active_count"], s3["eligible_unconsumed_count"]), (3, 0))
        original_ends_at = datetime.fromisoformat(s3["restricted_until"])

        # Cancelling the 4th already-booked class late WHILE restricted adds strike #4 (unconsumed)
        # WITHOUT extending restricted_until!
        self.assertEqual(self.client.delete(f"/api/classes/{classes[3]['id']}/book", headers=m_hdr).status_code, 204)
        s4 = self.client.get("/api/bookings/me/strikes", headers=m_hdr).json()
        self.assertEqual((s4["active_count"], s4["eligible_unconsumed_count"]), (4, 1))
        self.assertEqual(datetime.fromisoformat(s4["restricted_until"]), original_ends_at)

        # Simulate boundary: 1 second BEFORE ends_at -> still blocked!
        c_future = self.create_class(starts_in=timedelta(days=10), capacity=2, name="After Unlock")
        with Session(self.engine) as db:
            db.execute(
                update(BookingRestriction)
                .where(BookingRestriction.member_id == m_id, BookingRestriction.status == "ACTIVE")
                .values(starts_at=datetime.now(UTC) - timedelta(days=7) + timedelta(seconds=3),
                        ends_at=datetime.now(UTC) + timedelta(seconds=3))
            )
            db.commit()
        still_blocked = self.client.post(f"/api/classes/{c_future['id']}/book", headers=m_hdr)
        self.assertEqual(still_blocked.status_code, 409)
        self.assertEqual(still_blocked.json()["error"]["code"], "BOOKING_RESTRICTED")

        # Simulate exact expiry (ends_at <= now): member is immediately unlocked EVEN THOUGH 4 strikes are still <30d!
        with Session(self.engine) as db:
            db.execute(
                update(BookingRestriction)
                .where(BookingRestriction.member_id == m_id, BookingRestriction.status == "ACTIVE")
                .values(starts_at=datetime.now(UTC) - timedelta(days=7, seconds=1),
                        ends_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            db.commit()
        unlocked = self.client.post(f"/api/classes/{c_future['id']}/book", headers=m_hdr)
        self.assertEqual(unlocked.status_code, 201, unlocked.text)
        after = self.client.get("/api/bookings/me/strikes", headers=m_hdr).json()
        self.assertFalse(after["is_restricted"])
        self.assertEqual(after["active_count"], 4)
        self.assertEqual(after["eligible_unconsumed_count"], 1)
        self.assertEqual(after["restriction_history"][0]["status"], "EXPIRED")

    def test_plan_class_entitlements_advance_window_future_cap_and_parallel_quota_race(self) -> None:
        """ENT-01..04: Basic 0/0, Standard 7d/3, Premium 14d/5, hold no double-count, parallel 2-class quota race."""
        basic_id, basic_hdr = self.make_member(
            allows_classes=False, booking_advance_days=0, max_future_bookings=0, allows_waitlist=False, plan_name="Basic"
        )
        std_id, std_hdr = self.make_member(
            allows_classes=True, booking_advance_days=7, max_future_bookings=3, allows_waitlist=True, plan_name="Standard"
        )
        prem_id, prem_hdr = self.make_member(
            allows_classes=True, booking_advance_days=14, max_future_bookings=5, allows_waitlist=True, plan_name="Premium"
        )
        filler_id, filler_hdr = self.make_member(booking_advance_days=30, max_future_bookings=10)

        # ENT-01: Basic denied on both direct book and waitlist.
        c_soon = self.create_class(starts_in=timedelta(hours=10), capacity=3, name="Soon")
        self.assertEqual(self.client.post(f"/api/classes/{c_soon['id']}/book", headers=basic_hdr).status_code, 403)
        self.assertEqual(self.client.post(f"/api/classes/{c_soon['id']}/waitlist/me", headers=basic_hdr).status_code, 403)

        # ENT-02: Standard advance window (7d allowed, 7d + 2m rejected with BOOKING_ADVANCE_LIMIT).
        trainer2 = self.create_trainer()
        room2 = self.create_room()
        c_7d_ok = self.create_class(starts_in=timedelta(days=7) - timedelta(minutes=2), capacity=3, name="Day 7 OK")
        c_7d_over = self.create_class(
            starts_in=timedelta(days=7, minutes=2), capacity=3, name="Day 7+ Over", trainer_id=trainer2, room_id=room2
        )
        c_14d_ok = self.create_class(starts_in=timedelta(days=14) - timedelta(minutes=2), capacity=3, name="Day 14 OK")
        c_14d_over = self.create_class(
            starts_in=timedelta(days=14, minutes=2), capacity=3, name="Day 14+ Over", trainer_id=trainer2, room_id=room2
        )

        self.assertEqual(self.client.post(f"/api/classes/{c_7d_ok['id']}/book", headers=std_hdr).status_code, 201)
        over_std = self.client.post(f"/api/classes/{c_7d_over['id']}/book", headers=std_hdr)
        self.assertEqual(over_std.status_code, 403, over_std.text)
        self.assertEqual(over_std.json()["error"]["code"], "BOOKING_ADVANCE_LIMIT")
        self.assertIn("available_at", over_std.json()["error"]["data"])

        # Premium can book 14d_ok, rejected on 14d_over.
        self.assertEqual(self.client.post(f"/api/classes/{c_14d_ok['id']}/book", headers=prem_hdr).status_code, 201)
        over_prem = self.client.post(f"/api/classes/{c_14d_over['id']}/book", headers=prem_hdr)
        self.assertEqual(over_prem.status_code, 403)
        self.assertEqual(over_prem.json()["error"]["code"], "BOOKING_ADVANCE_LIMIT")

        # ENT-02 & ENT-04: Standard already has 1 booking (c_7d_ok). Book 2nd (c_soon), get ACTIVE HOLD on 3rd (c_hold).
        self.assertEqual(self.client.post(f"/api/classes/{c_soon['id']}/book", headers=std_hdr).status_code, 201)

        c_hold = self.create_class(starts_in=timedelta(days=2), capacity=1, name="Hold Quota")
        self.assertEqual(self.client.post(f"/api/classes/{c_hold['id']}/book", headers=filler_hdr).status_code, 201)
        self.assertEqual(self.client.post(f"/api/classes/{c_hold['id']}/waitlist/me", headers=std_hdr).status_code, 201)
        self.assertEqual(self.client.delete(f"/api/classes/{c_hold['id']}/book", headers=filler_hdr).status_code, 204)
        hold_info = self.client.get(f"/api/classes/{c_hold['id']}/waitlist/me", headers=std_hdr).json()
        self.assertEqual(hold_info["state"], "OFFERED")

        # Quota now 2 booked + 1 active hold = 3/3! Trying a 4th class MUST fail with 409 FUTURE_BOOKING_LIMIT!
        q_full = self.client.get("/api/bookings/me/quota", headers=std_hdr).json()
        self.assertEqual((q_full["used_future_bookings"], q_full["active_hold_count"], q_full["remaining_future_bookings"]), (3, 1, 0))

        c_fourth = self.create_class(starts_in=timedelta(days=3), capacity=3, name="Fourth Class")
        blocked4 = self.client.post(f"/api/classes/{c_fourth['id']}/book", headers=std_hdr)
        self.assertEqual(blocked4.status_code, 409, blocked4.text)
        self.assertEqual(blocked4.json()["error"]["code"], "FUTURE_BOOKING_LIMIT")
        self.assertEqual(blocked4.json()["error"]["data"]["limit"], 3)

        # Accepting the ACTIVE hold MUST succeed (NEVER double-counts the hold being converted -> still 3/3)!
        acc = self.client.post(f"/api/classes/{c_hold['id']}/holds/{hold_info['hold_id']}/accept", headers=std_hdr)
        self.assertEqual(acc.status_code, 200, acc.text)

        # Cancelling 1 booking frees 1 quota -> leaves 2/3 used (1 remaining)!
        self.assertEqual(self.client.delete(f"/api/classes/{c_soon['id']}/book", headers=std_hdr).status_code, 204)

        # ENT-03: Parallel race! Standard has 2/3 used (1 slot left) and fires 2 parallel POST /book on 2 DIFFERENT classes!
        c_race_a = self.create_class(starts_in=timedelta(days=4), capacity=5, name="Race A")
        c_race_b = self.create_class(starts_in=timedelta(days=5), capacity=5, name="Race B")
        gate = Barrier(2)

        def race_book(target_cid: str) -> tuple[int, str | None]:
            gate.wait(timeout=5)
            r = TestClient(app).post(f"/api/classes/{target_cid}/book", headers=std_hdr)
            code = None if r.status_code == 201 else r.json()["error"]["code"]
            return r.status_code, code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = sorted(pool.map(race_book, [c_race_a["id"], c_race_b["id"]]))
        self.assertEqual(results, [(201, None), (409, "FUTURE_BOOKING_LIMIT")])

    def test_auto_class_completion_worker_incident_guard_and_staff_waive_resolution(self) -> None:
        """CLS-01..03: Worker auto-completes with evidence, flags NEEDS_REVIEW without evidence/incident, idempotent."""
        m_attended_id, m_attended = self.make_member()
        m_noshow_id, m_noshow = self.make_member()

        # 1) CLS-01: Class with 1 ATTENDED + 1 pending BOOKED -> worker auto-completes as SYSTEM & strikes NO_SHOW!
        c_auto = self.create_class(starts_in=timedelta(hours=5), duration=timedelta(hours=1), capacity=4, name="Auto Complete")
        b_att = self.client.post(f"/api/classes/{c_auto['id']}/book", headers=m_attended).json()
        b_ns = self.client.post(f"/api/classes/{c_auto['id']}/book", headers=m_noshow).json()
        starts_auto = datetime.fromisoformat(c_auto["starts_at"])
        ends_auto = datetime.fromisoformat(c_auto["ends_at"])
        with patch("app.class_attendance.now_utc", return_value=starts_auto + timedelta(minutes=5)):
            self.assertEqual(
                self.client.patch(
                    f"/api/classes/{c_auto['id']}/bookings/{b_att['id']}/attendance",
                    headers=self.staff,
                    json={"status": "ATTENDED"},
                ).status_code,
                200,
            )

        # Run worker sweep after ends_at (plus repeat run to prove idempotency & ATTENDED preserved!).
        m1 = booking_worker_run_sweep(self.engine, now_override=ends_auto + timedelta(minutes=3))
        self.assertEqual(m1["completed"], 1)
        self.assertEqual(m1["needs_review"], 0)
        m2 = booking_worker_run_sweep(self.engine, now_override=ends_auto + timedelta(minutes=5))
        self.assertEqual((m2["completed"], m2["needs_review"]), (0, 0))

        cls_done = self.client.get(f"/api/classes/{c_auto['id']}", headers=self.staff).json()
        self.assertEqual((cls_done["status"], cls_done["finalization_status"], cls_done["finalized_by_role"]), ("COMPLETED", "FINALIZED", "SYSTEM"))

        with Session(self.engine) as db:
            att_row = db.get(Booking, UUID(b_att["id"]))
            ns_row = db.get(Booking, UUID(b_ns["id"]))
            self.assertEqual(att_row.status, "ATTENDED")
            self.assertEqual((ns_row.status, ns_row.attendance_source, ns_row.marked_by), ("NO_SHOW", "SYSTEM", None))
        # m_noshow got exactly 1 NO_SHOW strike anchored on ends_at; m_attended got 0 strikes!
        ns_strikes = self.client.get("/api/bookings/me/strikes", headers=m_noshow).json()
        self.assertEqual(ns_strikes["active_count"], 1)
        self.assertEqual(datetime.fromisoformat(ns_strikes["items"][0]["occurred_at"]), ends_auto)
        self.assertEqual(self.client.get("/api/bookings/me/strikes", headers=m_attended).json()["active_count"], 0)

        # 2) CLS-02: Class with 0 ATTENDED evidence (kiosk offline / class did not run) -> NEEDS_REVIEW, 0 strikes!
        c_no_ev = self.create_class(starts_in=timedelta(hours=8), duration=timedelta(hours=1), capacity=4, name="No Evidence")
        self.assertEqual(self.client.post(f"/api/classes/{c_no_ev['id']}/book", headers=m_noshow).status_code, 201)
        ends_no_ev = datetime.fromisoformat(c_no_ev["ends_at"])

        m_rev = booking_worker_run_sweep(self.engine, now_override=ends_no_ev + timedelta(minutes=2))
        self.assertEqual((m_rev["completed"], m_rev["needs_review"]), (0, 1))
        cls_rev = self.client.get(f"/api/classes/{c_no_ev['id']}", headers=self.staff).json()
        self.assertEqual((cls_rev["status"], cls_rev["finalization_status"], cls_rev["review_reason"]), ("SCHEDULED", "NEEDS_REVIEW", "NO_ATTENDANCE_EVIDENCE"))
        with Session(self.engine) as db:
            review_evts = db.scalars(
                select(BookingOutboxEvent).where(BookingOutboxEvent.event_type == "booking.class.needs_review")
            ).all()
            self.assertGreaterEqual(len(review_evts), 1)
            self.assertEqual(review_evts[-1].payload["data"]["review_reason"], "NO_ATTENDANCE_EVIDENCE")
        # Zero new strikes!
        self.assertEqual(self.client.get("/api/bookings/me/strikes", headers=m_noshow).json()["active_count"], 1)

        # Review queue surfaces it!
        rq = self.client.get("/api/classes/review-queue", headers=self.staff)
        self.assertEqual(rq.status_code, 200)
        self.assertTrue(any(item["id"] == c_no_ev["id"] for item in rq.json()["items"]))

        # Staff reports incident on another class that even has 1 ATTENDED -> worker STILL sends to NEEDS_REVIEW!
        c_inc = self.create_class(starts_in=timedelta(hours=11), duration=timedelta(hours=1), capacity=4, name="Incident Class")
        b_inc_att = self.client.post(f"/api/classes/{c_inc['id']}/book", headers=m_attended).json()
        self.assertEqual(self.client.post(f"/api/classes/{c_inc['id']}/book", headers=m_noshow).status_code, 201)
        starts_inc = datetime.fromisoformat(c_inc["starts_at"])
        ends_inc = datetime.fromisoformat(c_inc["ends_at"])
        with patch("app.class_attendance.now_utc", return_value=starts_inc + timedelta(minutes=5)):
            self.client.patch(
                f"/api/classes/{c_inc['id']}/bookings/{b_inc_att['id']}/attendance",
                headers=self.staff,
                json={"status": "ATTENDED"},
            )
            inc_res = self.client.post(
                f"/api/classes/{c_inc['id']}/incident",
                headers=self.staff,
                json={"note": "Kiosk lớp mất mạng giữa buổi"},
            )
            self.assertEqual(inc_res.status_code, 200, inc_res.text)
            self.assertTrue(inc_res.json()["has_attendance_incident"])

        m_inc = booking_worker_run_sweep(self.engine, now_override=ends_inc + timedelta(minutes=2))
        self.assertEqual((m_inc["completed"], m_inc["needs_review"]), (0, 1))
        self.assertEqual(self.client.get("/api/bookings/me/strikes", headers=m_noshow).json()["active_count"], 1)

        # Staff resolves c_inc with waive_no_show_strikes=True -> COMPLETED/FINALIZED with ZERO extra strikes!
        with patch("app.class_attendance.now_utc", return_value=ends_inc + timedelta(minutes=10)):
            resolved = self.client.post(
                f"/api/classes/{c_inc['id']}/complete",
                headers=self.staff,
                json={"waive_no_show_strikes": True, "reason": "Kiosk mất mạng, miễn phạt vắng mặt"},
            )
            self.assertEqual(resolved.status_code, 200, resolved.text)
            self.assertEqual((resolved.json()["status"], resolved.json()["finalization_status"]), ("COMPLETED", "FINALIZED"))
        self.assertEqual(self.client.get("/api/bookings/me/strikes", headers=m_noshow).json()["active_count"], 1)

    def test_waitlist_ten_min_ttl_t15_cutoff_standby_release_and_outbox_reminders(self) -> None:
        """GF206 & CLS-04 & NTF outbox: 10m TTL, T-15m online offer cutoff, standby OFF/ON guards, no overbook, reminders."""
        m1_id, m1 = self.make_member()
        m2_id, m2 = self.make_member()
        m3_id, m3 = self.make_member()
        trainer2 = self.create_trainer()
        room2 = self.create_room()

        # 1) Waitlist default offer TTL = 10 minutes & outbox event booking.waitlist.offered enqueued.
        c_std = self.create_class(starts_in=timedelta(hours=3), capacity=1, name="TTL 10m")
        self.assertEqual(self.client.post(f"/api/classes/{c_std['id']}/book", headers=m1).status_code, 201)
        self.assertEqual(self.client.post(f"/api/classes/{c_std['id']}/waitlist/me", headers=m2).status_code, 201)
        self.assertEqual(self.client.delete(f"/api/classes/{c_std['id']}/book", headers=m1).status_code, 204)
        wl2 = self.client.get(f"/api/classes/{c_std['id']}/waitlist/me", headers=m2).json()
        self.assertEqual(wl2["state"], "OFFERED")
        ttl_secs = (datetime.fromisoformat(wl2["expires_at"]) - datetime.now(UTC)).total_seconds()
        self.assertTrue(500 <= ttl_secs <= 610, f"expected ~10m TTL, got {ttl_secs}s")

        with Session(self.engine) as db:
            offered_evts = db.scalars(
                select(BookingOutboxEvent).where(BookingOutboxEvent.event_type == "booking.waitlist.offered")
            ).all()
            self.assertGreaterEqual(len(offered_evts), 1)

        # 2) Class starting in 12 minutes (inside T-15m cutoff) MUST NOT issue useless online offer!
        c_cut = self.create_class(starts_in=timedelta(minutes=12), capacity=1, name="Inside Cutoff")
        self.assertEqual(self.client.post(f"/api/classes/{c_cut['id']}/book", headers=m1).status_code, 201)
        self.assertEqual(self.client.post(f"/api/classes/{c_cut['id']}/waitlist/me", headers=m3).status_code, 201)
        self.assertEqual(self.client.delete(f"/api/classes/{c_cut['id']}/book", headers=m1).status_code, 204)
        wl3 = self.client.get(f"/api/classes/{c_cut['id']}/waitlist/me", headers=m3).json()
        self.assertEqual(wl3["state"], "WAITING")

        # 3) Standby release default OFF -> returns 409 STANDBY_RELEASE_DISABLED.
        c_sb = self.create_class(
            starts_in=timedelta(minutes=4),
            duration=timedelta(hours=1),
            capacity=1,
            name="Standby Class",
            trainer_id=trainer2,
            room_id=room2,
        )
        b_unclaimed = self.client.post(f"/api/classes/{c_sb['id']}/book", headers=m1).json()
        self.assertEqual(self.client.post(f"/api/classes/{c_sb['id']}/waitlist/me", headers=m2).status_code, 201)
        off_res = self.client.post(f"/api/classes/{c_sb['id']}/standby/release", headers=self.staff)
        self.assertEqual(off_res.status_code, 409, off_res.text)
        self.assertEqual(off_res.json()["error"]["code"], "STANDBY_RELEASE_DISABLED")

        # 4) Standby release ON with presence guard: without standby check-in -> 0 released; with check-in -> atomic transfer!
        with patch.dict(os.environ, {"CLASS_STANDBY_RELEASE_ENABLED": "true"}):
            no_present = self.client.post(f"/api/classes/{c_sb['id']}/standby/release", headers=self.staff)
            self.assertEqual(no_present.status_code, 200)
            self.assertEqual(no_present.json(), {"released_count": 0, "assigned_count": 0})

            ci_sb = self.client.post(
                f"/api/classes/{c_sb['id']}/standby/check-in",
                headers=self.staff,
                json={"member_id": str(m2_id)},
            )
            self.assertEqual(ci_sb.status_code, 200, ci_sb.text)

            rel_res = self.client.post(f"/api/classes/{c_sb['id']}/standby/release", headers=self.staff)
            self.assertEqual(rel_res.status_code, 200, rel_res.text)
            self.assertEqual(rel_res.json(), {"released_count": 1, "assigned_count": 1})

            # Capacity stays strictly 1/1 (never overbooks!), unclaimed booking is RELEASED_UNCLAIMED with 0 immediate strike!
            cls_after = self.client.get(f"/api/classes/{c_sb['id']}", headers=self.staff).json()
            self.assertEqual((cls_after["booked_count"], cls_after["seats_remaining"]), (1, 0))
            with Session(self.engine) as db:
                row_u = db.get(Booking, UUID(b_unclaimed["id"]))
                self.assertEqual(row_u.status, "RELEASED_UNCLAIMED")
                self.assertIsNotNone(row_u.released_at)
            # Reclaim while class is full MUST fail 409 CLASS_FULL (never displaces standby assignee)!
            reclaim_full = self.client.post(
                f"/api/classes/{c_sb['id']}/bookings/{b_unclaimed['id']}/reclaim",
                headers=self.staff,
                json={"reason": "Hội viên tới muộn"},
            )
            self.assertEqual(reclaim_full.status_code, 409)
            self.assertEqual(reclaim_full.json()["error"]["code"], "CLASS_FULL")

        # 5) Class reminder sweep queues 24h reminder idempotently (zero duplicate on repeat sweep!).
        c_rem = self.create_class(starts_in=timedelta(hours=23, minutes=30), capacity=2, name="Tomorrow Yoga")
        self.assertEqual(self.client.post(f"/api/classes/{c_rem['id']}/book", headers=m3).status_code, 201)
        booking_worker_run_sweep(self.engine)
        booking_worker_run_sweep(self.engine)
        with Session(self.engine) as db:
            rems = db.scalars(
                select(BookingOutboxEvent).where(BookingOutboxEvent.event_type == "booking.class.reminder")
            ).all()
            self.assertEqual(len(rems), 1)

    def test_admin_member_strikes_lookup_and_direct_strike_reversal_revokes_restriction(self) -> None:
        """Admin/Staff can inspect GET /api/members/{id}/strikes and Admin can directly reverse any strike (including LATE_CANCELLATION)."""
        m_id, m_hdr = self.make_member()
        base = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=30)
        classes = []
        for i in range(3):
            start = base + timedelta(minutes=i * 35)
            end = start + timedelta(minutes=30)
            res = self.client.post("/api/classes", headers=self.staff, json={
                "name": f"LateCancel {i}",
                "trainer_id": self.trainer_id,
                "room_id": self.room_id,
                "starts_at": start.isoformat(),
                "ends_at": end.isoformat(),
                "capacity": 3,
            })
            self.assertEqual(res.status_code, 201, res.text)
            c = res.json()
            classes.append(c)
            self.assertEqual(self.client.post(f"/api/classes/{c['id']}/book", headers=m_hdr).status_code, 201)
            self.assertEqual(self.client.delete(f"/api/classes/{c['id']}/book", headers=m_hdr).status_code, 204)

        # RBAC: Member cannot read /api/members/{id}/strikes; Staff and Admin can.
        self.assertEqual(self.client.get(f"/api/members/{m_id}/strikes", headers=m_hdr).status_code, 403)
        staff_view = self.client.get(f"/api/members/{m_id}/strikes", headers=self.staff)
        self.assertEqual(staff_view.status_code, 200, staff_view.text)
        admin_view = self.client.get(f"/api/members/{m_id}/strikes", headers=self.admin)
        self.assertEqual(admin_view.status_code, 200, admin_view.text)
        payload = admin_view.json()
        self.assertTrue(payload["is_restricted"])
        self.assertEqual(payload["active_count"], 3)
        target_strike_id = payload["items"][0]["id"]

        # RBAC: Member and Staff cannot reverse a strike; only Admin can.
        self.assertEqual(
            self.client.post(
                f"/api/bookings/strikes/{target_strike_id}/reverse",
                headers=m_hdr,
                json={"reason": "Member tự gỡ"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/bookings/strikes/{target_strike_id}/reverse",
                headers=self.staff,
                json={"reason": "Staff không đủ quyền"},
            ).status_code,
            403,
        )

        # Admin directly reverses the LATE_CANCELLATION strike -> revokes 7-day restriction & unlocks booking!
        rev = self.client.post(
            f"/api/bookings/strikes/{target_strike_id}/reverse",
            headers=self.admin,
            json={"reason": "Hội viên báo lỗi hệ thống không hủy sớm được"},
        )
        self.assertEqual(rev.status_code, 200, rev.text)
        rev_data = rev.json()
        self.assertFalse(rev_data["strike"]["is_active"])
        self.assertIsNotNone(rev_data["strike"]["reversed_at"])
        self.assertIsNotNone(rev_data["revoked_restriction"])
        self.assertEqual(rev_data["revoked_restriction"]["status"], "REVOKED")

        # Repeat reversal returns 409 STRIKE_ALREADY_REVERSED.
        dup_rev = self.client.post(
            f"/api/bookings/strikes/{target_strike_id}/reverse",
            headers=self.admin,
            json={"reason": "Gỡ lại lần 2"},
        )
        self.assertEqual(dup_rev.status_code, 409)
        self.assertEqual(dup_rev.json()["error"]["code"], "STRIKE_ALREADY_REVERSED")

        # Member is unlocked and audit log recorded BOOKING_STRIKE_REVERSED.
        after = self.client.get(f"/api/members/{m_id}/strikes", headers=self.admin).json()
        self.assertFalse(after["is_restricted"])
        self.assertEqual(after["active_count"], 2)
        c_next = self.create_class(starts_in=timedelta(days=2), capacity=2, name="Unlocked After Reverse")
        self.assertEqual(self.client.post(f"/api/classes/{c_next['id']}/book", headers=m_hdr).status_code, 201)
        with Session(self.engine) as db:
            audit_actions = set(db.scalars(select(BookingAuditLog.action)).all())
            self.assertIn("BOOKING_STRIKE_REVERSED", audit_actions)
            self.assertIn("BOOKING_RESTRICTION_REVOKED", audit_actions)

    def test_trainer_audit_name_sync_and_class_trainer_filter(self) -> None:
        """Trainer create/update writes audit logs, syncs future class instructor names, and GET /api/classes filters by trainer_id."""
        t1_res = self.client.post("/api/trainers", headers=self.admin, json={
            "full_name": "HLV Minh Anh",
            "specialization": "Strength & Conditioning",
            "phone": "0901234567",
        })
        self.assertEqual(t1_res.status_code, 201, t1_res.text)
        t1_id = t1_res.json()["id"]
        t2_id = self.create_trainer()
        r2_id = self.create_room()

        c1 = self.create_class(starts_in=timedelta(days=1), capacity=5, name="Strength T1", trainer_id=t1_id)
        self.create_class(starts_in=timedelta(days=1, hours=2), capacity=5, name="Cardio T2", trainer_id=t2_id, room_id=r2_id)

        filtered = self.client.get(f"/api/classes?trainer_id={t1_id}", headers=self.staff)
        self.assertEqual(filtered.status_code, 200, filtered.text)
        self.assertEqual([item["id"] for item in filtered.json()["items"]], [c1["id"]])

        # Rename trainer -> updates GymClass.instructor for scheduled future class & writes TRAINER_UPDATED audit log.
        upd = self.client.patch(f"/api/trainers/{t1_id}", headers=self.admin, json={"full_name": "HLV Minh Anh Pro"})
        self.assertEqual(upd.status_code, 200, upd.text)
        c1_after = self.client.get(f"/api/classes/{c1['id']}", headers=self.staff).json()
        self.assertEqual(c1_after["instructor"], "HLV Minh Anh Pro")

        with Session(self.engine) as db:
            actions = list(
                db.scalars(
                    select(BookingAuditLog.action).where(
                        BookingAuditLog.resource_type == "TRAINER",
                        BookingAuditLog.resource_id == t1_id,
                    )
                ).all()
            )
            self.assertIn("TRAINER_CREATED", actions)
            self.assertIn("TRAINER_UPDATED", actions)


if __name__ == "__main__":
    unittest.main()
