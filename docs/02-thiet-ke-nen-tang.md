# GymFlow 2.0 · Thiết kế, Dữ liệu và Triển khai (v2.0.1)

GymFlow v2.0.1 phục vụ vận hành thực tế của một phòng tập theo kiến trúc **3 Microservices (`Database-per-Service`)**, giữ nguyên ranh giới nghiệp vụ **Membership**, **Payment**, **Booking** với 3 vai trò tài khoản (**Admin**, **Staff**, **Member**) và ngữ cảnh **Smart Kiosk công cộng** (`GYM` / `CLASS`, xác thực bằng HttpOnly device cookie có thể thu hồi). Toàn bộ hệ thống dùng VND nguyên, lưu thời điểm UTC và hiển thị theo múi giờ Việt Nam (`Asia/Ho_Chi_Minh`, UTC+7).

## 1. Yêu cầu và Ca sử dụng (v2.0.1)

| Vai trò | Ca sử dụng chính |
| --- | --- |
| **Khách** | Đọc trang **Điều khoản & Chính sách hội viên (`/policy`)** công khai (gắn rõ thông báo bản Demo đồ án); đăng ký hội viên (yêu cầu đồng ý chính sách phiên bản `2026.11.v1` + xác minh email 1 lần), đăng nhập mật khẩu (rate limit bền vững), đăng nhập **Google Identity Services (GIS)**, quên/đặt lại mật khẩu chống dò email |
| **Hội viên** | Quản lý hồ sơ/ảnh đại diện (Firebase Storage), bật/tắt nhận email thông báo, liên kết Google, xem & thu hồi phiên đăng nhập; so sánh quyền lợi gói tập (**Basic 0/0**, **Standard 7d/3**, **Premium 14d/5**), mua gói mới / gia hạn nối tiếp / **Add-on quyền lớp (+50.000đ)** theo đúng thời hạn gói gốc, xác nhận chính sách trước khi mua nếu chưa đồng ý; thanh toán **SePay VietQR (Test mode)** hoặc tiền mặt; mở **Thẻ hội viên số (`/pass`)** Dynamic QR RS256 30s; đặt/hủy lớp (mốc hủy muộn **`<4h`**), vào **Waitlist FIFO** (hold **`10p`**, cắt chào **`T-15p`**), theo dõi hạn mức đặt lớp, điểm vi phạm 30 ngày & **khóa đặt lớp 7 ngày**; đọc & quản lý thông báo tại **Trung tâm thông báo (`/notifications`)** |
| **Nhân viên** | Tạo/tra cứu hội viên, thu ngân tiền mặt & in biên nhận, quản lý lịch lớp gắn HLV & phòng tập, điểm danh & báo **sự cố điểm danh** (ngăn phạt oan khi tự chốt lớp), chốt lớp thủ công (có tùy chọn **miễn phạt `waive_no_show_strikes`**), xử lý hàng đợi lớp `NEEDS_REVIEW`, check-in/check-out thủ công kèm lý do kiểm toán (dự phòng khi Kiosk lỗi) & đóng bất thường phiên quên check-out |
| **Quản trị viên** | Toàn bộ quyền Nhân viên + cấu hình hạng gói (`booking_advance_days`, `max_future_bookings`, `allows_waitlist`), quản lý phòng tập/HLV/nhân viên, cấp mật khẩu tạm thu hồi phiên xuyên 3 service, **quản lý Smart Kiosk (`/kiosk/devices`)** với chế độ cổng `ENTRY`/`EXIT`/`BIDIRECTIONAL` & cấp mã kích hoạt 1 lần/thu hồi, **gỡ điểm vi phạm** (tự thu hồi lệnh khóa 7 ngày liên quan, không thay thế bằng điểm khác) & hiệu chỉnh điểm danh (`ATTENDED ↔ NO_SHOW`), Tài chính (tách doanh thu SePay Test / Tiền mặt / VNPay lịch sử, đối soát SePay API v2 & VNPay QueryDR, **Hàng đợi xử lý ngoại lệ Add-on `REQUIRES_REVIEW`**) và kiểm toán cả 3 service |
| **Smart Kiosk** | Kích hoạt bằng mã ngắn hạn 1 lần nhận cookie HttpOnly (`Path=/api/kiosk`); chế độ **`ENTRY`** chỉ check-in (chặn `409 ALREADY_CHECKED_IN`, không lật sang check-out), chế độ **`EXIT`** chỉ check-out (không cần gọi kiểm tra quyền gói, luôn hướng dẫn an toàn thoát hiểm vật lý), chế độ **`BIDIRECTIONAL`** tự chọn vào/ra + debounce 10s; **Class Kiosk** điểm danh trong `[starts_at-15p, ends_at)` mà không lộ roster hay PII |

> **Giới hạn phạm vi nghiệp vụ (Out-of-Scope đợt phát hành v2.0.1):** Hệ thống quản lý HLV (`Trainer`) ở mức hồ sơ chuyên môn, lịch lớp nhóm phụ trách (`GET /api/classes?trainer_id=`), kiểm tra trùng giờ dạy và kiểm toán (`TRAINER_CREATED`/`TRAINER_UPDATED`). Vai trò tài khoản đăng nhập riêng cho PT (`TRAINER` role), gói tập kèm 1-1 theo số buổi (`session-based`), lịch rảnh PT, theo dõi chỉ số cơ thể (InBody), bảo lưu/chuyển nhượng gói tập (Freeze/Transfer), lịch lớp lặp định kỳ và hoàn tiền tự động được định vị ở giai đoạn phát triển tiếp theo.

## 2. Kiến trúc container và ranh giới dịch vụ

```mermaid
flowchart LR
    UI["React 19 PWA (Desktop / Mobile)"] --> GW["Caddy Gateway :8080"]
    KT["Smart Kiosk (/kiosk/gym, /kiosk/class)"] --> GW
    SP["SePay Webhook (HTTPS Tunnel)"] -->|"POST /api/payments/sepay/webhook"| CB["Caddy Callback :8081"]
    VP["VNPay Legacy Callback"] -.->|"GET legacy only"| CB
    CB --> P["Payment Service"]
    P -->|"GET /v2/transactions (Reconcile)"| SPAPI["SePay Sandbox API v2"]
    GW --> M["Membership Service"]
    GW --> P
    GW --> B["Booking Service"]
    M --> MD[("gym_membership")]
    P --> PD[("gym_payment")]
    B --> BD[("gym_booking")]
    M <-->|"Internal REST + Service Token"| P
    B -->|"Verify actor/sid & plan entitlements"| M
    PD --> W["Payment Outbox Worker"]
    BD --> BW["Booking Waitlist, Lifecycle & Outbox Worker"]
    W -->|"payment.*"| Q["RabbitMQ (gymflow.events + Retry/DLQ)"]
    BW -->|"booking.*"| Q
    Q -->|"membership.payment-succeeded & membership.booking-notifications"| C["Membership Consumer & Reminder Worker"]
    C --> MD
    M --> FM["Firebase Storage (Members)"]
    B --> FT["Firebase Storage (Trainers)"]
    M --> EXT["Google JWKS & Gmail SMTP TLS"]
    C -.->|"SMTP TLS (Non-blocking)"| EXT
```

- **Tách cổng Gateway**: cổng `8080` phục vụ SPA/PWA và API người dùng/Kiosk (gồm `/api/notifications*`, `/api/policies*`), chặn webhook & `/internal/*`. Cổng `8081` chỉ proxy `POST /api/payments/sepay/webhook` và `GET` VNPay legacy.
- **Đặc quyền tối thiểu (Least Privilege)**: `membership-consumer` chỉ nạp cấu hình DB + RabbitMQ + SMTP (`SmtpMailSettings`), không gắn khóa bí mật JWT hay token nội bộ.
- **Thứ tự khóa toàn cục trong Booking**: mọi giao dịch đều khóa `lock_member` (theo thứ tự UUID tăng dần nếu nhiều hội viên) **trước** `lock_class` (theo UUID tăng dần) và không bao giờ giữ khóa DB khi gọi HTTP sang Membership.

## 3. ERD Membership (head `0009_notifications_policies`)

```mermaid
erDiagram
    USERS ||--o{ AUTH_IDENTITIES : links
    USERS ||--o{ AUTH_SESSIONS : signs_in
    AUTH_SESSIONS ||--o{ AUTH_REFRESH_TOKENS : rotates
    USERS ||--o{ AUTH_ACTION_TOKENS : verifies_or_resets
    USERS ||--o{ SUBSCRIPTIONS : owns
    MEMBERSHIP_PLANS ||--o{ SUBSCRIPTIONS : snapshotted
    SUBSCRIPTIONS ||--o{ PROCESSED_EVENTS : consumes
    USERS ||--o{ NOTIFICATIONS : receives
    NOTIFICATIONS ||--o{ NOTIFICATION_DELIVERIES : delivers
    USERS ||--o{ MEMBER_POLICY_CONSENTS : accepts
    USERS {
        uuid id PK
        string email UK
        string password_hash
        string display_name
        string role
        bool is_active
        string member_code UK
        timestamp email_verified_at
        bool email_verification_required
        bool email_notifications_enabled
        int token_version
        bool must_change_password
        string avatar_object_key
    }
    MEMBERSHIP_PLANS {
        uuid id PK
        string name
        bigint amount_vnd
        int duration_days
        bool is_active
        bool allows_gym
        bool allows_group_classes
        int booking_advance_days
        int max_future_bookings
        bool allows_waitlist
    }
    SUBSCRIPTIONS {
        uuid id PK
        uuid member_id FK
        uuid plan_id FK
        uuid upgrade_target_subscription_id FK
        string payment_method
        string payment_status
        string fulfillment_status
        string fulfillment_reason
        timestamp fulfillment_resolved_at
        uuid fulfillment_resolved_by
        string fulfillment_resolution_note
        uuid payment_order_id UK
        bigint amount_vnd
        int duration_days
        bool allows_gym_snapshot
        bool allows_classes_snapshot
        int booking_advance_days_snapshot
        int max_future_bookings_snapshot
        bool allows_waitlist_snapshot
        timestamp starts_at
        timestamp ends_at
    }
    NOTIFICATIONS {
        uuid id PK
        uuid user_id FK
        string notification_type
        string dedup_key UK
        string title
        string body
        string action_route
        timestamp expires_at
        timestamp read_at
        timestamp created_at
    }
    NOTIFICATION_DELIVERIES {
        uuid id PK
        uuid notification_id FK
        string channel
        string status
        int attempts
        timestamp next_retry_at
        timestamp sent_at
        string last_error
    }
    MEMBER_POLICY_CONSENTS {
        uuid id PK
        uuid user_id FK
        string policy_version
        string source
        timestamp accepted_at
    }
    PROCESSED_EVENTS {
        uuid event_id PK
        uuid subscription_id FK
        string event_type
        timestamp processed_at
    }
    MEMBERSHIP_AUDIT_LOGS {
        uuid id PK
        uuid actor_id
        string action
        string resource_type
        string resource_id
        jsonb after_state
    }
```

## 4. ERD Payment (head `0006_sepay`)

```mermaid
erDiagram
    PAYMENT_ORDERS ||--o{ PAYMENT_ATTEMPTS : attempts
    PAYMENT_ATTEMPTS ||--o| SEPAY_ATTEMPT_DETAILS : vietqr
    PAYMENT_ORDERS ||--o{ SEPAY_TRANSACTION_OBSERVATIONS : observes
    PAYMENT_ORDERS ||--o| CASH_RECEIPTS : cash_ledger
    PAYMENT_ORDERS ||--o{ PAYMENT_REVIEW_RECORDS : reviews
    PAYMENT_ORDERS ||--o{ OUTBOX_EVENTS : publishes
    PAYMENT_ORDERS {
        uuid id PK
        uuid subscription_id UK
        uuid member_id
        uuid plan_id
        bigint amount_vnd
        string provider
        string status
        uuid idempotency_key UK
        timestamp paid_at
    }
    PAYMENT_ATTEMPTS {
        uuid id PK
        uuid payment_order_id FK
        string txn_ref UK
        string provider
        string provider_transaction_no
        string status
        timestamp expires_at
        timestamp confirmed_at
    }
    SEPAY_ATTEMPT_DETAILS {
        uuid id PK
        uuid payment_attempt_id FK
        string payment_code UK
        string bank_code
        string bank_account
        string account_holder
        bigint amount_vnd
        string mode
        timestamp expires_at
    }
    SEPAY_TRANSACTION_OBSERVATIONS {
        uuid id PK
        string source
        string source_tx_id
        string canonical_match_key
        string transfer_type
        bigint amount_vnd
        string matched_code
        uuid matched_order_id FK
        string outcome
        string anomaly_reason
        timestamp observed_at
    }
    OUTBOX_EVENTS {
        uuid event_id PK
        uuid payment_order_id FK
        string event_type
        jsonb payload
        int attempts
        timestamp published_at
    }
```

## 5. ERD Booking (head `0010_kiosk_standby_outbox`)

```mermaid
erDiagram
    TRAINERS ||--o{ GYM_CLASSES : teaches
    TRAINING_ROOMS ||--o{ GYM_CLASSES : hosts
    GYM_CLASSES ||--o{ BOOKINGS : reserves
    GYM_CLASSES ||--o{ CLASS_WAITLIST_ENTRIES : queues
    CLASS_WAITLIST_ENTRIES ||--o{ BOOKING_HOLDS : offers
    BOOKINGS ||--o{ BOOKING_STRIKES : penalizes
    BOOKING_RESTRICTIONS ||--o{ BOOKING_STRIKES : consumes
    KIOSK_DEVICES ||--o{ KIOSK_ACTIVATION_CODES : activates
    KIOSK_DEVICES ||--o{ KIOSK_SCAN_REQUESTS : deduplicates
    KIOSK_DEVICES ||--o{ CONSUMED_QR_JTIS : consumes
    KIOSK_DEVICES ||--o{ ATTENDANCE_RECORDS : scans
    KIOSK_DEVICES ||--o{ BOOKINGS : marks
    GYM_CLASSES {
        uuid id PK
        uuid trainer_id FK
        uuid room_id FK
        string name
        timestamp starts_at
        timestamp ends_at
        int capacity
        string status
        string finalization_status
        string finalized_by_role
        bool has_attendance_incident
        string incident_note
        string review_reason
        int schedule_version
    }
    BOOKINGS {
        uuid id PK
        uuid class_id FK
        uuid member_id
        string status
        timestamp released_at
        string release_reason
        string attendance_source
        uuid attendance_device_id FK
        string cancellation_reason
    }
    CLASS_WAITLIST_ENTRIES {
        uuid id PK
        uuid class_id FK
        uuid member_id
        string status
        timestamp enqueued_at
        timestamp offered_at
        timestamp standby_checked_in_at
    }
    BOOKING_HOLDS {
        uuid id PK
        uuid class_id FK
        uuid waitlist_entry_id FK
        uuid member_id
        string status
        timestamp expires_at
        uuid booking_id FK
    }
    BOOKING_STRIKES {
        uuid id PK
        uuid booking_id FK
        uuid member_id
        string strike_type
        timestamp occurred_at
        timestamp expires_at
        bool is_active
        uuid consumed_by_restriction_id FK
        timestamp reversed_at
    }
    BOOKING_RESTRICTIONS {
        uuid id PK
        uuid member_id
        timestamp starts_at
        timestamp ends_at
        string status
        string reason
        uuid trigger_strike_id FK
        timestamp revoked_at
        string reversal_reason
    }
    KIOSK_DEVICES {
        uuid id PK
        string name
        string scope
        string access_mode
        uuid assigned_class_id FK
        string status
        string credential_hash UK
    }
    BOOKING_OUTBOX_EVENTS {
        uuid event_id PK
        string event_type
        string dedup_key UK
        string correlation_id
        jsonb payload
        int attempts
        timestamp next_retry_at
        timestamp published_at
    }
    ATTENDANCE_RECORDS {
        uuid id PK
        uuid member_id
        uuid staff_id
        string check_in_source
        uuid check_in_device_id FK
        timestamp checked_in_at
        timestamp checked_out_at
        string check_out_source
        uuid check_out_device_id FK
        string closure_kind
        bool legacy_record
    }
```

---

## 6. Bộ 7 Sequence Diagram Nghiệp vụ cốt lõi (v2.0.1)

### Sequence 1 · SePay VietQR Test Mode → Webhook / Đối soát → Outbox → Membership

```mermaid
sequenceDiagram
    actor Member as Hội viên
    participant M as Membership
    participant P as Payment
    participant CB as Caddy :8081
    participant Q as RabbitMQ
    Member->>M: POST /api/subscriptions/purchases (method=SEPAY, Idempotency-Key)
    M->>P: POST /internal/payment-orders (snapshot)
    P-->>M: 201 Order PENDING
    Member->>P: POST /api/payments/{id}/checkout
    P-->>Member: 200 payment_code + qr_image_url (SVG EMVCo) + expires_at
    Note over CB,P: SePay gửi POST webhook ký HMAC-SHA256 tới :8081
    CB->>P: POST /api/payments/sepay/webhook (X-SePay-Timestamp, X-SePay-Signature)
    P->>P: Xác minh HMAC-SHA256 ±300s trước khi parse JSON
    P->>P: Khóa PaymentOrder -> PaymentAttempt, đối chiếu mã/STK/số tiền/hạn
    P->>P: Commit PAID + sepay_transaction_observations + outbox_events (payment.succeeded)
    P-->>Q: Outbox Worker phát sự kiện (publisher confirms)
    Q->>M: Membership Consumer kiểm tra processed_events + snapshot -> kích hoạt gói ACTIVE + tạo thông báo
```

### Sequence 2 · Đặt lớp trực tiếp theo Hạn mức Gói, Thứ tự khóa & Outbox Thông báo

```mermaid
sequenceDiagram
    actor Member as Hội viên
    participant B as Booking API
    participant M as Membership
    participant BW as Booking Worker
    participant Q as RabbitMQ
    participant MC as Membership Consumer
    Member->>B: POST /api/classes/{id}/book
    B->>M: GET /internal/members/{id}/eligibility?purpose=GROUP_CLASS&at=starts&until=ends
    M-->>B: 200 {eligible, booking_advance_days, max_future_bookings, allows_waitlist}
    Note over B: Kiểm tra cửa sổ đặt trước (starts_at <= now + advance_days)
    B->>B: lock_member(member_id) -> lock_class(class_id)
    B->>B: Kiểm tra không có active BookingRestriction (7 ngày), không trùng giờ
    B->>B: Kiểm tra future_bookings + active_holds < max_future_bookings và chỗ trống
    B->>B: Commit Booking(BOOKED) + booking_outbox_events(booking.confirmed)
    B-->>Member: 201 BookingView
    BW->>Q: Publish booking.confirmed lên gymflow.events
    Q->>MC: Consumer membership.booking-notifications ghi notifications + notification_deliveries
```

### Sequence 3 · Smart Waitlist FIFO (Hold 10 phút & Cắt chào T-15 phút)

```mermaid
sequenceDiagram
    actor M1 as Hội viên 1 (đã đặt)
    actor M2 as Hội viên 2 (Waitlist #1)
    participant B as Booking API & Worker
    participant M as Membership
    M2->>B: POST /api/classes/{id}/waitlist/me
    B->>M: Xác minh GROUP_CLASS + allows_waitlist=true + cửa sổ đặt trước
    B->>B: lock_member -> lock_class, kiểm tra không bị khóa 7 ngày -> ghi WAITING (FIFO)
    M1->>B: DELETE /api/classes/{id}/book
    B->>B: Nếu còn < 4 giờ -> ghi LATE_CANCELLATION + strike (30d); nếu >= 4 giờ -> 0 strike
    B->>B: Sau commit -> promote_waitlist_for_class (chỉ chào nếu now <= starts_at - 15m)
    Note over B: expires_at = min(now + 10m, starts_at - 15m), yêu cầu >= 2m phản hồi
    B->>B: Cấp BookingHold(ACTIVE) + ghi booking.waitlist.offered vào Outbox
    M2->>B: POST /api/classes/{id}/holds/{hold_id}/accept
    B->>M: Xác minh lại GROUP_CLASS (nếu 503 giữ nguyên hold)
    B->>B: lock_member -> lock_class (hold của M2 không bị tính trùng vào cap) -> tạo Booking + Outbox
```

### Sequence 4 · Tích lũy Vi phạm → Khóa đặt lớp 7 ngày & Giải phóng Hold/Waitlist

```mermaid
sequenceDiagram
    actor Member as Hội viên
    actor Admin as Quản trị viên
    participant B as Booking API
    Member->>B: DELETE /api/classes/{id}/book (còn < 4 giờ trước giờ học)
    B->>B: lock_member -> lock_class
    B->>B: Ghi BookingStrike (expires_at = now + 30d, consumed_by_restriction_id = NULL)
    B->>B: Đếm active unconsumed strikes trong 30 ngày == 3
    B->>B: Tạo BookingRestriction (starts_at = now, ends_at = now + 7d, status = ACTIVE)
    B->>B: Gắn consumed_by_restriction_id cho đúng 3 strike (không tái sử dụng sau 7 ngày)
    B->>B: Tự động thu hồi toàn bộ active BookingHold & WAITING entries của Member
    B->>B: Ghi booking.restriction.created vào Outbox + đẩy Waitlist cho lớp vừa trống
    Admin->>B: POST /api/bookings/strikes/{strike_id}/reverse (reason bắt buộc)
    B->>B: lock_member -> đảo ngược strike -> thu hồi BookingRestriction ACTIVE liên quan (status=REVOKED)
    B->>B: Ghi booking.restriction.revoked vào Outbox + BookingAuditLog
```

### Sequence 5 · Tự động chốt lớp (Auto-Completion) & Guard Sự cố `NEEDS_REVIEW`

```mermaid
sequenceDiagram
    participant BW as Booking Worker
    participant B as Booking DB
    actor Staff as Nhân viên / Admin
    BW->>B: Tìm lớp SCHEDULED đã đến/quá ends_at & finalization_status=PENDING
    BW->>B: lock_members(sorted) -> lock_class
    alt Có cờ has_attendance_incident=true HOẶC (có booking BOOKED nhưng 0 người ATTENDED)
        BW->>B: Đặt finalization_status = NEEDS_REVIEW + review_reason (KHÔNG ghi NO_SHOW/strike)
        BW->>B: Ghi booking.class.needs_review vào Outbox (gửi thông báo in-app cho Staff/Admin)
        Staff->>B: POST /api/classes/{id}/complete {waive_no_show_strikes: true|false, reason}
        B->>B: Chốt COMPLETED/FINALIZED (STAFF); nếu waive=true thì 0 strike
    else Có bằng chứng điểm danh bình thường
        BW->>B: Chuyển BOOKED còn lại -> NO_SHOW (SYSTEM) + đánh giá strike/restriction
        BW->>B: Chốt COMPLETED/FINALIZED (SYSTEM) + ghi Outbox thông báo
    end
```

### Sequence 6 · Smart Kiosk `ENTRY` / `EXIT` / `BIDIRECTIONAL` & An toàn thoát hiểm

```mermaid
sequenceDiagram
    actor Member as Hội viên
    participant K as Smart Kiosk (ENTRY / EXIT)
    participant B as Booking API
    participant M as Membership
    Member->>K: Quét Dynamic QR RS256 (TTL 30s, jti duy nhất)
    K->>B: POST /api/kiosk/gym/scan (device cookie + Idempotency-Key)
    B->>B: Xác minh chữ ký RS256, aud=gymflow-kiosk-qr, purpose=GYM_ACCESS
    alt Cổng access_mode = ENTRY
        B->>M: Xác minh tài khoản/sid + quyền GYM_ACCESS
        B->>B: lock_member -> nếu đã có phiên OPEN -> 409 ALREADY_CHECKED_IN (KHÔNG tự check-out)
        B->>B: Nếu chưa có phiên OPEN -> tiêu thụ jti, tạo Attendance OPEN (source=KIOSK)
        B-->>K: 200 CHECKED_IN
    else Cổng access_mode = EXIT
        Note over B: Không kiểm tra hết hạn gói tập để đảm bảo quyền rời phòng tập
        B->>B: lock_member -> nếu không có phiên OPEN -> 409 NO_OPEN_SESSION (KHÔNG tự check-in)
        B->>B: Nếu có phiên OPEN -> tiêu thụ jti, đóng phiên (source=KIOSK)
        B-->>K: 200 CHECKED_OUT (nếu Membership 503 vẫn hiển thị hướng dẫn rời phòng an toàn & báo quầy)
    end
```

### Sequence 7 · Nâng cấp Add-on quyền lớp & Hàng đợi ngoại lệ `REQUIRES_REVIEW`

```mermaid
sequenceDiagram
    actor Member as Hội viên (Gói Basic)
    participant M as Membership API
    participant P as Payment & RabbitMQ
    participant MC as Membership Consumer
    actor Admin as Quản trị viên
    Member->>M: POST /api/subscriptions/class-upgrade (+50.000 VND)
    M->>M: Xác minh có gói gym gốc ACTIVE (target) -> tạo Subscription add-on (upgrade_target_subscription_id=target.id)
    M->>P: Tạo đơn thanh toán -> Hội viên thanh toán PAID -> Outbox -> RabbitMQ
    P-->>MC: payment.succeeded
    MC->>MC: Khóa member & kiểm tra target.ends_at > now
    alt target vẫn còn hiệu lực (target.ends_at > now)
        MC->>MC: Kích hoạt add-on: starts_at=now, ends_at=target.ends_at (KHÔNG dùng now+duration_days)
        MC->>MC: fulfillment_status = FULFILLED (quota Standard 7d/3/waitlist)
    else target đã hết hạn trước khi tiền về (target.ends_at <= now)
        MC->>MC: Giữ payment_status = PAID, đặt fulfillment_status = REQUIRES_REVIEW (starts_at=NULL, ends_at=NULL)
        MC->>MC: Tạo thông báo in-app/email minh bạch cho Member
        Admin->>M: GET /api/subscriptions/review-queue -> POST /api/subscriptions/{id}/resolve-review {note, evidence_ref}
        M->>M: Chuyển fulfillment_status = RESOLVED + ghi MembershipAuditLog
    end
```

---

Xem thêm [Hợp đồng API và Sự kiện (v2.0.1)](03-hop-dong-api-su-kien.md), [Báo cáo kiểm thử và bảo vệ (v2.0.1)](04-kiem-thu-va-bao-ve.md), [Nhật ký Business Hardening G0–G5](gymflow-2-business-hardening-progress.md) và [Ghi chú phát hành v2.0.1](release-notes-v2.0.1.md).
