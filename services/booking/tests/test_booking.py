import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app import attendance, classes, eligibility, security
from app.database import Base, session
from app.errors import ApiError
from app.main import app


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
        self.staff_id, self.member_id = uuid4(), uuid4()
        self.staff = self.authorization("STAFF", self.staff_id)
        self.member = self.authorization("MEMBER", self.member_id)

    def authorization(self, role: str, user_id: UUID, **overrides) -> dict[str, str]:
        claims = {
            "sub": str(user_id),
            "role": role,
            "iss": "gymflow-membership",
            "aud": "gymflow-api",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
            **overrides,
        }
        return {"Authorization": f"Bearer {jwt.encode(claims, self.key, algorithm='RS256')}"}


class ContractTests(AuthenticatedCase):
    def setUp(self) -> None:
        super().setUp()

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
        }), patch.object(eligibility.httpx, "get") as get:
            route = f"/internal/members/{self.member_id}/eligibility"
            get.return_value = httpx.Response(200, request=httpx.Request("GET", f"http://membership:8000{route}"), json={
                "member_id": str(self.member_id), "eligible": False, "checked_at": at.isoformat(),
            })
            with self.assertRaises(ApiError) as denied:
                eligibility.ensure_eligible(self.member_id, at, "booking-test")
            self.assertEqual(denied.exception.code, "MEMBERSHIP_REQUIRED")
            self.assertEqual(get.call_args.args, (f"http://membership:8000{route}",))
            self.assertEqual(get.call_args.kwargs["params"], {"at": at.isoformat()})
            self.assertEqual(get.call_args.kwargs["headers"], {
                "X-Service-Token": "booking-test-token", "X-Correlation-ID": "booking-test",
            })
            get.side_effect = httpx.ReadTimeout("timeout")
            with self.assertRaises(ApiError) as unavailable:
                eligibility.ensure_eligible(self.member_id, at, "booking-test")
            self.assertEqual(unavailable.exception.code, "MEMBERSHIP_UNAVAILABLE")


@unittest.skipUnless(os.environ.get("BOOKING_TEST_DATABASE_URL"), "needs PostgreSQL test connection")
class PostgreSQLTests(AuthenticatedCase):
    def setUp(self) -> None:
        super().setUp()
        url = os.environ["BOOKING_TEST_DATABASE_URL"]
        schema = f"booking_test_{uuid4().hex}"
        admin = create_engine(url)
        self.addCleanup(admin.dispose)
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))

        def drop_test_schema() -> None:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))

        self.addCleanup(drop_test_schema)
        engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)

        def test_session():
            with Session(engine, expire_on_commit=False) as db:
                yield db

        app.dependency_overrides[session] = test_session
        self.addCleanup(app.dependency_overrides.pop, session)
        self.class_starts = datetime.now(UTC) + timedelta(days=2)

    def create_class(self, capacity: int = 1) -> str:
        response = self.client.post("/api/classes", headers=self.staff, json={
            "name": "Yoga",
            "instructor": "Linh",
            "starts_at": self.class_starts.isoformat(),
            "ends_at": (self.class_starts + timedelta(hours=1)).isoformat(),
            "capacity": capacity,
        })
        self.assertEqual(response.status_code, 201, response.text)
        return f"/api/classes/{response.json()['id']}"

    def test_final_spot_is_serialized_and_can_be_booked_after_cancel(self) -> None:
        route = self.create_class()
        second_member = self.authorization("MEMBER", uuid4())
        arrival = Barrier(2)

        def confirm_after_both_arrive(*_):
            arrival.wait(timeout=5)

        def book(headers):
            return TestClient(app).post(f"{route}/book", headers=headers, json={})

        with patch.object(classes, "ensure_eligible", side_effect=confirm_after_both_arrive):
            with ThreadPoolExecutor(max_workers=2) as executor:
                responses = list(executor.map(book, (self.member, second_member)))

        self.assertEqual(sorted(r.status_code for r in responses), [201, 409])
        self.assertEqual(next(r for r in responses if r.status_code == 409).json()["error"]["code"], "CLASS_FULL")
        winner, loser = (self.member, second_member) if responses[0].status_code == 201 else (second_member, self.member)
        self.assertEqual(self.client.delete(f"{route}/book", headers=loser).status_code, 404)
        with patch.object(classes, "ensure_eligible") as eligible:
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

        def update_schedule(*_):
            response = self.client.patch(route, headers=self.staff, json={
                "starts_at": (self.class_starts + timedelta(minutes=10)).isoformat(),
            })
            self.assertEqual(response.status_code, 200, response.text)

        with patch.object(classes, "ensure_eligible", side_effect=update_schedule):
            response = self.client.post(f"{route}/book", headers=self.member)
        self.assertEqual(response.json()["error"]["code"], "CLASS_UNAVAILABLE")

        with patch.object(classes, "ensure_eligible"):
            self.assertEqual(self.client.post(f"{route}/book", headers=self.member).status_code, 201)
        self.assertEqual(self.client.delete(route, headers=self.staff).status_code, 204)
        self.assertEqual(self.client.get(route).status_code, 404)
        personal_history = self.client.get("/api/bookings/me", headers=self.member).json()
        self.assertEqual(personal_history["items"][0]["status"], "CANCELLED")

    def test_checkin_deduplicates_by_vietnam_day(self) -> None:
        route = "/api/attendance/check-in"
        at = datetime(2026, 11, 27, 16, 59, 59, tzinfo=UTC)
        body = {"member_id": str(self.member_id)}
        with patch.object(attendance, "ensure_eligible") as eligible:
            with patch.object(attendance, "now_utc", side_effect=[at, at, at + timedelta(seconds=1)]):
                first, duplicate, tomorrow = [self.client.post(route, headers=self.staff, json=body) for _ in range(3)]
        self.assertEqual(eligible.call_args_list[0].args[:2], (self.member_id, at))
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(first.json()["staff_id"], str(self.staff_id))
        self.assertEqual(first.json()["local_date"], "2026-11-27")
        self.assertEqual(duplicate.json()["error"]["code"], "ALREADY_CHECKED_IN")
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


if __name__ == "__main__":
    unittest.main()
