import asyncio
import logging
import os

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractExchange, AbstractIncomingMessage, AbstractQueue
from aio_pika.exceptions import AMQPError, ChannelInvalidStateError
from pamqp.commands import Basic
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from .database import make_engine
from .payment_events import PAYMENT_SUCCEEDED, PaymentSucceeded, RejectedPaymentEvent, activate_subscription


EXCHANGE_NAME = "gymflow.events"
QUEUE_NAME = "membership.payment-succeeded"
DEAD_LETTER_QUEUE = f"{QUEUE_NAME}.dlq"
RETRY_DELAYS_MS = (2_000, 8_000, 30_000, 60_000)
RETRY_COUNT_HEADER = "gymflow-retry-count"
log = logging.getLogger(__name__)


def retry_queue_name(delay_ms: int) -> str:
    return f"{QUEUE_NAME}.retry.{delay_ms}"


async def declare_topology(channel: AbstractChannel) -> AbstractQueue:
    exchange = await channel.declare_exchange(EXCHANGE_NAME, aio_pika.ExchangeType.TOPIC, durable=True)
    await channel.declare_queue(DEAD_LETTER_QUEUE, durable=True)
    queue = await channel.declare_queue(
        QUEUE_NAME,
        durable=True,
        arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": DEAD_LETTER_QUEUE},
    )
    await queue.bind(exchange, routing_key=PAYMENT_SUCCEEDED)

    for delay in RETRY_DELAYS_MS:
        await channel.declare_queue(
            retry_queue_name(delay),
            durable=True,
            arguments={
                "x-message-ttl": delay,
                "x-dead-letter-exchange": "",
                "x-dead-letter-routing-key": QUEUE_NAME,
            },
        )
    return queue


async def retry_delivery(
    message: AbstractIncomingMessage,
    exchange: AbstractExchange,
    event: PaymentSucceeded,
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
        type=PAYMENT_SUCCEEDED,
    )
    confirmation = await exchange.publish(
        retry_message,
        routing_key=retry_queue_name(delay),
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
        event = PaymentSucceeded.model_validate_json(message.body)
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


async def run() -> None:
    rabbitmq_url = os.environ["RABBITMQ_URL"]
    engine = make_engine(os.environ["DATABASE_URL"])
    sessions = sessionmaker(engine)
    try:
        while True:
            try:
                async with await aio_pika.connect(rabbitmq_url, timeout=5) as connection:
                    channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
                    await channel.set_qos(prefetch_count=1)
                    queue = await declare_topology(channel)
                    log.info("membership consumer listening queue=%s", QUEUE_NAME)
                    async with queue.iterator() as deliveries:
                        async for message in deliveries:
                            await consume_delivery(message, sessions, channel.default_exchange)
            except (AMQPError, ChannelInvalidStateError, OSError) as error:
                log.warning("membership consumer will reconnect after %s", type(error).__name__)
            await asyncio.sleep(2)
    finally:
        engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
