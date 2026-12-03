# GymFlow 2.0 · Nhật ký triển khai và nghiệm thu

Bắt đầu ngày `28/11/2026` (UTC+7), hạn nộp `07/12/2026`. Cơ sở: `GymFlow v1.0.1` tại `D:\final_SOA` theo đặc tả [GymFlow_2.0_Antigravity_Final.md](../GymFlow_2.0_Antigravity_Final.md). Mọi giá trị bí mật trong `.env`, `.secrets/` và token xác thực đều được che khỏi báo cáo và log.

## Tổng quan tiến độ theo giai đoạn

| Giai đoạn | Ưu tiên | Trạng thái | Tóm tắt bằng chứng |
| --- | --- | --- | --- |
| G0 · Cấu hình Docker, sao lưu & Payment auth | P0 | `PASS` | 9 container khỏe; `PAYMENT_MEMBERSHIP_TOKEN` khớp ở Membership & Payment (len=38, sha256 prefix `59a07736`); 3/3 API Payment trả `200 OK`; sao lưu & phục hồi cô lập 3 DB khớp 100% số dòng; cập nhật `.env.example` & `scripts/setup_dev.py`. |
| G1 · Tài khoản, Google GIS, Email & Phiên | P0 | `PASS` | 55/55 Membership pytest (gồm `test_auth_sessions.py`); frontend build pass; kết nối thật Google JWKS (2 RSA keys) & Gmail SMTP TLS 587 auth `250 OK`; tách biến theo service trong Compose & cập nhật CSP Caddy. |
| G2 · SePay VietQR Test mode, Webhook & Đối soát | P0 | `PASS` | 30/30 Payment pytest (gồm `test_sepay.py`), 26/26 Membership consumer/migration tests, frontend build pass, live `GET userapi-sandbox.sepay.vn/v2/transactions` `200 OK`, tách Caddy `:8080`/`:8081`. |
| G3 · Digital Membership Pass, Dynamic QR & Kiosk | P0 | `PASS` | 56/56 Membership pytest (gồm `test_digital_membership_pass_and_dynamic_qr`), 31/31 Booking PostgreSQL tests + `alembic check` (gồm `test_kiosk.py` concurrent JTI, debounce, expired-plan checkout & class window), frontend build pass. |
| G4 · Smart Booking, Waitlist FIFO & Strike | P0 | `PASS` | 34/34 Booking PostgreSQL tests + `alembic check` (gồm `test_waitlist.py` FIFO, race chỗ cuối, hold hết hạn/worker, ưu tiên hàng chờ khi Membership lỗi tạm, biên hủy 2h, no-show, hiệu chỉnh Admin & chặn 3 strike), Compose & frontend build pass. |
| G5 · Firebase Storage, PWA & UI theo vai trò | P0/P1 | `PASS` | Nghiệm thu thật 2 bucket Firebase (Membership & Booking: upload/read `private, no-store`/replace/delete/RBAC/415/413); PWA `manifest.webmanifest` + `sw.js` + 3 PNG icons; live SePay→Outbox→RabbitMQ & Kiosk E2E; Browser QA 4 vai trò (`1280`/`768`/`390`/`360px`) 0 tràn ngang sau khi sửa SVG `viewBox` & deep-link `/kiosk/devices`. |
| G6 · Hồi quy, Migration, Tài liệu & Đóng gói ZIP | P0 | `PASS` | `verify_release.ps1` (`125/125` backend tests + `20/20` live/recovery + Caddy valid); nâng cấp bản sao `v1.0.1 → v2.0.0` khớp 100% số dòng/digest; nâng cấp stack `gymflow` thật an toàn giữ nguyên dữ liệu; đồng bộ toàn bộ docs/báo cáo/slide/demo; đóng gói & kiểm thử bản giải nén sạch `deliverables/GymFlow-v2.0.0-source.zip`. |
| v2.0.1 · Real-World Business Hardening (G0–G5) | P0/P1 | `PASS` | Hoàn thiện GF201–GF215 (khóa 7 ngày, hạn mức lớp theo gói, auto-completion + `NEEDS_REVIEW`, add-on `target.ends_at` + `REQUIRES_REVIEW`, waitlist 10p/T-15p, Notification Center Outbox→RabbitMQ→Membership, Smart Kiosk `ENTRY`/`EXIT`/`BIDIRECTIONAL`, Chính sách `2026.11.v1`). Chi tiết tại [gymflow-2-business-hardening-progress.md](gymflow-2-business-hardening-progress.md) và [release-notes-v2.0.1.md](release-notes-v2.0.1.md). |

---

## G0 · Xác minh cấu hình Docker và bảo toàn dữ liệu (`PASS` · 28/11/2026)

### Tệp đã thay đổi
- [.env.example](../.env.example): bổ sung đầy đủ 9 biến nền tảng với giá trị rỗng (gồm `PAYMENT_MEMBERSHIP_TOKEN`), tách rõ nhóm cấu hình SePay Test mode, Google Login, Email/SMTP và 2 kho ảnh Firebase.
- [scripts/setup_dev.py](../scripts/setup_dev.py): chuyển sang chế độ **kiểm tra chỉ đọc** khi `.env` đã tồn tại (không ghi đè `.env` hay cặp khóa PEM đang dùng); nhánh khởi tạo `.env` và cặp khóa RSA chỉ chạy trên checkout sạch bằng cờ exclusive (`O_CREAT | O_EXCL`).
- [docs/gymflow-2-progress.md](gymflow-2-progress.md): khởi tạo nhật ký tiến độ GymFlow 2.0.

### Migration
- Chưa áp migration mới trong G0. Revision hiện tại trên stack `gymflow`:
  - `gym_membership`: `0004_plans_security_audit (head)`
  - `gym_payment`: `0005_querydr_review_audit (head)`
  - `gym_booking`: `0006_sessions_rooms_audit (head)`

### Lệnh đã chạy và kết quả
1. Kiểm tra Compose base & 2 Firebase overlay:
   - `docker compose --env-file .env -f compose.yaml config --quiet` → `PASS` (exit `0`).
   - `docker compose --env-file .env -f compose.yaml -f compose.firebase.yaml -f compose.booking-firebase.yaml config --quiet` → `PASS` (exit `0`).
   - `docker compose --env-file .env -f compose.yaml -f compose.firebase.yaml -f compose.booking-firebase.yaml ps` → `PASS`: cả `9` container đều `Up (healthy)`.
2. Xác minh mount, volume và nạp cấu hình trên container đang chạy:
   - Volumes: `gymflow_postgres-data`, `gymflow_rabbitmq-data`.
   - Bind/Secret mounts: `jwt-public.pem`, `jwt-private.pem`, `membership-firebase.json -> /run/secrets/firebase-service-account`, `booking-firebase.json -> /run/secrets/booking-firebase-service-account`.
   - `PAYMENT_MEMBERSHIP_TOKEN`: đã nạp đồng nhất trong `gymflow-membership-1` và `gymflow-payment-1` (`len=38`, `sha256[:8]=59a07736`). Không cần recreate container trong G0.
   - `SEPAY_*`, `GOOGLE_*`, `SMTP_*`: hiện có đủ trong `.env` (34 biến không rỗng) nhưng chưa khai báo truyền vào `compose.yaml` (sẽ cấu hình theo service ở G1/G2).
   - Ready probes: `membership /ready`, `payment /ready`, `booking /ready`, `gateway /health` → đều `200 OK`.
3. Kiểm thử API Payment qua Gateway (`http://127.0.0.1:8080`) cho 3 vai trò (dùng tài khoản mẫu đang có trên stack):
   - `MEMBER` (`member1@gymflow.test`): `POST /api/auth/login` → `200`, `GET /api/payments/me` → `200 OK` (`items: len=1`).
   - `STAFF` (`staff@gymflow.test`): `POST /api/auth/login` → `200`, `GET /api/payments/cash/pending` → `200 OK` (`items: len=0`).
   - `ADMIN` (`admin@gymflow.test`): `POST /api/auth/login` → `200`, `GET /api/payments/admin/stats` → `200 OK`.
   - Kết luận: xác thực nội bộ `Payment → Membership` hoạt động ổn định, không phát sinh `503 MEMBERSHIP_UNAVAILABLE`.
4. Sao lưu 3 DB hiện hữu và kiểm chứng phục hồi trên PostgreSQL cô lập:
   - Thư mục sao lưu riêng tư (ngoài Git): `.secrets/pre-gymflow2-backup-20261128/` (`gym_membership.dump` 21.065 B, `gym_payment.dump` 23.814 B, `gym_booking.dump` 19.812 B). Giữ nguyên thư mục sao lưu cũ `.secrets/pre-final-backup-20261126-163550/`.
   - Phục hồi thử trên container tạm `gymflow-g0-restore-verify` (`postgres:16-alpine`): `pg_restore -l` và `pg_restore --no-owner --exit-on-error` đều `PASS` cho cả 3 DB.
   - Đối chiếu số hàng trước/sau phục hồi (khớp 100%):
     - `gym_membership`: `users=7` (gồm 6 demo + `huypham16082006@gmail.com`), `membership_plans=5`, `subscriptions=6`, `processed_events=2`, `login_rate_limits=1`, `member_code_numbers=1`, `membership_audit_logs=0`.
     - `gym_payment`: `payment_orders=3`, `payment_attempts=3`, `outbox_events=2`, `cash_receipts=0`, `payment_audit_logs=0`, `payment_review_records=0`.
     - `gym_booking`: `gym_classes=6`, `trainers=3`, `training_rooms=2`, `bookings=2`, `attendance_records=1`, `booking_audit_logs=2`.
5. Kiểm tra `python scripts/setup_dev.py` trên workspace đang có `.env`:
   - Kết quả: `PASS` (`Read-only check passed: existing .env and JWT key pair are intact and unmodified.`). `.env` giữ nguyên từng byte.

---

## G1 · Tài khoản, phiên và email (`PASS` · 28/11/2026)

### Tệp đã thay đổi / bổ sung
- Membership backend:
  - [services/membership/app/config.py](../services/membership/app/config.py): bổ sung cấu hình tập trung cho Access TTL (`900s`), Refresh TTL (`30 ngày`), Email verify (`24h`), Password reset (`30p`), Google challenge (`300s`), `GOOGLE_CLIENT_ID`, `SMTP_*`, `APP_WEB_BASE_URL`.
  - [services/membership/app/models.py](../services/membership/app/models.py): bổ sung `users.email_verified_at`, `users.email_verification_required`, cho phép `users.password_hash` nullable cho tài khoản chỉ dùng Google; thêm bảng `auth_identities`, `auth_action_tokens`, `auth_sessions`, `auth_refresh_tokens`, `google_auth_challenges`; mở rộng scope `login_rate_limits`.
  - [services/membership/alembic/versions/0005_auth_sessions.py](../services/membership/alembic/versions/0005_auth_sessions.py): migration nối `0004_plans_security_audit`, giữ nguyên tài khoản legacy (`email_verified_at=NULL`, `email_verification_required=false`).
  - [services/membership/app/auth.py](../services/membership/app/auth.py): access JWT RS256 15 phút có claim `sid`, kiểm tra phiên hoạt động, chặn QR-audience bearer vào API auth, bảo vệ `Origin`/`Sec-Fetch-Site` CSRF.
  - [services/membership/app/auth_email.py](../services/membership/app/auth_email.py): phát hành & tiêu thụ token xác minh/đặt lại dùng một lần (lưu SHA-256 digest), vô hiệu hóa token cũ trong cùng transaction, gửi SMTP TLS.
  - [services/membership/app/auth_sessions.py](../services/membership/app/auth_sessions.py): `POST /api/auth/refresh` xoay vòng trong transaction + phát hiện replay thu hồi cả family, `POST /api/auth/logout`, `POST /api/auth/logout-all`, `GET /api/auth/sessions`, `DELETE /api/auth/sessions/{session_id}`, HttpOnly cookie `gymflow_refresh` (`Path=/api/auth`, `SameSite=Lax`, không đặt `Domain`).
  - [services/membership/app/google_auth.py](../services/membership/app/google_auth.py): `POST /api/auth/google/challenge`, `POST /api/auth/google`, `POST /api/auth/google/link`; xác minh chữ ký JWKS RS256, `iss`, `aud`, `exp`, `nonce` dùng một lần; chính sách email có thẩm quyền (`@gmail.com` / Workspace `hd`), chặn auto-link email trùng (kể cả Staff/Admin), yêu cầu xác minh email GymFlow cho email bên thứ ba.
  - [services/membership/app/accounts.py](../services/membership/app/accounts.py), [services/membership/app/schemas.py](../services/membership/app/schemas.py), [services/membership/app/main.py](../services/membership/app/main.py): `POST /api/auth/email/resend` (202), `/api/auth/email/verify` (204), `/api/auth/password/forgot` (202), `/api/auth/password/reset` (204); mở rộng `GET /internal/accounts/{id}/status?sid=` giữ tương thích ngược (`response_model_exclude_none=True`); thu hồi phiên khi khóa/đổi/reset mật khẩu.
- Cross-service session revocation:
  - [services/payment/app/auth.py](../services/payment/app/auth.py) & [services/booking/app/security.py](../services/booking/app/security.py): đọc claim `sid` tùy chọn từ JWT và truyền `?sid=` sang Membership để từ chối ngay phiên đã logout/thu hồi.
- Hạ tầng & Frontend:
  - [compose.yaml](../compose.yaml), [frontend/Dockerfile](../frontend/Dockerfile), [infra/caddy/Caddyfile](../infra/caddy/Caddyfile): tách biến Google/SMTP vào riêng `membership`, truyền `VITE_GOOGLE_CLIENT_ID` qua build arg cho `frontend`, cấu hình CSP & COOP cho GIS và CSP chặt không script bên thứ ba trên `/verify-email`, `/reset-password`.
  - [frontend/src/api.ts](../frontend/src/api.ts), [frontend/src/session.tsx](../frontend/src/session.tsx), [frontend/src/people.tsx](../frontend/src/people.tsx), [frontend/src/people.css](../frontend/src/people.css), [frontend/src/main.tsx](../frontend/src/main.tsx): giữ access token trong bộ nhớ RAM (xóa `sessionStorage` cũ), điều phối single-flight refresh giữa request và tab qua `navigator.locks` + `BroadcastChannel`, thêm màn hình kiểm tra hộp thư, `/verify-email`, `/forgot-password`, `/reset-password`, nút Google GIS, liên kết Google và quản lý phiên trong Hồ sơ.
  - [services/membership/tests/test_auth_sessions.py](../services/membership/tests/test_auth_sessions.py), [services/membership/tests/test_membership.py](../services/membership/tests/test_membership.py), [scripts/demo.py](../scripts/demo.py).

### Kết quả kiểm thử G1
- `pytest` Membership (trong container `gymflow-membership-g1`): `55 passed, 0 failed` (`PASS`) — bao phủ đầy đủ đăng ký/xác minh/gửi lại/reset một lần/hết hạn/rate-limit/anti-enumeration, xoay vòng refresh + phát hiện reuse + CSRF Origin + thu hồi phiên đơn/tất cả + chặn QR token, Google GIS authoritative/third-party/conflict Staff&Admin/explicit link, và tương thích tài khoản legacy/quầy.
- Build Frontend (`docker build ./frontend` chạy `tsc --noEmit && vite build`): `PASS` (0 lỗi, 725ms).
- Kiểm tra kết nối dịch vụ bên ngoài thật:
  - Google JWKS (`https://www.googleapis.com/oauth2/v3/certs`): `PASS` (`200 OK`, 2 khóa RSA). *(Lưu ý: nghiệm thu đăng nhập popup Google hoàn chỉnh cần phiên đăng nhập tài khoản Google thật của người dùng trên trình duyệt HTTPS/origin đã đăng ký — sẽ ghi rõ mức nghiệm thu trong G5/G6).*
  - SMTP TLS (`smtp.gmail.com:587`, STARTTLS + đăng nhập credential `.env` + `NOOP`): `PASS` (`250 OK`).

---

## G2 · SePay VietQR Test mode và tiền mặt (`PASS` · 28/11/2026)

### Tệp đã thay đổi / bổ sung
- Membership (consumer-first):
  - [services/membership/alembic/versions/0006_sepay_method.py](../services/membership/alembic/versions/0006_sepay_method.py): mở rộng `ck_subscriptions_method` nhận `SEPAY`, bảo toàn toàn bộ snapshot `LEGACY`/`CASH`/`VNPAY`/`MOCK`.
  - [services/membership/app/models.py](../services/membership/app/models.py), [services/membership/app/schemas.py](../services/membership/app/schemas.py), [services/membership/app/subscriptions.py](../services/membership/app/subscriptions.py): chấp nhận `SEPAY` trong consumer/API, chặn tạo đơn `VNPAY` mới (`409 PAYMENT_PROVIDER_UNAVAILABLE`).
- Payment:
  - [services/payment/alembic/versions/0006_sepay.py](../services/payment/alembic/versions/0006_sepay.py): mở rộng constraint `provider` & `source`, thêm bảng `sepay_attempt_details` (unique `payment_code`) và `sepay_transaction_observations` (unique `(source, source_tx_id)` + `canonical_match_key`).
  - [services/payment/app/sepay.py](../services/payment/app/sepay.py): tạo payload EMVCo VietQR chuẩn NAPAS 247 + CRC16-CCITT và sinh ảnh SVG cục bộ cùng origin qua `segno`; xác thực `X-SePay-Timestamp` (±300s) & `X-SePay-Signature` HMAC-SHA256 trước khi parse JSON; chuẩn hóa thống nhất webhook (camelCase) và API v2 (snake_case); xử lý đầy đủ `AMOUNT_MISMATCH`, `UNKNOWN_CODE`, `WRONG_ACCOUNT`, `LATE_TRANSFER`, `DUPLICATE_TRANSFER`, `AMBIGUOUS_MATCH`, `IGNORED_OUTBOUND`, `ORDER_ALREADY_CLOSED`; đối soát API v2 phân trang + backoff `429 Retry-After`; khóa `PaymentOrder` trước `PaymentAttempt`.
  - [services/payment/app/config.py](../services/payment/app/config.py), [services/payment/app/models.py](../services/payment/app/models.py), [services/payment/app/schemas.py](../services/payment/app/schemas.py), [services/payment/app/orders.py](../services/payment/app/orders.py), [services/payment/app/api.py](../services/payment/app/api.py), [services/payment/app/callbacks.py](../services/payment/app/callbacks.py), [services/payment/app/admin.py](../services/payment/app/admin.py), [services/payment/app/main.py](../services/payment/app/main.py), [services/payment/requirements.txt](../services/payment/requirements.txt).
- Hạ tầng & Frontend:
  - [compose.yaml](../compose.yaml): chỉ truyền biến `SEPAY_*` và `PAYMENT_SEPAY_ENABLED` vào riêng service `payment`.
  - [infra/caddy/Caddyfile](../infra/caddy/Caddyfile): chặn `/api/payments/sepay/webhook`, `/api/payments/vnpay/ipn`, `/api/payments/vnpay/return` trên cổng `8080` trước matcher rộng; mở riêng `POST /api/payments/sepay/webhook` trên cổng `8081` (giữ GET legacy VNPay).
  - [frontend/src/commerce.tsx](../frontend/src/commerce.tsx), [frontend/src/finance.tsx](../frontend/src/finance.tsx), [frontend/src/overview.tsx](../frontend/src/overview.tsx): hiển thị VietQR SVG cùng origin, nút sao chép nội dung/STK, đồng hồ đếm ngược, nhãn Test mode mô phỏng, polling có backoff dừng khi ẩn tab hoặc terminal, tách doanh thu `SePay VietQR (Test)` khỏi `Tiền mặt` và `VNPay (Lịch sử)`.
  - [services/payment/tests/test_sepay.py](../services/payment/tests/test_sepay.py), [services/payment/tests/test_payment_postgres.py](../services/payment/tests/test_payment_postgres.py), [services/payment/tests/test_payment.py](../services/payment/tests/test_payment.py).

### Kết quả kiểm thử G2
- `pytest` Payment (`test_payment.py`, `test_payment_migrations.py`, `test_reconciliation.py`, `test_sepay.py`): `30 passed, 0 failed` (`PASS`).
- `pytest` Membership consumer/methods/migration: `26 passed, 0 failed` (`PASS`).
- Build Frontend (`docker build ./frontend`): `PASS` (0 lỗi, 923ms).
- Kết nối thật SePay Sandbox API v2 (`GET https://userapi-sandbox.sepay.vn/v2/transactions?limit=2`): `PASS` (`200 OK`, xác nhận đúng schema `status`, `data[]`, `meta.pagination`). *(Sẽ chạy thêm kịch bản tích hợp Outbox/RabbitMQ + PostgreSQL race test trên stack Docker cô lập ở G6).*

---

## G3 · Digital Membership Pass, Dynamic QR và Kiosk (`PASS` · 28/11/2026)

### Tệp đã thay đổi / bổ sung
- Membership:
  - [services/membership/app/pass_qr.py](../services/membership/app/pass_qr.py): `GET /api/profile/me/pass` (trả trạng thái gói, khoảng hiệu lực, quyền lợi và thẻ số hội viên) và `POST /api/profile/me/pass/qr` (ký RS256 Dynamic QR với `aud="gymflow-kiosk-qr"`, TTL 30s, payload tối thiểu `sub`/`sid`/`jti`/`iss`/`aud`/`iat`/`exp`/`purpose`/`class_id?`, kèm SVG cùng origin và `Cache-Control: no-store`).
  - [services/membership/app/main.py](../services/membership/app/main.py), [services/membership/requirements.txt](../services/membership/requirements.txt) (thêm `segno>=1.6,<2`).
  - [services/membership/tests/test_auth_sessions.py](../services/membership/tests/test_auth_sessions.py): bổ sung `test_digital_membership_pass_and_dynamic_qr` (xác minh chữ ký RS256, `aud`, chặn QR token dùng như Bearer API và cho phép mở thẻ khi gói hết hạn để check-out).
- Booking:
  - [services/booking/app/models.py](../services/booking/app/models.py) & [services/booking/migrations/versions/0007_kiosk_and_access.py](../services/booking/migrations/versions/0007_kiosk_and_access.py): thêm bảng `kiosk_devices`, `kiosk_activation_codes`, `kiosk_scan_requests` (`UNIQUE(device_id, idempotency_key)`), `consumed_qr_jtis` (`UNIQUE(issuer, jti)`); mở rộng `attendance_records` (`staff_id` nullable, `check_in_source`, `check_in_device_id`, `check_out_source`, `check_out_device_id`) và `bookings` (`attendance_source`, `attendance_device_id`) cùng ràng buộc actor bảo toàn dữ liệu `LEGACY` và `STAFF`.
  - [services/booking/app/kiosk.py](../services/booking/app/kiosk.py): quản trị thiết bị Kiosk (`GET/POST /api/kiosk/devices`, `/activation`, `/revoke`, `PATCH`), kích hoạt thiết bị bằng mã ngắn hạn dùng một lần cấp HttpOnly cookie `gymflow_kiosk_device` (`Path=/api/kiosk`, kiểm tra Origin/CSRF), `GET /api/kiosk/me`, `POST /api/kiosk/gym/scan` (khóa hội viên dùng chung, tiêu thụ JTI đơn nhất trong transaction, chống quét lặp 10s, cho phép check-out dù gói vừa hết hạn) và `POST /api/kiosk/class/scan` (khung giờ `[starts_at-15p, ends_at)`, xác minh `GROUP_CLASS` toàn buổi, không tự tạo booking, idempotent khi đã `ATTENDED`).
  - [services/booking/app/attendance.py](../services/booking/app/attendance.py), [services/booking/app/class_attendance.py](../services/booking/app/class_attendance.py), [services/booking/app/schemas.py](../services/booking/app/schemas.py), [services/booking/app/main.py](../services/booking/app/main.py), [compose.yaml](../compose.yaml).
  - [services/booking/tests/test_kiosk.py](../services/booking/tests/test_kiosk.py): kiểm thử PostgreSQL cho vòng đời Kiosk Gym/Class, hai thiết bị quét đồng thời cùng 1 QR (`[200, 409]`), debounce 10s, gói hết hạn vẫn check-out, idempotency replay & xung đột fingerprint, thu hồi thiết bị và luồng dự phòng Staff.
- Frontend:
  - [frontend/src/pass.tsx](../frontend/src/pass.tsx): thẻ hội viên số, QR động tự làm mới khi tab đang hiển thị và chuyển chế độ QR phòng tập / điểm danh lớp.
  - [frontend/src/kiosk.tsx](../frontend/src/kiosk.tsx): màn hình quản trị thiết bị Kiosk cho Admin (`/kiosk/devices`) và màn hình quét Kiosk công cộng (`/kiosk/gym`, `/kiosk/class`) hỗ trợ đầu đọc QR USB và camera (chỉ xin quyền trong secure context, tự xóa kết quả tối giản sau vài giây).
  - [frontend/src/api.ts](../frontend/src/api.ts), [frontend/src/main.tsx](../frontend/src/main.tsx).

### Kết quả kiểm thử G3
- `pytest` Membership (`gymflow-membership-g3`): `56 passed, 0 failed` (`PASS`).
- Booking PostgreSQL (`alembic upgrade head && alembic check && unittest discover` trên `postgres:16-alpine` cô lập): `31/31 OK` (`PASS`, `No new upgrade operations detected`).
- Build Frontend (`docker build ./frontend` — `tsc --noEmit && vite build`): `PASS` (0 lỗi, 1.04s). *(Nghiệm thu giao diện trình duyệt & Kiosk trên stack Docker cô lập sẽ hoàn tất trong G5).*

---

## G4 · Smart Booking, waitlist và strike (`PASS` · 28/11/2026)

### Tệp đã thay đổi / bổ sung
- Booking DB & Migration:
  - [services/booking/app/models.py](../services/booking/app/models.py) & [services/booking/migrations/versions/0008_waitlist_and_strikes.py](../services/booking/migrations/versions/0008_waitlist_and_strikes.py): bổ sung `class_waitlist_entries` (partial unique hàng chờ mở + index FIFO), `booking_holds` (partial unique hold active + index hết hạn + `booking_id` hỗ trợ idempotent accept), `booking_strikes` (`UNIQUE(booking_id, strike_type)` + ràng buộc trạng thái đảo ngược + index theo hội viên/hạn 30 ngày).
- Booking Backend & Worker:
  - [services/booking/app/strikes.py](../services/booking/app/strikes.py): quy tắc hủy muộn `<2h` và `NO_SHOW` (hiệu lực 30 ngày từ sự kiện gốc), ngưỡng chặn 3 strike (`409 BOOKING_RESTRICTED`), đồng bộ kích hoạt/đảo ngược strike trong cùng transaction khi Admin hiệu chỉnh điểm danh, endpoint `GET /api/bookings/me/strikes`.
  - [services/booking/app/waitlist.py](../services/booking/app/waitlist.py): `POST/GET/DELETE /api/classes/{class_id}/waitlist/me`, `POST /api/classes/{class_id}/holds/{hold_id}/accept` (idempotent khi accept lặp, giữ hold khi Membership tạm lỗi `503`, giải phóng khi mất quyền `403` hoặc hết hạn `409 HOLD_EXPIRED`), hàm `promote_waitlist_for_class` khóa lớp theo 3 pha đưa HTTP call ra ngoài khóa dài và không bỏ người khỏi hàng đợi khi mất kết nối tạm (`409 WAITLIST_PRIORITY`).
  - [services/booking/app/waitlist_worker.py](../services/booking/app/waitlist_worker.py) & [compose.yaml](../compose.yaml): tiến trình `booking-waitlist-worker` dùng chung image `gymflow-booking` (`pull_policy: never`) quét hết hạn và đẩy hàng chờ an toàn theo giờ DB.
  - [services/booking/app/classes.py](../services/booking/app/classes.py), [services/booking/app/class_attendance.py](../services/booking/app/class_attendance.py), [services/booking/app/schemas.py](../services/booking/app/schemas.py), [services/booking/app/main.py](../services/booking/app/main.py): tính chỗ gồm `booked + active_holds`, bảo vệ `PATCH` sức chứa/giờ lớp khi có hold, hủy lớp hủy toàn bộ booking/hold/waitlist không cộng strike, chốt lớp `complete` ghi strike `NO_SHOW` (idempotent, không hồi tố dữ liệu cũ).
  - [services/booking/tests/test_waitlist.py](../services/booking/tests/test_waitlist.py): kiểm thử PostgreSQL đầy đủ cho FIFO waitlist, tranh chấp 4 người lấy 1 chỗ cuối, hold hết hạn & worker, bảo vệ thứ tự hàng chờ khi Membership `503`, biên hủy 2 giờ, no-show, hiệu chỉnh Admin và chặn ở mức 3 strike.
- Frontend:
  - [frontend/src/api.ts](../frontend/src/api.ts), [frontend/src/components.tsx](../frontend/src/components.tsx), [frontend/src/booking.tsx](../frontend/src/booking.tsx), [frontend/src/booking.css](../frontend/src/booking.css), [frontend/src/overview.tsx](../frontend/src/overview.tsx): hiển thị chỗ còn lại, nút vào/rời waitlist, khung xác nhận giữ chỗ 15 phút, cảnh báo hủy muộn `<2h` và bảng tổng hợp vi phạm strike trong trang Lịch lớp & Lịch sử tập.

### Kết quả kiểm thử G4
- Booking PostgreSQL (`alembic upgrade head && alembic check && unittest discover` trên `postgres:16-alpine` cô lập): `34/34 OK` (`PASS`, `No new upgrade operations detected`).
- Build Frontend (`docker build ./frontend` — `tsc --noEmit && vite build`): `PASS` (0 lỗi, 893ms).
- Xác thực Compose (`compose.yaml` + 2 overlay Firebase với `booking-waitlist-worker`): `PASS` (exit `0`).

---

## G5 · Firebase Storage, PWA và UI theo vai trò (`PASS` · 28/11/2026)

### Tệp đã thay đổi / bổ sung
- PWA & Gateway:
  - [frontend/public/manifest.webmanifest](../frontend/public/manifest.webmanifest): cấu hình PWA standalone (`theme_color=#16211b`, `background_color=#f6f7f2`, 3 icon 192/512/maskable-512).
  - [frontend/public/sw.js](../frontend/public/sw.js): chỉ cache tài nguyên tĩnh được phép (`/assets/*`, `/icons/*`, `/manifest.webmanifest`, `/gym-*.webp`), chặn tuyệt đối `/api/*`, `/internal/*`, `/verify-email`, `/reset-password`, ảnh riêng tư và dữ liệu người dùng; xóa cache cũ khi `activate` và hỗ trợ `SKIP_WAITING`.
  - [frontend/public/icons/icon-192.png](../frontend/public/icons/icon-192.png), [icon-512.png](../frontend/public/icons/icon-512.png), [icon-maskable-512.png](../frontend/public/icons/icon-maskable-512.png).
  - [frontend/src/pwa.ts](../frontend/src/pwa.ts), [frontend/index.html](../frontend/index.html), [frontend/Caddyfile](../frontend/Caddyfile), [frontend/src/main.tsx](../frontend/src/main.tsx), [frontend/src/api.ts](../frontend/src/api.ts), [frontend/src/styles.css](../frontend/src/styles.css): đăng ký service worker, hiển thị banner ngoại tuyến và cập nhật phiên bản mới, khóa các yêu cầu mutating khi mất mạng, tăng kích thước vùng chạm trên mobile (`min-height: 44px`).
- Sửa lỗi phát hiện trong Browser QA:
  - [services/membership/app/pass_qr.py](../services/membership/app/pass_qr.py), [services/payment/app/sepay.py](../services/payment/app/sepay.py), [frontend/src/pass.tsx](../frontend/src/pass.tsx), [frontend/src/styles.css](../frontend/src/styles.css): dùng `omitsize=True` để SVG QR xuất `viewBox` responsive nằm gọn trong `.pass-qr-frame` (xóa hoàn toàn lỗi tràn ngang ở `1280px`, `390px`, `360px`).
  - [frontend/src/session.tsx](../frontend/src/session.tsx): giới hạn bỏ qua silent refresh chỉ cho 2 trang Kiosk công cộng (`/kiosk/gym`, `/kiosk/class`), giữ silent refresh cho deep-link `/kiosk/devices`; thêm `keepalive: true` cho `POST /api/auth/logout`.
  - [frontend/src/people.tsx](../frontend/src/people.tsx): bổ sung xem trước ảnh cục bộ có dọn `ObjectURL` trong `AvatarEditor` cùng trạng thái tải, ảnh mặc định và nút thử lại.

### Kết quả kiểm thử G5 (trên stack Docker cô lập `gymflow-g5-qa` cổng `18150`/`18151`)
- **Nghiệm thu Firebase Storage thật — Bucket Membership** (`membership-firebase.json`): `PASS` — từ chối file giả ảnh (`415 INVALID_AVATAR_TYPE`), từ chối `>5 MiB` (`413 AVATAR_TOO_LARGE`), upload PNG (`200`), đọc có xác thực kèm `Cache-Control: private, no-store`, chặn đọc không token (`401`), thay ảnh WebP (xóa ảnh cũ), xóa ảnh (`204` + đọc lại `404`, dọn sạch object test).
- **Nghiệm thu Firebase Storage thật — Bucket Booking/HLV** (`booking-firebase.json`): `PASS` — chặn Member/Staff upload (`403`), từ chối ảnh giả (`415`) và `>5 MiB` (`413`), Admin upload PNG (`200`), chặn đọc không token (`401`), Member đọc có xác thực kèm `Cache-Control: private, no-store`, thay ảnh JPEG, xóa ảnh (`204` + `404`, dọn sạch object test).
- **PWA & Gateway**: `PASS` — `caddy validate` hợp lệ; `manifest.webmanifest` (`application/manifest+json`), `sw.js` (`application/javascript`, `Cache-Control: no-cache`), 3 icon PNG hợp lệ; cổng `18150` trả `404` cho `/api/payments/sepay/webhook` và `/internal/*`, cổng `18151` chỉ nhận `POST /api/payments/sepay/webhook` (`401` khi thiếu chữ ký) và trả `404` cho `GET`.
- **E2E live trên 10 container**:
  - SePay VietQR checkout + SVG → HMAC-SHA256 webhook `:18151` (kèm replay) → Outbox → RabbitMQ → Membership kích hoạt gói `ACTIVE`: `PASS`.
  - Thẻ số + Dynamic QR `viewBox` → kích hoạt thiết bị Kiosk → Gym Kiosk check-in + idempotent replay + chặn dùng lại JTI (`409 QR_ALREADY_USED`): `PASS`.
- **Browser & Mobile UI QA (4 vai trò trên `1280x800`, `768x1024`, `390x844`, `360x740`)**: `PASS` — 0 lỗi console JS, 0 lỗi HTTP 5xx, 0 tràn ngang trên mọi khung hình sau sửa lỗi; kiểm chứng đầy đủ Member (`/overview`, `/pass` Gym & Class QR, `/classes` đặt & hủy, `/plans` SePay+Cash không có VNPay mới, `/history/bookings`, `/profile` phiên đăng nhập), Staff (`/classes`, `/cashier`, `/attendance`, `/members`, chặn `/finance` & `/kiosk/devices`), Admin (`/overview`, `/finance`, `/kiosk/devices` tạo & cấp mã kích hoạt) và Kiosk công cộng (`/kiosk/gym`, `/kiosk/class` không lộ PII/roster, fallback camera an toàn trên HTTP).
- *Ghi chú phạm vi môi trường*: nghiệm thu cài PWA lên màn hình chính điện thoại thật và quét camera trực tiếp yêu cầu truy cập từ thiết bị di động qua HTTPS (sẽ nêu rõ trong báo cáo bàn giao và kịch bản demo; mọi kiểm tra mã nguồn SW, MIME, responsive `360/390/768px`, fallback camera và E2E Kiosk đã đạt).

---

## G6 · Hồi quy toàn hệ thống, Migration 2 đường, Tài liệu & Bàn giao (`PASS` · 28/11/2026)

### Tệp đã thay đổi / bổ sung
- Kiểm thử & Đóng gói:
  - [scripts/verify_release.ps1](../scripts/verify_release.ps1): bổ sung `PAYMENT_SEPAY_ENABLED=true` và `tests/test_sepay.py`, giữ `.env`/PEM thật không bị ghi đè.
  - [scripts/verify_operations.py](../scripts/verify_operations.py): cập nhật kiểm tra đăng ký đồng thời tương thích trạng thái `202` xác minh email ở GymFlow 2.0.
  - [scripts/verify_migrations.py](../scripts/verify_migrations.py): bổ sung chế độ `--baseline v1.0.1` so sánh số dòng & MD5 digest các bảng v1.0.1 và kiểm chứng bất biến nâng cấp v2.0.0 (`email_verification_required=false` cho cohort cũ, backfill `check_in_source`, 0 strike hồi tố).
  - [scripts/package_release.py](../scripts/package_release.py): cập nhật allowlist gồm `GymFlow_2.0_Antigravity_Final.md`, `.webmanifest`, `.js`, `.png`, xác minh bắt buộc 5 tài nguyên PWA trong gói và tăng cường quét nội dung khóa riêng / Firebase service account JSON.
- Tài liệu & Hồ sơ bảo vệ:
  - [README.md](../README.md), [docs/02-thiet-ke-nen-tang.md](02-thiet-ke-nen-tang.md), [docs/03-hop-dong-api-su-kien.md](03-hop-dong-api-su-kien.md), [docs/04-kiem-thu-va-bao-ve.md](04-kiem-thu-va-bao-ve.md), [docs/release-notes-v2.0.0.md](release-notes-v2.0.0.md), [docs/gymflow-2-progress.md](gymflow-2-progress.md).
  - [deliverables/GymFlow-Kich-Ban-Demo.md](../deliverables/GymFlow-Kich-Ban-Demo.md), [deliverables/GymFlow-Bao-Cao.docx](../deliverables/GymFlow-Bao-Cao.docx) (bổ sung Chương 9 + bảng tổng hợp G0–G6), [deliverables/GymFlow-Bao-Ve.pptx](../deliverables/GymFlow-Bao-Ve.pptx) (cập nhật số liệu & bổ sung 3 slide GymFlow 2.0, tổng 12 slide). Bảo toàn [deliverables/GymFlow-Ket-Qua-RC1.txt](../deliverables/GymFlow-Ket-Qua-RC1.txt).

### Kết quả kiểm thử G6
1. **Hồi quy đầy đủ (`scripts/verify_release.ps1` trên project cô lập `gymflow-final-verify-cf95c4a0`, cổng `18150`/`18151`)**: `PASS`
   - `setup_dev.py` chỉ đọc: `.env` & PEM giữ nguyên.
   - `alembic check` ×3 DB: `No new upgrade operations detected.`
   - Seed idempotent ×2 (`app.seed` + `demo.py seed-classes`): `PASS`.
   - `demo.py smoke` (`8/8`), `verify_cash.py` (`3/3`), `verify_operations.py` (`5/5`), `verify_recovery.py` (`4/4` — dừng Consumer, dừng RabbitMQ, replay & DLQ, dừng Membership API): `PASS` (`20/20`).
   - Backend tự động: **125/125 PASS** (`56` Membership pytest, `30` Payment pytest gồm `test_sepay.py`, `5` Payment PostgreSQL concurrency gồm race SePay webhook vs reconcile & QueryDR vs IPN, `34` Booking PostgreSQL tests gồm Kiosk & Waitlist/Strikes).
   - `caddy validate`: `Valid configuration`.
2. **Kiểm chứng Migration nâng cấp `v1.0.1 → v2.0.0` (project cô lập `gymflow-v2-upgrade-test`)**: `PASS`
   - Khôi phục bản sao `.secrets/pre-gymflow2-backup-20261128/` → `verify_migrations.py capture --baseline v1.0.1` → nâng cấp tự động qua Alembic lên `0006_sepay_method`, `0006_sepay`, `0008_waitlist_and_strikes` → single head & `alembic check` `0` drift → `verify_migrations.py compare --baseline v1.0.1`: **100% số dòng & MD5 digest khớp tuyệt đối**, `huypham16082006@gmail.com|MEMBER|t|f` nguyên vẹn, `0` strike hồi tố.
3. **Nâng cấp an toàn stack `gymflow` đang chạy cục bộ (`8080`/`8081`, giữ nguyên `.env` và volume)**: `PASS`
   - Cả 10 container (kèm `booking-waitlist-worker` và 2 overlay Firebase) ở trạng thái `Up (healthy)`.
   - `alembic check` trên cả 3 DB thật đạt `0` drift; giữ nguyên 7 người dùng (gồm `huypham16082006@gmail.com`), 3 đơn thanh toán, 9 lớp tập.
   - Kiểm tra live `:8080`: `GET /api/payments/methods` trả `["CASH", "SEPAY"]`, 3 vai trò gọi Payment API trả `200 OK`, `/manifest.webmanifest` & `/sw.js` trả `200 OK`, `/api/payments/sepay/webhook` & `/internal/*` bị chặn `404`.
4. **Đóng gói `deliverables/GymFlow-v2.0.0-source.zip` & kiểm thử chạy từ bản giải nén sạch**: `PASS`
   - Số tệp nguồn: `193` tệp (không chứa `.env`, `.secrets/`, `__pycache__`, `.pytest_cache`, `*.dump`, `*.pyc`, `node_modules`, `dist`, `.venv`, `.git`, `demo.txt`, private key hay Firebase JSON; chứa đủ 5 tệp PWA).
   - Kích thước: `816.312` byte · **SHA-256**: `c4ce3da5df0e1f41214edc35a5c660ace39d1b60a0af6c3a05c0da05f997bb2c`.
   - Chạy thử bản giải nén sạch ngoài Git (`gymflow-zip-smoke`, cổng `18350`/`18351`): `setup_dev.py` tạo `.env` & RSA PEM mới → build 4 image → 10/10 container `healthy` → `alembic check` ×3 (`0` drift) → `app.seed` + `demo.py seed-classes` → `demo.py smoke` (`8/8 PASS`) → `caddy validate` (`Valid configuration`) → dọn sạch `down -v`.

### Tổng hợp minh bạch trạng thái tích hợp bên ngoài
| Tích hợp ngoài | Trạng thái | Ghi chú bằng chứng / Giới hạn môi trường |
| --- | --- | --- |
| Firebase Storage · Membership bucket | `PASS` (thật) | Upload PNG, đọc `private, no-store`, chặn 401/415/413, thay WebP, xóa 204+404 bằng `membership-firebase.json` |
| Firebase Storage · Booking/HLV bucket | `PASS` (thật) | RBAC 403, chặn 401/415/413, upload PNG, đọc `private, no-store`, thay JPEG, xóa 204+404 bằng `booking-firebase.json` |
| SePay Sandbox API v2 (`userapi-sandbox.sepay.vn`) | `PASS` (thật) | `GET /v2/transactions?limit=2` trả `200 OK` đúng schema; E2E checkout + SVG + webhook ký HMAC-SHA256 `:8081` → Outbox → RabbitMQ → kích hoạt gói `PASS` |
| SePay Dashboard đẩy webhook trực tiếp qua Internet | `BLOCKED` (hạ tầng mạng) | Yêu cầu HTTPS tunnel công khai trỏ vào `127.0.0.1:8081` và thao tác kích giao dịch từ SePay Dashboard |
| Gmail SMTP TLS (`smtp.gmail.com:587`) | `PASS` (thật) | Kết nối STARTTLS + đăng nhập credential `.env` + `NOOP` trả `250 OK` |
| Google OAuth2 JWKS & GIS | `PASS` (JWKS thật) / `BLOCKED` (popup tài khoản thật) | `https://www.googleapis.com/oauth2/v3/certs` trả `200 OK` (2 khóa RSA), nút GIS & `/api/auth/google/challenge` hoạt động; đăng nhập popup Google thật yêu cầu tài khoản Google người dùng trên origin đã đăng ký |
| Cài đặt PWA & Camera trên điện thoại thật | `BLOCKED` (thiết bị HTTPS) | Đã nghiệm thu `manifest.webmanifest`, `sw.js`, 3 icon PNG, responsive `360/390/768px`, fallback camera và E2E Kiosk; cài đặt Home Screen và `getUserMedia` camera trên điện thoại thật yêu cầu HTTPS |
