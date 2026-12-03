from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.models import CashReceipt, OutboxEvent, PaymentAttempt, PaymentOrder

ALEMBIC_CONFIG = Path(__file__).resolve().parents[1] / "alembic.ini"


def order_values(order_id, status, provider, now):
    return {
        "id": order_id,
        "subscription_id": uuid4(),
        "member_id": uuid4(),
        "plan_id": uuid4(),
        "amount_vnd": 900000,
        "currency": "VND",
        "status": status,
        "provider": provider,
        "idempotency_key": uuid4(),
        "request_fingerprint": "a" * 64,
        "correlation_id": uuid4(),
        "created_at": now,
        "paid_at": now if status == "PAID" else None,
    }


def attempt_values(order_id, status, now, **overrides):
    return {
        "id": uuid4(),
        "payment_order_id": order_id,
        "txn_ref": uuid4().hex,
        "provider": "VNPAY",
        "status": status,
        "checkout_url": "https://sandbox.vnpayment.vn/paymentv2/vpcpay.html",
        "created_at": now,
        "expires_at": now + timedelta(minutes=15),
        **overrides,
    }


def test_rc1_upgrade_preserves_paid_order_and_materializes_verified_review(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'payment.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(ALEMBIC_CONFIG))
    command.upgrade(config, "0002_payment_review_evidence")

    engine = create_engine(url)
    paid_id, review_id, failed_id, event_id = (uuid4() for _ in range(4))
    now = datetime.now(UTC)
    paid = order_values(paid_id, "PAID", "VNPAY", now)
    review = order_values(review_id, "PENDING", "VNPAY", now)
    failed = order_values(failed_id, "FAILED", "MOCK", now)
    paid_attempt = attempt_values(paid_id, "PAID", now, provider_transaction_no="10001")
    review_attempt = attempt_values(
        review_id,
        "PENDING",
        now,
        last_callback_at=now,
        last_callback_transaction_no="10002",
        provider_response_code="07",
        provider_transaction_status="02",
        review_reason="UNCONFIRMED_PROVIDER_STATUS",
    )
    old_payload = {"schema_version": 1, "event_type": "payment.succeeded", "event_id": str(event_id)}
    with engine.begin() as connection:
        connection.execute(PaymentOrder.__table__.insert(), [paid, review, failed])
        connection.execute(PaymentAttempt.__table__.insert(), paid_attempt)
        connection.execute(PaymentAttempt.__table__.insert(), review_attempt)
        connection.execute(OutboxEvent.__table__.insert().values(
            event_id=event_id,
            payment_order_id=paid_id,
            event_type="payment.succeeded",
            payload=old_payload,
            attempts=0,
            created_at=now,
            next_retry_at=now,
        ))

    command.upgrade(config, "head")
    command.check(config)
    assert {"cash_receipts", "payment_review_records"} <= set(inspect(engine).get_table_names())

    with engine.begin() as connection:
        orders = connection.execute(select(PaymentOrder.__table__)).mappings()
        by_id = {order["id"]: order for order in orders}
        assert by_id[paid_id]["status"] == "PAID"
        assert by_id[paid_id]["paid_at"] is not None
        assert by_id[paid_id]["request_fingerprint"] == paid["request_fingerprint"]
        assert by_id[failed_id]["status"] == "FAILED"
        assert by_id[review_id]["status"] == "REVIEW"
        assert by_id[review_id]["paid_at"] is None
        callback = connection.execute(
            select(PaymentAttempt.__table__).where(PaymentAttempt.id == review_attempt["id"])
        ).mappings().one()
        assert callback["status"] == "REVIEW"
        assert callback["last_callback_transaction_no"] == "10002"
        assert callback["review_reason"] == "UNCONFIRMED_PROVIDER_STATUS"
        assert connection.scalar(select(OutboxEvent.payload).where(OutboxEvent.event_id == event_id)) == old_payload

        connection.execute(PaymentAttempt.__table__.insert(), attempt_values(review_id, "FAILED", now))
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(PaymentAttempt.__table__.insert(), attempt_values(review_id, "PENDING", now))
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(PaymentAttempt.__table__.insert(), attempt_values(paid_id, "PAID", now))

        cash_order = uuid4()
        connection.execute(PaymentOrder.__table__.insert(), order_values(cash_order, "PAID", "CASH", now))
        receipt = {
            "payment_order_id": cash_order,
            "receipt_no": f"GF-{uuid4().hex}",
            "amount_vnd": 900000,
            "received_by": uuid4(),
            "received_at": now,
            "idempotency_key": uuid4(),
            "request_fingerprint": "b" * 64,
        }
        connection.execute(CashReceipt.__table__.insert(), receipt)
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(CashReceipt.__table__.insert(), {
                **receipt, "receipt_no": f"GF-{uuid4().hex}", "idempotency_key": uuid4(),
            })
    engine.dispose()


def test_setup_accepts_blank_flags_and_respects_explicit_mock_override(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    for name in ("PAYMENT_PROVIDER", "PAYMENT_MOCK_ENABLED", "PAYMENT_VNPAY_ENABLED", "PAYMENT_CASH_ENABLED"):
        monkeypatch.setenv(name, "")
    settings = Settings.from_env()
    assert settings.payment_cash_enabled
    assert not settings.payment_vnpay_enabled
    assert not settings.mock_enabled

    monkeypatch.setenv("PAYMENT_PROVIDER", "MOCK")
    assert Settings.from_env().mock_enabled
    monkeypatch.setenv("PAYMENT_MOCK_ENABLED", "false")
    assert not Settings.from_env().mock_enabled
    monkeypatch.setenv("PAYMENT_MOCK_ENABLED", "true")
    monkeypatch.setenv("PAYMENT_PROVIDER", "")
    assert Settings.from_env().mock_enabled
    monkeypatch.setenv("APP_ENV", "production")
    assert not Settings.from_env().mock_enabled
