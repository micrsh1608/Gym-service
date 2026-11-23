# GymFlow Payment

Payment lưu đơn, kết quả checkout và Transactional Outbox trong PostgreSQL. Xác nhận thanh toán và tạo sự kiện `payment.succeeded` cùng commit. Browser Return đã qua xác minh chỉ đưa hội viên về trang kết quả. Frontend luôn đọc trạng thái từ API. Mock giữ nhãn `MOCK` trong lịch sử và chỉ xác nhận được trong `development` hoặc `test`. [Hợp đồng API và sự kiện](../../docs/03-hop-dong-api-su-kien.md)

## Sự kiện và phục hồi

`python -m app.worker` sử dụng exchange `gymflow.events`, routing key `payment.succeeded`, queue `membership.payment-succeeded` và DLQ `membership.payment-succeeded.dlq`. Exchange và queue có cấu hình durable. Bản tin persistent được gửi với `mandatory` và publisher confirms. Worker chỉ điền `published_at` sau khi nhận ACK của broker và không có báo cáo unroutable. Khi timeout, NACK hoặc mất route, bản ghi giữ nguyên `event_id` và được gửi lại sau backoff. Mất binding hoặc kết nối buộc worker kết nối lại và khai báo topology. [Publisher confirms của RabbitMQ](https://www.rabbitmq.com/docs/confirms)

Một lần crash giữa broker ACK và commit có thể làm cùng `event_id` được gửi lại. Membership cần chống xử lý lặp trong database. Queue có thể giữ bản tin khi consumer tạm dừng. Cấu hình demo có một node RabbitMQ và dùng volume của Compose để giữ dữ liệu qua lần khởi động lại broker.

```sql
SELECT event_id, payment_order_id, attempts, next_retry_at, published_at
FROM outbox_events
ORDER BY created_at DESC
LIMIT 20;
```

## Giao dịch VNPay chờ đối soát

Hai mã `vnp_ResponseCode` và `vnp_TransactionStatus` cùng là `00` với mã giao dịch hợp lệ mới được xác nhận `PAID`. Một mã từ chối dứt điểm kèm transaction status `02` mới được ghi `FAILED`. Giao dịch đáng ngờ, giao dịch đảo, lỗi chung, kết quả mâu thuẫn hoặc hết hạn checkout mà chưa có kết quả vẫn `PENDING`. Checkout hết hạn trả `PAYMENT_REVIEW_REQUIRED`, giữ nguyên tham chiếu. [Mã kết quả của VNPay](https://sandbox.vnpayment.vn/apis/docs/bang-ma-loi/)

Operator có thể dùng truy vấn chỉ đọc sau trên Payment DB để tìm attempt cần kiểm tra và lấy tham chiếu gốc. `review_reason` và các trường `last_callback_*` lưu dữ liệu từ callback đã xác minh chữ ký, merchant, tham chiếu và số tiền. Mã giao dịch quan sát được trên callback chờ được lưu riêng với mã giao dịch đã ghi nhận kết quả dứt điểm. Chữ ký và payload callback đầy đủ không lưu vào bảng.

```sql
SELECT p.id, p.amount_vnd, a.txn_ref, a.created_at, a.expires_at,
       a.provider_response_code, a.provider_transaction_status,
       a.last_callback_at, a.last_callback_transaction_no, a.review_reason
FROM payment_orders AS p
JOIN payment_attempts AS a ON a.payment_order_id = p.id
WHERE p.provider = 'VNPAY'
  AND p.status = 'PENDING'
  AND (a.review_reason IS NOT NULL OR a.expires_at <= now())
ORDER BY a.created_at;
```

Đối chiếu theo `txn_ref`, số tiền và thời điểm tạo attempt trên cổng merchant được cấp phép. QueryDR nhận `vnp_TransactionDate` theo GMT+7 từ thời điểm tạo attempt ban đầu và có quy tắc ký riêng. Bản hiện tại ghi nhận kết quả qua IPN đã xác minh. Tích hợp QueryDR tự động có thể dùng cùng transaction chuyển trạng thái và ghi Outbox sau khi xác thực phản hồi. Trong lúc chờ kết quả, giữ đơn `PENDING` và chờ IPN hoặc quy trình đối soát của nhóm. [Đặc tả QueryDR](https://sandbox.vnpayment.vn/apis/docs/truy-van-hoan-tien/querydr%26refund.html)

## Kiểm thử

Chạy trong thư mục `services/payment`.

```powershell
python -m pip install -r requirements-test.txt
python -m pytest -q
```

Hai bài kiểm thử đồng thời cần biến `PAYMENT_TEST_DATABASE_URL` trỏ vào PostgreSQL và quyền tạo schema. Mỗi bài dùng schema `payment_test_<uuid>` riêng. Khi Payment đã được dựng bằng Compose, chạy lệnh sau từ thư mục gốc. Các test dùng khóa giả lập do bộ test đặt.

```powershell
Get-Content -Raw services/payment/tests/test_payment_postgres.py | docker compose exec -T payment sh -ec 'export PAYMENT_TEST_DATABASE_URL=$DATABASE_URL; exec python -'
```
