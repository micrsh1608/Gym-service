from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import make_engine
from app.models import Plan, ProcessedEvent, Subscription, User, as_utc
from app.schemas import PurchaseView


ALEMBIC = Path(__file__).resolve().parents[1] / "alembic.ini"


@pytest.fixture
def migration_database(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'membership-schema.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    engine = make_engine(url)
    try:
        yield Config(str(ALEMBIC)), engine
    finally:
        engine.dispose()


def test_rc1_profile_and_purchase_backfill(migration_database):
    config, engine = migration_database
    command.upgrade(config, "0001_membership")
    member, staff, plan, paid, pending, order, event, key = (uuid4() for _ in range(8))
    start = datetime(2026, 11, 25, tzinfo=UTC)
    end = start + timedelta(days=30)

    with engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO users (id, email, password_hash, display_name, role, is_active, created_at)
            VALUES (:id, :email, 'test fixture', :role, :role, true, :created)
        """), [
            {"id": member.hex, "email": "legacy-member@gymflow.test", "role": "MEMBER", "created": start},
            {"id": staff.hex, "email": "legacy-staff@gymflow.test", "role": "STAFF", "created": start},
        ])
        connection.execute(text("""
            INSERT INTO membership_plans (id, name, amount_vnd, duration_days, is_active)
            VALUES (:id, 'Gói lịch sử', 300000, 30, true)
        """), {"id": plan.hex})
        connection.execute(text("""
            INSERT INTO subscriptions (id, member_id, plan_id, idempotency_key, plan_name_snapshot, amount_vnd,
                currency, duration_days, payment_status, payment_order_id, starts_at, ends_at, created_at)
            VALUES (:id, :member, :plan, :key, 'Gói lịch sử', 300000, 'VND', 30,
                :status, :order_id, :starts_at, :ends_at, :created)
        """), [
            {"id": paid.hex, "member": member.hex, "plan": plan.hex, "key": paid.hex, "status": "PAID",
             "order_id": order.hex, "starts_at": start, "ends_at": end, "created": start},
            {"id": pending.hex, "member": member.hex, "plan": plan.hex, "key": key.hex, "status": "PENDING_PAYMENT",
             "order_id": None, "starts_at": None, "ends_at": None, "created": start},
        ])
        connection.execute(text("""
            INSERT INTO processed_events (event_id, subscription_id, processed_at)
            VALUES (:event_id, :subscription_id, :processed_at)
        """), {"event_id": event.hex, "subscription_id": paid.hex, "processed_at": start})

    command.upgrade(config, "head")
    with Session(engine) as database:
        legacy = database.get(User, member)
        assert legacy.member_code == "GF000001" and legacy.token_version == 1 and legacy.is_active
        assert as_utc(legacy.updated_at) == as_utc(legacy.created_at) == start
        assert database.get(User, staff).member_code is None
        old_plan = database.get(Plan, plan)
        assert old_plan.allows_gym and old_plan.allows_group_classes
        assert old_plan.booking_advance_days == 7 and old_plan.max_future_bookings == 3 and old_plan.allows_waitlist
        paid_purchase = database.get(Subscription, paid)
        assert paid_purchase.payment_method == "LEGACY" and paid_purchase.payment_order_id == order
        assert paid_purchase.created_by == member
        assert paid_purchase.allows_gym_snapshot and paid_purchase.allows_classes_snapshot
        # Legacy sold contracts must NOT be retroactively capped.
        assert paid_purchase.booking_advance_days_snapshot is None
        assert paid_purchase.max_future_bookings_snapshot is None
        assert paid_purchase.allows_waitlist_snapshot is True
        assert paid_purchase.fulfillment_status == "FULFILLED"
        assert as_utc(paid_purchase.starts_at) == start and as_utc(paid_purchase.ends_at) == end
        pending_purchase = database.get(Subscription, pending)
        assert pending_purchase.idempotency_key == key
        assert pending_purchase.fulfillment_status == "PENDING"
        assert database.get(ProcessedEvent, event).event_type == "payment.succeeded"
        assert PurchaseView.from_subscription(paid_purchase, start).status == "ACTIVE"

        new_member = User(email="new-schema@gymflow.test", display_name="Mới", password_hash="test fixture")
        database.add(new_member)
        database.commit()
        assert new_member.member_code == "GF000002"

    assert {tuple(fk["constrained_columns"]) for fk in inspect(engine).get_foreign_keys("subscriptions")} == {
        ("member_id",), ("plan_id",), ("created_by",), ("upgrade_target_subscription_id",),
    }


def test_clean_schema_enforces_benefits_and_terminal_window(migration_database):
    config, engine = migration_database
    command.upgrade(config, "head")
    with Session(engine) as database:
        invalid = Plan(name="Không hợp lệ", amount_vnd=1, duration_days=1, allows_gym=False, allows_group_classes=True)
        database.add(invalid)
        with pytest.raises(IntegrityError, match=r"ck_plans_(active_)?benefits"):
            database.commit()
        database.rollback()

        invalid_inactive = Plan(
            name="Không hợp lệ 2", amount_vnd=1, duration_days=1, is_active=False, allows_gym=False, allows_group_classes=True
        )
        database.add(invalid_inactive)
        with pytest.raises(IntegrityError, match="ck_plans_benefits"):
            database.commit()
        database.rollback()

        invalid_ent = Plan(
            name="Quota sai", amount_vnd=1, duration_days=1, allows_gym=True, allows_group_classes=False,
            booking_advance_days=7, max_future_bookings=3, allows_waitlist=False,
        )
        database.add(invalid_ent)
        with pytest.raises(IntegrityError, match="ck_plans_class_entitlements"):
            database.commit()
        database.rollback()

        member = User(email="schema-member@gymflow.test", display_name="Hội viên", password_hash="test fixture")
        plan = Plan(name="Gym", amount_vnd=350_000, duration_days=30, allows_group_classes=False)
        database.add_all([member, plan])
        database.flush()
        assert member.member_code == "GF000001"
        purchase = Subscription(member_id=member.id, plan_id=plan.id, idempotency_key=uuid4(),
                                plan_name_snapshot=plan.name, amount_vnd=plan.amount_vnd,
                                duration_days=plan.duration_days, payment_method="CASH",
                                allows_classes_snapshot=False)
        database.add(purchase)
        database.commit()
        assert purchase.created_by == member.id
        purchase.payment_status = "CANCELLED"
        with pytest.raises(IntegrityError, match="ck_subscriptions_cancellation_time"):
            database.commit()
        database.rollback()

        now = datetime.now(UTC)
        purchase.payment_status = "CANCELLED"
        purchase.cancelled_at = now
        purchase.failure_reason = "CANCELLED_BY_CASHIER"
        database.commit()
        result = PurchaseView.from_subscription(purchase, now)
        assert result.status == result.payment_status == "CANCELLED"
        assert result.payment_method == "CASH" and not result.allows_classes_snapshot
        assert result.cancelled_at == now and result.starts_at is None and result.ends_at is None
