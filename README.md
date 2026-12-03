# GymFlow 2.0 — Hệ thống Quản lý Phòng tập & Kiosk (Microservices)

> **Phiên bản hiện tại**: `v2.0.1 — GymFlow 2.0 Real-World Business Hardening (Final Release)`
>
> **Phạm vi**: Quản lý vận hành một phòng tập thực tế với 4 ngữ cảnh sử dụng (**Quản trị viên**, **Nhân viên**, **Hội viên**, **Thiết bị Kiosk công cộng**), kiến trúc 3 Microservices tách biệt cơ sở dữ liệu (`Database-per-Service`), giao tiếp bất đồng bộ hai chiều qua **RabbitMQ Transactional Outbox** (`payment.*` và `booking.*`), thanh toán **SePay VietQR (Test mode) + Tiền mặt** (bảo toàn lịch sử VNPay), **Thẻ hội viên số & Dynamic QR RS256**, **Smart Booking & Hạn mức theo hạng gói**, **Tự động chốt lớp + Guard sự cố**, **Notification Center**, **Smart Kiosk (`ENTRY`/`EXIT`/`BIDIRECTIONAL`)**, **Chính sách hội viên có phiên bản**, lưu trữ ảnh riêng tư **Firebase Storage** và ứng dụng **PWA mobile-first**.

---

## Mục lục

1. [Tính năng chính (GymFlow v2.0.1)](#1-tính-năng-chính-gymflow-v201)
2. [Kiến trúc & Công nghệ](#2-kiến-trúc--công-nghệ)
3. [Cấu trúc thư mục](#3-cấu-trúc-thư-mục)
4. [Yêu cầu môi trường](#4-yêu-cầu-môi-trường)
5. [Hướng dẫn chạy dự án (Quick Start)](#5-hướng-dẫn-chạy-dự-án-quick-start)
6. [Tài khoản mẫu & Trải nghiệm nhanh 4 vai trò](#6-tài-khoản-mẫu--trải-nghiệm-nhanh-4-vai-trò)
7. [Quản lý vòng đời hệ thống & Nâng cấp an toàn từ v2.0.0](#7-quản-lý-vòng-đời-hệ-thống--nâng-cấp-an-toàn-từ-v200)
8. [Cấu hình thanh toán, thông báo, feature flags & dịch vụ ngoài](#8-cấu-hình-thanh-toán-thông-báo-feature-flags--dịch-vụ-ngoài)
9. [Kiểm thử tự động & Đóng gói phát hành](#9-kiểm-thử-tự-động--đóng-gói-phát-hành)
10. [Tài liệu tham khảo trong kho mã nguồn](#10-tài-liệu-tham-khảo-trong-kho-mã-nguồn)

---

## 1. Tính năng chính (GymFlow v2.0.1)

| Nhóm nghiệp vụ | Chức năng đã hoàn thiện & kiểm chứng trong v2.0.1 |
| --- | --- |
| **Xác thực, Phiên & Chính sách** | Đăng ký tự xác minh email 1 lần (SMTP TLS, chặn gửi domain kiểm thử RFC 2606), quên/đặt lại mật khẩu chống dò email, **Google Identity Services (GIS)** (chặn auto-link trùng tài khoản/Staff/Admin), Access JWT RS256 15 phút lưu thuần RAM, Refresh token xoay vòng qua cookie HttpOnly kèm phát hiện replay, quản lý/thu hồi phiên xuyên 3 service; trang công khai `/policy` minh bạch bản **Demo đồ án** và lưu `member_policy_consents` theo phiên bản (`2026.11.v1`). |
| **Gói tập, Hạn mức lớp & Add-on** | Phân tầng quyền lợi đặt lớp rõ ràng theo snapshot hợp đồng: **Basic** (`0 ngày / 0 suất / không waitlist`), **Standard** (`đặt trước 7 ngày / tối đa 3 suất tương lai / waitlist`), **Premium** (`đặt trước 14 ngày / tối đa 5 suất tương lai / waitlist`), bảo toàn hợp đồng cũ đã bán (`NULL` snapshot không bị thu hẹp hồi tố). **Add-on quyền lớp (+50.000 VND)** nhận hạn mức Standard, kết thúc đúng theo `target.ends_at` (không kéo dài gói gốc, loại trừ khỏi mốc gia hạn), tách rõ `fulfillment_status` (`REQUIRES_REVIEW` / `RESOLVED`) khỏi `payment_status=PAID` kèm hàng đợi xử lý cho Admin. |
| **Thanh toán & Đối soát** | **SePay VietQR (Test mode)** sinh mã EMVCo chuẩn NAPAS 247 & SVG cùng origin, xác thực webhook **HMAC-SHA256** (`±300s`) trên cổng riêng `8081`, đối soát **SePay API v2** (phân trang + backoff 429), kích hoạt gói qua **Payment Outbox + RabbitMQ**; thu **Tiền mặt (`CASH`)** kèm biên nhận `GF-...`; bảo toàn lịch sử & đối soát **VNPay** (chặn tạo đơn mới). |
| **Smart Booking, Strike 7 ngày & Chốt lớp tự động** | Khóa đồng bộ chuẩn `lock_member → lock_class` chống deadlock và vượt hạn mức khi đặt song song; hủy muộn **`< 4 giờ`** & `NO_SHOW` cộng điểm vi phạm 30 ngày; đạt **3 điểm hiệu lực chưa tiêu thụ trong 30 ngày** kích hoạt bản ghi **khóa đặt lớp đúng 7 ngày** (`booking_restrictions`, tự giải phóng hold/waitlist, vẫn check-in gym bình thường), Admin gỡ điểm tự thu hồi lệnh khóa liên quan; **Waitlist FIFO** với hold **`10 phút`**, cắt chào online trước **`T-15 phút`** (cửa sổ phản hồi tối thiểu `2 phút`), Standby release (`RELEASED_UNCLAIMED`) có guard và feature flag `CLASS_STANDBY_RELEASE_ENABLED=false`; **Tự động chốt lớp** trong `booking-waitlist-worker` kèm guard sự cố/chưa ai điểm danh chuyển `NEEDS_REVIEW` (0 phạt oan), Staff xử lý có tùy chọn miễn phạt. |
| **Notification Center & Nhắc lịch** | **Booking Transactional Outbox (`booking_outbox_events`) → RabbitMQ (`gymflow.events`) → `membership.booking-notifications`** (kèm retry & DLQ) tạo thông báo trong ứng dụng (`/notifications`, chuông thông báo polling 45s) + gửi email bất đồng bộ không chặn giao dịch (tôn trọng opt-out & `email_verified_at`), nhắc lịch học **`24h`** & **`4h trước giờ cắt hủy`**, nhắc gia hạn gói **`7 / 3 / 1 ngày`** (bỏ qua nếu đã gia hạn nối tiếp). |
| **Smart Kiosk, Thẻ QR, Firebase & PWA** | **Thẻ hội viên số (`/pass`)** với Dynamic QR RS256 30s không PII; **Smart Kiosk GYM** hỗ trợ 3 chế độ **`ENTRY`** (chỉ vào), **`EXIT`** (chỉ ra, không chặn bởi hết hạn gói, luôn hướng dẫn an toàn thoát hiểm vật lý khi lỗi mạng/dịch vụ), **`BIDIRECTIONAL`** (hai chiều + debounce 10s); **Class Kiosk** điểm danh trong `[starts_at-15p, ends_at)`; **2 bucket Firebase Storage riêng biệt** (`Cache-Control: private, no-store`); **PWA** (`manifest.webmanifest`, `sw.js` `v2.0.1` dọn sạch cache và trạng thái khi đăng xuất). |

---

## 2. Kiến trúc & Công nghệ

```mermaid
flowchart LR
    UI["React 19 PWA (Vite + TypeScript)"] --> GW["Caddy Gateway :8080"]
    K["Smart Kiosk (/kiosk/gym, /kiosk/class)"] --> GW
    SP["SePay Webhook (HTTPS Tunnel)"] -->|"POST /api/payments/sepay/webhook only"| CB["Caddy Callback :8081"]
    CB --> P["Payment Service (FastAPI)"]
    P -->|"SePay API v2 (Reconcile)"| SPAPI["SePay Sandbox API v2"]
    GW --> M["Membership Service (FastAPI)"]
    GW --> P
    GW --> B["Booking Service (FastAPI)"]
    M --> MD[("PostgreSQL · gym_membership")]
    P --> PD[("PostgreSQL · gym_payment")]
    B --> BD[("PostgreSQL · gym_booking")]
    M <-->|"REST nội bộ (Service Token)"| P
    B -->|"Xác thực tài khoản, phiên (sid) & hạn mức gói"| M
    PD --> W["Payment Outbox Worker"]
    BD --> BW["Booking Waitlist, Lifecycle & Outbox Worker"]
    W -->|"payment.*"| Q["RabbitMQ (gymflow.events + Retry/DLQ)"]
    BW -->|"booking.*"| Q
    Q -->|"payment.* + booking.*"| C["Membership Consumer & Reminder Worker"]
    C --> MD
    M -.->|"Firebase Admin"| FM["Firebase Storage (Hội viên)"]
    B -.->|"Firebase Admin"| FT["Firebase Storage (HLV)"]
    M -.->|"JWKS / SMTP TLS"| EXT["Google OAuth2 JWKS & Gmail SMTP"]
    C -.->|"SMTP TLS (Non-blocking)"| EXT
```

### Các thành phần chạy trong Docker Compose (`10` container)

| Container | Vai trò | Công nghệ / Ghi chú |
| --- | --- | --- |
| `gateway` | Reverse proxy hợp nhất & tách ranh giới cổng | Caddy 2 — `:8080` (SPA + API gồm `/api/notifications*`, `/api/policies*`, chặn webhook & `/internal/*`), `:8081` (chỉ nhận `POST` SePay webhook & `GET` legacy VNPay) |
| `frontend` | Giao diện web PWA responsive cho 4 vai trò | React 19, TypeScript, Vite, Service Worker tĩnh (`sw.js` `v2.0.1`), Manifest & 3 icon PNG |
| `membership` | Tài khoản, Google GIS, Email/SMTP, Refresh Session, Pass QR, Gói & Hạn mức, Add-on Review, Thông báo, Chính sách, Audit | FastAPI, SQLAlchemy 2, Alembic (`0009_notifications_policies`), Argon2, PyJWT RS256, `segno` |
| `payment` | Đơn thanh toán, SePay VietQR & HMAC Webhook, API v2 Reconcile, Cash & Receipt, Audit | FastAPI, SQLAlchemy 2, Alembic (`0006_sepay`), `segno` |
| `booking` | Phòng tập, HLV, Lịch lớp, Quota & Restriction 7d, Waitlist/Hold 10m, Auto-Complete/Review, Smart Kiosk (`ENTRY`/`EXIT`/`BIDIRECTIONAL`), Outbox, Audit | FastAPI, SQLAlchemy 2, Alembic (`0010_kiosk_standby_outbox`), `aio-pika` |
| `payment-outbox-worker` | Đọc `outbox_events` và phát sự kiện thanh toán lên RabbitMQ | Python worker + Publisher Confirms |
| `membership-consumer` | Tiêu thụ `membership.payment-succeeded` + `membership.booking-notifications` (`booking.*`), quét nhắc gia hạn `7/3/1d` và gửi email SMTP không chặn | Python consumer (least-privilege SMTP config, không gắn khóa JWT) + Retry & DLQ |
| `booking-waitlist-worker` | Hết hạn/đẩy waitlist FIFO, giải phóng hold người bị khóa, tự chốt lớp quá giờ (có guard `NEEDS_REVIEW`), sinh nhắc lịch `24h`/`4h`, phát `booking_outbox_events` lên RabbitMQ | Python worker dùng chung image `gymflow-booking` |
| `postgres` | Lưu trữ 3 database & 3 role tách biệt (`gym_membership`, `gym_payment`, `gym_booking`) | PostgreSQL 16 (không join xuyên DB) |
| `rabbitmq` | Hàng đợi thông điệp bền vững cho cả Payment và Booking → Membership | RabbitMQ 3.13 |

---

## 3. Cấu trúc thư mục

```text
final_SOA/
├── compose.yaml                                       # Stack chính (10 container)
├── compose.firebase.yaml                              # Overlay Firebase Storage cho Membership
├── compose.booking-firebase.yaml                      # Overlay Firebase Storage cho Booking
├── .env.example                                       # Mẫu biến môi trường (không chứa secret)
├── GymFlow_2.0_Antigravity_Final.md                   # Đặc tả nền tảng GymFlow 2.0
├── GymFlow_2.0_RealWorld_Business_Hardening_Antigravity.md  # Đặc tả hoàn thiện nghiệp vụ thực tế v2.0.1
├── infra/
│   ├── caddy/Caddyfile                                # Cấu hình cổng 8080 (app) và 8081 (callback-only)
│   └── postgres/init-databases.sh                     # Khởi tạo 3 database & 3 role PostgreSQL riêng biệt
├── services/
│   ├── membership/                                    # Membership + Consumer + Alembic (0009) + 62 pytest
│   ├── payment/                                       # Payment + Outbox Worker + Alembic (0006) + 30 pytest + 5 PG tests
│   └── booking/                                       # Booking + Waitlist/Lifecycle/Outbox Worker + Alembic (0010) + 40 PG tests
├── frontend/                                          # React 19 + Vite + TS PWA (notifications, policies, booking, commerce, kiosk, finance)
├── scripts/
│   ├── start.py                                       # Khởi động GymFlow bằng một lệnh
│   ├── setup_dev.py                                   # Chế độ chỉ đọc khi đã có .env; khởi tạo an toàn trên bản sạch
│   ├── demo.py                                        # Nạp lớp mẫu & chạy smoke test
│   ├── verify_cash.py                                 # Kiểm thử luồng tiền mặt & biên nhận
│   ├── verify_operations.py                           # Kiểm thử vận hành, đăng ký đồng thời, thu hồi JWT & E2E v2.0.1
│   ├── verify_recovery.py                             # Kiểm thử gián đoạn RabbitMQ/Consumer/DLQ/Membership
│   ├── verify_migrations.py                           # Kiểm chứng nâng cấp lược đồ bảo toàn dữ liệu
│   ├── verify_release.ps1                             # Chạy trọn bộ hồi quy v2.0.1 trên stack Docker cô lập
│   └── package_release.py                             # Đóng gói ZIP nguồn sạch (allowlist PWA + quét bí mật)
├── docs/                                              # Thiết kế, ERD, 7 Sequence, API/Event Contract, Kiểm thử, Tiến độ & Release Notes
└── deliverables/                                      # Kịch bản demo, báo cáo .docx, slide .pptx và GymFlow-v2.0.1-source.zip
```

---

## 4. Yêu cầu môi trường

| Công cụ | Phiên bản tối thiểu | Mục đích |
| --- | --- | --- |
| **Docker Desktop** / Docker Engine + Compose | Compose `v2+` | Chạy toàn bộ 10 container của hệ thống |
| **Python** | `3.10+` | Chạy lệnh khởi động và các kịch bản kiểm thử |
| **OpenSSL** | Có sẵn trong Git for Windows / macOS / Linux | Sinh cặp khóa RSA 2048-bit trên checkout sạch |
| **Node.js & npm** *(tùy chọn)* | Node `22+` | Chỉ cần nếu phát triển `frontend/` trực tiếp ngoài Docker |

---

## 5. Hướng dẫn chạy dự án (Quick Start)

Mở Docker Desktop, rồi chạy từ thư mục gốc của dự án.

```powershell
python scripts/start.py
```

Lệnh kiểm tra cấu hình, dựng stack, áp dụng migration và chờ các dịch vụ sẵn sàng. Mở URL được in ở cuối, mặc định là [http://localhost:8080](http://localhost:8080).

- Lần đầu trên bản sạch, lệnh tạo `.env`, cặp khóa JWT và nạp tài khoản, gói, lớp mẫu. Mật khẩu của tài khoản mẫu nằm ở dòng `DEMO_PASSWORD` trong `.env`.
- Khi đã có `.env`, lệnh giữ cấu hình, khóa và Docker volumes hiện tại. Có thể dùng `python scripts/start.py --demo` để nạp lại dữ liệu trên stack demo, hoặc `--no-demo` để khởi tạo một stack sạch không có dữ liệu mẫu.
- Firebase tự được bật cho từng service khi có cả tên bucket và đường dẫn khóa tương ứng. SePay, VNPay, Google Login và SMTP lấy cấu hình từ `.env`.
- Trang chính sách ở [http://localhost:8080/policy](http://localhost:8080/policy). Cổng webhook mặc định là `127.0.0.1:8081`.

---

## 6. Tài khoản mẫu & Trải nghiệm nhanh 4 vai trò

| Tài khoản / Lối vào | Vai trò | Kịch bản nổi bật của GymFlow v2.0.1 |
| --- | --- | --- |
| `admin@gymflow.test` | **Quản trị viên** | **Tổng quan** (cảnh báo lớp `NEEDS_REVIEW`, add-on `REQUIRES_REVIEW`, phiên mở ước tính), **Quản lý gói tập** (cấu hình hạn mức đặt trước/số suất/waitlist), **Tài chính** (tách doanh thu SePay Test / Tiền mặt / VNPay cũ, đối soát SePay API v2 & **Hàng đợi ngoại lệ Add-on**), **Thiết bị Kiosk** (cấu hình chiều cổng `ENTRY`/`EXIT`/`BIDIRECTIONAL`), **Chi tiết hội viên** (xem & gỡ điểm vi phạm tự thu hồi khóa 7 ngày). |
| `staff@gymflow.test` | **Nhân viên** | Quản lý **Hội viên**, **Thu ngân** tiền mặt & in biên nhận, **Lịch lớp & Điểm danh** (báo sự cố điểm danh ngăn auto-penalty, chốt lớp có tùy chọn miễn phạt), **Ra vào phòng tập** (nhập lý do hỗ trợ thủ công khi Kiosk gặp sự cố & đóng phiên quá hạn). |
| `member1@gymflow.test` / `newmember@gymflow.test` | **Hội viên** | Đọc & xác nhận **Chính sách hội viên (`2026.11.v1`)**, mua gói / **Add-on quyền lớp (+50.000đ)** theo đúng thời hạn gói gốc qua SePay VietQR Test hoặc tiền mặt, mở **Thẻ hội viên số** (`/pass`) Dynamic QR 30s, theo dõi **Hạn mức đặt lớp** / **Waitlist 10p** / **Điểm vi phạm & Khóa 7 ngày**, nhận thông báo tại **Trung tâm thông báo** (`/notifications`) và bật/tắt email thông báo tại `/profile`. |
| `/kiosk/gym` & `/kiosk/class` | **Thiết bị Kiosk** | Kích hoạt bằng mã dùng một lần nhận cookie thiết bị HttpOnly; hiển thị rõ banner **CỔNG VÀO / CỔNG RA / HAI CHIỀU** + lưu ý an toàn thoát hiểm vật lý; quét QR động bằng đầu đọc USB hoặc camera. |

---

## 7. Quản lý vòng đời hệ thống & Nâng cấp an toàn từ v2.0.0

1. **Sao lưu 3 database** (`gym_membership`, `gym_payment`, `gym_booking`) bằng `pg_dump -Fc` ra thư mục riêng ngoài Git và kiểm chứng `pg_restore` cô lập trước khi nâng cấp. **Tuyệt đối không chạy `docker compose down -v`** nếu cần giữ dữ liệu hiện có.
2. Nâng cấp tại chỗ (giữ nguyên `.env`, `.secrets/` và Docker volumes):
   ```powershell
   python scripts/start.py
   ```
3. Alembic tự nâng lên các head `0009_notifications_policies` (Membership), `0006_sepay` (Payment), `0010_kiosk_standby_outbox` (Booking):
   - Giữ nguyên 100% tài khoản, đơn thanh toán, hợp đồng cũ (`booking_advance_days_snapshot=NULL`, `max_future_bookings_snapshot=NULL` không bị thu hẹp).
   - Backfill các thiết bị Kiosk `GYM` hiện có sang `access_mode='BIDIRECTIONAL'`.
   - Không tạo điểm vi phạm, lệnh khóa hay consent giả hồi tố.

---

## 8. Cấu hình thanh toán, thông báo, feature flags & dịch vụ ngoài

- **SePay VietQR Test mode** (`PAYMENT_SEPAY_ENABLED=true`, `SEPAY_MODE=test`): cấu hình nhóm `SEPAY_*` trong `.env`. Muốn nhận webhook trực tiếp từ SePay Dashboard qua Internet cần mở HTTPS tunnel trỏ vào `127.0.0.1:8081` (`POST /api/payments/sepay/webhook`).
- **VNPay lịch sử**: mặc định `PAYMENT_VNPAY_ENABLED=false` (chặn tạo đơn mới, bảo toàn lịch sử & đối soát cũ).
- **Google Login (GIS) & Gmail SMTP TLS**: cấu hình `GOOGLE_CLIENT_ID`, `VITE_GOOGLE_CLIENT_ID` và nhóm `SMTP_*` (`SMTP_PORT=587`, `SMTP_USE_TLS=true`). SMTP tự bỏ qua các domain kiểm thử RFC 2606 (`example.org/com/net`, `.test`, `.local`, `.invalid`) để tránh gửi thư bật lại (bounce).
- **Firebase Storage (2 bucket riêng)**: dùng `compose.firebase.yaml` + `compose.booking-firebase.yaml` với 2 tệp JSON service account ngoài Git.
- **Tùy chỉnh chính sách & Feature Flags** (khai báo trong `.env.example`):
  - `LATE_CANCELLATION_HOURS=4` (mốc tính hủy muộn)
  - `WAITLIST_HOLD_TTL_MINUTES=10` (thời hạn giữ chỗ waitlist)
  - `CLASS_STANDBY_RELEASE_ENABLED=false` (mặc định tắt; chỉ bật khi phòng tập có quy trình xác nhận trực tiếp tại cửa lớp)

---

## 9. Kiểm thử tự động & Đóng gói phát hành

```powershell
# Chạy toàn bộ ma trận hồi quy GymFlow v2.0.1 trên stack Docker cô lập (137 backend + 21 E2E):
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/verify_release.ps1

# Đóng gói tệp mã nguồn phát hành sạch (allowlist PWA + quét bí mật/khóa):
python scripts/package_release.py deliverables/GymFlow-v2.0.1-source.zip
```

---

## 10. Tài liệu tham khảo trong kho mã nguồn

- **Đặc tả Real-World Business Hardening (v2.0.1)**: [GymFlow_2.0_RealWorld_Business_Hardening_Antigravity.md](GymFlow_2.0_RealWorld_Business_Hardening_Antigravity.md)
- **Nhật ký tiến độ & nghiệm thu v2.0.1 (G0–G5)**: [docs/gymflow-2-business-hardening-progress.md](docs/gymflow-2-business-hardening-progress.md)
- **Ghi chú phát hành v2.0.1**: [docs/release-notes-v2.0.1.md](docs/release-notes-v2.0.1.md) *(lịch sử: [v2.0.0](docs/release-notes-v2.0.0.md), [v1.0.1](docs/release-notes-v1.0.1.md))*
- **Thiết kế, Kiến trúc, ERD & 7 Sequence Diagram (v2.0.1)**: [docs/02-thiet-ke-nen-tang.md](docs/02-thiet-ke-nen-tang.md)
- **Hợp đồng REST API, Webhook & RabbitMQ Events (v2.0.1)**: [docs/03-hop-dong-api-su-kien.md](docs/03-hop-dong-api-su-kien.md)
- **Báo cáo kiểm thử & bảo vệ (v2.0.1)**: [docs/04-kiem-thu-va-bao-ve.md](docs/04-kiem-thu-va-bao-ve.md)
- **Nhật ký nền tảng GymFlow 2.0 (v2.0.0 G0–G6)**: [docs/gymflow-2-progress.md](docs/gymflow-2-progress.md)
- **Kịch bản bảo vệ 12–15 phút**: [deliverables/GymFlow-Kich-Ban-Demo.md](deliverables/GymFlow-Kich-Ban-Demo.md)
