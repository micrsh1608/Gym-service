import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from app import consumer, payment_events
from app.database import make_engine
from app.models import Base, Plan, ProcessedEvent, Subscription, User, as_utc
from app.payment_events import (
    PaymentSucceeded, PaymentSucceededData, RejectedPaymentEvent, activate_subscription, payment_event_adapter,
)


@pytest.fixture
def database(tmp_path, monkeypatch):
    engine = make_engine(f"sqlite+pysqlite:///{(tmp_path / 'events.db').as_posix()}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    now = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)
    monkeypatch.setattr(payment_events, "utc_now", lambda: now)
    with sessions.begin() as session:
        member = User(email="event-test@example.org", display_name="Test Member", password_hash="fixture")
        plan = Plan(name="Short plan", amount_vnd=250_000, duration_days=30)
        session.add_all([member, plan])
    yield SimpleNamespace(sessions=sessions, now=now, member=member, plan=plan)
    engine.dispose()


def add_purchase(database, *, linked=False, starts_at=None, ends_at=None):
    with database.sessions.begin() as session:
        purchase = Subscription(
            member_id=database.member.id,
            plan_id=database.plan.id,
            idempotency_key=uuid4(),
            plan_name_snapshot=database.plan.name,
            amount_vnd=database.plan.amount_vnd,
            duration_days=database.plan.duration_days,
            payment_status="PAID" if starts_at is not None else "PENDING_PAYMENT",
            starts_at=starts_at,
            ends_at=ends_at,
            payment_order_id=uuid4() if linked else None,
        )
        session.add(purchase)
    return purchase


def make_event(database, purchase):
    return PaymentSucceeded(
        event_id=uuid4(),
        event_type="payment.succeeded",
        schema_version=1,
        occurred_at=database.now,
        correlation_id=uuid4(),
        data=PaymentSucceededData(
            payment_order_id=purchase.payment_order_id or uuid4(),
            subscription_id=purchase.id,
            member_id=purchase.member_id,
            plan_id=purchase.plan_id,
            amount_vnd=purchase.amount_vnd,
            currency="VND",
            provider="MOCK",
            paid_at=database.now,
        ),
    )


def processed_count(session):
    return session.scalar(select(func.count()).select_from(ProcessedEvent))


def test_activation_links_unlinked_purchase_and_keeps_snapshot(database):
    purchase = add_purchase(database)
    event = make_event(database, purchase)
    with database.sessions.begin() as session:
        plan = session.get(Plan, database.plan.id)
        plan.amount_vnd = 800_000
        plan.duration_days = 90
        plan.is_active = False

    assert activate_subscription(database.sessions, event) == "activated"
    with database.sessions() as session:
        row = session.get(Subscription, purchase.id)
        assert row.payment_status == "PAID" and row.payment_order_id == event.data.payment_order_id
        assert as_utc(row.starts_at) == database.now
        assert as_utc(row.ends_at) == database.now + timedelta(days=30)
        assert row.amount_vnd == 250_000 and row.duration_days == 30
        assert session.get(ProcessedEvent, event.event_id).subscription_id == row.id


def test_duplicate_event_and_duplicate_order_do_not_extend_membership(database):
    purchase = add_purchase(database, linked=True)
    event = make_event(database, purchase)
    assert activate_subscription(database.sessions, event) == "activated"
    assert activate_subscription(database.sessions, event) == "duplicate"
    assert activate_subscription(database.sessions, event.model_copy(update={"event_id": uuid4()})) == "duplicate"
    with database.sessions() as session:
        row = session.get(Subscription, purchase.id)
        assert as_utc(row.ends_at) == database.now + timedelta(days=30)
        assert processed_count(session) == 2

    another_purchase = add_purchase(database, linked=True)
    another_payment = make_event(database, another_purchase).model_copy(update={"event_id": event.event_id})
    with pytest.raises(RejectedPaymentEvent, match="event_id_already_used"):
        activate_subscription(database.sessions, another_payment)
    with database.sessions() as session:
        assert session.get(Subscription, another_purchase.id).payment_status == "PENDING_PAYMENT"


def test_renewal_ranges_are_contiguous_through_scheduled_subscriptions(database):
    existing_end = database.now + timedelta(days=12)
    add_purchase(database, starts_at=existing_end - timedelta(days=30), ends_at=existing_end)
    first = add_purchase(database, linked=True)
    second = add_purchase(database, linked=True)
    assert activate_subscription(database.sessions, make_event(database, first)) == "activated"
    assert activate_subscription(database.sessions, make_event(database, second)) == "activated"
    with database.sessions() as session:
        first = session.get(Subscription, first.id)
        second = session.get(Subscription, second.id)
        assert as_utc(first.starts_at) == existing_end
        assert as_utc(first.ends_at) == existing_end + timedelta(days=30)
        assert second.starts_at == first.ends_at
        assert as_utc(second.ends_at) == existing_end + timedelta(days=60)


def test_expired_subscription_does_not_backdate_activation(database):
    expired_end = database.now - timedelta(days=3)
    add_purchase(database, starts_at=expired_end - timedelta(days=30), ends_at=expired_end)
    purchase = add_purchase(database)
    assert activate_subscription(database.sessions, make_event(database, purchase)) == "activated"
    with database.sessions() as session:
        assert as_utc(session.get(Subscription, purchase.id).starts_at) == database.now


@pytest.mark.parametrize("field", ["amount_vnd", "plan_id", "payment_order_id"])
def test_snapshot_mismatch_leaves_purchase_and_event_unchanged(database, field):
    purchase = add_purchase(database, linked=True)
    event = make_event(database, purchase)
    value = event.data.amount_vnd + 1 if field == "amount_vnd" else uuid4()
    invalid_data = event.data.model_copy(update={field: value})
    with pytest.raises(RejectedPaymentEvent, match="snapshot_mismatch"):
        activate_subscription(database.sessions, event.model_copy(update={"data": invalid_data}))
    with database.sessions() as session:
        assert session.get(Subscription, purchase.id).payment_status == "PENDING_PAYMENT"
        assert processed_count(session) == 0


def test_known_method_mismatch_cannot_activate_purchase(database):
    purchase = add_purchase(database, linked=True)
    with database.sessions.begin() as session:
        session.get(Subscription, purchase.id).payment_method = "CASH"
    with pytest.raises(RejectedPaymentEvent, match="snapshot_mismatch"):
        activate_subscription(database.sessions, make_event(database, purchase))
    with database.sessions() as session:
        assert session.get(Subscription, purchase.id).payment_status == "PENDING_PAYMENT"
        assert processed_count(session) == 0


def terminal_event(succeeded, name, timestamp):
    return payment_event_adapter.validate_python({
        **succeeded.model_dump(exclude={"data"}),
        "event_id": uuid4(),
        "event_type": name,
        "data": {
            **succeeded.data.model_dump(exclude={"paid_at"}),
            timestamp: succeeded.data.paid_at,
            "reason": "TERMINAL_FOR_TEST",
        },
    })


@pytest.mark.parametrize(("name", "timestamp", "outcome", "status"), [
    ("payment.failed", "failed_at", "failed", "PAYMENT_FAILED"),
    ("payment.cancelled", "cancelled_at", "cancelled", "CANCELLED"),
])
def test_terminal_events_do_not_grant_access_and_contradictory_success_is_rejected(database, name, timestamp, outcome, status):
    purchase = add_purchase(database)
    succeeded = make_event(database, purchase)
    terminal = terminal_event(succeeded, name, timestamp)
    assert activate_subscription(database.sessions, terminal) == outcome
    assert activate_subscription(database.sessions, terminal) == "duplicate"
    with pytest.raises(RejectedPaymentEvent, match="terminal_status_conflict"):
        activate_subscription(database.sessions, succeeded)
    with database.sessions() as session:
        row = session.get(Subscription, purchase.id)
        assert row.payment_status == status and row.payment_order_id == succeeded.data.payment_order_id
        assert row.starts_at is None and row.ends_at is None and row.failure_reason == "TERMINAL_FOR_TEST"
        assert (row.cancelled_at is not None) == (status == "CANCELLED")
        assert session.get(ProcessedEvent, terminal.event_id).event_type == name
        assert processed_count(session) == 1


def test_late_failure_is_acked_without_downgrade_even_for_locked_member(database):
    purchase = add_purchase(database)
    with database.sessions.begin() as session:
        session.get(User, database.member.id).is_active = False
    succeeded = make_event(database, purchase)
    assert activate_subscription(database.sessions, succeeded) == "activated"
    late_failure = terminal_event(succeeded, "payment.failed", "failed_at")
    message = make_delivery(late_failure)
    asyncio.run(consumer.consume_delivery(message, database.sessions, SimpleNamespace(publish=AsyncMock())))
    message.ack.assert_awaited_once_with()
    with database.sessions() as session:
        row = session.get(Subscription, purchase.id)
        assert row.payment_status == "PAID" and as_utc(row.ends_at) == database.now + timedelta(days=30)
        assert session.get(ProcessedEvent, late_failure.event_id).event_type == "payment.failed"


def make_delivery(event, *, body=None, headers=None):
    return SimpleNamespace(
        body=body if body is not None else event.model_dump_json().encode(),
        message_id=str(event.event_id),
        headers={} if headers is None else headers,
        ack=AsyncMock(),
        reject=AsyncMock(),
    )


def test_success_ack_occurs_after_transaction_commit(database):
    purchase = add_purchase(database)
    event = make_event(database, purchase)
    message = make_delivery(event)

    async def verify_committed():
        with database.sessions() as session:
            assert session.get(Subscription, purchase.id).payment_status == "PAID"
            assert session.get(ProcessedEvent, event.event_id).subscription_id == purchase.id

    message.ack.side_effect = verify_committed
    asyncio.run(consumer.consume_delivery(message, database.sessions, SimpleNamespace(publish=AsyncMock())))
    message.ack.assert_awaited_once_with()
    message.reject.assert_not_awaited()


def test_malformed_and_mismatching_deliveries_go_to_dead_letter(database):
    purchase = add_purchase(database)
    event = make_event(database, purchase)
    mismatch = event.model_copy(update={"data": event.data.model_copy(update={"amount_vnd": 900_000})})
    malformed = make_delivery(event, body=b"not json")
    bad_schema = make_delivery(event.model_copy(update={"schema_version": 2}))
    invalid_snapshot = make_delivery(mismatch)
    exchange = SimpleNamespace(publish=AsyncMock())
    for message in (malformed, bad_schema, invalid_snapshot):
        asyncio.run(consumer.consume_delivery(message, database.sessions, exchange))
        message.reject.assert_awaited_once_with(requeue=False)
        message.ack.assert_not_awaited()
    exchange.publish.assert_not_awaited()


def test_transient_failure_retries_only_after_broker_confirmation(database, monkeypatch):
    event = make_event(database, add_purchase(database))
    message = make_delivery(event)

    def unavailable(sessions, event):
        raise SQLAlchemyError("temporarily unavailable")

    async def publish(retry_message, *, routing_key, mandatory, timeout):
        message.ack.assert_not_awaited()
        assert retry_message.body == message.body
        assert retry_message.message_id == message.message_id
        assert retry_message.headers[consumer.RETRY_COUNT_HEADER] == 1
        assert routing_key == consumer.retry_queue_name(consumer.RETRY_DELAYS_MS[0])
        assert mandatory
        return True

    monkeypatch.setattr(consumer, "activate_subscription", unavailable)
    exchange = SimpleNamespace(publish=AsyncMock(side_effect=publish))
    asyncio.run(consumer.consume_delivery(message, database.sessions, exchange))
    message.ack.assert_awaited_once_with()

    unknown = make_delivery(event)
    unconfirmed = SimpleNamespace(publish=AsyncMock(return_value=False))
    with pytest.raises(ConnectionError, match="did not confirm"):
        asyncio.run(consumer.consume_delivery(unknown, database.sessions, unconfirmed))
    unknown.ack.assert_not_awaited()
    unknown.reject.assert_not_awaited()

    exhausted = make_delivery(event, headers={consumer.RETRY_COUNT_HEADER: len(consumer.RETRY_DELAYS_MS)})
    asyncio.run(consumer.consume_delivery(exhausted, database.sessions, exchange))
    exhausted.reject.assert_awaited_once_with(requeue=False)
    exhausted.ack.assert_not_awaited()


def test_addon_review_required_acks_without_retry_and_renewal_ignores_addon_window(database):
    # Create a second user and an active target belonging to the OTHER user (wrong-member target).
    with database.sessions.begin() as session:
        other_member = User(email="other-member@example.org", display_name="Other", password_hash="fixture")
        session.add(other_member)
        session.flush()
        other_target = Subscription(
            member_id=other_member.id,
            plan_id=database.plan.id,
            idempotency_key=uuid4(),
            plan_name_snapshot="Basic",
            amount_vnd=300_000,
            duration_days=30,
            payment_status="PAID",
            fulfillment_status="FULFILLED",
            allows_gym_snapshot=True,
            allows_classes_snapshot=False,
            booking_advance_days_snapshot=0,
            max_future_bookings_snapshot=0,
            allows_waitlist_snapshot=False,
            starts_at=database.now - timedelta(days=5),
            ends_at=database.now + timedelta(days=25),
            payment_order_id=uuid4(),
        )
        session.add(other_target)
        session.flush()
        bad_addon = Subscription(
            member_id=database.member.id,
            plan_id=database.plan.id,
            idempotency_key=uuid4(),
            plan_name_snapshot="Basic + Lớp nhóm",
            amount_vnd=50_000,
            duration_days=25,
            payment_method="MOCK",
            payment_status="PENDING_PAYMENT",
            fulfillment_status="PENDING",
            allows_gym_snapshot=True,
            allows_classes_snapshot=True,
            booking_advance_days_snapshot=7,
            max_future_bookings_snapshot=3,
            allows_waitlist_snapshot=True,
            upgrade_target_subscription_id=other_target.id,
            payment_order_id=uuid4(),
        )
        session.add(bad_addon)

    event = make_event(database, bad_addon)
    message = make_delivery(event)
    exchange = SimpleNamespace(publish=AsyncMock())
    asyncio.run(consumer.consume_delivery(message, database.sessions, exchange))
    # Consumer MUST ACK after committing REQUIRES_REVIEW (no retry storm, no DLQ!).
    message.ack.assert_awaited_once_with()
    message.reject.assert_not_awaited()
    exchange.publish.assert_not_awaited()

    with database.sessions() as session:
        row = session.get(Subscription, bad_addon.id)
        assert row.payment_status == "PAID"
        assert row.fulfillment_status == "REQUIRES_REVIEW"
        assert row.fulfillment_reason == "ADDON_TARGET_INVALID"
        assert row.starts_at is None and row.ends_at is None

    # Verify renewal latest_end strictly ignores add-on rows even if an add-on existed.
    base_end = database.now + timedelta(days=10)
    with database.sessions.begin() as session:
        base_sub = Subscription(
            member_id=database.member.id,
            plan_id=database.plan.id,
            idempotency_key=uuid4(),
            plan_name_snapshot="Basic",
            amount_vnd=300_000,
            duration_days=30,
            payment_status="PAID",
            fulfillment_status="FULFILLED",
            allows_gym_snapshot=True,
            allows_classes_snapshot=False,
            booking_advance_days_snapshot=0,
            max_future_bookings_snapshot=0,
            allows_waitlist_snapshot=False,
            starts_at=database.now - timedelta(days=20),
            ends_at=base_end,
            payment_order_id=uuid4(),
        )
        session.add(base_sub)
        session.flush()
        addon_sub = Subscription(
            member_id=database.member.id,
            plan_id=database.plan.id,
            idempotency_key=uuid4(),
            plan_name_snapshot="Basic + Lớp nhóm",
            amount_vnd=50_000,
            duration_days=10,
            payment_status="PAID",
            fulfillment_status="FULFILLED",
            allows_gym_snapshot=True,
            allows_classes_snapshot=True,
            booking_advance_days_snapshot=7,
            max_future_bookings_snapshot=3,
            allows_waitlist_snapshot=True,
            upgrade_target_subscription_id=base_sub.id,
            starts_at=database.now,
            ends_at=base_end + timedelta(days=90),  # Synthetic anomalous end to prove latest_end excludes add-ons!
            payment_order_id=uuid4(),
        )
        session.add(addon_sub)

    renewal = add_purchase(database, linked=True)
    assert activate_subscription(database.sessions, make_event(database, renewal)) == "activated"
    with database.sessions() as session:
        renewed = session.get(Subscription, renewal.id)
        assert as_utc(renewed.starts_at) == base_end
        assert as_utc(renewed.ends_at) == base_end + timedelta(days=30)
