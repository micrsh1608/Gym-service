# GymFlow 2.0 · Hợp đồng API, Webhook và Sự kiện (v2.0.1)

JSON dùng `snake_case`, UUID và mốc thời gian RFC 3339 có timezone. Tiền dùng số nguyên VND. API phân trang trả `{items, total, limit, offset}` (mặc định `limit=20`, tối đa `100`). Caddy thêm `Cache-Control: no-store` cho mọi `/api/*`, định tuyến `/api/notifications*` và `/api/policies*` về Membership, chặn webhook & `/internal/*` trên cổng `8080`, mở riêng `POST /api/payments/sepay/webhook` (và `GET` VNPay legacy) trên cổng `8081`, loại `X-Service-Token` từ bên ngoài và luôn gắn `X-Correlation-ID`.

```json
{"error":{"code":"BOOKING_RESTRICTED","message":"Tài khoản đang tạm khóa đặt lớp trong 7 ngày đến 07/12/2026 10:00 do đạt 3 lần vi phạm hiệu lực trong 30 ngày.","correlation_id":"b0db4bdc-b885-43ab-b360-6b116dbe9ad4"}}
```

## 1. Token & Cookie bảo mật

- **Access JWT (RS256)**: `iss=gymflow-membership`, `aud=gymflow-api`, `sub`, `exp` (15 phút), `role`, `token_version`, `sid`. Chỉ giữ trong RAM phía trình duyệt.
- **Refresh Cookie**: HttpOnly cookie `gymflow_refresh`, `Path=/api/auth`, `SameSite=Lax`, xoay vòng từng lần gọi `POST /api/auth/refresh`; tái sử dụng token đã quay vòng thu hồi toàn bộ phiên (`REFRESH_TOKEN_REUSED`).
- **Dynamic QR JWT (RS256)**: `iss=gymflow-membership`, `aud=gymflow-kiosk-qr`, `sub`, `sid`, `jti`, `iat`, `exp` (30 giây), `purpose` (`GYM_ACCESS` | `GROUP_CLASS`), `class_id?`. Không mang PII; bị từ chối ở mọi API yêu cầu `aud=gymflow-api`.
- **Kiosk Device Cookie**: HttpOnly cookie `gymflow_kiosk_device`, `Path=/api/kiosk`, `SameSite=Lax`, bảo vệ `Origin`/`Sec-Fetch-Site` CSRF và thu hồi tức thời bởi Admin.

## 2. Bảng mã HTTP tiêu chuẩn (v2.0.1)

| HTTP | Mã lỗi / Trường hợp tiêu biểu |
| --- | --- |
| 400 | Thiếu `Idempotency-Key`, mật khẩu cũ sai, payload webhook không phải JSON object |
| 401 | `INVALID_TOKEN`, `EMAIL_NOT_VERIFIED`, `INVALID_ACTION_TOKEN`, `INVALID_WEBHOOK_SIGNATURE`, `QR_EXPIRED`, `QR_INVALID`, `QR_SESSION_REVOKED`, `KIOSK_AUTH_REQUIRED`, `KIOSK_DEVICE_REVOKED`, `KIOSK_ACTIVATION_INVALID` |
| 403 | `FORBIDDEN`, `CSRF_ORIGIN_MISMATCH`, `MEMBER_INACTIVE`, `MEMBERSHIP_REQUIRED`, `MEMBERSHIP_BENEFIT_REQUIRED`, `KIOSK_SCOPE_MISMATCH`, `BOOKING_RESTRICTED` *(khi đang khóa 7 ngày — hoặc 409 theo ngữ cảnh Booking)*, `WAITLIST_NOT_ALLOWED_BY_PLAN` |
| 404 | `RESOURCE_NOT_FOUND`, `BOOKING_NOT_FOUND`, thông báo của hội viên khác (chống IDOR), `/internal/*` hoặc webhook trên cổng `8080` |
| 409 | `EMAIL_TAKEN`, `GOOGLE_ACCOUNT_LINK_REQUIRED`, `PAYMENT_PROVIDER_UNAVAILABLE`, `IDEMPOTENCY_CONFLICT`, `CLASS_FULL`, `WAITLIST_PRIORITY`, `WAITLIST_OFFER_WINDOW_CLOSED`, `HOLD_EXPIRED`, `BOOKING_RESTRICTED`, `STRIKE_ALREADY_REVERSED`, `BOOKING_ADVANCE_LIMIT`, `FUTURE_BOOKING_LIMIT`, `ALREADY_CHECKED_IN` (cổng `ENTRY`), `NO_OPEN_SESSION` (cổng `EXIT`), `BOOKING_RELEASED_UNCLAIMED`, `STANDBY_RELEASE_DISABLED`, `QR_WRONG_PURPOSE`, `QR_WRONG_CLASS`, `QR_ALREADY_USED`, `SCAN_DEBOUNCED`, `CLASS_CHECKIN_WINDOW_CLOSED`, `KIOSK_CLASS_NOT_ASSIGNED` |
| 413 / 415 | `AVATAR_TOO_LARGE` (>5 MiB) / `INVALID_AVATAR_TYPE` (không phải JPEG/PNG/WebP thật) |
| 422 | `VALIDATION_ERROR`, gói không gồm lớp nhưng đặt `booking_advance_days > 0`, chính sách sai phiên bản |
| 429 | `LOGIN_RATE_LIMITED`, `ACTION_RATE_LIMITED`, `RECONCILE_RATE_LIMITED` (kèm `Retry-After`) |
| 503 | `MEMBERSHIP_UNAVAILABLE`, `PAYMENT_UNAVAILABLE`, `STORAGE_UNAVAILABLE`, `GOOGLE_AUTH_UNAVAILABLE` |

## 3. Membership Service (`0009_notifications_policies`)

| Method · path | Quyền | Request và response chính |
| --- | --- | --- |
| POST `/api/auth/register` | Công khai | `{email,password,display_name,phone?,date_of_birth?,accepted_policy_version?}` → `202` chờ xác minh email & lưu `member_policy_consents` nếu truyền phiên bản hợp lệ |
| POST `/api/auth/email/resend`, `/verify`, `/password/forgot`, `/reset` | Công khai | Token dùng 1 lần qua SMTP TLS (tự bỏ qua domain kiểm thử RFC 2606); đặt lại mật khẩu tăng `token_version` & thu hồi mọi phiên |
| POST `/api/auth/google/challenge`, `/google`, `/google/link` | Công khai / Chủ phiên | Google GIS nonce 1 lần + JWKS RS256 + chặn auto-link email trùng |
| POST `/api/auth/login`, `/refresh`, `/logout`, `/logout-all`, GET/DELETE `/sessions`, POST `/change-password` | Công khai / Chủ phiên | Access JWT RAM + Refresh cookie HttpOnly xoay vòng + phát hiện replay |
| GET/PATCH `/api/profile/me`, PUT/GET/DELETE `/avatar`, GET `/pass`, POST `/pass/qr` | Chủ phiên / Member | Bổ sung `email_notifications_enabled` trên hồ sơ; Pass trả snapshot quyền đặt lớp; Dynamic QR 30s (`no-store`) |
| GET/POST/PATCH/DELETE `/api/plans` | Đọc công khai, ghi Admin | Bổ sung `booking_advance_days`, `max_future_bookings`, `allows_waitlist` (ràng buộc `0/0/false` khi không gồm lớp) |
| GET `/api/subscriptions/me/preview`, POST `/purchases`, `/class-upgrade`, `/resume`, GET `/me`, GET `/me/class-upgrade` | Member / Staff | Add-on `+50.000đ` nhận quota Standard (`7/3/true`), `remaining_days`, hết hạn theo `target.ends_at`; tách `fulfillment_status` (`PENDING`/`FULFILLED`/`REQUIRES_REVIEW`/`RESOLVED`) |
| GET `/api/subscriptions/review-queue`, POST `/api/subscriptions/{id}/resolve-review` | Admin | Hàng đợi giao dịch add-on `REQUIRES_REVIEW` (`PAID` nhưng gói gốc đã hết hạn) và ghi nhận giải quyết thủ công `{note, evidence_ref?}` kèm audit |
| GET `/api/notifications/me`, GET `/me/unread-count`, POST `/{id}/read`, POST `/me/read-all` | Chủ phiên | Trung tâm thông báo in-app phân trang (`unread_only`), đếm chưa đọc, đánh dấu đã đọc (chống IDOR `404`) |
| GET `/api/policies/current` | Công khai | Trả văn bản chính sách phiên bản hiện hành (`2026.11.v1`), cờ `is_demo_notice=true`, `demo_disclaimer` và 6 mục quy định |
| GET/POST `/api/policies/me/consent` | Member | Kiểm tra trạng thái đã đồng ý & ghi nhận xác nhận `{policy_version, source}` (`REGISTER`/`POLICY_PAGE`/`PURCHASE_PROMPT`) |
| GET `/internal/accounts/{id}/status?sid=`, GET `/internal/members/{id}/eligibility` | Booking/Payment (`X-Service-Token`) | Trả thêm `booking_advance_days`, `max_future_bookings`, `allows_waitlist`, `subscription_ends_at` để Booking thực thi hạn mức |

## 4. Payment Service (`0006_sepay`)

| Method · path | Quyền | Request và response chính |
| --- | --- | --- |
| GET `/api/payments/methods` | Công khai | `{methods:["CASH","SEPAY"]}` (chặn tạo đơn VNPay mới) |
| POST `/internal/payment-orders`, GET `/by-subscription/{id}` | Membership | Tạo đơn idempotent theo `Idempotency-Key` hoặc tra cứu đơn treo |
| GET `/api/payments/me`, `/{id}`, POST `/{id}/checkout`, `/retry`, `/cancel`, GET `/{id}/sepay/qr` | Member sở hữu / Staff | SePay VietQR EMVCo + SVG cùng origin (`private, no-store`), đếm ngược hết hạn |
| POST `/api/payments/sepay/webhook` | Provider-only (cổng `8081`) | Xác thực `X-SePay-Timestamp` (±300s) & `X-SePay-Signature` HMAC-SHA256 trên raw body; xử lý mọi bất thường; phát Outbox `payment.succeeded` |
| GET `/api/payments/cash/pending`, POST `/{id}/cash/confirm`, GET `/{id}/receipt` | Staff/Admin / Chủ đơn | Thu tiền mặt idempotent sinh 1 biên nhận `GF-...` & phát Outbox |
| GET `/api/payments/admin/orders`, `/{id}`, `/stats`, `/cash-by-staff`, `/audit-logs`, POST `/{id}/reconcile`, POST `/{id}/review-records/{record_id}/resolution` | Admin | Tách doanh thu `SePay Test` / `Tiền mặt` / `VNPay lịch sử`; đối soát SePay API v2 & VNPay QueryDR |

## 5. Booking, Smart Kiosk & Lifecycle Service (`0010_kiosk_standby_outbox`)

| Method · path | Quyền | Request và response chính |
| --- | --- | --- |
| GET/POST/PATCH `/api/rooms`, `/api/trainers`, PUT/GET/DELETE `/api/trainers/{id}/avatar` | Bearer / Admin | Phòng tập, HLV (kèm `TRAINER_CREATED`/`TRAINER_UPDATED` audit log & đồng bộ `GymClass.instructor` cho lớp sắp tới) và ảnh HLV trên Firebase Storage (`private, no-store`) |
| GET/POST/PATCH `/api/classes`, GET `/api/classes/review-queue`, POST `/{id}/incident`, `/{id}/cancel`, `/{id}/complete` | Công khai / Staff / Admin | Hỗ trợ lọc `trainer_id` trên `GET /api/classes`; `ClassView` bổ sung `finalization_status`, `finalized_by_role`, `has_attendance_incident`, `incident_note`, `review_reason`, `schedule_version`; `POST /{id}/incident` gắn cờ sự cố ngăn auto-penalty; `POST /{id}/complete` hỗ trợ `{waive_no_show_strikes, reason?}` |
| POST/DELETE `/api/classes/{id}/book` | Member | Kiểm tra hạn mức đặt trước (`booking_advance_days`), trần suất tương lai (`max_future_bookings`), không bị khóa 7 ngày; hủy **`< 4 giờ`** cộng strike 30 ngày & đánh giá khóa 7 ngày; phát Outbox `booking.confirmed` / `booking.cancelled` |
| POST/GET/DELETE `/api/classes/{id}/waitlist/me`, POST `/{id}/holds/{hold_id}/accept` | Member | Kiểm tra `allows_waitlist`; hold TTL **`10 phút`**, cutoff **`T-15 phút`** (tối thiểu `2 phút` phản hồi); hold của chính mình không bị tính trùng vào cap suất tương lai |
| POST `/api/classes/{id}/standby/check-in`, `/{id}/standby/release`, POST `/api/bookings/{id}/reclaim` | Staff / Admin | Chỉ mở khi `CLASS_STANDBY_RELEASE_ENABLED=true` (mặc định `false` → `409 CLASS_STANDBY_DISABLED`); sử dụng trạng thái `RELEASED_UNCLAIMED`, bảo toàn sức chứa & không phạt oan |
| GET `/api/bookings/me`, GET `/api/bookings/me/quota`, GET `/api/bookings/me/strikes`, GET `/api/members/{id}/strikes`, POST `/api/bookings/strikes/{strike_id}/reverse` | Member / Staff / Admin | Trả hạn mức đặt lớp hiện hành, tách riêng điểm vi phạm 30 ngày vs lịch sử khóa 7 ngày (`booking_restrictions`); Caddy ưu tiên định tuyến `/api/members/{id}/strikes` về Booking; Admin gỡ điểm trực tiếp (kể cả `LATE_CANCELLATION` & `NO_SHOW`) kèm lý do kiểm toán (`BOOKING_STRIKE_REVERSED`) tự thu hồi lệnh khóa liên quan (`409 STRIKE_ALREADY_REVERSED` nếu gỡ lặp) |
| PATCH `/api/classes/{id}/bookings/{bid}/attendance`, POST `.../correction` | Staff / Admin | Điểm danh thủ công & hiệu chỉnh `ATTENDED ↔ NO_SHOW` (Admin không tạo khóa hồi tố oan) |
| POST `/api/attendance/check-in`, `/{id}/check-out`, `/{id}/close`, GET `/open`, `/me` | Staff / Member | Check-in/check-out thủ công nhận tùy chọn `{reason}` lưu kiểm toán (`STAFF_MANUAL_CHECK_IN` / `STAFF_MANUAL_CHECK_OUT`) |
| GET/POST `/api/kiosk/devices`, PATCH `/{id}`, POST `/{id}/activation`, `/{id}/revoke`, POST `/activate`, GET `/me`, POST `/gym/scan`, `/class/scan` | Admin / Kiosk Cookie | Thiết bị `GYM` hỗ trợ `access_mode` (`ENTRY` / `EXIT` / `BIDIRECTIONAL`); `ENTRY` chặn `409 ALREADY_CHECKED_IN`, `EXIT` chặn `409 NO_OPEN_SESSION` và bỏ qua kiểm tra hết hạn gói; `class/scan` chặn `409 BOOKING_RELEASED_UNCLAIMED` |

## 6. RabbitMQ Events Contract (Exchange `gymflow.events`)

Exchange topic bền vững `gymflow.events` phục vụ hai luồng sự kiện tách hàng đợi, cùng cấu trúc retry (`2s`, `8s`, `30s`, `60s`) và DLQ:

| Hàng đợi durable | Routing Keys | Nguồn phát | Mục đích & Chống trùng lặp |
| --- | --- | --- | --- |
| `membership.payment-succeeded` | `payment.succeeded`, `payment.failed`, `payment.cancelled` | Payment Outbox Worker | Kích hoạt/gia hạn gói tập hoặc add-on (kèm phân nhánh `REQUIRES_REVIEW` nếu gói gốc đã hết hạn) + tạo thông báo cho hội viên. Chống trùng theo `processed_events.event_id`. |
| `membership.booking-notifications` | `booking.*` (`booking.confirmed`, `booking.cancelled`, `booking.waitlist.offered`, `booking.waitlist.closed`, `booking.strike.recorded`, `booking.restriction.created`, `booking.restriction.revoked`, `booking.class.cancelled`, `booking.class.rescheduled`, `booking.class.reminder`, `booking.class.needs_review`) | Booking Outbox Worker | Ghi `notifications` in-app (hội viên cho các sự kiện đặt lớp/strike; Staff & Admin hoạt động cho `booking.class.needs_review`) + lập lịch `notification_deliveries` (SMTP bất đồng bộ không chặn). Chống trùng tuyệt đối theo `notifications.dedup_key` (ví dụ `reminder:{booking_id}:v{schedule_version}:REMINDER_24H`). |

**Envelope chuẩn v1** (không mang mật khẩu, JWT, số tài khoản ngân hàng hay raw webhook payload):

```json
{
  "event_id": "UUID",
  "event_type": "booking.waitlist.offered",
  "schema_version": 1,
  "occurred_at": "2026-11-30T10:00:00Z",
  "correlation_id": "string",
  "dedup_key": "waitlist:offered:<hold_id>",
  "data": {
    "member_id": "UUID",
    "class_id": "UUID",
    "class_name": "HIIT toàn thân",
    "hold_expires_at": "2026-11-30T10:10:00Z"
  }
}
```
