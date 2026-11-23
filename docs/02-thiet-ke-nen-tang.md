# GymFlow — Thiết kế nền tảng

Đồ án cuối kỳ môn Kiến trúc hướng dịch vụ · Thiết kế v1 để nhóm thống nhất trong giai đoạn 23–25/11/2026.

Đọc cùng [kế hoạch 14 ngày](01-ke-hoach-14-ngay.md), [hợp đồng API và sự kiện](03-hop-dong-api-su-kien.md) và [kịch bản kiểm thử và bảo vệ](04-kiem-thu-va-bao-ve.md).

## 1. Đặc tả yêu cầu

GymFlow hỗ trợ một phòng gym quản lý hội viên, gói tập, giao dịch mua và gia hạn, lịch lớp, đặt chỗ và check-in. Mục tiêu nghiệm thu là một hội viên có thể đăng ký, mua gói, nhận kích hoạt, đặt lớp và được nhân viên xác nhận lượt tập. Admin có thể quản lý dữ liệu vận hành và xem thống kê từ hệ thống.

| Vai trò | Nghiệp vụ chính |
| --- | --- |
| Khách | Đăng ký tài khoản Member, đăng nhập và xem gói đang bán. |
| Member | Xem và sửa hồ sơ của mình, mua hoặc gia hạn gói, theo dõi thanh toán, đặt/hủy lớp và xem lịch sử của mình. |
| Staff | Quản lý lịch lớp, tra cứu hội viên để xác minh gói, check-in và xem dữ liệu vận hành cần thiết. |
| Admin | Quản lý hội viên và gói tập, quản lý lớp và check-in, xem dashboard và dữ liệu phục vụ vận hành. |
| VNPay Sandbox | Tiếp nhận yêu cầu thanh toán, chuyển trình duyệt về Return URL và gửi IPN đến Payment Service. |
| Firebase Storage | Lưu object avatar. Membership Service kiểm tra quyền trước khi thao tác với object. |

| Mã | Yêu cầu chức năng | Điều kiện nghiệm thu |
| --- | --- | --- |
| FR-01 | Đăng ký, đăng nhập, hồ sơ và quản trị hội viên. | Email chuẩn hóa duy nhất, đăng ký cấp vai trò Member, API giới hạn dữ liệu theo vai trò và chủ sở hữu. |
| FR-02 | Quản lý gói và mua/gia hạn. | Admin cập nhật gói, Member mua theo giá và thời hạn chụp tại lúc tạo đơn. Khoảng hiệu lực chỉ xuất hiện khi xác nhận thanh toán. |
| FR-03 | Checkout và lịch sử thanh toán. | Tạo đơn theo subscription và hỗ trợ VNPay Sandbox hoặc Mock dev/test. Người dùng xem trạng thái lưu tại Payment Service. Callback lặp giữ nguyên số lần ghi nhận. |
| FR-04 | Quản lý lớp và đặt/hủy chỗ. | Staff/Admin quản lý lịch, Member đủ điều kiện mới được đặt. Hai yêu cầu tranh chỗ cuối chỉ tạo một booking thành công. |
| FR-05 | Check-in và lịch sử tham gia. | Staff/Admin xác minh gói còn hiệu lực và ghi nhận tối đa một lượt mỗi ngày địa phương cho một hội viên. |
| FR-06 | Avatar riêng tư và dashboard cơ bản. | Member thay/xem/xóa avatar của mình. Người có quyền xem avatar qua API đã xác thực. Dashboard hiển thị số liệu đọc từ các service sở hữu dữ liệu. |

QR động, hoàn tiền, PT cá nhân, quản lý thiết bị và nhiều chi nhánh nằm ngoài phạm vi nghiệm thu chính. QueryDR tự động thuộc phần mở rộng nếu tài khoản Sandbox hỗ trợ. Nếu kết quả thanh toán chưa xác định, đơn giữ `PENDING` để đối soát.

### Yêu cầu phi chức năng

| Mã | Yêu cầu | Cách chứng minh |
| --- | --- | --- |
| NFR-01 | Bảo mật tài khoản và phân quyền tài nguyên. | Hash mật khẩu bằng Argon2id. Kiểm tra chữ ký RS256, `iss`, `aud`, `exp` và quyền tại service. Test Member gọi API Admin trả `403` và Member đọc dữ liệu của người khác bị từ chối. |
| NFR-02 | Cô lập dữ liệu và API nội bộ. | Mỗi service dùng tài khoản DB riêng. Chứng minh Caddy trả `404` với đường dẫn nội bộ, service trực tiếp từ chối credential thiếu hoặc sai. |
| NFR-03 | Xử lý lặp an toàn. | IPN hoặc event lặp chỉ ghi nhận một lần, gia hạn chỉ được cộng một lần, một lớp không có booking trùng còn hiệu lực. |
| NFR-04 | Phục hồi gián đoạn. | Tắt RabbitMQ hoặc Membership trong thử nghiệm. Đơn đã xác nhận và dữ liệu outbox còn trong DB. Sau khi thành phần phục hồi, subscription có khoảng hiệu lực đúng một lần. |
| NFR-05 | Quan sát được một giao dịch xuyên service. | Tìm được `correlation_id` trong log REST, outbox và consumer. Log có service, request/event ID, kết quả và thời lượng. Loại mật khẩu, JWT, key và thông tin nhạy cảm khỏi log. |
| NFR-06 | Dựng lại được môi trường demo. | Từ bản clone sạch, cấu hình `.env`, chạy Compose, migration, seed lặp và smoke test. Lưu lại kết quả và thời gian dựng thực tế. |
| NFR-07 | Lỗi được phản hồi trong thời gian giới hạn. | Đề xuất timeout REST nội bộ 3 giây mỗi lần gọi, xác nhận qua test lỗi phụ thuộc và điều chỉnh bằng số đo. UI có trạng thái tải, rỗng, lỗi và chờ xác nhận. |

## 2. Ngữ cảnh và use case

```mermaid
flowchart LR
    Member[Hội viên] --> GymFlow[GymFlow]
    Staff[Nhân viên] --> GymFlow
    Admin[Quản trị viên] --> GymFlow
    GymFlow -->|Checkout| VNPay[VNPay Sandbox]
    VNPay -->|Return và IPN| GymFlow
    GymFlow -->|Đọc và ghi avatar| Firebase[Firebase Storage]
```

```mermaid
flowchart LR
    Guest[Khách]
    Member[Member]
    Staff[Staff]
    Admin[Admin]
    subgraph GymFlow[GymFlow]
        Auth((Đăng ký và đăng nhập))
        Profile((Quản lý hồ sơ))
        Plans((Xem gói))
        Purchase((Mua và gia hạn))
        Pay((Theo dõi thanh toán))
        Book((Đặt và hủy lớp))
        History((Xem lịch sử cá nhân))
        Classes((Quản lý lịch lớp))
        CheckIn((Xác minh gói và check-in))
        Search((Tra cứu hội viên))
        Manage((Quản lý hội viên và gói))
        Dashboard((Xem dashboard))
    end
    Guest --> Auth & Plans
    Member --> Auth & Profile & Plans & Purchase & Pay & Book & History
    Staff --> Auth & Classes & CheckIn & Search
    Admin --> Auth & Classes & CheckIn & Manage & Dashboard
```

## 3. Kiến trúc và triển khai

```mermaid
flowchart TB
    Client[Trình duyệt]
    VNPay[VNPay Sandbox]
    Firebase[Firebase Storage]
    Tunnel[HTTPS tunnel dành cho callback Sandbox]
    subgraph Compose[Docker Compose]
        Gateway[Caddy]
        Web[React + Vite + TypeScript + Tailwind]
        Membership[Membership FastAPI]
        Payment[Payment FastAPI]
        Booking[Booking và Attendance FastAPI]
        Relay[Payment outbox worker]
        Broker[RabbitMQ]
        MDB[(Membership PostgreSQL)]
        PDB[(Payment PostgreSQL)]
        BDB[(Booking PostgreSQL)]
    end
    Client --> Gateway
    Client -->|Payment URL| VNPay
    VNPay -->|IPN qua HTTPS| Tunnel
    Client -->|Return qua HTTPS nếu cần| Tunnel
    Tunnel --> Gateway
    Gateway --> Web & Membership & Payment & Booking
    Membership --> MDB
    Payment --> PDB
    Booking --> BDB
    Membership -->|REST tạo payment order| Payment
    Booking -->|REST kiểm tra eligibility| Membership
    Relay -->|Đọc outbox| PDB
    Relay -->|payment.succeeded| Broker
    Broker -->|Queue durable| Membership
    Membership -->|Admin SDK| Firebase
```

- Membership sở hữu tài khoản, gói, khoảng hiệu lực và hồ sơ. Payment sở hữu đơn, lần thanh toán, kết quả và outbox. Booking sở hữu lớp, lịch đặt và check-in. Mỗi API dùng Python 3.12, FastAPI và SQLAlchemy, có Alembic migration, Dockerfile, `/health` và `/ready` riêng. Có thể dùng một PostgreSQL server trong Compose với ba database, ba tài khoản riêng và quyền kết nối được kiểm tra.
- Caddy định tuyến frontend và các API công khai. Ba service, PostgreSQL và RabbitMQ dùng mạng Compose, tránh mở cổng ra ngoài nếu không cần. Tuyến tunnel dành cho thử nghiệm chỉ cho phép Return và IPN VNPay cần thiết. Trình duyệt đi từ Payment URL sang VNPay rồi theo Return đến trang kết quả tại `APP_WEB_BASE_URL` cố định trong cấu hình, trên địa chỉ mà máy demo truy cập được.
- Membership giữ private key RS256. Payment và Booking nhận public key. Với REST nội bộ, dùng credential riêng theo cặp caller–callee, giới hạn endpoint theo danh tính caller. Sinh secrets ngoài repo và cấp cho container đúng phạm vi qua cấu hình môi trường hoặc Docker secrets.
- Dùng REST cho quyết định cần đồng bộ như tạo đơn hoặc kiểm tra quyền đặt lớp. Dùng RabbitMQ với aio-pika cho thông báo thanh toán thành công vì Membership có thể kích hoạt gói sau khi phục hồi. Trình duyệt đọc trạng thái từ hai service, hiển thị riêng đơn đã thanh toán và gói đang chờ kích hoạt.
- Truyền `X-Correlation-ID` qua REST nội bộ. Payment lưu correlation ID liên kết với đơn để gắn lại khi callback đến, đưa cùng ID vào payload outbox và log consumer. Gateway chỉ giữ giá trị client gửi nếu đúng định dạng UUID. Nếu thiếu hoặc sai định dạng, gateway tạo UUID mới. Theo dõi trạng thái outbox và sự kiện bị dead-letter bằng ID này để truy nguyên lỗi demo.

Ba service phản ánh ba nhóm dữ liệu có quy tắc ghi khác nhau. Đổi lại, nhóm cần vận hành broker và xử lý các khoảng thời gian trạng thái chưa đồng bộ. PostgreSQL bảo vệ tính nhất quán trong phạm vi từng service. API và event là ranh giới giữa các service.

### Cấu trúc monorepo đề xuất

```text
gymflow/
├── compose.yaml
├── .env.example
├── frontend/                 # React, Vite, TypeScript và Tailwind
├── infra/
│   ├── caddy/Caddyfile       # tuyến công khai và callback Sandbox
│   └── postgres/            # khởi tạo 3 database và vai trò tương ứng
├── services/
│   ├── membership/          # app, alembic, tests và Dockerfile
│   ├── payment/             # app, outbox worker, alembic, tests và Dockerfile
│   └── booking/             # app, alembic, tests và Dockerfile
├── scripts/                  # seed và smoke test xuyên service
└── docs/                     # đặc tả, hợp đồng, kiểm thử và hướng dẫn demo
```

Trong `app` của mỗi service, tổ chức phần HTTP tại `api`, kiểu dữ liệu tại `schemas`, mô hình tại `models`, truy cập dữ liệu tại `repositories`, nghiệp vụ tại `services` và cấu hình tại `core`. Migration thuộc service sở hữu DB tương ứng.

## 4. Mô hình dữ liệu

Mỗi sơ đồ dưới đây biểu diễn một database. UUID do service khác cấp là tham chiếu nghiệp vụ. Chỉ khai báo foreign key cho các bảng trong cùng database. Lưu thời điểm bằng `timestamptz` và trao đổi qua ISO 8601 UTC. Ngày check-in dùng múi giờ `Asia/Ho_Chi_Minh`.

### Membership

```mermaid
erDiagram
    USERS ||--o{ SUBSCRIPTIONS : purchases
    MEMBERSHIP_PLANS ||--o{ SUBSCRIPTIONS : provides
    SUBSCRIPTIONS ||--o{ PROCESSED_EVENTS : receives
    USERS {
        uuid id PK
        text email UK
        text password_hash
        text display_name
        text role
        boolean is_active
        text avatar_object_key
        datetime created_at
    }
    MEMBERSHIP_PLANS {
        uuid id PK
        text name
        bigint amount_vnd
        int duration_days
        boolean is_active
    }
    SUBSCRIPTIONS {
        uuid id PK
        uuid member_id FK
        uuid plan_id FK
        text idempotency_key
        text plan_name_snapshot
        bigint amount_vnd
        text currency
        int duration_days
        text payment_status
        uuid payment_order_id UK
        datetime starts_at
        datetime ends_at
        datetime created_at
    }
    PROCESSED_EVENTS {
        uuid event_id PK
        uuid subscription_id FK
        datetime processed_at
    }
```

- Ràng buộc email chuẩn hóa duy nhất, role `ADMIN`/`STAFF`/`MEMBER`, giá và thời hạn dương, unique `(member_id, idempotency_key)`. Subscription lưu tên, giá và số ngày snapshot. Cập nhật gói chỉ ảnh hưởng các lần mua mới.
- Gói chờ thanh toán có `payment_status=PENDING_PAYMENT` và chưa có thời gian hiệu lực. Gói đã thanh toán có `payment_status=PAID` và `ends_at > starts_at`. API suy ra `SCHEDULED` nếu `now < starts_at`, `ACTIVE` nếu `starts_at ≤ now < ends_at`, `EXPIRED` nếu `now ≥ ends_at`.
- Consumer khóa hàng hội viên để tuần tự hóa các lần kích hoạt. Gói mới bắt đầu tại `max(now, latest_ends_at)` với `latest_ends_at` là hạn xa nhất của các khoảng đã cấp cho hội viên. Quy trình này giữ các khoảng liên tiếp khi gia hạn. Kiểm thử hai event cho hai giao dịch của cùng người dùng để chứng minh không có khoảng hiệu lực chồng nhau.
- Kiểm tra event khớp `subscription_id`, `member_id`, `plan_id`, số tiền, tiền tệ và `payment_order_id` nếu đã được ghi nhận. Khi event hợp lệ đến trước lúc REST tạo đơn trả về, consumer có thể gắn `payment_order_id` từ event đã kiểm tra snapshot. Cùng transaction ghi `processed_events` và khoảng hiệu lực, commit trước ack. Event trùng `event_id` hoặc cùng đơn đã kích hoạt được xác nhận an toàn sau khi kiểm tra dữ liệu phù hợp.

### Payment

```mermaid
erDiagram
    PAYMENT_ORDERS ||--o| PAYMENT_ATTEMPTS : has
    PAYMENT_ORDERS ||--o{ OUTBOX_EVENTS : records
    PAYMENT_ORDERS {
        uuid id PK
        uuid subscription_id UK
        uuid member_id
        uuid plan_id
        text idempotency_key
        text request_fingerprint
        bigint amount_vnd
        text currency
        text provider
        text status
        uuid correlation_id
        datetime created_at
        datetime paid_at
    }
    PAYMENT_ATTEMPTS {
        uuid id PK
        uuid order_id FK, UK
        text provider
        text txn_ref UK
        text provider_transaction_no
        text status
        text checkout_url
        datetime created_at
        datetime expires_at
    }
    OUTBOX_EVENTS {
        uuid event_id PK
        uuid payment_order_id FK
        text event_type
        jsonb payload
        int attempts
        datetime next_attempt_at
        datetime published_at
    }
```

- `subscription_id` duy nhất cho một order. Giữ khóa idempotency theo phạm vi nghiệp vụ đã chốt trong hợp đồng. Nếu payload khác cho cùng khóa, trả `409`. Giá nguyên VND dương, lấy từ snapshot Membership. MVP lưu một attempt cho mỗi order với `txn_ref` duy nhất. Ràng buộc duy nhất `(provider, provider_transaction_no)` đối với mã giao dịch đã xác minh nếu có.
- Đơn khởi đầu `PENDING`, kết thúc `PAID` hoặc `FAILED` khi nhận kết quả xác minh. Timeout, Return đến trước IPN hoặc trạng thái từ nhà cung cấp chưa rõ đều giữ `PENDING`. Đơn `PAID` giữ nguyên trạng thái khi callback đến muộn. Checkout lặp trả lại attempt còn hiệu lực với cùng URL. Attempt hết hạn mà chưa rõ kết quả cần đối soát. Sau thất bại xác định, Member bắt đầu lần mua mới với khóa idempotency mới.
- Sau khi xác minh chữ ký và merchant của IPN, tìm attempt theo mã tham chiếu, khóa hàng order trước rồi khóa attempt, cùng thứ tự với checkout. Đối chiếu số tiền, mã phản hồi, trạng thái giao dịch từ VNPay và trạng thái đơn hiện tại. Ghi `PAID` và một `payment.succeeded` vào outbox trong cùng transaction, với unique `(payment_order_id, event_type)` cho sự kiện thành công. Return chỉ đọc/điều hướng và trang kết quả đọc trạng thái backend.
- Relay dùng publisher confirm, exchange và queue durable, và message persistent. Khởi tạo binding trước khi phát để giữ event khi consumer chưa chạy. Chỉ đặt `published_at` sau khi broker xác nhận event được định tuyến. Lỗi publish trả event về lịch retry có backoff. Nếu tiến trình dừng sau khi broker nhận mà trước khi DB commit, lần phát lại dùng cùng `event_id`.

### Booking và Attendance

```mermaid
erDiagram
    GYM_CLASSES ||--o{ BOOKINGS : receives
    GYM_CLASSES {
        uuid id PK
        text name
        text instructor
        int capacity
        datetime starts_at
        datetime ends_at
        text status
    }
    BOOKINGS {
        uuid id PK
        uuid class_id FK
        uuid member_id
        text status
        datetime booked_at
        datetime cancelled_at
    }
    ATTENDANCE_RECORDS {
        uuid id PK
        uuid member_id
        uuid staff_id
        date local_date
        datetime checked_in_at
    }
```

- Lớp có `capacity > 0`, `ends_at > starts_at` và trạng thái `SCHEDULED` hoặc `CANCELLED`. Mọi thay đổi tác động công suất hoặc lịch đặt dùng cùng lock trên hàng lớp. Khi đã có booking còn hiệu lực, MVP giữ nguyên giờ bắt đầu và chặn giảm sức chứa dưới số chỗ đã đặt. Hủy lớp cập nhật các booking liên quan trong cùng transaction và giữ lịch sử.
- Booking dùng partial unique index `(class_id, member_id) WHERE status = 'BOOKED'`. Kiểm tra gói có hiệu lực tại giờ bắt đầu lớp, sau đó khóa lớp bằng `SELECT ... FOR UPDATE`, kiểm tra lại giờ bắt đầu/trạng thái và đếm các booking `BOOKED` trước khi tạo. Nếu giờ bắt đầu đã thay đổi sau lần kiểm tra REST, trả `409 CLASS_UNAVAILABLE` để trình duyệt tải lại lớp. Chủ booking hủy trước khi lớp bắt đầu qua `DELETE /api/classes/{id}/book`. Staff/Admin hủy lớp trước giờ bắt đầu qua `DELETE /api/classes/{id}` và xem danh sách đặt chỗ qua `GET /api/classes/{id}/bookings`.
- Check-in gym độc lập với điểm danh theo lớp. Lấy giờ từ backend, gọi Membership kiểm tra eligibility tại thời điểm đó, sau đó chèn bản ghi với unique `(member_id, local_date)`. `staff_id` lấy từ JWT đã xác thực. Nếu Membership lỗi hoặc quá hạn chờ, trả lỗi phụ thuộc và giữ nguyên dữ liệu Booking.

## 5. Luồng nghiệp vụ xuyên service

### Mua gói và xác nhận thanh toán

```mermaid
sequenceDiagram
    actor Member
    participant Web as React qua Caddy
    participant M as Membership
    participant P as Payment
    participant V as VNPay Sandbox
    participant R as Outbox relay
    participant Q as RabbitMQ
    Member->>Web: Chọn gói tập
    Web->>M: POST /api/subscriptions/purchases
    M->>M: Lưu PENDING_PAYMENT và snapshot
    M->>P: POST /internal/payment-orders
    P->>P: Tạo đơn PENDING hoặc trả đơn theo khóa idempotency
    P-->>M: payment_order_id
    M-->>Web: subscription_id và payment_order_id
    Web->>P: POST /api/payments/{id}/checkout
    P-->>Web: URL đã ký HMAC-SHA512
    Web->>V: Chuyển trình duyệt đến cổng thanh toán
    par Return qua trình duyệt
        V-->>Web: Chuyển trình duyệt về /api/payments/vnpay/return
        Web->>P: Gửi query Return
        P-->>Web: 303 đến trang kết quả tại APP_WEB_BASE_URL đã cấu hình
        Web->>P: GET /api/payments/{id}
        P-->>Web: PENDING hoặc trạng thái đã xác nhận
    and IPN về backend
        V->>P: GET /api/payments/vnpay/ipn
        P->>P: Xác minh IPN, ghi đơn và outbox trong một transaction
        P-->>V: Mã phản hồi IPN sau commit
        R->>Q: Gửi payment.succeeded với event_id cố định
        Q-->>R: Publisher confirm
        Q->>M: Giao event từ queue durable
        M->>M: Commit processed_events và khoảng hiệu lực
        M-->>Q: Ack
    end
    Web->>M: GET /api/subscriptions/me
    M-->>Web: Trạng thái gói đã cập nhật
```

Nếu REST tạo đơn bị timeout, giữ subscription chờ và thử lại bằng cùng `Idempotency-Key`. Payment trả lại cùng order sau khi kiểm tra payload. Nếu IPN gửi lặp, nghiệp vụ ghi nhận trong transaction đầu tiên và giữ ổn định số event. Nếu RabbitMQ hoặc consumer ngừng hoạt động, outbox và queue giữ dữ liệu để xử lý tiếp. Nếu payload sai schema hoặc lệch snapshot, đưa vào luồng dead-letter để kiểm tra. Với lỗi DB tạm thời, dùng retry có giới hạn và backoff.

Adapter Mock dùng cùng bước chuyển trạng thái, outbox và consumer, với nhãn `MOCK`. Chỉ bật xác nhận giả lập khi chạy dev/test, kiểm tra chủ đơn và cấu hình bật rõ ràng. Thanh toán VNPay Sandbox được nghiệm thu riêng bằng merchant test và IPN thực tế. Các reference GitHub dùng để nghiên cứu cấu trúc ký, xác minh và kiểm thử. Adapter được triển khai theo đặc tả VNPay và ràng buộc dữ liệu GymFlow. [Tài liệu VNPay PAY](https://sandbox.vnpayment.vn/apis/docs/thanh-toan-pay/pay.html)

### Đặt lớp và check-in

```mermaid
sequenceDiagram
    actor Member
    actor Staff
    participant B as Booking API qua Caddy
    participant M as Membership API nội bộ
    participant D as Booking PostgreSQL
    Member->>B: POST /api/classes/{id}/book
    B->>M: GET /internal/members/{member_id}/eligibility với at là giờ bắt đầu lớp
    alt Gói hợp lệ
        M-->>B: eligible=true
        B->>D: Khóa lớp, kiểm tra lịch và sức chứa, ghi booking
        alt Có chỗ và chưa đặt
            D-->>B: Commit
            B-->>Member: 201 Đặt lớp thành công
        else Trùng, hết chỗ hoặc lịch thay đổi
            B-->>Member: 409 Xung đột
        end
    else Gói không hợp lệ hoặc Membership gián đoạn
        B-->>Member: 403 hoặc 503, giữ nguyên dữ liệu
    end
    Staff->>B: POST /api/attendance/check-in
    B->>M: Kiểm tra gói tại giờ nhận check-in của backend
    alt Gói hợp lệ
        B->>D: Ghi một lượt cho member và ngày địa phương
        B-->>Staff: 201 đã ghi hoặc 409 đã check-in hôm nay
    else Gói không hợp lệ hoặc Membership gián đoạn
        B-->>Staff: 403 hoặc 503, giữ nguyên dữ liệu
    end
```

## 6. Màn hình tối thiểu

| Màn hình | Vai trò | Nội dung cần nghiệm thu |
| --- | --- | --- |
| Đăng ký và đăng nhập | Khách | Form, lỗi validation và điều hướng theo vai trò sau đăng nhập. |
| Gói tập và hồ sơ | Member | Danh sách gói đang bán, giá snapshot khi đặt mua, trạng thái và hạn gói, hồ sơ và avatar nếu cấu hình Firebase hợp lệ. |
| Checkout và lịch sử | Member | Nguồn thanh toán, trạng thái đang xác nhận, đã thanh toán hoặc thất bại, chỉ số tiền do backend cấp. |
| Lịch lớp và lịch sử | Member | Giờ bắt đầu, người hướng dẫn, chỗ trống, đặt/hủy và thông báo không đủ điều kiện. |
| Lịch lớp và check-in | Staff, Admin | Tạo/sửa/hủy lớp, tra cứu hội viên, xác nhận check-in và lỗi trùng. |
| Quản lý và tổng quan | Admin | Quản lý hội viên/gói tập, số liệu lớp và đặt chỗ từ `GET /api/classes/stats`. |

Avatar hỗ trợ JPEG, PNG, WebP tối đa 5 MiB. Membership kiểm tra nội dung ảnh và quyền, tự sinh object key theo UUID hội viên và UUID ảnh. Sau khi ghi object mới, khóa hàng người dùng trước khi thay key trong DB. Xóa object cũ sau commit. Nếu cập nhật DB thất bại, dọn object mới chưa được gắn. UI đọc qua API xác thực. Firebase service account dùng ở Membership backend. Tham khảo phần khởi tạo Firebase Admin và gọi Storage từ FileSpace. [Firebase Storage Admin SDK](https://firebase.google.com/docs/storage/admin/start), [FileSpace](https://github.com/micrsh1608/Firebase_Storage)

## 7. Giả định để nhóm chốt

- Staff và Admin được seed cho demo, còn đăng ký công khai luôn tạo Member. Quyền quản lý gói tập thuộc Admin. Staff/Admin tra cứu hội viên và xem avatar hội viên qua API được cấp quyền để phục vụ vận hành.
- Một ngày gói được tính theo khoảng 24 giờ. Ngày lịch địa phương áp dụng cho quy tắc dedupe check-in. Thẻ check-in gym và booking lớp lưu riêng để tránh suy ra một sự kiện từ sự kiện còn lại.
- Vận hành chủ yếu trên một máy với Compose và dữ liệu demo. Merchant VNPay, quyền chỉnh IPN và Firebase bucket chưa được xác nhận tại workspace. Dùng Mock để chứng minh luồng core trong khi nghiệm thu Sandbox và Firebase phụ thuộc môi trường thực tế.
