# GymFlow v2.0.1 · Kịch bản bảo vệ và demo (12–15 phút)

## 1. Chuẩn bị trước buổi bảo vệ

1. Xác nhận stack Docker Compose đang chạy khỏe cả **10 container** (`docker compose ps`): `gateway`, `frontend`, `membership`, `payment`, `booking`, `payment-outbox-worker`, `membership-consumer`, `booking-waitlist-worker`, `postgres`, `rabbitmq`.
2. Xác nhận 2 hàng đợi RabbitMQ đều có consumer hoạt động (`membership.payment-succeeded` và `membership.booking-notifications`, `0` tin trong DLQ).
3. Chuẩn bị sẵn trình duyệt với các vai trò: **Admin** (`admin@gymflow.test`), **Staff** (`staff@gymflow.test`), **Member** (`member1@gymflow.test` / `newmember@gymflow.test`), 1 tab cho trang **Chính sách (`/policy`)** và 1 tab riêng cho **Smart Kiosk** (`/kiosk/gym`, `/kiosk/class`).
4. Mở sẵn tài liệu tham chiếu: [Thiết kế, ERD & 7 Sequence Diagram v2.0.1](../docs/02-thiet-ke-nen-tang.md), [Nhật ký Business Hardening G0–G5](../docs/gymflow-2-business-hardening-progress.md) và [Báo cáo kiểm thử v2.0.1](../docs/04-kiem-thu-va-bao-ve.md).
5. *(Lưu ý minh bạch khi demo)*:
   - **SePay Test mode**: giải thích rõ chế độ mô phỏng Test mode (không thu tiền thật); nếu có HTTPS tunnel trỏ vào `127.0.0.1:8081` thì kích giao dịch trực tiếp từ SePay Dashboard, nếu demo cục bộ thì minh họa webhook ký **HMAC-SHA256** vào cổng `8081` kết hợp kết quả gọi thật `GET userapi-sandbox.sepay.vn/v2/transactions` (`200 OK`).
   - **Google Login & PWA điện thoại thật**: trình bày rõ nút Google GIS + `/api/auth/google/challenge`, `manifest.webmanifest`, `sw.js` (`v2.0.1`), responsive `360px/390px` và công khai trung thực phần tương tác popup Google cá nhân / camera điện thoại yêu cầu HTTPS công khai.

## 2. Kịch bản trình diễn 3 luồng cốt lõi (12–15 phút)

| Phút | Nội dung trình diễn | Điểm nhấn kỹ thuật & nghiệp vụ v2.0.1 |
| --- | --- | --- |
| **0–2** | **Kiến trúc 3 Microservices & 2 chiều Transactional Outbox** | Trình bày kiến trúc tại `docs/02-thiet-ke-nen-tang.md`: 3 DB PostgreSQL độc lập, **Payment Outbox (`payment.*`)** và **Booking Outbox (`booking.*`)** cùng đi qua RabbitMQ `gymflow.events` về **Membership Consumer** (có retry + DLQ, nguyên tắc đặc quyền tối thiểu); Caddy tách cổng `8080` (app) & `8081` (webhook-only). |
| **2–4** | **Chính sách minh bạch, Đăng ký & Hạn mức gói + Add-on (+50.000đ)** | Mở `/policy` (thông báo bản Demo đồ án + 6 mục rõ ràng) và `/register` (checkbox đồng ý `2026.11.v1` khóa nút tạo tài khoản cho tới khi tích). Đăng nhập Member mở `/plans`: so sánh rõ **Basic (0/0)**, **Standard (đặt trước 7 ngày / tối đa 3 suất / waitlist)**, **Premium (14 ngày / 5 suất / waitlist)** và thẻ **Add-on quyền lớp (+50.000đ)** ghi rõ hiệu lực theo đúng `target.ends_at` (không kéo dài ngày gym). Minh họa luồng thanh toán SePay VietQR Test / Tiền mặt và **Hàng đợi xử lý ngoại lệ Add-on (`REQUIRES_REVIEW`)** tại `/finance` của Admin. |
| **4–7.5** | **Smart Booking, Hạn mức, Waitlist 10p & Khóa đặt lớp 7 ngày** | Trên `/classes`: chỉ rõ thanh **Hạn mức đặt lớp** của hội viên và mốc hủy muộn **`< 4 giờ`**. Đặt chỗ cuối của lớp đầy → hội viên khác vào **Waitlist FIFO** → hủy chỗ để tự động chào **Hold 10 phút** (nhấn mạnh quy tắc cắt chào online trước **`T-15 phút`** và feature flag Standby mặc định `false`). Minh họa trên `/history/bookings` & `/members/:id` (Admin): tách biệt **Điểm vi phạm 30 ngày** và **Khóa đặt lớp đúng 7 ngày** (3 strike chưa tiêu thụ → khóa 7 ngày + tự nhả hold/waitlist, vẫn check-in gym), Admin bấm **Gỡ điểm** kèm lý do tự thu hồi lệnh khóa ngay. |
| **7.5–9.5** | **Tự động chốt lớp (`NEEDS_REVIEW`) & Trung tâm thông báo** | Mở chuông thông báo trên thanh điều hướng & trang `/notifications`: cho thấy thông báo `booking.confirmed` / `waitlist.offered` được chuyển xuyên dịch vụ từ **Booking Outbox → RabbitMQ → Membership Consumer** (kèm tùy chọn bật/tắt email ở `/profile` và nhắc gia hạn `7/3/1 ngày`). Đăng nhập Staff vào `/classes/:id/roster`: trình bày nút **Báo sự cố điểm danh** (khiến worker tự chốt lớp đưa vào hàng đợi `NEEDS_REVIEW` với 0 phạt oan) và chốt lớp thủ công có tùy chọn **Miễn phạt No-show**. |
| **9.5–12** | **Smart Kiosk (`ENTRY` / `EXIT` / `BIDIRECTIONAL`) & An toàn thoát hiểm** | Admin vào `/kiosk/devices` chuyển đổi chế độ cổng **`ENTRY`** / **`EXIT`** / **`BIDIRECTIONAL`** cho Kiosk Phòng tập. Mở `/kiosk/gym` thấy banner màu phân biệt rõ chiều cổng + thông báo **an toàn thoát hiểm vật lý**. Member mở `/pass` (mobile `390px`) lấy Dynamic QR 30s quét vào cổng `ENTRY` (chặn `409 ALREADY_CHECKED_IN` nếu quét lần 2 thay vì lật sang check-out) và cổng `EXIT` (cho phép check-out dù gói vừa hết hạn, chặn `409 NO_OPEN_SESSION`). |
| **12–15** | **Firebase Storage, Nâng cấp dữ liệu `MIG-01` & Tổng kết kiểm chứng** | Chỉ rõ ảnh hội viên (`/profile`) & ảnh HLV (`/trainers/:id`) đọc qua proxy `private, no-store` từ 2 bucket Firebase thật. Báo cáo kết quả thực thi v2.0.1: **`137/137` backend tests + `21/21` E2E + `3× alembic check` 0 drift**, kiểm thử nâng cấp `v2.0.0 → v2.0.1` bảo toàn 100% số dòng/tiền, Browser QA 4 khung hình sạch lỗi, gói nộp sạch `GymFlow-v2.0.1-source.zip` và bảng minh bạch `PASS`/`BLOCKED`. |

## 3. Bộ hồ sơ bàn giao GymFlow v2.0.1

- Gói mã nguồn phát hành sạch: `deliverables/GymFlow-v2.0.1-source.zip` (kèm SHA-256 trong `docs/release-notes-v2.0.1.md`)
- Báo cáo đồ án & Slide bảo vệ: `deliverables/GymFlow-Bao-Cao.docx`, `deliverables/GymFlow-Bao-Ve.pptx`
- Kịch bản demo: `deliverables/GymFlow-Kich-Ban-Demo.md`
- Bộ tài liệu kỹ thuật: `README.md`, `docs/02-thiet-ke-nen-tang.md`, `docs/03-hop-dong-api-su-kien.md`, `docs/04-kiem-thu-va-bao-ve.md`, `docs/gymflow-2-business-hardening-progress.md`, `docs/release-notes-v2.0.1.md`
- Bằng chứng lịch sử được bảo toàn: `docs/gymflow-2-progress.md`, `docs/release-notes-v2.0.0.md`, `docs/release-notes-v1.0.1.md`, `deliverables/GymFlow-Ket-Qua-RC1.txt`
