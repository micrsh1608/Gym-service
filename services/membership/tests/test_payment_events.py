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
from app.payment_events import PaymentSucceeded, PaymentSucceededData, RejectedPaymentEvent, activate_subscription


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
