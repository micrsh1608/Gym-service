# GymFlow v2.0.1 — Ghi chú phát hành (Final Release Notes)

- **Ngày phát hành**: `30/11/2026` (UTC+7)
- **Nâng cấp từ**: `GymFlow v2.0.0` (xem lịch sử tại [release-notes-v2.0.0.md](release-notes-v2.0.0.md) và [release-notes-v1.0.1.md](release-notes-v1.0.1.md))
- **Đặc tả tham chiếu**: [GymFlow_2.0_RealWorld_Business_Hardening_Antigravity.md](../GymFlow_2.0_RealWorld_Business_Hardening_Antigravity.md)
- **Nhật ký kiểm chứng G0–G5**: [gymflow-2-business-hardening-progress.md](gymflow-2-business-hardening-progress.md)

---

## 1. Tóm tắt thay đổi nghiệp vụ & kỹ thuật (GF201–GF215)

### P0 · Chính sách công bằng, Quyền lợi gói, Chốt lớp tự động & Add-on
- **GF201 · Hệ thống Booking Strike 30 ngày & Khóa đặt lớp đúng 7 ngày**:
  - Chuẩn hóa mốc hủy muộn thành **`4 giờ`** (`LATE_CANCELLATION_HOURS=4`).
  - Bổ sung bảng `booking_restrictions` và bảng ánh xạ `booking_restriction_strikes` (Booking migration `0009_restrictions_lifecycle`): đạt **3 điểm hiệu lực chưa tiêu thụ trong 30 ngày** kích hoạt bản ghi khóa đặt lớp **đúng 7 ngày**, đánh dấu tiêu thụ 3 điểm đó (mở khóa đúng mốc 7 ngày mà không tái phạt bằng điểm cũ, không kéo dài chồng lên khóa đang mở), tự động thu hồi toàn bộ `BookingHold` & vị trí `WAITING`, vẫn cho phép check-in phòng gym bình thường.
  - Bổ sung `POST /api/bookings/strikes/{strike_id}/reverse` và `GET /api/members/{id}/strikes`: Admin gỡ điểm (có lý do kiểm toán) tự thu hồi lệnh khóa `ACTIVE` liên quan mà không thay thế bằng điểm khác; hiệu chỉnh `NO_SHOW` của Admin không tạo khóa hồi tố.
- **GF202 / GF203 · Quyền lợi đặt lớp theo hạng gói & Thứ tự khóa chống đua lệnh**:
  - Bổ sung `booking_advance_days`, `max_future_bookings`, `allows_waitlist` trên `membership_plans` và bản snapshot trên `subscriptions` (Membership migration `0008_entitlements_addon_review`): **Basic** (`0 / 0 / false`), **Standard** (`7 ngày / 3 suất / true`), **Premium** (`14 ngày / 5 suất / true`).
  - Bảo toàn hợp đồng đã bán trước nâng cấp (`NULL` snapshot không bị thu hẹp quyền lợi).
  - Thực thi nguyên tử dưới thứ tự khóa chuẩn **`lock_member → lock_class`** (chống vượt trần suất khi đặt 2 lớp song song, không tính trùng hold của chính hội viên khi nhận chỗ). Bổ sung `GET /api/bookings/me/quota`.
- **GF204 · Automatic Class Lifecycle & Guard `NEEDS_REVIEW`**:
  - `booking-waitlist-worker` tự chốt các lớp `SCHEDULED` đã đến/quá `ends_at` sang `COMPLETED / FINALIZED (SYSTEM)`.
  - Guard bảo vệ công bằng: nếu lớp có cờ sự cố (`POST /api/classes/{id}/incident`) hoặc có người đặt nhưng `0` người điểm danh `ATTENDED`, worker chuyển lớp sang hàng đợi **`NEEDS_REVIEW`** (`GET /api/classes/review-queue`) với **0 điểm phạt oan** và phát sự kiện `booking.class.needs_review` qua Outbox tới Staff/Admin.
  - Staff/Admin chốt lớp thủ công hỗ trợ tùy chọn **`waive_no_show_strikes`** (miễn phạt kèm lý do kiểm toán).
- **GF205 · Sửa thời hạn Add-on quyền lớp (+50.000 VND) & Hàng đợi ngoại lệ**:
  - Loại bỏ hoàn toàn fallback `now + duration_days`; add-on nhận hạn mức hạng **Standard (`7d / 3 / waitlist`)**, hết hạn chính xác tại `target.ends_at` (không kéo dài ngày gym và không tính vào mốc gia hạn nối tiếp `latest_end`).
  - Tách riêng `fulfillment_status` (`PENDING` / `FULFILLED` / `REQUIRES_REVIEW` / `RESOLVED`) khỏi `payment_status=PAID`: nếu tiền về sau khi gói gốc đã hết hạn, add-on giữ `PAID` và chuyển `REQUIRES_REVIEW` lên Hàng đợi ngoại lệ cho Admin (`GET /api/subscriptions/review-queue`, `POST /api/subscriptions/{id}/resolve-review`).

### P1 · Smart Waitlist, Notification Center, Smart Kiosk & Chính sách hội viên
- **GF206 · Smart Waitlist 10 phút, Cutoff `T-15p` & Standby Guard**:
  - Rút thời hạn giữ chỗ waitlist xuống **`10 phút`** (`WAITLIST_HOLD_TTL_MINUTES=10`), cắt chào online trước **`T-15 phút`** (đảm bảo tối thiểu `2 phút` phản hồi).
  - Thống nhất bộ đếm sức chứa `COUNTED_BOOKING_STATUSES = ('BOOKED', 'ATTENDED', 'NO_SHOW')`, loại trừ `CANCELLED` và `RELEASED_UNCLAIMED`.
  - Triển khai sẵn luồng Standby release (`POST /standby/check-in`, `/standby/release`, `/bookings/{id}/reclaim`) sau feature flag **`CLASS_STANDBY_RELEASE_ENABLED=false`** (mặc định tắt, đã kiểm thử cả OFF và ON).
- **GF207 / GF208 · Trung tâm thông báo (Outbox → RabbitMQ → Membership) & Nhắc lịch**:
  - Bổ sung `booking_outbox_events` (Booking migration `0010_kiosk_standby_outbox`) phát sự kiện `booking.*` qua RabbitMQ `gymflow.events` tới hàng đợi durable `membership.booking-notifications` (retry + DLQ) trên `membership-consumer` (cấu hình SMTP đặc quyền tối thiểu không gắn khóa JWT).
  - Bổ sung `notifications`, `notification_deliveries`, `users.email_notifications_enabled` (Membership migration `0009_notifications_policies`), nhắc lịch **`24h`** & **`4h trước giờ cắt hủy`**, nhắc gia hạn **`7 / 3 / 1 ngày`** (bỏ qua nếu đã gia hạn), API `/api/notifications/me*` chống IDOR và giao diện `/notifications` + chuông thông báo.
  - Chặn gửi SMTP thật tới các domain kiểm thử RFC 2606 (`example.org/com/net`, `.test`, `.local`, `.invalid`) để tránh email bounce trong quá trình chạy test tự động.
- **GF209 · Smart Kiosk `ENTRY`, `EXIT`, `BIDIRECTIONAL` & Thoát hiểm an toàn**:
  - Bổ sung `kiosk_devices.access_mode` (backfill các thiết bị `GYM` cũ sang `BIDIRECTIONAL`): `ENTRY` chặn `409 ALREADY_CHECKED_IN`, `EXIT` chặn `409 NO_OPEN_SESSION`, bỏ qua kiểm tra hết hạn gói khi rời phòng và hiển thị hướng dẫn an toàn thoát hiểm vật lý; hỗ trợ ghi lý do kiểm toán cho thao tác check-in/out thủ công của Staff.
- **GF210 · Chính sách hội viên có phiên bản & Cải thiện UX/PWA**:
  - Bổ sung `member_policy_consents` (`2026.11.v1`), trang công khai `/policy` nêu rõ thông báo bản Demo đồ án + 6 mục quy định, checkbox đồng ý bắt buộc khi đăng ký mới và xác nhận trước mua gói cho tài khoản chưa đồng ý.
  - Dọn sạch trạng thái cục bộ khi đăng xuất và nâng phiên bản Service Worker `sw.js` lên `gymflow-static-v2.0.1`.

---

## 2. Lược đồ Migration & Bảo toàn dữ liệu

| Service | Head v2.0.0 | Head v2.0.1 | `alembic check` |
| --- | --- | --- | --- |
| Membership (`gym_membership`) | `0007_class_upgrade` | `0009_notifications_policies` | `0 drift` |
| Payment (`gym_payment`) | `0006_sepay` | `0006_sepay` | `0 drift` |
| Booking (`gym_booking`) | `0008_waitlist_and_strikes` | `0010_kiosk_standby_outbox` | `0 drift` |

Kiểm thử nâng cấp bản sao backup `v2.0.0 → v2.0.1` (`MIG-01`) bảo toàn **100% số dòng và tổng tiền** (`7 users`, `5 plans`, `10 subscriptions = 3.550.000đ`, `7 payment_orders = 2.650.000đ`, `9 classes`, `2 bookings`, `2 kiosk_devices`), không thu hẹp hợp đồng đã bán và không sinh vi phạm/lệnh khóa/consent hồi tố.

---

## 3. Kiểm chứng chất lượng & Gói bàn giao

- **Backend tự động**: **`137/137 PASS`** (`62` Membership pytest + `30` Payment pytest + `5` Payment PostgreSQL concurrency + `40` Booking PostgreSQL unittest).
- **Tích hợp live, xuyên dịch vụ & khôi phục**: **`21/21 PASS`** (bao gồm Booking Outbox → RabbitMQ → Membership Notification Center chống IDOR, Policy Consent, Smart Kiosk `ENTRY`/`EXIT`, và 4 kịch bản phục hồi gián đoạn) + Caddy `Valid configuration`.
- **Tích hợp ngoài thật đã đạt**: Firebase Storage ×2 bucket (`PASS`), SePay Sandbox API v2 (`200 OK`), Gmail SMTP TLS + Auth (`250 OK`), Google GIS challenge (`200 OK`), RabbitMQ 2 hàng đợi hoạt động (`0` DLQ).
- **Phạm vi bị chặn bởi môi trường ngoài (ghi nhận trung thực)**: Webhook đẩy qua Internet từ SePay Dashboard (cần HTTPS tunnel → `:8081`), popup đăng nhập tài khoản Google cá nhân trên trình duyệt người dùng, và cài đặt PWA + camera trên điện thoại thật qua HTTPS.
- **Gói mã nguồn phát hành sạch**: `deliverables/GymFlow-v2.0.1-source.zip` (checksum SHA-256 lưu tại `deliverables/GymFlow-v2.0.1-source.zip.sha256` và ghi nhận trong [gymflow-2-business-hardening-progress.md](gymflow-2-business-hardening-progress.md)).
