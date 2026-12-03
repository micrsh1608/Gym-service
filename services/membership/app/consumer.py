import asyncio
import json
import logging
import os

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractExchange, AbstractIncomingMessage, AbstractQueue
from aio_pika.exceptions import AMQPError, ChannelInvalidStateError
from pamqp.commands import Basic
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from .auth_email import SmtpEmailSender, SmtpMailSettings
from .database import make_engine
from .notifications import (
    BOOKING_ROUTING_PATTERNS,
    deliver_pending_emails,
    ingest_booking_event,
    sweep_expiry_reminders,
)
from .payment_events import (
    PAYMENT_EVENT_TYPES,
    PaymentEvent,
    RejectedPaymentEvent,
    activate_subscription,
    payment_event_adapter,
)


EXCHANGE_NAME = "gymflow.events"
QUEUE_NAME = "membership.payment-succeeded"
DEAD_LETTER_QUEUE = f"{QUEUE_NAME}.dlq"
BOOKING_QUEUE_NAME = "membership.booking-notifications"
BOOKING_DEAD_LETTER_QUEUE = f"{BOOKING_QUEUE_NAME}.dlq"
RETRY_DELAYS_MS = (2_000, 8_000, 30_000, 60_000)
RETRY_COUNT_HEADER = "gymflow-retry-count"
NOTIFICATION_SWEEP_INTERVAL_SECONDS = float(os.environ.get("NOTIFICATION_SWEEP_INTERVAL_SECONDS", "15"))
log = logging.getLogger(__name__)


def retry_queue_name(delay_ms: int, base_queue: str = QUEUE_NAME) -> str:
    return f"{base_queue}.retry.{delay_ms}"


async def declare_topology(channel: AbstractChannel) -> AbstractQueue:
    exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True)
    await channel.declare_queue(DEAD_LETTER_QUEUE, durable=True)
    queue = await channel.declare_queue(
        QUEUE_NAME,
        durable=True,
        arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": DEAD_LETTER_QUEUE},
    )
    for event_type in PAYMENT_EVENT_TYPES:
        await queue.bind(exchange, routing_key=event_type)

    for delay in RETRY_DELAYS_MS:
        await channel.declare_queue(
            retry_queue_name(delay, QUEUE_NAME),
            durable=True,
            arguments={
                "x-message-ttl": delay,
                "x-dead-letter-exchange": "",
                "x-dead-letter-routing-key": QUEUE_NAME,
            },
        )
    return queue


async def declare_booking_notification_topology(channel: AbstractChannel) -> AbstractQueue:
    exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True)
    await channel.declare_queue(BOOKING_DEAD_LETTER_QUEUE, durable=True)
    queue = await channel.declare_queue(
        BOOKING_QUEUE_NAME,
        durable=True,
        arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": BOOKING_DEAD_LETTER_QUEUE},
    )
    for pattern in BOOKING_ROUTING_PATTERNS:
        await queue.bind(exchange, routing_key=pattern)

    for delay in RETRY_DELAYS_MS:
        await channel.declare_queue(
            retry_queue_name(delay, BOOKING_QUEUE_NAME),
            durable=True,
            arguments={
                "x-message-ttl": delay,
                "x-dead-letter-exchange": "",
                "x-dead-letter-routing-key": BOOKING_QUEUE_NAME,
            },
        )
    return queue


async def retry_delivery(
    message: AbstractIncomingMessage,
    exchange: AbstractExchange,
    event: PaymentEvent,
    error: SQLAlchemyError,
) -> None:
    retry_count = message.headers.get(RETRY_COUNT_HEADER, 0)
    if type(retry_count) is not int or not 0 <= retry_count < len(RETRY_DELAYS_MS):
        log.error("payment event retry exhausted event_id=%s error=%s", event.event_id, type(error).__name__)
        await message.reject(requeue=False)
        return

    delay = RETRY_DELAYS_MS[retry_count]
    retry_message = aio_pika.Message(
        message.body,
        headers={RETRY_COUNT_HEADER: retry_count + 1},
        content_type="application/json",
        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        message_id=str(event.event_id),
        correlation_id=str(event.correlation_id),
        type=event.event_type,
    )
    confirmation = await exchange.publish(
        retry_message,
        routing_key=retry_queue_name(delay, QUEUE_NAME),
        mandatory=True,
        timeout=5,
    )
    if confirmation is not True and not isinstance(confirmation, Basic.Ack):
        # Let the channel close and the broker redeliver the unacknowledged original.
        raise ConnectionError("RabbitMQ did not confirm the membership retry publish")
    log.warning(
        "payment event retry scheduled event_id=%s correlation_id=%s delay_ms=%s error=%s",
        event.event_id,
        event.correlation_id,
        delay,
        type(error).__name__,
    )
    await message.ack()


async def consume_delivery(
    message: AbstractIncomingMessage,
    sessions: sessionmaker,
    exchange: AbstractExchange,
) -> None:
    try:
        event = payment_event_adapter.validate_json(message.body)
    except ValidationError:
        log.warning("payment event rejected reason=invalid_schema")
        await message.reject(requeue=False)
        return

    if message.message_id is not None and message.message_id != str(event.event_id):
        log.warning("payment event rejected event_id=%s reason=message_id_mismatch", event.event_id)
        await message.reject(requeue=False)
        return

    try:
        outcome = await asyncio.to_thread(activate_subscription, sessions, event)
    except RejectedPaymentEvent as error:
        log.warning(
            "payment event rejected event_id=%s correlation_id=%s reason=%s",
            event.event_id,
            event.correlation_id,
            error,
        )
        await message.reject(requeue=False)
        return
    except IntegrityError:
        log.warning("payment event rejected event_id=%s reason=constraint_violation", event.event_id)
        await message.reject(requeue=False)
        return
    except SQLAlchemyError as error:
        await retry_delivery(message, exchange, event, error)
        return

    # activate_subscription returns only after its transaction commits.
    await message.ack()
    log.info(
        "payment event processed event_id=%s correlation_id=%s subscription_id=%s outcome=%s",
        event.event_id,
        event.correlation_id,
        event.data.subscription_id,
        outcome,
    )


async def consume_booking_delivery(
    message: AbstractIncomingMessage,
    sessions: sessionmaker,
    exchange: AbstractExchange,
) -> None:
    try:
        envelope = json.loads(message.body.decode("utf-8"))
        if not isinstance(envelope, dict) or envelope.get("schema_version") != 1:
            raise ValueError("invalid_envelope")
    except Exception:
        log.warning("booking notification event rejected reason=invalid_schema")
        await message.reject(requeue=False)
        return

    try:
        outcome = await asyncio.to_thread(ingest_booking_event, sessions, envelope)
    except SQLAlchemyError as error:
        retry_count = message.headers.get(RETRY_COUNT_HEADER, 0)
        if type(retry_count) is not int or not 0 <= retry_count < len(RETRY_DELAYS_MS):
            log.error("booking notification retry exhausted error=%s", type(error).__name__)
            await message.reject(requeue=False)
            return
        delay = RETRY_DELAYS_MS[retry_count]
        retry_message = aio_pika.Message(
            message.body,
            headers={RETRY_COUNT_HEADER: retry_count + 1},
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=message.message_id,
            correlation_id=message.correlation_id,
            type=message.type,
        )
        confirmation = await exchange.publish(
            retry_message,
            routing_key=retry_queue_name(delay, BOOKING_QUEUE_NAME),
            mandatory=True,
            timeout=5,
        )
        if confirmation is not True and not isinstance(confirmation, Basic.Ack):
            raise ConnectionError("RabbitMQ did not confirm booking notification retry publish")
        await message.ack()
        return

    await message.ack()
    log.info(
        "booking notification processed event_type=%s outcome=%s",
        envelope.get("event_type"),
        outcome,
    )


async def _consume_loop(queue: AbstractQueue, handler) -> None:
    async with queue.iterator() as deliveries:
        async for message in deliveries:
            await handler(message)


async def _notification_maintenance_loop(sessions: sessionmaker) -> None:
    mail_settings = SmtpMailSettings.from_env()
    sender = SmtpEmailSender(mail_settings)
    while True:
        try:
            reminders = await asyncio.to_thread(sweep_expiry_reminders, sessions)
            delivery_stats = await asyncio.to_thread(deliver_pending_emails, sessions, mail_settings, sender)
            if reminders or any(delivery_stats.values()):
                log.info(
                    "notification_sweep expiry_reminders=%d email_sent=%d email_skipped=%d email_failed=%d",
                    reminders,
                    delivery_stats["sent"],
                    delivery_stats["skipped"],
                    delivery_stats["failed"],
                )
        except Exception as exc:
            log.warning("notification_sweep_error=%s", type(exc).__name__)
        await asyncio.sleep(NOTIFICATION_SWEEP_INTERVAL_SECONDS)


async def run() -> None:
    rabbitmq_url = os.environ["RABBITMQ_URL"]
    engine = make_engine(os.environ["DATABASE_URL"])
    sessions = sessionmaker(engine, expire_on_commit=False)
    maintenance_task = asyncio.create_task(_notification_maintenance_loop(sessions))
    try:
        while True:
            try:
                async with await aio_pika.connect(rabbitmq_url, timeout=5) as connection:
                    payment_channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
                    await payment_channel.set_qos(prefetch_count=1)
                    payment_queue = await declare_topology(payment_channel)

                    booking_channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
                    await booking_channel.set_qos(prefetch_count=5)
                    booking_queue = await declare_booking_notification_topology(booking_channel)

                    log.info(
                        "membership consumer listening queues=%s,%s",
                        QUEUE_NAME,
                        BOOKING_QUEUE_NAME,
                    )
                    await asyncio.gather(
                        _consume_loop(
                            payment_queue,
                            lambda msg: consume_delivery(msg, sessions, payment_channel.default_exchange),
                        ),
                        _consume_loop(
                            booking_queue,
                            lambda msg: consume_booking_delivery(msg, sessions, booking_channel.default_exchange),
                        ),
                    )
            except (AMQPError, ChannelInvalidStateError, OSError) as error:
                log.warning("membership consumer will reconnect after %s", type(error).__name__)
            await asyncio.sleep(2)
    finally:
        maintenance_task.cancel()
        engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
