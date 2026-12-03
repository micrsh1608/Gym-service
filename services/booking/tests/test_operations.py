"""Operations acceptance cases for live authorization and PostgreSQL invariants."""

import os
import unittest
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import Base, session
from app.main import app
from app.models import Attendance, Booking, GymClass
from test_booking import AuthenticatedCase, isolated_postgresql


@dataclass(frozen=True)
class Entitlement:
    id: UUID
    starts_at: datetime
    ends_at: datetime
    allows_group_classes: bool = True
    booking_advance_days: int | None = None
    max_future_bookings: int | None = None
    allows_waitlist: bool = True
    plan_name: str = "Standard"


class MembershipFixture:
    def __init__(self) -> None:
        self.accounts: dict[UUID, tuple[str, bool, int]] = {}
        self.entitlements: dict[UUID, Entitlement] = {}
        self.requests: list[httpx.Request] = []
        self.status_offline = False
        self.eligibility_offline = False
        self.eligibility_gate: Barrier | None = None
        self.on_eligibility: Callable[[], None] | None = None

    def get(self, url, *, params=None, headers=None, **_) -> httpx.Response:
        request = httpx.Request("GET", url, params=params, headers=headers)
        if request.url.host != "membership" or request.headers.get("X-Service-Token") != "booking-fixture-token":
            raise AssertionError("Membership request used an unexpected host or service token")
        if not request.headers.get("X-Correlation-ID"):
            raise AssertionError("Membership request lost its correlation ID")
        self.requests.append(request)
        _, _, resource, subject, action = request.url.path.split("/")
        account_id = UUID(subject)
        account = self.accounts.get(account_id)
        if (resource, action) == ("accounts", "status"):
            if self.status_offline:
                raise httpx.ConnectError("test status outage", request=request)
            if account is None:
                return httpx.Response(404, request=request)
            role, active, version = account
            return httpx.Response(200, request=request, json={
                "account_id": subject, "role": role, "is_active": active, "token_version": version,
            })
        if (resource, action) != ("members", "eligibility"):
            raise AssertionError(f"Unexpected Membership API path {request.url.path}")
        if self.eligibility_offline:
            raise httpx.ReadTimeout("test eligibility outage", request=request)
        if self.eligibility_gate is not None:
            self.eligibility_gate.wait(timeout=5)
        if self.on_eligibility is not None:
            self.on_eligibility()
        query = request.url.params
        at = datetime.fromisoformat(query["at"])
        until = datetime.fromisoformat(query["until"]) if "until" in query else at
        purpose = query["purpose"]
        entitlement = self.entitlements.get(account_id)
        allowed_at = bool(entitlement and entitlement.starts_at <= at < entitlement.ends_at and until <= entitlement.ends_at)
        allowed_benefit = bool(entitlement and (purpose == "GYM_ACCESS" or entitlement.allows_group_classes))
        eligible = bool(account and account[1] and allowed_at and allowed_benefit)
        if account is None:
            reason = "MEMBER_NOT_FOUND"
        elif not account[1]:
            reason = "MEMBER_INACTIVE"
        elif not allowed_at:
            reason = "NO_VALID_SUBSCRIPTION"
        elif not allowed_benefit:
            reason = "BENEFIT_DENIED"
        else:
            reason = "ELIGIBLE"
        return httpx.Response(200, request=request, json={
            "member_id": subject,
            "checked_at": at.isoformat(),
            "eligible": eligible,
            "reason": reason,
            "subscription_id": str(entitlement.id) if allowed_at else None,
            "starts_at": entitlement.starts_at.isoformat() if allowed_at else None,
            "ends_at": entitlement.ends_at.isoformat() if allowed_at else None,
            "allows_gym": allowed_at,
            "allows_group_classes": allowed_at and bool(entitlement and entitlement.allows_group_classes),
            "plan_name": entitlement.plan_name if allowed_at else None,
            "booking_advance_days": entitlement.booking_advance_days if allowed_at else None,
            "max_future_bookings": entitlement.max_future_bookings if allowed_at else None,
            "allows_waitlist": bool(entitlement and entitlement.allows_waitlist) if allowed_at else False,
            "entitlement_version": 2,
        })


class LiveActorContract(AuthenticatedCase):
    def setUp(self) -> None:
        super().setUp()
        self.membership = MembershipFixture()
        self.membership.accounts = {self.staff_id: ("STAFF", True, 1), self.member_id: ("MEMBER", True, 1)}
        self.enterContext(patch.dict(os.environ, {
            "MEMBERSHIP_BASE_URL": "http://membership:8000",
            "BOOKING_MEMBERSHIP_TOKEN": "booking-fixture-token",
        }))
        self.enterContext(patch.object(httpx, "get", side_effect=self.membership.get))


class LiveActorTests(LiveActorContract):
    def setUp(self) -> None:
        super().setUp()

        def unbound_session():
            with Session() as db:
                yield db

        app.dependency_overrides[session] = unbound_session
        self.addCleanup(app.dependency_overrides.pop, session)

    def test_protected_reads_fail_closed_for_revoked_disabled_or_mismatched_actor(self) -> None:
        route = "/api/bookings/me"
        for role, active, version in (("MEMBER", True, 2), ("MEMBER", False, 1), ("STAFF", True, 1)):
            with self.subTest(role=role, active=active, version=version):
                self.membership.accounts[self.member_id] = (role, active, version)
                response = self.client.get(route, headers=self.member)
                self.assertEqual(response.status_code, 401, response.text)
        self.membership.status_offline = True
        response = self.client.get(route, headers=self.member)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.client.get("/health").status_code, 200)


@unittest.skipUnless(os.environ.get("BOOKING_TEST_DATABASE_URL"), "needs PostgreSQL test connection")
class OperationTests(LiveActorContract):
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

    def create_trainer(self, name="Linh") -> str:
        response = self.client.post("/api/trainers", headers=self.admin, json={
            "full_name": name, "specialization": "Yoga", "phone": "0912345678",
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def create_room(self, name=None, capacity=20) -> str:
        response = self.client.post("/api/rooms", headers=self.admin, json={
            "name": name or f"Room {uuid4().hex[:6]}", "capacity": capacity,
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def class_body(self, trainer_id: str, *, room_id: str | None = None, start=None, end=None, capacity=2) -> dict:
        return {
            "name": "Yoga",
            "trainer_id": trainer_id,
            "room_id": room_id or self.create_room(),
            "starts_at": (start or self.class_starts).isoformat(),
            "ends_at": (end or self.class_ends).isoformat(),
            "capacity": capacity,
        }

    def create_class(self, trainer_id: str, **kwargs) -> str:
        response = self.client.post("/api/classes", headers=self.staff, json=self.class_body(trainer_id, **kwargs))
        self.assertEqual(response.status_code, 201, response.text)
        return f"/api/classes/{response.json()['id']}"

    def give_entitlement(self, member_id=None, *, until=None, allows_group_classes=True) -> None:
        member_id = member_id or self.member_id
        self.membership.entitlements[member_id] = Entitlement(
            uuid4(), self.class_starts - timedelta(days=5), until or self.class_ends + timedelta(days=5),
            allows_group_classes,
        )

    def booking_total(self, member_id=None) -> int:
        with Session(self.engine) as db:
            statement = select(func.count()).select_from(Booking)
            if member_id is not None:
                statement = statement.where(Booking.member_id == member_id)
            return db.scalar(statement)

    def test_trainer_schedule_serializes_concurrent_overlap_and_allows_adjacent(self) -> None:
        trainer = self.create_trainer()
        rooms = [self.create_room(), self.create_room()]
        gate = Barrier(2)

        def create(index):
            gate.wait(timeout=5)
            return TestClient(app).post("/api/classes", headers=self.staff, json=self.class_body(trainer, room_id=rooms[index]))

        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = sorted(response.status_code for response in executor.map(create, range(2)))
        self.assertEqual(statuses, [201, 409])
        adjacent = self.create_class(trainer, start=self.class_ends, end=self.class_ends + timedelta(hours=1))
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(GymClass)), 2)
        deactivation = self.client.patch(f"/api/trainers/{trainer}", headers=self.admin, json={"is_active": False})
        self.assertEqual(deactivation.status_code, 409, deactivation.text)
        self.assertEqual(self.client.post(f"{adjacent}/cancel", headers=self.staff, json={"reason": "Đổi lịch"}).status_code, 200)

    def test_inactive_trainer_cannot_get_future_class_or_expose_phone_to_member(self) -> None:
        trainer = self.create_trainer()
        for headers, visible in ((self.member, False), (self.staff, True), (self.admin, True)):
            view = self.client.get(f"/api/trainers/{trainer}", headers=headers)
            self.assertEqual(view.status_code, 200, view.text)
            self.assertEqual(view.json().get("phone") == "+84912345678", visible)
            self.assertNotIn("avatar_object_key", view.json())
        self.assertEqual(self.client.patch(
            f"/api/trainers/{trainer}", headers=self.admin, json={"is_active": False},
        ).status_code, 200)
        response = self.client.post("/api/classes", headers=self.staff, json=self.class_body(trainer))
        self.assertEqual(response.status_code, 409, response.text)

    def test_class_eligibility_covers_whole_interval_and_requires_group_benefit(self) -> None:
        route = self.create_class(self.create_trainer())
        self.give_entitlement(allows_group_classes=False)
        denied = self.client.post(f"{route}/book", headers=self.member)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["error"]["code"], "MEMBERSHIP_BENEFIT_REQUIRED")
        self.give_entitlement(until=self.class_ends - timedelta(seconds=1))
        denied = self.client.post(f"{route}/book", headers=self.member)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(self.booking_total(), 0)
        self.give_entitlement(until=self.class_ends)
        accepted = self.client.post(f"{route}/book", headers=self.member)
        self.assertEqual(accepted.status_code, 201, accepted.text)
        eligibility = self.membership.requests[-1]
        self.assertEqual(dict(eligibility.url.params), {
            "at": self.class_starts.isoformat(), "until": self.class_ends.isoformat(), "purpose": "GROUP_CLASS",
        })
        self.assertEqual(self.booking_total(), 1)

    def test_member_overlap_is_serialized_across_different_trainers(self) -> None:
        routes = [self.create_class(self.create_trainer(name)) for name in ("Linh", "Mai")]
        self.give_entitlement()
        self.membership.eligibility_gate = Barrier(2)

        def book(route):
            return TestClient(app).post(f"{route}/book", headers=self.member)

        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(book, routes))
        self.assertEqual(sorted(response.status_code for response in responses), [201, 409])
        self.assertEqual(self.booking_total(self.member_id), 1)

    def test_class_end_change_during_eligibility_cannot_reuse_stale_entitlement(self) -> None:
        route = self.create_class(self.create_trainer())
        self.give_entitlement(until=self.class_ends)

        def extend_class():
            response = self.client.patch(route, headers=self.staff, json={
                "ends_at": (self.class_ends + timedelta(minutes=15)).isoformat(),
            })
            self.assertEqual(response.status_code, 200, response.text)

        self.membership.on_eligibility = extend_class
        response = self.client.post(f"{route}/book", headers=self.member)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.booking_total(), 0)

    def test_cancel_class_and_bookings_retains_reason(self) -> None:
        route = self.create_class(self.create_trainer())
        self.give_entitlement()
        self.assertEqual(self.client.post(f"{route}/book", headers=self.member).status_code, 201)
        self.assertEqual(self.client.post(f"{route}/cancel", headers=self.staff, json={"reason": "Nhà tập bảo trì"}).status_code, 200)
        bookings = self.client.get(f"{route}/bookings", headers=self.staff).json()["items"]
        self.assertEqual([(item["status"], item["cancellation_reason"]) for item in bookings], [("CANCELLED", "Nhà tập bảo trì")])
        self.assertEqual(self.client.get(route, headers=self.staff).json()["status"], "CANCELLED")

    def test_booked_class_cannot_be_rescheduled_or_shrunk_below_booking_count(self) -> None:
        route = self.create_class(self.create_trainer())
        self.give_entitlement()
        another_id = uuid4()
        self.membership.accounts[another_id] = ("MEMBER", True, 1)
        self.give_entitlement(another_id)
        for headers in (self.member, self.authorization("MEMBER", another_id)):
            self.assertEqual(self.client.post(f"{route}/book", headers=headers).status_code, 201)
        shrunk = self.client.patch(route, headers=self.staff, json={"capacity": 1})
        self.assertEqual(shrunk.status_code, 409, shrunk.text)
        rescheduled = self.client.patch(route, headers=self.staff, json={
            "starts_at": (self.class_starts + timedelta(minutes=1)).isoformat(),
        })
        self.assertEqual(rescheduled.status_code, 409, rescheduled.text)
        current = self.client.get(route).json()
        self.assertEqual((current["capacity"], current["booked_count"]), (2, 2))
        self.assertEqual(datetime.fromisoformat(current["starts_at"]), self.class_starts)

    def test_attend_then_complete_marks_remaining_no_show_without_freeing_places(self) -> None:
        route = self.create_class(self.create_trainer())
        another_id = uuid4()
        self.membership.accounts[another_id] = ("MEMBER", True, 1)
        self.give_entitlement()
        self.give_entitlement(another_id)
        first = self.client.post(f"{route}/book", headers=self.member).json()
        second = self.client.post(f"{route}/book", headers=self.authorization("MEMBER", another_id)).json()
        mark_route = f"{route}/bookings/{first['id']}/attendance"
        with patch("app.class_attendance.now_utc", return_value=self.class_starts + timedelta(minutes=5)):
            marked = self.client.patch(mark_route, headers=self.staff, json={"status": "ATTENDED"})
            self.assertEqual(marked.status_code, 200, marked.text)
            self.assertEqual(marked.json()["marked_by"], str(self.staff_id))
            self.assertEqual(self.client.patch(mark_route, headers=self.staff, json={"status": "ATTENDED"}).json(), marked.json())
            self.assertEqual(self.client.post(f"{route}/complete", headers=self.staff).status_code, 409)
        with patch("app.class_attendance.now_utc", return_value=self.class_ends + timedelta(minutes=1)):
            completed = self.client.post(f"{route}/complete", headers=self.staff)
            self.assertEqual(completed.status_code, 200, completed.text)
            self.assertEqual(completed.json()["booked_count"], 2)
            self.assertEqual(self.client.post(f"{route}/complete", headers=self.staff).json(), completed.json())
        statuses = {item["id"]: item["status"] for item in self.client.get(f"{route}/bookings", headers=self.staff).json()["items"]}
        self.assertEqual(statuses, {first["id"]: "ATTENDED", second["id"]: "NO_SHOW"})

    def test_check_out_ignores_member_eligibility_and_allows_same_day_reentry(self) -> None:
        self.give_entitlement()
        at = self.class_starts - timedelta(hours=2)
        route = "/api/attendance/check-in"
        body = {"member_id": str(self.member_id)}
        with patch("app.attendance.now_utc", return_value=at):
            first = self.client.post(route, headers=self.staff, json=body)
        self.assertEqual(first.status_code, 201, first.text)
        checkout_url = f"/api/attendance/{first.json()['id']}/check-out"
        self.assertEqual(self.client.post(checkout_url, headers=self.member).status_code, 403)
        self.membership.accounts[self.member_id] = ("MEMBER", False, 2)
        self.membership.eligibility_offline = True
        self.membership.requests.clear()
        with patch("app.attendance.now_utc", return_value=at + timedelta(minutes=10)):
            closed = self.client.post(checkout_url, headers=self.staff)
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(closed.json()["duration_seconds"], 600)
        self.assertEqual(closed.json()["check_out_staff_id"], str(self.staff_id))
        self.assertEqual([request.url.path for request in self.membership.requests], [f"/internal/accounts/{self.staff_id}/status"])
        self.assertEqual(self.client.post(checkout_url, headers=self.staff).json(), closed.json())
        self.membership.accounts[self.member_id] = ("MEMBER", True, 3)
        self.membership.eligibility_offline = False
        with patch("app.attendance.now_utc", return_value=at + timedelta(minutes=30)):
            another = self.client.post(route, headers=self.staff, json=body)
        self.assertEqual(another.status_code, 201, another.text)
        self.assertEqual(another.json()["local_date"], first.json()["local_date"])
        self.assertNotEqual(another.json()["id"], first.json()["id"])
        open_records = self.client.get("/api/attendance/open", params=body, headers=self.staff).json()
        self.assertEqual([item["id"] for item in open_records["items"]], [another.json()["id"]])

    def test_check_in_denies_inactive_member_or_dependency_failure_without_rows(self) -> None:
        self.give_entitlement()
        route = "/api/attendance/check-in"
        body = {"member_id": str(self.member_id)}
        self.membership.accounts[self.member_id] = ("MEMBER", False, 2)
        inactive = self.client.post(route, headers=self.staff, json=body)
        self.assertEqual(inactive.status_code, 403, inactive.text)
        self.membership.accounts[self.member_id] = ("MEMBER", True, 3)
        self.membership.eligibility_offline = True
        unavailable = self.client.post(route, headers=self.staff, json=body)
        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(Attendance)), 0)

    def test_concurrent_check_in_and_checkout_each_write_once(self) -> None:
        self.give_entitlement()
        at = self.class_starts - timedelta(hours=2)
        self.membership.eligibility_gate = Barrier(2)

        def check_in(_):
            return TestClient(app).post("/api/attendance/check-in", headers=self.staff, json={"member_id": str(self.member_id)})

        with patch("app.attendance.now_utc", return_value=at), ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(check_in, range(2)))
        self.assertEqual(sorted(response.status_code for response in responses), [201, 409])
        identifier = next(response.json()["id"] for response in responses if response.status_code == 201)
        gate = Barrier(2)

        def check_out(_):
            gate.wait(timeout=5)
            return TestClient(app).post(f"/api/attendance/{identifier}/check-out", headers=self.staff)

        with patch("app.attendance.now_utc", return_value=at + timedelta(minutes=20)), ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(check_out, range(2)))
        self.assertEqual([response.status_code for response in responses], [200, 200])
        self.assertEqual(responses[0].json(), responses[1].json())
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(Attendance)), 1)
            self.assertEqual(db.get(Attendance, UUID(identifier)).checked_out_at, at + timedelta(minutes=20))
