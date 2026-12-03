# GymFlow v1.0.1 · Ghi chú phát hành (Business Hardening & Final QA)

Ngày phát hành: **27/11/2026** | Nâng cấp tương thích ngược trực tiếp từ **GymFlow v1.0.0** (không phá vỡ kiến trúc Microservices, không mất dữ liệu cũ).

## 1. Các hạng mục đã hoàn thiện (v1.0.0 → v1.0.1)

### P0 — Thanh toán, Đối soát, Độ bền & Ràng buộc nghiệp vụ cốt lõi
- **FIX-01 & FIX-02 — VNPay QueryDR 2.1.0 & Đối soát Admin**:
  - Bổ sung `POST /api/payments/admin/orders/{id}/reconcile` gọi chuẩn `POST https://sandbox.vnpayment.vn/merchant_webapi/api/transaction`, ký & xác minh HMAC-SHA512 nối `|` (9 trường request / 15 trường response) theo tài liệu VNPay chính thức.
  - Đồng bộ khóa `SELECT ... FOR UPDATE` với IPN (đua lệnh QueryDR ↔ IPN chỉ chốt `PAID` và phát đúng 1 Outbox event).
  - Bổ sung rate limit cooldown theo đơn (`429 RECONCILE_RATE_LIMITED` + `Retry-After`) và API ghi nhận xử lý ngoại lệ đối soát `POST /api/payments/admin/orders/{id}/review-records/{record_id}/resolution` (`ACKNOWLEDGED` / `RESOLVED_WITH_EVIDENCE` bắt buộc `evidence_ref`, không bao giờ tự ép `PAID`).
- **FIX-03 — Phục hồi đơn thanh toán treo (`/resume`)**:
  - Thêm `POST /api/subscriptions/me/{id}/resume` (Member) và `POST /api/members/{member_id}/subscriptions/{id}/resume` (Admin/Staff — Staff giới hạn đơn `CASH`) tra cứu đơn bên Payment trước khi tạo lại, bảo vệ không ghi đè trạng thái đã chốt bởi RabbitMQ.
  - Hiển thị nút **Phục hồi đơn** trên UI Gói của tôi, Thu ngân và Chi tiết hội viên.
- **FIX-04 — Chặn mở bán gói không có quyền vào phòng gym**:
  - Ràng buộc `NOT is_active OR allows_gym` ở Pydantic, route, UI tạo/sửa gói và DB `CHECK` constraint `ck_plans_active_benefits`. Migration `0004_plans_security_audit` tự động ngừng bán các gói active không có quyền gym nếu tồn tại, bảo toàn 100% snapshot lịch sử.

### P1 — Hoàn thiện vận hành thực tế phòng gym & Quản trị
- **FIX-05**: Xem trước mua/gia hạn nối tiếp (`GET /api/subscriptions/me/preview`, `GET /api/members/{id}/subscriptions/preview`) hiển thị dự kiến bắt đầu/kết thúc, cảnh báo gia hạn nối tiếp & disclaimer.
- **FIX-06**: Phát hiện phiên tập mở quá hạn (`stale_only=true`, ngưỡng `STALE_SESSION_HOURS=8` hoặc qua ngày Việt Nam) và đóng bất thường (`POST /api/attendance/{id}/close`) theo 2 chế độ `ADMIN_KNOWN_TIME` / `ADMIN_UNKNOWN_TIME` (không bịa `checked_out_at` hay `duration_seconds`).
- **FIX-07**: Tách bạch doanh thu theo kỳ (`CASH`, `VNPay Sandbox`, `Mock`) và hiển thị **Backlog đối soát toàn thời gian** (`review_backlog_count`, `unresolved_late_success_count`) trên Tổng quan và Tài chính kèm nút lọc nhanh không giới hạn ngày.
- **FIX-08**: Login rate limit bền vững trong PostgreSQL (`login_rate_limits`) trả `429` + `Retry-After`; Admin cấp lại mật khẩu tạm (`POST /api/members/{id}/reset-password`, `/api/staff/{id}/reset-password`) thu hồi JWT tức thời và buộc đổi mật khẩu.
- **FIX-09**: Bảng nhật ký kiểm toán nguyên tử ở cả 3 service (`membership_audit_logs`, `payment_audit_logs`, `booking_audit_logs`) kèm API tra cứu chỉ dành cho Admin qua Caddy.
- **FIX-10**: Quản lý phòng tập (`training_rooms`, CRUD Admin, xem Staff), gán phòng tập cho lớp học, khóa thứ tự tất định chống trùng phòng + trùng HLV và kiểm tra sức chứa phòng.
- **FIX-11**: Admin hiệu chỉnh điểm danh lớp (`POST /api/classes/{id}/bookings/{booking_id}/attendance/correction`, `ATTENDED <-> NO_SHOW`) kèm lý do bắt buộc và audit log.
- **FIX-12**: Tra cứu Tài chính theo mã hội viên `GF...`, báo cáo **Thu tiền mặt theo nhân viên** (`GET /api/payments/admin/cash-by-staff`), và trang Chi tiết hội viên hợp nhất (Hồ sơ + Gói tập + Ra vào + Đơn thanh toán cho Admin) tuân thủ database-per-service.
- **Sửa lỗi chủ động (`NEW-01..08`)**: Chặn vô hiệu hóa HLV đang có lớp diễn ra, chuẩn hóa SĐT HLV, thêm nút Hủy đơn CASH trên Thu ngân, đồng bộ `effective_order_status` khi replay, hoàn thiện thông báo lỗi tiếng Việt, sửa bố cục hàng "Đang tập" ở `/attendance` và sửa chuyển hướng sau đăng xuất giữa các vai trò.

## 2. Hành vi hệ thống khi Membership ngừng hoạt động (Fail-Closed)

GymFlow áp dụng mô hình **fail-closed có chủ đích** cho xác thực trạng thái tài khoản:
- Khi Membership container không phản hồi, mọi API người dùng cần kiểm tra trạng thái sống (`is_active`, `role`, `token_version`) tại Payment và Booking trả về `503 MEMBERSHIP_UNAVAILABLE` thay vì bỏ qua kiểm tra thu hồi phiên.
- VNPay IPN, Payment Outbox Worker và dữ liệu trong PostgreSQL/RabbitMQ tiếp tục bảo toàn nguyên vẹn; ngay khi Membership phục hồi, Payment và Booking hoạt động bình thường trở lại (đã kiểm chứng tự động bởi `scripts/verify_recovery.py`).

## 3. Các Migration mới trong v1.0.1

| Service | Head trước (v1.0.0) | Head mới (v1.0.1) | Tương thích dữ liệu cũ |
| --- | --- | --- | --- |
| Membership | `0003_plan_benefits_and_purchase` | `0004_plans_security_audit` | Giữ nguyên toàn bộ user & subscription snapshot |
| Payment | `0004_payment_receipts_review` | `0005_querydr_review_audit` | Giữ nguyên toàn bộ order, attempt, receipt, review_record, outbox |
| Booking | `0005_require_class_trainer` | `0006_sessions_rooms_audit` | Giữ nguyên trainer, class (`room_id=NULL` cho lớp cũ), booking & legacy attendance |

## 4. Các hạng mục phụ thuộc bên ngoài (`BLOCKED_EXTERNAL`) & Hướng dẫn kích hoạt

Trong bản kiểm thử cục bộ ngày 27/11/2026, `.env` chưa có thông tin kết nối dịch vụ bên ngoài nên 3 ca Cloud/Sandbox thật đang ở trạng thái **`BLOCKED_EXTERNAL`** (không giả lập kết quả):

### 4.1. Kích hoạt VNPay Sandbox thật (`DEP04` — FIX-14)
1. Đăng ký tài khoản merchant tại [VNPay Sandbox](https://sandbox.vnpayment.vn/) và lấy `VNPAY_TMN_CODE`, `VNPAY_HASH_SECRET`.
2. Mở HTTPS tunnel **chỉ trỏ vào cổng callback `127.0.0.1:8081`** (ví dụ Cloudflare Tunnel hoặc ngrok), không trỏ vào `8080`.
3. Đăng ký IPN URL trên trang merchant VNPay là `https://<tunnel-domain>/api/payments/vnpay/ipn`.
4. Cập nhật `.env`:
   ```env
   PAYMENT_VNPAY_ENABLED=true
   VNPAY_TMN_CODE=<mã_tmn_8_ký_tự>
   VNPAY_HASH_SECRET=<chuỗi_secret>
   VNPAY_RETURN_URL=https://<tunnel-domain>/api/payments/vnpay/return
   APP_WEB_BASE_URL=http://localhost:8080
   ```
5. Khởi động lại stack (`docker compose up -d --wait`) và kiểm thử thanh toán 1 đơn VNPay Sandbox + đối soát QueryDR trực tiếp từ trang `/finance/{id}`.

### 4.2. Kích hoạt Firebase Storage thật (`FB01`, `FB02` — FIX-13)
1. Tạo bucket Firebase Storage ở chế độ private và tải tệp JSON service account đặt ngoài thư mục Git (ví dụ `C:\secrets\firebase-membership.json` và `C:\secrets\firebase-booking.json`).
2. Điền vào `.env` (tên bucket **không** có `gs://`):
   ```env
   FIREBASE_STORAGE_BUCKET=<ten-bucket>
   FIREBASE_CREDENTIALS_SOURCE=C:/secrets/firebase-membership.json
   BOOKING_FIREBASE_STORAGE_BUCKET=<ten-bucket>
   BOOKING_FIREBASE_CREDENTIALS_SOURCE=C:/secrets/firebase-booking.json
   ```
3. Khởi động với overlay Firebase:
   ```powershell
   docker compose -f compose.yaml -f compose.firebase.yaml -f compose.booking-firebase.yaml up -d --build --wait
   ```
4. Thử upload, xem, thay thế và xóa ảnh đại diện ở `/profile` (Hội viên) và `/trainers` (Admin).
