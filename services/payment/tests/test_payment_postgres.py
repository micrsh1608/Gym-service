import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from urllib.parse import parse_qsl
from uuid import uuid4

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.api import confirm_vnpay
from app.config import Settings
from app.gateways import VNPayGateway, signed_query
from app.models import Base, OutboxEvent, PaymentAttempt, PaymentOrder
from app.orders import create_order, start_checkout
from app.schemas import Snapshot


@unittest.skipUnless(os.environ.get("PAYMENT_TEST_DATABASE_URL"), "needs PostgreSQL test connection")
class ConcurrentVNPayTest(unittest.TestCase):
    def setUp(self):
        database_url = os.environ["PAYMENT_TEST_DATABASE_URL"]
        self.schema = f"payment_test_{uuid4().hex}"
        self.admin = create_engine(database_url)
        self.addCleanup(self.admin.dispose)
        if self.admin.dialect.name != "postgresql":
            self.fail("PAYMENT_TEST_DATABASE_URL must point to PostgreSQL")
        with self.admin.begin() as connection:
            connection.execute(CreateSchema(self.schema))
        self.addCleanup(self.drop_test_schema)
        self.engine = create_engine(database_url, connect_args={"options": f"-c search_path={self.schema}"})
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.settings = replace(
            Settings.from_env(),
            payment_provider="VNPAY",
            vnpay_tmn_code="TESTDEMO",
            vnpay_hash_secret="only-for-local-payment-concurrency-test",
            vnpay_return_url="https://example.test/api/payments/vnpay/return",
        )

    def drop_test_schema(self):
        with self.admin.begin() as connection:
            connection.execute(DropSchema(self.schema, cascade=True))

    def make_pending_attempt(self):
        snapshot = Snapshot(
            subscription_id=uuid4(), member_id=uuid4(), plan_id=uuid4(), amount_vnd=300000, currency="VND"
        )
        with self.sessions.begin() as session:
            order, _ = create_order(session, snapshot, snapshot.subscription_id, uuid4(), self.settings)
            start_checkout(session, order, self.settings, "127.0.0.1")
            reference = session.scalar(select(PaymentAttempt.txn_ref).where(PaymentAttempt.payment_order_id == order.id))
        return order.id, reference

    def confirm_concurrently(self, references):
        barrier = Barrier(len(references))
        gateway = VNPayGateway(self.settings)

        def confirm(reference):
            fields = {
                "vnp_TmnCode": self.settings.vnpay_tmn_code,
                "vnp_TxnRef": reference,
                "vnp_Amount": "30000000",
                "vnp_BankCode": "NCB",
                "vnp_OrderInfo": "GymFlow PostgreSQL concurrency test",
                "vnp_ResponseCode": "00",
                "vnp_TransactionStatus": "00",
                "vnp_TransactionNo": "30789012",
            }
            signed = signed_query(fields, self.settings.vnpay_hash_secret)
            barrier.wait(timeout=10)
            with self.sessions() as session:
                return confirm_vnpay(session, gateway.verify_callback(parse_qsl(signed)))

        with ThreadPoolExecutor(max_workers=len(references)) as executor:
            return list(executor.map(confirm, references))

    def test_duplicate_ipns_confirm_once(self):
        order_id, reference = self.make_pending_attempt()
        self.assertCountEqual(self.confirm_concurrently([reference, reference]), ["00", "02"])
        with self.sessions() as session:
            self.assertEqual(session.get(PaymentOrder, order_id).status, "PAID")
            self.assertEqual(session.scalar(select(func.count()).select_from(OutboxEvent)), 1)

    def test_same_provider_transaction_cannot_pay_distinct_orders(self):
        attempts = [self.make_pending_attempt(), self.make_pending_attempt()]
        self.assertCountEqual(self.confirm_concurrently([reference for _, reference in attempts]), ["00", "99"])
        with self.sessions() as session:
            orders = [session.get(PaymentOrder, order_id) for order_id, _ in attempts]
            self.assertCountEqual([order.status for order in orders], ["PAID", "PENDING"])
            self.assertEqual(session.scalar(select(func.count()).select_from(OutboxEvent)), 1)
            pending = next(order for order in orders if order.status == "PENDING")
            attempt = session.scalar(select(PaymentAttempt).where(PaymentAttempt.payment_order_id == pending.id))
            self.assertEqual(attempt.review_reason, "TRANSACTION_ALREADY_RECORDED")
            self.assertEqual(attempt.last_callback_transaction_no, "30789012")
            self.assertIsNone(attempt.provider_transaction_no)


if __name__ == "__main__":
    unittest.main()
