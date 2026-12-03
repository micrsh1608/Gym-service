# GymFlow 2.0 — Nhật ký Real-World Business Hardening (v2.0.0 → v2.0.1)

Bắt đầu ngày `30/11/2026` (UTC+7), hạn nộp `07/12/2026`.  
Tài liệu đặc tả chuẩn: [GymFlow_2.0_RealWorld_Business_Hardening_Antigravity.md](../GymFlow_2.0_RealWorld_Business_Hardening_Antigravity.md).  
Baseline: GymFlow v2.0.0 tại `D:\final_SOA` (giữ nguyên 3 Microservices Membership / Payment / Booking, giữ nguyên `.env`, `.secrets/` và Docker volumes). Mọi bí mật và thông tin nhạy cảm đều được che khỏi log và tài liệu.

## Tổng quan tiến độ G0–G5

| Giai đoạn | Phạm vi | Ưu tiên | Trạng thái | Tóm tắt bằng chứng |
| --- | --- | --- | --- | --- |
| G0 · Baseline & Backup | Source, Compose, `.env`, backup 3 DB, baseline tests | P0 | `PASS` | Compose config `exit=0`; `setup_dev.py` chỉ đọc `PASS`; backup + `pg_restore` 3 DB khớp 100% bảng tại `.secrets/pre-hardening-backup-20261130/`; baseline `verify_release.ps1` đạt `127/127` backend + `20/20` E2E. |
| G1 · Entitlement & Penalty | GF201 (7-day restriction), GF202/203 (advance window & future cap) | P0 | `PASS` | Migration `membership/0008_entitlements_addon_review` + `booking/0009_restrictions_lifecycle` `0 drift`; mốc hủy muộn `4h`, khóa đúng `7 ngày` trên 3 strike chưa tiêu thụ trong 30 ngày, tự nhả hold/waitlist, Admin reverse thu hồi khóa; gói `Basic 0/0/F`, `Standard 7/3/T`, `Premium 14/5/T`, parallel 2-class quota race trên PostgreSQL `PASS`. |
| G2 · Class Lifecycle & Add-on | GF204 (auto complete + review guard), GF205 (add-on validity & review) | P0 | `PASS` | Worker `booking-waitlist-worker` tự chốt lớp `COMPLETED/FINALIZED` (`SYSTEM`), guard sự cố/0-attended chuyển `NEEDS_REVIEW` không phạt oan, Staff resolve có tùy chọn miễn phạt; Add-on `+50.000đ` bỏ fallback `now+duration_days`, hết hạn theo `target.ends_at`, tách `fulfillment_status` (`REQUIRES_REVIEW`/`RESOLVED`), renewal bỏ qua add-on. |
| G3 · Customer Experience | GF206 (waitlist 10m/T-15p + standby guard), GF207/208 (Notification Center + reminders), GF209 (Kiosk `ENTRY`/`EXIT`/`BIDIRECTIONAL`), GF210 (Policy `2026.11.v1` + Consent + UX/PWA) | P1 | `PASS` | Migration `membership/0009_notifications_policies` + `booking/0010_kiosk_standby_outbox` `0 drift`; Booking Outbox → RabbitMQ → Membership Consumer hoạt động; Smart Kiosk 3 chiều + thoát hiểm an toàn; toàn bộ giao diện Frontend `tsc --noEmit && vite build` `0` lỗi (`1.26s`), `sw.js` nâng `v2.0.1`. |
| G4 · Integration, Migration & QA | GF211–GF214 (Firebase ×2, SePay API v2, Gmail SMTP, Google GIS, RabbitMQ, concurrency, `MIG-01`, Browser QA) | P0 | `PASS` (kèm mục `BLOCKED` ngoài hạ tầng minh bạch) | Hồi quy cô lập **`137/137` backend + `21/21` E2E** (gồm Booking Outbox → RabbitMQ → Notifications chống IDOR); `MIG-01` copy upgrade bảo toàn 100% dòng & tiền; nâng cấp live 10/10 container khỏe; Firebase ×2, SePay API v2 (`200 OK`), Gmail SMTP TLS (`250 OK`) `PASS`; Browser QA 4 viewport `0` lỗi console/5xx/tràn ngang. |
| G5 · Final Release | GF215 (README, API/Event contract, ERD, Use Case, 7 Sequence Diagrams, báo cáo `.docx`, slide `.pptx`, demo script, `GymFlow-v2.0.1-source.zip`) | P0 | `PASS` | Đồng bộ trọn bộ tài liệu, 7 Sequence Diagrams, Chương 10 báo cáo Word, 14 slide PowerPoint, đóng gói `deliverables/GymFlow-v2.0.1-source.zip` (quét bí mật, kiểm tra PWA, SHA-256 & kiểm thử giải nén sạch). |

## Quyết định chính sách đã chốt cùng chủ sở hữu dự án

1. **Add-on quyền lớp (`+50.000 VND`)**: nhận hạn mức tương đương gói `Standard` (`booking_advance_days=7`, `max_future_bookings=3`, `allows_waitlist=true`), kết thúc đúng tại `target.ends_at`, không cấp thêm ngày gym và không tính vào mốc gia hạn `latest_end`.
2. **Standby release (`CLASS_STANDBY_RELEASE_ENABLED`)**: triển khai đầy đủ trạng thái `RELEASED_UNCLAIMED`, kiểm tra sức chứa thống nhất, guard sự cố và bài test cả 2 chế độ, giữ mặc định `false`.
3. **Hợp đồng đã bán trước v2.0.1 (`Gói 30 ngày`, `Gói 90 ngày`)**: backfill plan cho lượt bán mới là `7/3/true`, nhưng giữ `booking_advance_days_snapshot = NULL`, `max_future_bookings_snapshot = NULL` cho các subscription đã thanh toán trước nâng cấp.
4. **An toàn SMTP kiểm thử**: chặn gửi SMTP thật tới các domain kiểm thử RFC 2606 (`example.org/com/net`, `.local`, `.test`, `.invalid`) trong `auth_email.py` và tắt `SMTP_HOST` trong `verify_release.ps1` sau phát hiện bounce từ tài khoản kiểm thử `register-*@example.org`.

---

## G0 · Kiểm toán Baseline và Sao lưu dữ liệu (`PASS` · 30/11/2026)

- `docker compose -f compose.yaml -f compose.firebase.yaml -f compose.booking-firebase.yaml config --quiet` → `PASS (exit=0)`.
- `python scripts/setup_dev.py` → `PASS` (chỉ đọc; `.env` bảo toàn nguyên vẹn).
- Sao lưu 3 DB thực vào `.secrets/pre-hardening-backup-20261130/` và kiểm chứng `pg_restore` cô lập:
  - `gym_membership.dump` (`13/13` bảng, head `0007_class_upgrade`), `gym_payment.dump` (`9/9` bảng, head `0006_sepay`), `gym_booking.dump` (`14/14` bảng, head `0008_waitlist_and_strikes`).
- Baseline `verify_release.ps1`: `127/127` backend + `20/20` E2E `PASS`.

---

## G1, G2 & G3 · Triển khai đầy đủ GF201–GF210 (`PASS` · 30/11/2026)

### Backend & Migrations
- **Membership (`0008_entitlements_addon_review` → `0009_notifications_policies`)**:
  - [models.py](../services/membership/app/models.py), [schemas.py](../services/membership/app/schemas.py), [plans.py](../services/membership/app/plans.py), [seed.py](../services/membership/app/seed.py), [subscriptions.py](../services/membership/app/subscriptions.py), [payment_events.py](../services/membership/app/payment_events.py), [pass_qr.py](../services/membership/app/pass_qr.py), [auth_email.py](../services/membership/app/auth_email.py), [notifications.py](../services/membership/app/notifications.py), [policies.py](../services/membership/app/policies.py), [consumer.py](../services/membership/app/consumer.py), [accounts.py](../services/membership/app/accounts.py), [google_auth.py](../services/membership/app/google_auth.py), [main.py](../services/membership/app/main.py).
  - Tests: `62/62 PASS` (thêm `test_class_upgrade.py`, `test_notifications_and_policies.py`, cập nhật `test_payment_events.py` & `test_schema_upgrade.py`).
- **Booking (`0009_restrictions_lifecycle` → `0010_kiosk_standby_outbox`)**:
  - [models.py](../services/booking/app/models.py), [errors.py](../services/booking/app/errors.py), [schemas.py](../services/booking/app/schemas.py), [eligibility.py](../services/booking/app/eligibility.py), [strikes.py](../services/booking/app/strikes.py), [waitlist.py](../services/booking/app/waitlist.py), [classes.py](../services/booking/app/classes.py), [class_attendance.py](../services/booking/app/class_attendance.py), [kiosk.py](../services/booking/app/kiosk.py), [attendance.py](../services/booking/app/attendance.py), [outbox.py](../services/booking/app/outbox.py), [waitlist_worker.py](../services/booking/app/waitlist_worker.py), [main.py](../services/booking/app/main.py).
  - Tests: `40/40 PASS` trên PostgreSQL 16 thật (bổ sung `STR-01..06`, `ENT-01..04`, `CLS-01..04`, `GF206`, `KSK-01..03`, `NTF` outbox & reminders).
- **Gateway, Compose & Frontend**:
  - [infra/caddy/Caddyfile](../infra/caddy/Caddyfile), [compose.yaml](../compose.yaml), [.env.example](../.env.example).
  - Frontend: [api.ts](../frontend/src/api.ts), [components.tsx](../frontend/src/components.tsx), [booking.tsx](../frontend/src/booking.tsx), [commerce.tsx](../frontend/src/commerce.tsx), [finance.tsx](../frontend/src/finance.tsx), [kiosk.tsx](../frontend/src/kiosk.tsx), [notifications.tsx](../frontend/src/notifications.tsx), [policies.tsx](../frontend/src/policies.tsx), [people.tsx](../frontend/src/people.tsx), [overview.tsx](../frontend/src/overview.tsx), [session.tsx](../frontend/src/session.tsx), [main.tsx](../frontend/src/main.tsx), [sw.js](../frontend/public/sw.js) (`v2.0.1`). Build `tsc --noEmit && vite build`: **`0` lỗi (`1.26s`)**.

---

## G4 · Kiểm thử toàn hệ thống, Migration & Nghiệm thu tích hợp (`PASS` · 30/11/2026)

1. **Hồi quy toàn phần (`scripts/verify_release.ps1 -GatewayPort 18255`, project cô lập `gymflow-final-verify-25859e61`)**: **`PASS` (`exit=0`)**
   - `3× alembic check`: **0 drift** (`membership/0009_notifications_policies`, `payment/0006_sepay`, `booking/0010_kiosk_standby_outbox`).
   - `2×` idempotent seed + **`21/21` live, xuyên dịch vụ & recovery E2E** (bao gồm `PASS v2.0.1 cross-service E2E: policy consent, Booking Outbox -> RabbitMQ -> Notifications (IDOR-safe), and Smart Kiosk modes`).
   - **`137/137` backend tests PASS**: `62` Membership pytest + `30` Payment pytest + `5` Payment PG concurrency + `40` Booking PG unittest.
   - Caddy: `Valid configuration`.
2. **Nâng cấp dữ liệu trên bản sao backup (`MIG-01`, `v2.0.0 → v2.0.1`)**: **`PASS`**
   - Trước & sau nâng cấp khớp 100%: `gym_membership` (`7 users`, `5 plans`, `10 subscriptions = 3.550.000đ`), `gym_payment` (`7 payment_orders = 2.650.000đ`, `0 cash_receipts`), `gym_booking` (`9 classes`, `2 bookings`, `0 strikes`, `2 kiosk_devices`).
   - Backfill plan: `Basic 0/0/F`, `Standard / Gói 30 ngày / Gói 90 ngày 7/3/T`, `Premium 14/5/T`; hợp đồng cũ giữ `NULL` snapshot (`0` bị thu hẹp); `2` thiết bị Kiosk `GYM` backfill `BIDIRECTIONAL`; `0` strike / restriction / consent giả.
3. **Nâng cấp stack `gymflow` chạy thật (`8080`/`8081`, giữ nguyên volume)**: **`PASS`**
   - 10/10 container `Up (healthy)`, `3× alembic check` `0 drift`, RabbitMQ xác nhận `membership.payment-succeeded` (`1` consumer, `0` DLQ) và `membership.booking-notifications` (`1` consumer, `0` DLQ).
4. **Browser & Mobile UI QA trên `http://localhost:8080`**: **`PASS`**
   - Kiểm tra trực quan trên `1280×800`, `768×1024`, `390×844`, `360×800`: **0 lỗi console, 0 lỗi HTTP 5xx, 0 tràn ngang** trên `/login`, `/register`, `/policy`, `/kiosk/gym`, `/kiosk/class`, `manifest.webmanifest` + 3 icon PNG (`200 OK`) và `sw.js` (`v2.0.1`).
5. **Bảng nghiệm thu tích hợp dịch vụ ngoài thật (Trung thực `PASS` / `BLOCKED`)**:

| Tích hợp ngoài | Trạng thái | Bằng chứng thực tế / Lý do bị chặn |
| --- | --- | --- |
| Firebase Storage · Bucket Membership | `PASS` (thật) | Live `:8080`: upload PNG (`200`), chặn `401`/`415`/`413`, đọc khớp byte, thay ảnh, xóa (`204` + `404`), dọn sạch object test |
| Firebase Storage · Bucket Booking (HLV) | `PASS` (thật) | Live `:8080`: chặn Member upload (`403`), Admin upload (`200`), chặn `401`, Member đọc (`200`), thay ảnh, xóa (`204` + `404`), dọn sạch object test |
| SePay Sandbox API v2 (`userapi-sandbox.sepay.vn`) | `PASS` (thật) | `GET /v2/transactions?limit=1&page=1` trả **`200 OK`**, `mode=test`, `data[]` (`6` giao dịch) |
| SePay Dashboard webhook qua Internet | `BLOCKED` | Yêu cầu HTTPS tunnel công khai trỏ tới `127.0.0.1:8081` và thao tác kích giao dịch từ SePay Dashboard (webhook ký HMAC-SHA256 cục bộ → Outbox → RabbitMQ đã `PASS`) |
| Gmail SMTP TLS (`smtp.gmail.com:587`) | `PASS` (thật) | STARTTLS + AUTH + `NOOP` trả **`250 OK`** + minh chứng thực tế email xác minh `GymFlow — Xác minh địa chỉ email của bạn` gửi qua Gmail |
| Google Login (GIS) | `PASS` (challenge) / `BLOCKED` (popup thật) | `POST /api/auth/google/challenge` với Origin hợp lệ trả `200 OK` (`client_id`, `nonce`, cookie HttpOnly), nút GIS hiển thị; đăng nhập popup Google cá nhân cần người dùng thao tác trực tiếp |
| PWA cài Home Screen & Camera điện thoại thật | `BLOCKED` (thiết bị HTTPS) | Đã nghiệm thu `manifest.webmanifest`, `sw.js` `v2.0.1`, 3 icon PNG, responsive `360/390/768px` và fallback camera; cài PWA & `getUserMedia` trên điện thoại thật yêu cầu HTTPS |

---

## G5 · Tài liệu, Báo cáo, Slide & Đóng gói GymFlow v2.0.1 (`PASS` · 30/11/2026)

- Đã cập nhật đồng bộ: [README.md](../README.md), [02-thiet-ke-nen-tang.md](02-thiet-ke-nen-tang.md) (ERD v2.0.1 + 7 Sequence Diagrams), [03-hop-dong-api-su-kien.md](03-hop-dong-api-su-kien.md), [04-kiem-thu-va-bao-ve.md](04-kiem-thu-va-bao-ve.md), [gymflow-2-progress.md](gymflow-2-progress.md), [release-notes-v2.0.1.md](release-notes-v2.0.1.md), [deliverables/GymFlow-Kich-Ban-Demo.md](../deliverables/GymFlow-Kich-Ban-Demo.md).
- Đã cập nhật hồ sơ bảo vệ: [deliverables/GymFlow-Bao-Cao.docx](../deliverables/GymFlow-Bao-Cao.docx) (bổ sung Chương 10 + bảng kiểm chứng) và [deliverables/GymFlow-Bao-Ve.pptx](../deliverables/GymFlow-Bao-Ve.pptx) (cập nhật số liệu & bổ sung 2 slide v2.0.1, tổng 14 slide).
- Đã cập nhật [scripts/package_release.py](../scripts/package_release.py) (đưa `GymFlow_2.0_RealWorld_Business_Hardening_Antigravity.md` vào allowlist, giữ nguyên chốt quét bí mật & allowlist PWA), đóng gói `deliverables/GymFlow-v2.0.1-source.zip` và lưu mã kiểm tra tại `deliverables/GymFlow-v2.0.1-source.zip.sha256`.

## Bổ sung sửa avatar ngày 03/12/2026

Đã xử lý lỗi 500 khi Pillow nhận diện JPEG điện thoại thành MPO. Ảnh chính được chuyển sang JPEG trước khi lưu. Namespace tài khoản được xác định theo vai trò MEMBER, STAFF, ADMIN. Bucket Booking giữ namespace trainers.

Hồi quy đạt 19 ca Membership avatar và 4 ca HLV, thêm kiểm tra API ba vai trò với Firebase thật và SQLite kiểm thử riêng. Đã triển khai image Membership và Booking, chuyển một ảnh quản trị viên sang admins và chạy lại công cụ chuyển thư mục với kết quả 0 ảnh chờ xử lý. Có bản sao database Membership và hai ảnh gốc tại thư mục .secrets/firebase-avatar-fix-20261203-131439 trên máy cục bộ.

Ảnh tải xuống dùng đoạn 256 KiB có kiểm tra generation và giới hạn kích thước. Transport timeout được quy đổi thành 503 STORAGE_UNAVAILABLE. Chi tiết và phạm vi kiểm thử được bổ sung trong báo cáo kiểm thử và tài liệu bảo mật.
