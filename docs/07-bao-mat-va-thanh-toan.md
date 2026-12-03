# GymFlow · Bảo mật và đối soát thanh toán (v1.0.1)

## 1. Xác thực, phân quyền và chống tấn công đăng nhập

- **Argon2 + JWT RS256**: Membership băm mật khẩu bằng Argon2id, phát hành JWT RS256 và gắn `token_version`. Khóa/mở tài khoản, tự đổi mật khẩu hoặc Admin cấp lại mật khẩu tạm (`POST /api/members/{id}/reset-password`, `/api/staff/{id}/reset-password`) đều tăng `token_version` trong DB để thu hồi ngay mọi phiên cũ trên cả 3 service.
- **Rate limit đăng nhập bền vững (v1.0.1 — FIX-08)**: Bảng `login_rate_limits` trong PostgreSQL giới hạn cả cặp `(email, client_ip)` (`LOGIN_RATE_LIMIT_MAX_ATTEMPTS=5`, cửa sổ `LOGIN_RATE_LIMIT_WINDOW_SECONDS=900`, khóa `LOGIN_RATE_LIMIT_COOLDOWN_SECONDS=900`) và theo `client_ip` (`LOGIN_IP_RATE_LIMIT_MAX_ATTEMPTS=25`). Khi vượt ngưỡng trả `429 LOGIN_RATE_LIMITED` kèm header `Retry-After` mà không tiết lộ email có tồn tại hay không; trạng thái giữ nguyên sau khi restart service.
- **Kiến trúc fail-closed khi Membership gián đoạn**: Payment và Booking gọi `GET /internal/accounts/{id}/status` (bảo vệ bởi service token riêng từng chiều gọi) để kiểm tra tài khoản còn hoạt động và đúng `token_version`. Khi Membership ngừng hoạt động hoàn toàn, các thao tác bảo vệ ở Payment/Booking trả `503 MEMBERSHIP_UNAVAILABLE` (fail-closed) thay vì tin mù quáng vào JWT chưa hết hạn; IPN từ VNPay, Outbox Worker và dữ liệu hiện hữu không bị ảnh hưởng.
- **Ranh giới Gateway (Caddy)**: Loại bỏ `X-Service-Token` từ client ngoài, chặn `/internal/*` trên cổng `8080`, và cô lập cổng `8081` chỉ cho phép `GET /api/payments/vnpay/return` và `GET /api/payments/vnpay/ipn`.

## 2. Nhật ký kiểm toán (Audit Logs — FIX-09)

Cả ba service đều có bảng audit riêng (`membership_audit_logs`, `payment_audit_logs`, `booking_audit_logs`), ghi nguyên tử trong cùng transaction với thao tác nghiệp vụ (nếu transaction rollback thì không để lại audit rác) và chỉ cho phép **Admin** đọc qua:
- `GET /api/audit/membership` (khóa/mở tài khoản, tạo/sửa staff, Admin reset mật khẩu, tạo/sửa/ngừng bán gói tập)
- `GET /api/payments/admin/audit-logs` (xác nhận tiền mặt, hủy đơn, đối soát VNPay QueryDR, ghi nhận xử lý ngoại lệ đối soát)
- `GET /api/audit/booking` (đóng phiên tập bất thường, điều chỉnh điểm danh lớp, hủy lớp, quản lý phòng tập)

Tuyệt đối không ghi mật khẩu, JWT, `VNPAY_HASH_SECRET`, chuỗi ký hoặc credentials Firebase vào audit log hay ứng dụng log.

## 3. Thu tiền, đối soát VNPay QueryDR và xử lý ngoại lệ

1. **Tiền mặt (`CASH`)**: Xác nhận qua `POST /api/payments/{id}/cash/confirm` kèm `Idempotency-Key` UUID và đúng `received_amount_vnd`. Một đơn `CASH` chỉ sinh tối đa một biên nhận duy nhất (`cash_receipts`) và một sự kiện Outbox `payment.succeeded`.
2. **VNPay IPN & QueryDR 2.1.0 (FIX-01 / FIX-02)**:
   - Return (`GET /api/payments/vnpay/return`) chỉ xác minh chữ ký và chuyển hướng; tuyệt đối không chốt `PAID`.
   - IPN và Admin QueryDR (`POST /api/payments/admin/orders/{id}/reconcile`) chia sẻ cùng nguyên tắc khóa hàng `SELECT ... FOR UPDATE` trên `payment_orders` và `payment_attempts`.
   - QueryDR sử dụng checksum nối `|` bằng HMAC-SHA512 cho request (9 trường) và response (15 trường) theo tài liệu chính thức VNPay 2.1.0.
   - Chỉ `ResponseCode="00" & TransactionStatus="00"` (kèm `TransactionType` hợp lệ, khớp số tiền/merchant và `TransactionNo` khác 0) mới chốt `PAID`. Chỉ `ResponseCode="00" & TransactionStatus="02"` mới mở lại retry (`attempt -> FAILED`, `order -> PENDING`). Mọi mã mơ hồ (`91`, `01`, `04`, `07`), sai chữ ký hoặc lỗi mạng đều giữ nguyên `REVIEW`.
3. **Backlog đối soát toàn thời gian & ghi nhận ngoại lệ**:
   - `GET /api/payments/admin/stats` luôn trả `review_backlog_count` toàn thời gian (không bị ẩn bởi bộ lọc ngày) để Admin không bỏ sót đơn `REVIEW` cũ hoặc đơn đã đóng có `SUCCESS_AFTER_ORDER_CLOSED`.
   - Admin ghi nhận quá trình xử lý bằng `POST /api/payments/admin/orders/{id}/review-records/{record_id}/resolution` (`ACKNOWLEDGED` hoặc `RESOLVED_WITH_EVIDENCE` kèm `evidence_ref` khi đơn đã terminal). Thao tác này **không bao giờ** chuyển đơn thành `PAID`.

## 4. Lưu trữ ảnh đại diện (Firebase Storage)

Chỉ chấp nhận JPEG, PNG, WebP tối đa 5 MiB (kiểm tra magic bytes và giới hạn giải mã pixel). Lưu trên private bucket với tên object UUID, metadata nằm trong DB riêng của Membership/Booking. Lỗi storage không làm gián đoạn luồng nghiệp vụ chính.

Ảnh tài khoản lưu theo vai trò hiện tại trong `gymflow/members/{id}/avatars/`, `gymflow/staff/{id}/avatars/` hoặc `gymflow/admins/{id}/avatars/`. Ảnh HLV dùng `gymflow/trainers/{id}/avatars/` trên bucket Booking. Server xác định vai trò từ tài khoản đã xác thực. Quyền đọc vẫn được kiểm tra qua API.

JPEG điện thoại có dữ liệu MPO được chuyển ảnh chính sang JPEG để dùng làm avatar, có áp dụng chiều xoay EXIF. Ảnh phụ được bỏ qua. Giới hạn 5 MiB và giới hạn kích thước vẫn áp dụng. [Tài liệu Pillow về MPO](https://pillow.readthedocs.io/en/stable/handbook/image-file-formats.html#mpo)

Đọc ảnh từ Firebase theo từng đoạn tối đa 256 KiB, giới hạn tổng kích thước từ metadata và cố định generation để tránh ghép byte từ các phiên bản object khác nhau. Timeout của transport được trả về lỗi `503 STORAGE_UNAVAILABLE`.

Ảnh cũ được đọc theo khóa trong database. Công cụ `python -m app.migrate_avatar_paths` trong container Membership xem trước các ảnh cần chuyển, thêm `--apply` để thực hiện. Công cụ khóa tài khoản, sao chép và đối chiếu byte, cập nhật khóa trong transaction rồi xóa object cũ. Sao lưu database và ảnh trước khi áp dụng.

Xem [Báo cáo kiểm thử v1.0.1](hardening-test-report.md) và [Ghi chú phát hành v1.0.1](release-notes-v1.0.1.md).
