"""Booking local transactional outbox and RabbitMQ topic publisher for GF207/GF208 notifications."""

import asyncio
from datetime import UTC, datetime, timedelta
import json
import logging
from typing import Any
from uuid import uuid4

import aio_pika
from pamqp.commands import Basic
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .models import BookingOutboxEvent


logger = logging.getLogger("gymflow.booking_outbox")

EXCHANGE_NAME = "gymflow.events"
BACKOFF_SECONDS = (2, 5, 15, 30, 60)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def enqueue_booking_event(
    db: Session,
    *,
    event_type: str,
    dedup_key: str,
    correlation_id: str,
    data: dict[str, Any],
    occurred_at: datetime | None = None,
) -> None:
    """Insert an idempotent outbox event inside the caller's existing DB transaction."""
    now = occurred_at or _utc_now()
    event_id = uuid4()
    envelope = {
        "event_id": str(event_id),
        "event_type": event_type,
        "schema_version": 1,
        "dedup_key": dedup_key[:160],
        "occurred_at": now.astimezone(UTC).isoformat(),
        "correlation_id": correlation_id,
        "data": data,
    }
    db.execute(
        insert(BookingOutboxEvent)
        .values(
            id=event_id,
            event_type=event_type[:64],
            dedup_key=dedup_key[:160],
            correlation_id=correlation_id[:64],
            payload=envelope,
            attempts=0,
            next_attempt_at=now,
            created_at=now,
        )
        .on_conflict_do_nothing(constraint="uq_booking_outbox_dedup_key")
    )


async def _publish_batch_async(rabbitmq_url: str, rows: list[tuple[Any, str, str, dict[str, Any]]]) -> list[tuple[Any, bool, str | None]]:
    results: list[tuple[Any, bool, str | None]] = []
    connection = await aio_pika.connect(rabbitmq_url, timeout=5)
    try:
        channel = await connection.channel(publisher_confirms=True)
        exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True)
        for row_id, event_type, correlation_id, payload in rows:
            try:
                msg = aio_pika.Message(
                    body=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
                    content_type="application/json",
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                    message_id=str(row_id),
                    correlation_id=correlation_id,
                    type=event_type,
                )
                confirmation = await exchange.publish(msg, routing_key=event_type, timeout=5)
                if confirmation is True or isinstance(confirmation, Basic.Ack):
                    results.append((row_id, True, None))
                else:
                    results.append((row_id, False, "BROKER_NACK"))
            except Exception as exc:
                results.append((row_id, False, type(exc).__name__))
    finally:
        await connection.close()
    return results


def publish_due_booking_events(db_engine, rabbitmq_url: str, *, batch_size: int = 25) -> int:
    """Publish pending outbox rows to RabbitMQ with exponential backoff on broker outage."""
    if not rabbitmq_url:
        return 0
    now = _utc_now()
    with Session(db_engine, expire_on_commit=False) as db:
        with db.begin():
            pending = list(
                db.scalars(
                    select(BookingOutboxEvent)
                    .where(
                        BookingOutboxEvent.published_at.is_(None),
                        BookingOutboxEvent.next_attempt_at <= now,
                    )
                    .order_by(BookingOutboxEvent.created_at.asc(), BookingOutboxEvent.id.asc())
                    .limit(batch_size)
                ).all()
            )
            batch = [(row.id, row.event_type, row.correlation_id, row.payload) for row in pending]
    if not batch:
        return 0

    try:
        outcomes = asyncio.run(_publish_batch_async(rabbitmq_url, batch))
    except Exception as exc:
        err_name = type(exc).__name__
        logger.warning("booking_outbox_broker_unavailable error=%s batch=%d", err_name, len(batch))
        with Session(db_engine, expire_on_commit=False) as db:
            with db.begin():
                for row_id, _, _, _ in batch:
                    row = db.scalar(
                        select(BookingOutboxEvent).where(BookingOutboxEvent.id == row_id).with_for_update()
                    )
                    if row is not None and row.published_at is None:
                        row.attempts += 1
                        delay = BACKOFF_SECONDS[min(row.attempts - 1, len(BACKOFF_SECONDS) - 1)]
                        row.next_attempt_at = _utc_now() + timedelta(seconds=delay)
                        row.last_error = err_name[:200]
        return 0

    published_count = 0
    done_now = _utc_now()
    with Session(db_engine, expire_on_commit=False) as db:
        with db.begin():
            for row_id, ok, err in outcomes:
                row = db.scalar(
                    select(BookingOutboxEvent).where(BookingOutboxEvent.id == row_id).with_for_update()
                )
                if row is None or row.published_at is not None:
                    continue
                row.attempts += 1
                if ok:
                    row.published_at = done_now
                    row.last_error = None
                    published_count += 1
                else:
                    delay = BACKOFF_SECONDS[min(row.attempts - 1, len(BACKOFF_SECONDS) - 1)]
                    row.next_attempt_at = done_now + timedelta(seconds=delay)
                    row.last_error = (err or "PUBLISH_FAILED")[:200]
    return published_count
