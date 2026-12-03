# GymFlow Payment (v1.0.1)

Payment sở hữu đơn thanh toán (`payment_orders`), các lần checkout (`payment_attempts`), biên nhận tiền mặt (`cash_receipts`), sổ bằng chứng đối soát (`payment_review_records`), Transactional Outbox (`outbox_events`) và nhật ký kiểm toán thanh toán (`payment_audit_logs`). Mỗi lượt mua có một đơn với số tiền VND nguyên và phương thức cố định (`CASH`, `VNPAY`, `MOCK`). Xem [Hợp đồng API và sự kiện](../../docs/03-hop-dong-api-su-kien.md).

## Cấu hình phương thức, đối soát và xác thực

| Biến | Mục đích |
| --- | --- |
| `PAYMENT_CASH_ENABLED` | Cho phép tạo đơn và xác nhận tiền mặt. Mặc định `true`. |
| `PAYMENT_VNPAY_ENABLED` | Cho phép tạo đơn và checkout VNPay Sandbox khi đủ credentials. Mặc định `false`. |
| `PAYMENT_MOCK_ENABLED` | Mở Mock khi `true` trong `development` hoặc `test`. |
| `PAYMENT_RECONCILE_COOLDOWN_SECONDS` | Thời gian giãn cách tối thiểu (giây) giữa 2 lần Admin gọi QueryDR trên cùng 1 đơn. Mặc định `10`. |
| `VNPAY_TMN_CODE`, `VNPAY_HASH_SECRET`, `VNPAY_RETURN_URL` | Merchant, khóa bí mật HMAC-SHA512 và Return HTTPS Sandbox được cấp. |
| `APP_WEB_BASE_URL` | Origin frontend cố định làm đích redirect sau Return. |
| `MEMBERSHIP_PAYMENT_TOKEN` | Xác thực Membership gọi API nội bộ tạo/tra cứu đơn. |
| `PAYMENT_MEMBERSHIP_TOKEN`, `MEMBERSHIP_BASE_URL` | Payment kiểm tra trạng thái tài khoản, vai trò và `token_version` tại Membership (fail-closed khi gián đoạn). |

`GET /api/payments/methods` trả danh sách theo thứ tự `CASH`, `VNPAY`, `MOCK` gồm các phương thức đang khả dụng.

## Tiền mặt, biên nhận và hủy đơn

- Admin hoặc Staff xem `/api/payments/cash/pending`, hủy đơn chờ an toàn qua `POST /api/payments/{id}/cancel`, hoặc xác nhận thu đủ tiền qua `POST /api/payments/{id}/cash/confirm` (`Idempotency-Key` UUID + `received_amount_vnd`, tùy chọn `note`).
- Backend lấy `received_by` từ JWT đã xác thực trạng thái sống tại Membership, khóa hàng `payment_orders`, kiểm tra đúng số tiền, và commit nguyên tử: `status=PAID`, `cash_receipts`, `outbox_events` (`payment.succeeded`) và `payment_audit_logs` (`CASH_CONFIRMED`).
- `GET /api/payments/admin/cash-by-staff` tổng hợp số biên nhận và tổng tiền mặt đã thu theo từng nhân viên trong khoảng thời gian Việt Nam (`Asia/Ho_Chi_Minh`).

## VNPay PAY 2.1.0, IPN và Đối soát QueryDR (v1.0.1)

- **Checkout & Return**: Checkout tái sử dụng attempt còn hạn và lưu `provider_transaction_date` (định dạng GMT+7 `yyyyMMddHHmmss`, trùng `vnp_CreateDate` gửi VNPay). Return chỉ xác minh chữ ký và redirect về trang đọc trạng thái; không cập nhật `PAID`.
- **IPN (`GET /api/payments/vnpay/ipn`)**: Xác minh HMAC-SHA512 theo tham số đã sắp xếp, đối chiếu merchant, `txn_ref`, số tiền (`amount_vnd * 100`) và mã kết quả (`vnp_ResponseCode == "00"` và `vnp_TransactionStatus == "00"` kèm `vnp_TransactionNo` khác 0).
- **QueryDR 2.1.0 (`POST /api/payments/admin/orders/{id}/reconcile`, chỉ Admin)**:
  - Gọi `POST https://sandbox.vnpayment.vn/merchant_webapi/api/transaction` với payload JSON `vnp_Command=querydr`, `vnp_Version=2.1.0`.
  - **Chuỗi ký request** nối bằng `|` (không sort A–Z): `vnp_RequestId|vnp_Version|vnp_Command|vnp_TmnCode|vnp_TxnRef|vnp_TransactionDate|vnp_CreateDate|vnp_IpAddr|vnp_OrderInfo` → `HMAC-SHA512`.
  - **Chuỗi xác minh response** nối bằng `|` đúng 15 trường theo [Đặc tả QueryDR chính thức](https://sandbox.vnpayment.vn/apis/docs/truy-van-hoan-tien/querydr%26refund.html).
  - **Đồng bộ khóa với IPN**: Gọi HTTP QueryDR ngoài DB lock, sau đó khóa `SELECT ... FOR UPDATE` trên `payment_orders` và `payment_attempts` trước khi áp dụng trạng thái để đảm bảo đua lệnh IPN ↔ QueryDR chỉ phát đúng 1 Outbox event `payment.succeeded`.
  - **Bảng quyết định an toàn**:
    - `CONFIRMED_PAID` (`ResponseCode=="00"`, `TransactionStatus=="00"`, `TransactionType in ("01", "", None)`, `TransactionNo` hợp lệ, khớp số tiền/merchant): chốt `PAID` + ghi `outbox_events`. Nếu đơn đã chốt `PAID`/`FAILED`/`CANCELLED` trước đó → trả `CONFLICT` và lưu `payment_review_records(reason="SUCCESS_AFTER_ORDER_CLOSED", source="QUERYDR")`, không phát event lần hai.
    - `CONFIRMED_NOT_PAID` (`ResponseCode=="00"`, `TransactionStatus=="02"`, `TransactionType in ("01", "", None)`): chỉ chuyển attempt sang `FAILED` và mở đơn về `PENDING` để hội viên retry bằng `txn_ref` mới.
    - `STILL_UNKNOWN` (`91` chưa tìm thấy, `01` chưa hoàn tất, `04` đảo giao dịch, `07` nghi ngờ, hoặc response lỗi/sai chữ ký) / `PROVIDER_UNAVAILABLE` (mất mạng/timeout/thiếu credentials): giữ nguyên `REVIEW`, không tự chốt `PAID` và không mở retry.
  - Mọi lần đối soát đều ghi `payment_audit_logs` (không lưu `VNPAY_HASH_SECRET` hoặc chuỗi ký nhạy cảm).

## Xử lý ngoại lệ đối soát, thống kê và kiểm toán

- `GET /api/payments/admin/stats` tách riêng:
  - Doanh thu theo kỳ lọc (`cash_paid_amount_vnd`, `vnpay_sandbox_paid_amount_vnd`, `mock_paid_amount_vnd`) và số lượng đơn theo trạng thái trong kỳ.
  - **Backlog đối soát toàn thời gian**: `review_backlog_count` (mọi đơn đang `REVIEW` hoặc có `SUCCESS_AFTER_ORDER_CLOSED` chưa giải quyết, không bị che khuất bởi bộ lọc ngày hôm nay) và `unresolved_late_success_count`.
- `POST /api/payments/admin/orders/{id}/review-records/{record_id}/resolution` (chỉ Admin):
  - Cho phép ghi nhận `ACKNOWLEDGED` (luôn khả dụng, bắt buộc `note`) hoặc `RESOLVED_WITH_EVIDENCE` (chỉ khi đơn không còn `REVIEW`, bắt buộc `note` + `evidence_ref` như mã sao kê/hoàn tiền).
  - Tuyệt đối không chuyển trạng thái đơn sang `PAID` hay phát Outbox event.
- `GET /api/payments/admin/audit-logs` (chỉ Admin): tra cứu nhật ký kiểm toán theo `action` và `resource_id`.

## Migration & Kiểm thử

- Head hiện tại: `0005_querydr_review_audit` (nâng tiếp từ `0004_payment_receipts_review`).
- Bộ kiểm thử offline (`pytest`): **26 ca** (`test_payment.py`, `test_payment_migrations.py`, `test_reconciliation.py`).
- Bộ kiểm thử PostgreSQL đồng thời (`test_payment_postgres.py`): **4 ca** (IPN lặp, trùng `provider_transaction_no`, 2 thu ngân xác nhận CASH đồng thời, và **QueryDR đua đồng thời với IPN**).

```powershell
# Chạy trong container của stack kiểm thử cô lập:
docker compose -p gymflow-final-verify exec -T payment sh -ec 'PAYMENT_TEST_DATABASE_URL=$DATABASE_URL PYTHONPATH=/app python /tmp/gymflow-test-payment.py -v'
```
