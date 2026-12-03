# GymFlow 2.0 · Báo cáo Kiểm thử và Bảo vệ (v2.0.1)

Toàn bộ kết quả kiểm thử dưới đây được thực thi trực tiếp ngày **30/11/2026** (UTC+7) cho phiên bản **GymFlow v2.0.1 — Real-World Business Hardening** trên cả stack Docker Compose cô lập (`18255`/`18256`), container PostgreSQL phục hồi bản sao backup thực tế (`MIG-01`), và stack `gymflow` chạy thật (`8080`/`8081`). Nhật ký chi tiết từng giai đoạn `G0–G5` xem tại [gymflow-2-business-hardening-progress.md](gymflow-2-business-hardening-progress.md).

## 1. Tổng hợp kết quả kiểm thử tự động & tích hợp (v2.0.1)

| Nhóm kiểm thử | Môi trường / Lệnh thực thi | Kết quả thực tế |
| --- | --- | --- |
| **G0 · Baseline & Sao lưu 3 DB** | `pg_dump -Fc` + `pg_restore` cô lập vào `.secrets/pre-hardening-backup-20261130/` | **PASS** — 3 DB (`gym_membership` 13 bảng, `gym_payment` 9 bảng, `gym_booking` 14 bảng) phục hồi khớp 100%; `setup_dev.py` chế độ chỉ đọc giữ nguyên `.env` & PEM |
| **Migration & Schema Drift (×3)** | `alembic check` trên cả DB rỗng và DB nâng cấp thực tế | **PASS** — Single head mỗi DB (`membership/0009_notifications_policies`, `payment/0006_sepay`, `booking/0010_kiosk_standby_outbox`), `No new upgrade operations detected.` |
| **Nâng cấp bảo toàn dữ liệu `v2.0.0 → v2.0.1` (`MIG-01`)** | Phục hồi bản sao `.secrets/pre-hardening-backup-20261130/` trên `postgres:16-alpine` cô lập + `alembic upgrade head && alembic check` | **PASS** — Giữ nguyên 100% số dòng & tổng tiền (`7 users`, `5 plans`, `10 subscriptions = 3.550.000đ`, `7 payment_orders = 2.650.000đ`, `9 classes`, `2 bookings`, `2 kiosk_devices`); hợp đồng cũ giữ `NULL` snapshot không bị thu hẹp; 2 Kiosk `GYM` backfill `BIDIRECTIONAL`; 0 strike/restriction/consent giả hồi tố |
| **Membership backend (`pytest`)** | `pytest tests` trong container `gymflow-membership` | **PASS** — **62 passed, 0 failed** (bao gồm `ENT-01/02/05`, `ADD-01/02` add-on validity & `REQUIRES_REVIEW` queue, `NTF-01/02` Notification Center + expiry reminders + opt-out + IDOR, `GF210` versioned consent, schema upgrade từ `0001` lên `0009`) |
| **Payment backend (`pytest` + PG)** | `pytest tests/` + `test_payment_postgres.py` trên PostgreSQL 16 thật | **PASS** — **35 passed, 0 failed** (`30` pytest + `5` PostgreSQL concurrency: đua lệnh SePay webhook vs reconcile, VNPay QueryDR vs IPN, hai thu ngân chốt CASH song song) |
| **Booking PostgreSQL (`unittest`)** | `unittest discover -s tests` trên PostgreSQL 16 thật | **PASS** — **40 passed, 0 failed** (bao gồm `STR-01..06` biên hủy `4h` & khóa đúng `7 ngày` không tái dùng strike/không kéo dài khi đang khóa/Admin reverse thu hồi khóa, `ENT-01..04` gồm đua lệnh đặt 2 lớp song song kiểm tra trần suất trên PostgreSQL, `CLS-01..04` auto-complete + guard `NEEDS_REVIEW` + Staff waive, `GF206` waitlist `10p` + cutoff `T-15p` + standby OFF/ON, `KSK-01..03` cổng `ENTRY`/`EXIT`/`BIDIRECTIONAL` + thoát hiểm an toàn, `NTF` outbox & reminders) |
| **Live, Cross-Service & Recovery E2E** | `scripts/verify_release.ps1` (`seed` ×2, `demo.py smoke`, `verify_cash.py`, `verify_operations.py`, `verify_recovery.py`, `caddy validate`) | **PASS** — **21/21 nhóm** PASS (8 smoke, 3 CASH, 6 vận hành gồm **E2E xuyên dịch vụ Booking Outbox → RabbitMQ → Membership Notification Center chống IDOR + Policy Consent + Smart Kiosk `ENTRY`/`EXIT`**, 4 khôi phục khi dừng Consumer / RabbitMQ / replay+DLQ / dừng Membership) + Caddy `Valid configuration` |
| **Frontend Build & TypeScript** | `cd frontend && npm run build` (`tsc --noEmit && vite build`) | **PASS** — 0 lỗi TypeScript, build production trong `1.26s`, Service Worker `gymflow-static-v2.0.1` |
| **Browser & Mobile UI QA** | Trình duyệt thật trên `http://localhost:8080` (`1280×800`, `768×1024`, `390×844`, `360×800`) | **PASS** — 0 lỗi console JS, 0 lỗi HTTP 5xx, 0 tràn ngang trên `/login` (Google GIS + Policy link), `/register` (checkbox đồng ý chính sách `2026.11.v1` khóa submit cho tới khi chọn), `/policy` (cảnh báo Demo + 6 mục), `/kiosk/gym`, `/kiosk/class`, `manifest.webmanifest` + 3 icon PNG (`200 OK`) và `sw.js` (`v2.0.1`) |

## 2. Ma trận nghiệm thu tích hợp dịch vụ ngoài thật (Trung thực `PASS` / `BLOCKED`)

| Tích hợp ngoài | Trạng thái | Bằng chứng thực tế hoặc lý do bị chặn |
| --- | --- | --- |
| **Firebase Storage · Bucket Membership** | `PASS` (thật) | Chạy thật trên live `:8080`: upload PNG (`200`), chặn đọc không token (`401`), chặn file giả ảnh (`415`), chặn >5 MiB (`413`), đọc có xác thực khớp byte, thay ảnh (`200`), xóa (`204`) + đọc lại (`404`), dọn sạch object test |
| **Firebase Storage · Bucket Booking (HLV)** | `PASS` (thật) | Chạy thật trên live `:8080`: chặn Member upload (`403`), Admin upload (`200`), chặn đọc không token (`401`), Member đọc có xác thực (`200`), thay ảnh, xóa (`204` + `404`), dọn sạch object test |
| **SePay Sandbox API v2 (`userapi-sandbox.sepay.vn`)** | `PASS` (thật) | Gọi HTTPS thật từ `gymflow-payment-1`: `GET /v2/transactions?limit=1&page=1` trả **`200 OK`**, `mode=test`, `data[]` hợp lệ (`6` giao dịch sandbox) |
| **SePay Dashboard đẩy webhook qua Internet** | `BLOCKED` | Yêu cầu mở HTTPS tunnel công khai trỏ tới `127.0.0.1:8081` và người dùng kích giao dịch mô phỏng trực tiếp trên SePay Dashboard (luồng webhook ký HMAC-SHA256 cục bộ → Outbox → RabbitMQ → kích hoạt gói đã `PASS`) |
| **Gmail SMTP TLS (`smtp.gmail.com:587`)** | `PASS` (thật) | STARTTLS + đăng nhập App Password thật + `NOOP` trả **`250 OK`**; đã chứng thực gửi thành công email xác minh `GymFlow — Xác minh địa chỉ email của bạn` qua Gmail thật (và đã bổ sung chốt chặn domain RFC 2606 ngăn bounce trong kiểm thử tự động) |
| **Google Login (GIS)** | `PASS` (cấu hình & challenge) / `BLOCKED` (popup thật) | `POST /api/auth/google/challenge` với Origin hợp lệ trả `200 OK` (`client_id`, `nonce`, cookie HttpOnly), nút Google GIS hiển thị trên `/login`; đăng nhập popup tài khoản Google cá nhân cần người dùng tương tác trực tiếp trên trình duyệt |
| **RabbitMQ Dual-Queue Topology** | `PASS` (thật) | `rabbitmqctl list_queues` xác nhận đồng thời `membership.payment-succeeded` (`1` consumer, `0` DLQ) và `membership.booking-notifications` (`1` consumer, `0` DLQ) khỏe mạnh |
| **PWA cài đặt Home Screen & Camera trên điện thoại thật** | `BLOCKED` (thiết bị HTTPS) | Đã nghiệm thu `manifest.webmanifest`, `sw.js`, 3 icon PNG, responsive `360/390/768px`, fallback camera và Kiosk API; cài đặt PWA và gọi `getUserMedia` trên điện thoại thật yêu cầu truy cập qua tên miền HTTPS |

> **Lưu ý minh bạch**: Hệ thống đang chạy ở chế độ **SePay Test mode** (không thu tiền thật) và một số bước tương tác dịch vụ bên ngoài (popup Google cá nhân, webhook từ Internet qua HTTPS tunnel, cài PWA trên điện thoại thật) được ghi rõ `BLOCKED` theo điều kiện môi trường, nên không tuyên bố sản phẩm đã sẵn sàng thu tiền thực tế ngoài môi trường đồ án/kiểm thử.

## 3. Điểm nhấn bảo vệ trước Hội đồng

1. **Nghiệp vụ công bằng & chống lạm dụng có cơ sở dữ liệu bảo vệ**: Khóa đặt lớp **đúng 7 ngày** tách bạch khỏi cửa sổ tính **3 điểm vi phạm trong 30 ngày** (`booking_restrictions` + `consumed_by_restriction_id`), không tái phạt bằng điểm cũ, không gia hạn chồng khóa, tự nhả hold/waitlist và cho phép Admin gỡ oan ngay trong 1 transaction.
2. **Bảo vệ quyền lợi khách hàng khi nâng cấp và vận hành thực tế**: Hợp đồng đã bán trước nâng cấp không bị thu hẹp hạn mức; add-on `+50.000đ` không bao giờ cộng thêm ngày gym sai quy định và tách trạng thái `REQUIRES_REVIEW` khỏi `PAID` nếu tiền về muộn sau khi gói gốc hết hạn; lớp thiếu bằng chứng điểm danh hoặc có sự cố chuyển `NEEDS_REVIEW` thay vì phạt oan toàn bộ hội viên.
3. **Tính nhất quán dữ liệu & không deadlock trong Microservices**: Thứ tự khóa chuẩn `lock_member → lock_class` trên PostgreSQL loại bỏ cả vượt trần suất song song lẫn deadlock; **Transactional Outbox** trên cả Payment và Booking bảo đảm thông báo & kích hoạt gói không thất lạc khi RabbitMQ/Consumer gián đoạn; Smart Kiosk `ENTRY`/`EXIT` chống lật chiều check-in/out và luôn bảo đảm an toàn thoát hiểm vật lý.
4. **Con số kiểm chứng cuối cùng (`v2.0.1`)**:
   - **137 / 137** bài kiểm thử backend tự động (`62 Membership + 30 Payment + 5 Payment PG + 40 Booking PG`).
   - **21 / 21** kịch bản tích hợp live, xuyên dịch vụ & khôi phục gián đoạn qua Caddy.
   - **2 / 2** đường migration (DB sạch & bản sao nâng cấp `v2.0.0 → v2.0.1`) đạt **0 drift** và bảo toàn 100% số liệu.
   - **0** lỗi console JS, **0** HTTP 5xx, **0** tràn ngang trên 4 kích thước màn hình.

## 4. Sửa avatar theo phản hồi ngày 03/12/2026

Log ghi nhận `KeyError: 'MPO'` tại bước xác thực ảnh trước khi tải lên Firebase. Bổ sung chuẩn hóa ảnh chính của JPEG/MPO và phân thư mục tài khoản theo vai trò từ phiên đăng nhập. Đường dẫn mới được mô tả trong tài liệu bảo mật.

Hồi quy chuyên biệt đạt 19 ca avatar Membership và 4 ca ảnh HLV, gồm phân quyền, JPEG/PNG/WebP/MPO, thay/xóa, dữ liệu cũ, lỗi storage và chuyển thư mục. Các ca HLV dùng schema PostgreSQL riêng. Đã sửa thêm timeout transport của SDK và đọc ảnh theo đoạn 256 KiB có kiểm tra generation, kích thước và độ dài dữ liệu.

Kiểm tra Firebase thật qua API FastAPI với database SQLite kiểm thử riêng đạt cho MEMBER, STAFF và ADMIN. Mỗi vai trò tải MPO, đọc ảnh JPEG có xác thực và xóa ảnh thành công. Object kiểm thử được dọn sau lượt chạy. Hai ảnh thực tế có kích thước 312.455 và 1.373.975 byte được sao lưu và kiểm chứng SHA-256 trước khi chuyển thư mục quản trị viên. Hai lượt sao lưu ban đầu gặp timeout khi đọc toàn ảnh, lượt đọc theo đoạn đạt.

Đợt này chạy hồi quy tập trung cho avatar. Kết quả bộ kiểm thử phát hành ở các phần trước thuộc lượt nghiệm thu v2.0.1 đã ghi nhận.

Sau triển khai, một ảnh quản trị viên đã chuyển sang admins, công cụ chạy lại báo 0 ảnh chờ xử lý. SHA-256 của cả hai ảnh đang được tham chiếu khớp bản sao lưu, object quản trị viên cũ đã được xóa sau commit. Đọc ảnh quản trị viên qua gateway localhost:8080 trả 200, Cache-Control no-store và nội dung khớp bản gốc. Phiên đăng nhập của lượt xác minh cuối đã được thu hồi. Cả 10 container đang chạy.
