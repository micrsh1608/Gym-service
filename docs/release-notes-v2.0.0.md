# GymFlow v2.0.0 — Ghi chú phát hành (Release Notes)

- **Ngày phát hành**: `28/11/2026` (UTC+7)
- **Nâng cấp từ**: `GymFlow v1.0.1 — Business Hardening & Final QA` (xem lịch sử tại [release-notes-v1.0.1.md](release-notes-v1.0.1.md))
- **Đặc tả tham chiếu**: [GymFlow_2.0_Antigravity_Final.md](../GymFlow_2.0_Antigravity_Final.md)

## Các thay đổi chính theo giai đoạn G0–G6

### G0 · Xác minh cấu hình, sao lưu và bảo toàn dữ liệu
- Xác minh cấu hình Docker Compose base + 2 overlay Firebase Storage, đồng bộ `PAYMENT_MEMBERSHIP_TOKEN` giữa Membership và Payment.
- Chuẩn hóa `.env.example` và chế độ **kiểm tra chỉ đọc** trên `scripts/setup_dev.py` để tuyệt đối không ghi đè `.env` hoặc cặp khóa JWT RSA hiện hữu.
- Sao lưu custom-format (`pg_dump -Fc`) và kiểm chứng phục hồi cô lập 100% số dòng cho cả 3 database trước khi áp migration.

### G1 · Xác thực hiện đại, Google GIS, Email/SMTP & Phiên xoay vòng
- Rút Access JWT RS256 xuống 15 phút (bổ sung claim `sid`), lưu thuần trong bộ nhớ RAM (loại bỏ `sessionStorage`), thêm Refresh Token xoay vòng qua cookie HttpOnly `gymflow_refresh` (`Path=/api/auth`, `SameSite=Lax`) với phát hiện replay thu hồi toàn bộ chuỗi phiên và đồng bộ đa tab (`navigator.locks` + `BroadcastChannel`).
- Bổ sung xác minh email & đặt lại mật khẩu dùng token 1 lần (SHA-256 digest, chống dò email, gửi SMTP TLS) và đăng nhập **Google Identity Services** (JWKS RS256, nonce 1 lần, chặn auto-link trùng tài khoản cũ/Staff/Admin, hỗ trợ liên kết tường minh trong Hồ sơ).
- Mở rộng `GET /internal/accounts/{id}/status?sid=` để Payment và Booking thu hồi phiên tức thời xuyên 3 service.
- Migration Membership: `0005_auth_sessions` (giữ nguyên tài khoản legacy với `email_verification_required=false`).

### G2 · Thanh toán SePay VietQR (Test mode), Webhook & Bảo toàn Tiền mặt/VNPay
- Triển khai consumer-first nhận phương thức `SEPAY` trên Membership (`0006_sepay_method`), chặn tạo đơn `VNPAY` mới (`409 PAYMENT_PROVIDER_UNAVAILABLE`) nhưng giữ nguyên lịch sử và đối soát VNPay cũ.
- Triển khai `services/payment/app/sepay.py` và migration `0006_sepay`: sinh VietQR EMVCo NAPAS 247 + ảnh SVG cùng origin, xác thực `POST /api/payments/sepay/webhook` bằng HMAC-SHA256 (`X-SePay-Timestamp` ±300s, `X-SePay-Signature`) trên raw body, đối soát **SePay API v2** (phân trang + backoff 429), xử lý toàn bộ bất thường (`AMOUNT_MISMATCH`, `UNKNOWN_CODE`, `WRONG_ACCOUNT`, `LATE_TRANSFER`, `DUPLICATE_TRANSFER`, `AMBIGUOUS_MATCH`), khóa đồng bộ `PaymentOrder -> PaymentAttempt` và kích hoạt gói qua **Transactional Outbox + RabbitMQ**.
- Tách cổng Caddy: `:8080` chặn webhook trước matcher Payment rộng; `:8081` chỉ mở `POST /api/payments/sepay/webhook` và `GET` legacy VNPay.

### G3 · Thẻ hội viên số, Dynamic QR RS256 & Kiosk Phòng tập/Lớp
- Bổ sung `GET /api/profile/me/pass` và `POST /api/profile/me/pass/qr` (Membership): Dynamic QR RS256 TTL 30 giây dùng `aud="gymflow-kiosk-qr"` (không chứa PII/access token, SVG `viewBox` responsive, `Cache-Control: no-store`).
- Bổ sung quản trị thiết bị Kiosk (`GET/POST /api/kiosk/devices`, `/activation`, `/revoke`, `PATCH`), kích hoạt 1 lần đổi cookie HttpOnly `gymflow_kiosk_device` (`Path=/api/kiosk`, bảo vệ Origin/CSRF), `POST /api/kiosk/gym/scan` (khóa hội viên dùng chung, tiêu thụ `jti` đơn nhất, debounce 10s, cho phép check-out dù gói vừa hết hạn) và `POST /api/kiosk/class/scan` (`[starts_at-15p, ends_at)`, không tự tạo booking, màn hình công cộng tối giản không PII).
- Migration Booking: `0007_kiosk_and_access` (bảo toàn bản ghi `LEGACY` và `STAFF`).

### G4 · Smart Booking: Waitlist FIFO, Giữ chỗ 15 phút & Booking Strike
- Bổ sung `class_waitlist_entries`, `booking_holds`, `booking_strikes` (`0008_waitlist_and_strikes`), API `POST/GET/DELETE /api/classes/{id}/waitlist/me`, `POST /api/classes/{id}/holds/{hold_id}/accept`, `GET /api/bookings/me/strikes` và worker nền `booking-waitlist-worker`.
- Thực thi giữ chỗ `min(now+15p, starts_at)`, bảo vệ thứ tự FIFO khi Membership tạm lỗi (`409 WAITLIST_PRIORITY`), hủy muộn `<2h` & `NO_SHOW` cộng strike 30 ngày (idempotent, không hồi tố dữ liệu cũ), Admin hiệu chỉnh điểm danh đồng bộ strike trong cùng transaction, và ngưỡng 3 strike chặn đặt mới/nhận hold (`409 BOOKING_RESTRICTED`).

### G5 · Firebase Storage thật, PWA mobile-first & UI 4 vai trò
- Nghiệm thu thật cả 2 bucket Firebase Storage riêng biệt (Membership & Booking/HLV) với proxy `Cache-Control: private, no-store`, RBAC, MIME (`415`), 5 MiB (`413`), thay ảnh xóa ảnh cũ và dọn sạch object thử nghiệm.
- Bổ sung PWA: `frontend/public/manifest.webmanifest`, `frontend/public/sw.js` (chỉ cache asset tĩnh, tuyệt đối không cache `/api/*`, QR hay ảnh riêng tư), 3 PNG icon (`192`, `512`, `maskable-512`), `frontend/src/pwa.ts`, banner ngoại tuyến & khóa thao tác mutating khi offline.
- Nghiệm thu Browser & Mobile QA 4 vai trò (`1280px`, `768px`, `390px`, `360px`): 0 console errors, 0 tràn ngang.

## Kiểm chứng chất lượng & Gói bàn giao

- **Backend tự động**: `125/125 PASS` (`56 Membership + 30 Payment + 5 Payment PostgreSQL + 34 Booking PostgreSQL`).
- **Tích hợp live & Khôi phục**: `20/20 PASS` (`demo.py smoke`, `verify_cash.py`, `verify_operations.py`, `verify_recovery.py`) + Caddy `Valid configuration`.
- **Migration 2 đường**: DB mới & nâng cấp từ bản sao `v1.0.1` đều đạt single Alembic head, `alembic check` 0 drift và 100% số dòng/digest bảo toàn.
- **Gói mã nguồn phát hành**: `deliverables/GymFlow-v2.0.0-source.zip` (đã xác minh quét bí mật, chứa đủ tài nguyên PWA và chạy thử từ bản giải nén sạch trên stack Docker mới). Xem thông số checksum SHA-256 trong [gymflow-2-progress.md](gymflow-2-progress.md).
