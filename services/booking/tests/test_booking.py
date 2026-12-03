import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import jwt
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app import attendance, classes, eligibility, security
from app.database import Base, session
from app.errors import ApiError
from app.main import app
from app.models import Attendance
from app.schemas import AttendanceView


def isolated_postgresql(test: unittest.TestCase) -> Engine:
    url = os.environ["BOOKING_TEST_DATABASE_URL"]
    schema = f"booking_test_{uuid4().hex}"
    admin = create_engine(url)
    test.addCleanup(admin.dispose)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))

    def drop_test_schema() -> None:
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))

    test.addCleanup(drop_test_schema)
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    test.addCleanup(engine.dispose)
    return engine


class AuthenticatedCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.pem = cls.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )

    def setUp(self) -> None:
        self.enterContext(patch.object(security, "public_key", return_value=self.pem))
        self.client = TestClient(app)
        self.account_roles: dict[UUID, str] = {}
        self.staff_id, self.member_id = uuid4(), uuid4()
        self.staff = self.authorization("STAFF", self.staff_id)
        self.member = self.authorization("MEMBER", self.member_id)

    def authorization(self, role: str, user_id: UUID, **overrides) -> dict[str, str]:
        self.account_roles[user_id] = role
        claims = {
            "sub": str(user_id),
            "role": role,
            "iss": "gymflow-membership",
            "aud": "gymflow-api",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
            **overrides,
        }
        return {"Authorization": f"Bearer {jwt.encode(claims, self.key, algorithm='RS256')}"}

    def allow_fixture_actors(self) -> None:
        def read_account(path, _correlation_id, response_type, **_):
            identifier = UUID(path.split("/")[-2])
            role = self.account_roles.get(identifier)
            if role is None:
                return None
            return response_type(account_id=identifier, role=role, is_active=True, token_version=1)

        self.enterContext(patch.object(security, "fetch_membership", side_effect=read_account))


class ContractTests(AuthenticatedCase):
    def setUp(self) -> None:
        super().setUp()
        self.allow_fixture_actors()

        def unbound_session():
            with Session() as db:
                yield db

        app.dependency_overrides[session] = unbound_session
        self.addCleanup(app.dependency_overrides.pop, session)

    def test_health_and_jwt_scope(self) -> None:
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/api/bookings/me").json()["error"]["code"], "AUTH_REQUIRED")
        self.assertEqual(self.client.get("/api/bookings/me", headers=self.staff).status_code, 403)
        expired = self.authorization("MEMBER", self.member_id, exp=datetime.now(UTC) - timedelta(minutes=1))
        self.assertEqual(self.client.get("/api/bookings/me", headers=expired).json()["error"]["code"], "INVALID_TOKEN")

    def test_class_validation_preserves_correlation_id(self) -> None:
        invalid = self.client.get("/api/classes", params={"from": "2026-11-27T08:00:00"}, headers={
            "X-Correlation-ID": "booking-test",
        })
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(invalid.headers["X-Correlation-ID"], "booking-test")
        self.assertEqual(invalid.json()["error"]["correlation_id"], "booking-test")
        route = f"/api/classes/{uuid4()}"
        self.assertEqual(self.client.patch(route, json={}, headers=self.staff).status_code, 422)
        self.assertEqual(self.client.patch(route, json={"name": None}, headers=self.staff).status_code, 422)

    def test_membership_http_contract_and_timeout(self) -> None:
        at = datetime(2026, 11, 27, 8, tzinfo=UTC)
        with patch.dict(os.environ, {
            "MEMBERSHIP_BASE_URL": "http://membership:8000",
            "BOOKING_MEMBERSHIP_TOKEN": "booking-test-token",
        }), patch.object(httpx, "get") as get:
            route = f"/internal/members/{self.member_id}/eligibility"
            get.return_value = httpx.Response(200, request=httpx.Request("GET", f"http://membership:8000{route}"), json={
                "member_id": str(self.member_id), "eligible": False, "checked_at": at.isoformat(),
                "reason": "NO_VALID_SUBSCRIPTION", "subscription_id": None, "ends_at": None,
                "allows_gym": False, "allows_group_classes": False,
            })
            with self.assertRaises(ApiError) as denied:
                eligibility.ensure_eligible(self.member_id, at, "booking-test")
            self.assertEqual(denied.exception.code, "MEMBERSHIP_REQUIRED")
            self.assertEqual(get.call_args.args, (f"http://membership:8000{route}",))
            self.assertEqual(get.call_args.kwargs["params"], {"at": at.isoformat(), "purpose": "GYM_ACCESS"})
            self.assertEqual(get.call_args.kwargs["headers"], {
                "X-Service-Token": "booking-test-token", "X-Correlation-ID": "booking-test",
            })
            get.side_effect = httpx.ReadTimeout("timeout")
            with self.assertRaises(ApiError) as unavailable:
                eligibility.ensure_eligible(self.member_id, at, "booking-test")
            self.assertEqual(unavailable.exception.code, "MEMBERSHIP_UNAVAILABLE")

    def test_session_view_preserves_unknown_legacy_checkout(self) -> None:
        at = datetime(2026, 11, 27, 8, tzinfo=UTC)
        values = {"id": uuid4(), "staff_id": self.staff_id, "member_id": self.member_id,
                  "checked_in_at": at, "local_date": at.date()}
        legacy = AttendanceView(**values, legacy_record=True)
        self.assertEqual((legacy.status, legacy.checked_out_at, legacy.duration_seconds), ("CLOSED", None, None))
        current = AttendanceView(**values)
        self.assertEqual((current.status, current.duration_seconds), ("OPEN", None))
        closed = AttendanceView(**values, checked_out_at=at + timedelta(seconds=120), check_out_staff_id=uuid4())
        self.assertEqual((closed.status, closed.duration_seconds), ("CLOSED", 120))


@unittest.skipUnless(os.environ.get("BOOKING_TEST_DATABASE_URL"), "needs PostgreSQL test connection")
class PostgreSQLTests(AuthenticatedCase):
    def setUp(self) -> None:
        super().setUp()
        self.allow_fixture_actors()
        self.engine = isolated_postgresql(self)
        Base.metadata.create_all(self.engine)

        def test_session():
            with Session(self.engine, expire_on_commit=False) as db:
                yield db

        app.dependency_overrides[session] = test_session
        self.addCleanup(app.dependency_overrides.pop, session)
        self.class_starts = datetime.now(UTC) + timedelta(days=2)
        trainer = self.client.post("/api/trainers", headers=self.authorization("ADMIN", uuid4()), json={
            "full_name": "Linh", "specialization": "Yoga",
        })
        self.assertEqual(trainer.status_code, 201, trainer.text)
        self.trainer_id = trainer.json()["id"]
        room = self.client.post("/api/rooms", headers=self.authorization("ADMIN", uuid4()), json={
            "name": f"Studio {uuid4().hex[:6]}", "capacity": 20,
        })
        self.assertEqual(room.status_code, 201, room.text)
        self.room_id = room.json()["id"]

    def create_class(self, capacity: int = 1) -> str:
        response = self.client.post("/api/classes", headers=self.staff, json={
            "name": "Yoga",
            "trainer_id": self.trainer_id,
            "room_id": self.room_id,
            "starts_at": self.class_starts.isoformat(),
            "ends_at": (self.class_starts + timedelta(hours=1)).isoformat(),
            "capacity": capacity,
        })
        self.assertEqual(response.status_code, 201, response.text)
        return f"/api/classes/{response.json()['id']}"

    def _mock_entitlement(self, member_id=None, at=None, until=None) -> eligibility.Eligibility:
        now = at or datetime.now(UTC)
        return eligibility.Eligibility(
            member_id=member_id or self.member_id,
            eligible=True,
            checked_at=now,
            reason="ELIGIBLE",
            subscription_id=uuid4(),
            starts_at=now - timedelta(days=1),
            ends_at=(until or now) + timedelta(days=30),
            allows_gym=True,
            allows_group_classes=True,
            plan_name="Legacy",
            booking_advance_days=None,
            max_future_bookings=None,
            allows_waitlist=True,
            entitlement_version=2,
        )

    def test_final_spot_is_serialized_and_can_be_booked_after_cancel(self) -> None:
        route = self.create_class()
        second_member = self.authorization("MEMBER", uuid4())
        arrival = Barrier(2)

        def confirm_after_both_arrive(member_id, at, *_args, until=None, **_kwargs):
            arrival.wait(timeout=5)
            return self._mock_entitlement(member_id, at, until)

        def book(headers):
            return TestClient(app).post(f"{route}/book", headers=headers, json={})

        with patch.object(classes, "ensure_eligible", side_effect=confirm_after_both_arrive):
            with ThreadPoolExecutor(max_workers=2) as executor:
                responses = list(executor.map(book, (self.member, second_member)))

        self.assertEqual(sorted(r.status_code for r in responses), [201, 409])
        self.assertEqual(next(r for r in responses if r.status_code == 409).json()["error"]["code"], "CLASS_FULL")
        winner, loser = (self.member, second_member) if responses[0].status_code == 201 else (second_member, self.member)
        self.assertEqual(self.client.delete(f"{route}/book", headers=loser).status_code, 404)
        with patch.object(classes, "ensure_eligible", return_value=self._mock_entitlement()) as eligible:
            duplicate = book(winner)
            self.assertEqual(duplicate.json()["error"]["code"], "ALREADY_BOOKED")
            self.assertEqual(eligible.call_args.args[1], self.class_starts)
            self.assertEqual(self.client.delete(f"{route}/book", headers=winner).status_code, 204)
            self.assertEqual(self.client.delete(f"{route}/book", headers=winner).status_code, 204)
            self.assertEqual(book(loser).status_code, 201)

        listing = self.client.get(f"{route}/bookings", headers=self.staff).json()
        self.assertEqual(listing["total"], 2)
        self.assertEqual({row["status"] for row in listing["items"]}, {"BOOKED", "CANCELLED"})
        self.assertEqual(self.client.get(route).json()["booked_count"], 1)

    def test_availability_after_eligibility_uses_new_class_state(self) -> None:
        route = self.create_class()

        def update_schedule(member_id, at, *_args, until=None, **_kwargs):
            response = self.client.patch(route, headers=self.staff, json={
                "starts_at": (self.class_starts + timedelta(minutes=10)).isoformat(),
            })
            self.assertEqual(response.status_code, 200, response.text)
            return self._mock_entitlement(member_id, at, until)

        with patch.object(classes, "ensure_eligible", side_effect=update_schedule):
            response = self.client.post(f"{route}/book", headers=self.member)
        self.assertEqual(response.json()["error"]["code"], "CLASS_UNAVAILABLE")

        with patch.object(classes, "ensure_eligible", return_value=self._mock_entitlement()):
            self.assertEqual(self.client.post(f"{route}/book", headers=self.member).status_code, 201)
        self.assertEqual(self.client.delete(route, headers=self.staff).status_code, 204)
        self.assertEqual(self.client.get(route).status_code, 404)
        personal_history = self.client.get("/api/bookings/me", headers=self.member).json()
        self.assertEqual(personal_history["items"][0]["status"], "CANCELLED")

    def test_checkin_uses_vietnam_day_and_open_session_uniqueness(self) -> None:
        route = "/api/attendance/check-in"
        at = datetime(2026, 11, 27, 16, 59, 59, tzinfo=UTC)
        body = {"member_id": str(self.member_id)}
        with patch.object(attendance, "ensure_eligible") as eligible:
            with patch.object(attendance, "now_utc", side_effect=[at, at + timedelta(seconds=1)]):
                first, duplicate = [self.client.post(route, headers=self.staff, json=body) for _ in range(2)]
            self.assertEqual(first.status_code, 201, first.text)
            self.assertEqual(first.json()["status"], "OPEN")
            with patch.object(attendance, "now_utc", return_value=at):
                closed = self.client.post(f"/api/attendance/{first.json()['id']}/check-out", headers=self.staff)
            self.assertEqual(closed.status_code, 200, closed.text)
            with patch.object(attendance, "now_utc", return_value=at + timedelta(seconds=1)):
                tomorrow = self.client.post(route, headers=self.staff, json=body)
        self.assertEqual(eligible.call_args_list[0].args[:2], (self.member_id, at))
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(first.json()["staff_id"], str(self.staff_id))
        self.assertEqual(first.json()["local_date"], "2026-11-27")
        self.assertEqual(duplicate.json()["error"]["code"], "ALREADY_CHECKED_IN")
        self.assertEqual(tomorrow.status_code, 201, tomorrow.text)
        self.assertEqual(tomorrow.json()["local_date"], "2026-11-28")
        history = self.client.get("/api/attendance/me", headers=self.member).json()
        self.assertEqual(history["total"], 2)
        filtered = self.client.get("/api/attendance", params={"date": "2026-11-27"}, headers=self.staff).json()
        self.assertEqual(filtered["total"], 1)

    def test_failed_eligibility_writes_neither_type_of_record(self) -> None:
        route = self.create_class()
        for status, code in ((403, "MEMBERSHIP_REQUIRED"), (503, "MEMBERSHIP_UNAVAILABLE")):
            error = ApiError(status, code, "Test dependency response")
            with patch.object(classes, "ensure_eligible", side_effect=error), patch.object(attendance, "ensure_eligible", side_effect=error):
                self.assertEqual(self.client.post(f"{route}/book", headers=self.member).status_code, status)
                response = self.client.post("/api/attendance/check-in", headers=self.staff, json={
                    "member_id": str(self.member_id),
                })
                self.assertEqual(response.json()["error"]["code"], code)
        self.assertEqual(self.client.get("/api/bookings/me", headers=self.member).json()["total"], 0)
        self.assertEqual(self.client.get("/api/attendance/me", headers=self.member).json()["total"], 0)


@unittest.skipUnless(os.environ.get("BOOKING_TEST_DATABASE_URL"), "needs PostgreSQL test connection")
class BookingMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = isolated_postgresql(self)
        self.enterContext(patch("app.database.engine", return_value=self.engine))
        self.config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))

    def test_clean_migration_matches_current_models(self) -> None:
        command.upgrade(self.config, "head")
        command.check(self.config)

    def test_rc1_upgrade_preserves_legacy_rows_and_never_invents_checkout(self) -> None:
        command.upgrade(self.config, "0001_booking")
        member, staff, visit, booking = uuid4(), uuid4(), uuid4(), uuid4()
        course_a, course_b, course_c = uuid4(), uuid4(), uuid4()
        starts_at = datetime(2026, 11, 27, 8, tzinfo=UTC)
        ends_at = starts_at + timedelta(hours=1)
        booked_at = starts_at - timedelta(days=1)
        local_date = starts_at.date()
        with self.engine.begin() as db:
            db.execute(text("""
                INSERT INTO gym_classes (id, name, instructor, starts_at, ends_at, capacity, status)
                VALUES (:id, :name, :instructor, :starts_at, :ends_at, 4, :status)
            """), [
                {"id": course_a, "name": "Yoga", "instructor": "Linh", "starts_at": starts_at,
                 "ends_at": ends_at, "status": "SCHEDULED"},
                {"id": course_b, "name": "Pilates", "instructor": "Linh", "starts_at": ends_at,
                 "ends_at": ends_at + timedelta(hours=1), "status": "CANCELLED"},
                {"id": course_c, "name": "Boxing", "instructor": "LINH", "starts_at": starts_at,
                 "ends_at": ends_at, "status": "SCHEDULED"},
            ])
            db.execute(text("""
                INSERT INTO bookings (id, class_id, member_id, status, booked_at)
                VALUES (:id, :class_id, :member_id, 'BOOKED', :booked_at)
            """), {"id": booking, "class_id": course_a, "member_id": member, "booked_at": booked_at})
            db.execute(text("""
                INSERT INTO attendance_records (id, member_id, staff_id, checked_in_at, local_date)
                VALUES (:id, :member_id, :staff_id, :checked_in_at, :local_date)
            """), {"id": visit, "member_id": member, "staff_id": staff,
                    "checked_in_at": starts_at, "local_date": local_date})

        command.upgrade(self.config, "0004_gym_attendance_sessions")
        transitional_course = uuid4()
        with self.engine.begin() as db:
            db.execute(text("""
                INSERT INTO gym_classes (id, name, instructor, starts_at, ends_at, capacity, status)
                VALUES (:id, 'Cycle', 'Lan', :starts_at, :ends_at, 4, 'SCHEDULED')
            """), {"id": transitional_course, "starts_at": starts_at, "ends_at": ends_at})
        command.upgrade(self.config, "head")

        with self.engine.connect() as db:
            classes = {row.id: row for row in db.execute(text("""
                SELECT c.id, c.trainer_id, c.instructor, c.status, t.full_name
                FROM gym_classes c JOIN trainers t ON c.trainer_id = t.id
            """))}
            self.assertEqual(len(classes), 4)
            self.assertEqual(classes[course_a].trainer_id, classes[course_b].trainer_id)
            self.assertNotEqual(classes[course_a].trainer_id, classes[course_c].trainer_id)
            self.assertEqual(classes[course_b].status, "CANCELLED")
            self.assertEqual(classes[transitional_course].full_name, "Lan")
            self.assertTrue(all(row.instructor == row.full_name for row in classes.values()))
            self.assertEqual(db.execute(text("""
                SELECT status, booked_at, attended_at, marked_at FROM bookings WHERE id = :id
            """), {"id": booking}).one(), ("BOOKED", booked_at, None, None))
            self.assertEqual(db.execute(text("""
                SELECT legacy_record, checked_in_at, checked_out_at, check_out_staff_id
                FROM attendance_records WHERE id = :id
            """), {"id": visit}).one(), (True, starts_at, None, None))

        with Session(self.engine) as db, db.begin():
            new_record = Attendance(member_id=member, staff_id=staff, checked_in_at=starts_at, local_date=local_date)
            db.add(new_record)
            db.flush()
            self.assertFalse(new_record.legacy_record)


if __name__ == "__main__":
    unittest.main()
