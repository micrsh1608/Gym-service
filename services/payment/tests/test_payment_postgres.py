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
from app.auth import Actor
from app.cash import confirm_cash
from app.config import Settings
from app.errors import ApiError
from app.gateways import QUERYDR_RESPONSE_CHECKSUM_FIELDS, VNPayGateway, sign_pipe_fields, signed_query
from app.models import Base, CashReceipt, OutboxEvent, PaymentAttempt, PaymentOrder, PaymentReviewRecord
from app.orders import create_order, start_checkout
from app.reconciliation import reconcile_vnpay_order
from app.schemas import CashConfirmation, OrderCreate
import httpx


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
            payment_cash_enabled=True,
            payment_vnpay_enabled=True,
            vnpay_tmn_code="TESTDEMO",
            vnpay_hash_secret="only-for-local-payment-concurrency-test",
            vnpay_return_url="https://example.test/api/payments/vnpay/return",
        )

    def drop_test_schema(self):
        with self.admin.begin() as connection:
            connection.execute(DropSchema(self.schema, cascade=True))

    def make_pending_attempt(self):
        snapshot = OrderCreate(
            subscription_id=uuid4(), member_id=uuid4(), plan_id=uuid4(), amount_vnd=300000, currency="VND",
            provider="VNPAY",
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
            self.assertCountEqual([order.status for order in orders], ["PAID", "REVIEW"])
            self.assertEqual(session.scalar(select(func.count()).select_from(OutboxEvent)), 1)
            pending = next(order for order in orders if order.status == "REVIEW")
            attempt = session.scalar(select(PaymentAttempt).where(PaymentAttempt.payment_order_id == pending.id))
            self.assertEqual(attempt.review_reason, "TRANSACTION_ALREADY_RECORDED")
            self.assertEqual(attempt.last_callback_transaction_no, "30789012")
            self.assertIsNone(attempt.provider_transaction_no)
            self.assertEqual(session.scalar(select(func.count()).select_from(PaymentReviewRecord)), 1)

    def test_two_cashiers_create_one_receipt_and_event(self):
        snapshot = OrderCreate(
            subscription_id=uuid4(), member_id=uuid4(), plan_id=uuid4(), amount_vnd=300000, currency="VND",
            provider="CASH",
        )
        with self.sessions.begin() as session:
            order, _ = create_order(session, snapshot, snapshot.subscription_id, uuid4(), self.settings)
            order_id = order.id
        barrier = Barrier(2)

        def confirm(actor_id):
            barrier.wait(timeout=10)
            try:
                with self.sessions.begin() as session:
                    confirm_cash(session, order_id, actor_id, uuid4(), CashConfirmation(received_amount_vnd=300000), cash_enabled=True)
                return 201
            except ApiError as exc:
                return exc.status

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertCountEqual(list(executor.map(confirm, [uuid4(), uuid4()])), [201, 409])
        with self.sessions() as session:
            self.assertEqual(session.get(PaymentOrder, order_id).status, "PAID")
            self.assertEqual(session.scalar(select(func.count()).select_from(CashReceipt)), 1)
            self.assertEqual(session.scalar(select(func.count()).select_from(OutboxEvent)), 1)
            self.assertEqual(session.scalar(select(func.count()).select_from(PaymentAttempt)), 0)

    def test_concurrent_querydr_and_ipn_confirm_once(self):
        order_id, reference = self.make_pending_attempt()
        barrier = Barrier(2)
        gateway = VNPayGateway(self.settings)
        reconcile_settings = replace(self.settings, reconcile_cooldown_seconds=0)

        def querydr_handler(request):
            payload = {
                "vnp_ResponseId": uuid4().hex[:24],
                "vnp_Command": "querydr",
                "vnp_ResponseCode": "00",
                "vnp_Message": "Success",
                "vnp_TmnCode": reconcile_settings.vnpay_tmn_code,
                "vnp_TxnRef": reference,
                "vnp_Amount": "30000000",
                "vnp_BankCode": "NCB",
                "vnp_PayDate": "20261127153000",
                "vnp_TransactionNo": "88776655",
                "vnp_TransactionType": "01",
                "vnp_TransactionStatus": "00",
                "vnp_OrderInfo": "GymFlow race test",
                "vnp_PromotionCode": "",
                "vnp_PromotionAmount": "",
            }
            payload["vnp_SecureHash"] = sign_pipe_fields(
                payload, QUERYDR_RESPONSE_CHECKSUM_FIELDS, reconcile_settings.vnpay_hash_secret
            )
            return httpx.Response(200, json=payload)

        def run_ipn():
            fields = {
                "vnp_TmnCode": self.settings.vnpay_tmn_code,
                "vnp_TxnRef": reference,
                "vnp_Amount": "30000000",
                "vnp_BankCode": "NCB",
                "vnp_OrderInfo": "GymFlow race test",
                "vnp_ResponseCode": "00",
                "vnp_TransactionStatus": "00",
                "vnp_TransactionNo": "88776655",
            }
            signed = signed_query(fields, self.settings.vnpay_hash_secret)
            barrier.wait(timeout=10)
            with self.sessions() as session:
                return confirm_vnpay(session, gateway.verify_callback(parse_qsl(signed)))

        def run_querydr():
            barrier.wait(timeout=10)
            with httpx.Client(transport=httpx.MockTransport(querydr_handler)) as client, self.sessions() as session:
                return reconcile_vnpay_order(
                    session,
                    order_id=order_id,
                    attempt_id=None,
                    actor=Actor(uuid4(), "ADMIN", 1),
                    settings=reconcile_settings,
                    vnpay_client=client,
                    correlation_id=uuid4(),
                ).outcome

        with ThreadPoolExecutor(max_workers=2) as executor:
            ipn_future = executor.submit(run_ipn)
            querydr_future = executor.submit(run_querydr)
            ipn_code = ipn_future.result()
            querydr_outcome = querydr_future.result()

        self.assertIn(ipn_code, ("00", "02"))
        self.assertEqual(querydr_outcome, "CONFIRMED_PAID")
        with self.sessions() as session:
            self.assertEqual(session.get(PaymentOrder, order_id).status, "PAID")
            self.assertEqual(session.scalar(select(func.count()).select_from(OutboxEvent)), 1)

    def test_concurrent_sepay_webhook_and_reconcile_confirm_once(self):
        from datetime import UTC, datetime, timedelta
        from app.sepay import handle_sepay_webhook, reconcile_sepay_order
        import hashlib, hmac, json

        sepay_cfg = replace(
            self.settings,
            payment_provider="SEPAY",
            payment_sepay_enabled=True,
            sepay_mode="test",
            sepay_api_base_url="https://userapi-sandbox.sepay.vn",
            sepay_api_token="pg-test-token",
            sepay_payment_prefix="GF",
            sepay_webhook_secret="pg-test-secret",
            sepay_bank_code="MBBank",
            sepay_bank_account="0123456789",
            sepay_account_holder="GYMFLOW DEMO",
            reconcile_cooldown_seconds=0,
        )
        snap = OrderCreate(
            subscription_id=uuid4(), member_id=uuid4(), plan_id=uuid4(),
            amount_vnd=300000, currency="VND", provider="SEPAY",
        )
        with self.sessions.begin() as session:
            order, _ = create_order(session, snap, snap.subscription_id, uuid4(), sepay_cfg)
            checkout = start_checkout(session, order, sepay_cfg, "127.0.0.1")
            order_id = order.id
            payment_code = checkout.payment_code

        vn_date = (datetime.now(UTC) + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M:%S")
        ref_code = "FTPGCONCUR001"
        raw = json.dumps({
            "id": 777001, "gateway": "MBBank", "transactionDate": vn_date,
            "accountNumber": "0123456789", "code": payment_code, "content": payment_code,
            "transferType": "in", "transferAmount": 300000, "referenceCode": ref_code,
        }, separators=(",", ":")).encode("utf-8")
        ts = str(int(datetime.now(UTC).timestamp()))
        sig = "sha256=" + hmac.new(b"pg-test-secret", ts.encode() + b"." + raw, hashlib.sha256).hexdigest()

        def api_handler(request):
            return httpx.Response(200, json={
                "status": "success",
                "data": [{
                    "id": str(uuid4()), "transaction_date": vn_date, "account_number": "0123456789",
                    "va": "", "transfer_type": "in", "amount_in": 300000, "amount_out": 0,
                    "transaction_content": payment_code, "reference_number": ref_code,
                    "code": payment_code, "bank_brand_name": "MBBank",
                }],
                "meta": {"pagination": {"has_more": False}},
            })

        barrier = Barrier(2)

        def run_webhook():
            barrier.wait(timeout=10)
            with self.sessions() as session:
                return handle_sepay_webhook(
                    session, raw_body=raw, timestamp_header=ts, signature_header=sig, settings=sepay_cfg,
                )

        def run_reconcile():
            barrier.wait(timeout=10)
            with self.sessions() as session, httpx.Client(transport=httpx.MockTransport(api_handler)) as client:
                return reconcile_sepay_order(
                    session, order_id=order_id, attempt_id=None,
                    actor=Actor(uuid4(), "ADMIN", 1), settings=sepay_cfg, sepay_client=client, correlation_id=uuid4(),
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            f_wh = executor.submit(run_webhook)
            f_rec = executor.submit(run_reconcile)
            wh_res = f_wh.result()
            rec_res = f_rec.result()

        self.assertEqual(wh_res, {"success": True})
        self.assertEqual(rec_res.outcome, "CONFIRMED_PAID")
        with self.sessions() as session:
            self.assertEqual(session.get(PaymentOrder, order_id).status, "PAID")
            self.assertEqual(session.scalar(select(func.count()).select_from(OutboxEvent)), 1)
            self.assertEqual(session.scalar(select(func.count()).select_from(PaymentReviewRecord)), 0)


if __name__ == "__main__":
    unittest.main()
