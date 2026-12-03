import asyncio
import json
import logging
from datetime import timedelta

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractExchange
from aio_pika.exceptions import AMQPError, ChannelInvalidStateError, PublishError
from pamqp.commands import Basic
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from .config import Settings
from .db import make_session_factory, utcnow
from .models import OutboxEvent
from .orders import PAYMENT_EVENTS

EXCHANGE_NAME = "gymflow.events"
QUEUE_NAME = "membership.payment-succeeded"
DEAD_LETTER_QUEUE = f"{QUEUE_NAME}.dlq"
log = logging.getLogger(__name__)


async def declare_topology(channel: AbstractChannel) -> AbstractExchange:
    exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True)
    await channel.declare_queue(DEAD_LETTER_QUEUE, durable=True)
    queue = await channel.declare_queue(
        QUEUE_NAME,
        durable=True,
        arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": DEAD_LETTER_QUEUE},
    )
    for routing_key in PAYMENT_EVENTS:
        await queue.bind(exchange, routing_key=routing_key)
    return exchange


async def publish_one(session_factory: sessionmaker, exchange: AbstractExchange) -> bool:
    reconnect_error = None
    with session_factory.begin() as session:
        query = (
            select(OutboxEvent)
            .where(OutboxEvent.published_at.is_(None), OutboxEvent.next_retry_at <= utcnow())
            .order_by(OutboxEvent.created_at, OutboxEvent.event_id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        event = session.scalar(query)
        if event is None:
            return False

        message = aio_pika.Message(
            json.dumps(event.payload, separators=(",", ":")).encode("utf-8"),
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=str(event.event_id),
            correlation_id=event.payload["correlation_id"],
            type=event.event_type,
        )
        event.attempts += 1
        try:
            confirmation = await exchange.publish(message, routing_key=event.event_type, mandatory=True, timeout=5)
        except (AMQPError, ChannelInvalidStateError, ConnectionError, TimeoutError) as exc:
            log.warning("outbox publish error=%s event_id=%s", type(exc).__name__, event.event_id)
            confirmation = None
            if isinstance(exc, (ChannelInvalidStateError, PublishError)):
                reconnect_error = exc

        if confirmation is True or isinstance(confirmation, Basic.Ack):
            event.published_at = utcnow()
            log.info("outbox confirmed event_id=%s correlation_id=%s", event.event_id, message.correlation_id)
        else:
            delay_seconds = min(60, 2 ** min(event.attempts, 6))
            event.next_retry_at = utcnow() + timedelta(seconds=delay_seconds)

    if reconnect_error is not None:
        raise reconnect_error
    return True


async def run() -> None:
    settings = Settings.from_env()
    if not settings.rabbitmq_url:
        raise ValueError("RABBITMQ_URL is required for the payment worker")
    sessions = make_session_factory(settings.database_url)

    reconnect_delay_seconds = 1
    while True:
        try:
            async with await aio_pika.connect(settings.rabbitmq_url, timeout=5) as connection:
                channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
                exchange = await declare_topology(channel)
                while not channel.is_closed:
                    published = await publish_one(sessions, exchange)
                    reconnect_delay_seconds = 1
                    if not published:
                        await asyncio.sleep(1)
        except (AMQPError, ChannelInvalidStateError, ConnectionError, TimeoutError, SQLAlchemyError) as exc:
            log.warning("outbox reconnect in %ss after %s", reconnect_delay_seconds, type(exc).__name__)
        await asyncio.sleep(reconnect_delay_seconds)
        reconnect_delay_seconds = min(15, reconnect_delay_seconds * 2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
