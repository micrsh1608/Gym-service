# GymFlow

Ứng dụng quản lý phòng tập với ba dịch vụ FastAPI. Membership quản lý tài khoản và gói tập. Payment quản lý đơn, VNPay Sandbox, chế độ thanh toán mô phỏng và Outbox. Booking quản lý lịch lớp, đặt chỗ và check-in. Caddy định tuyến đến React và các API công khai. Mỗi dịch vụ sở hữu database PostgreSQL riêng.

## Chạy bản cục bộ

Cần Docker Compose v2 trở lên, Python 3.10+ để tạo cấu hình cục bộ và OpenSSL. Trên Windows, script có thể dùng OpenSSL đi kèm Git for Windows. Từ thư mục gốc, chạy:

```powershell
python scripts/setup_dev.py
docker compose up -d --build --wait
docker compose exec -T membership python -m app.seed
python scripts/demo.py seed-classes
```

Mở [GymFlow](http://localhost:8080). Mật khẩu demo được tạo ngẫu nhiên và lưu tại dòng `DEMO_PASSWORD` trong `.env`. Các account mẫu sau sử dụng chung giá trị đó.

| Tài khoản | Cách dùng |
| --- | --- |
| `admin@gymflow.test` | Xem tổng quan, quản lý hội viên, gói tập và lớp. |
| `staff@gymflow.test` | Quản lý lịch lớp và check-in. |
| `member1@gymflow.test`, `member2@gymflow.test` | Có gói mẫu còn hiệu lực để đặt lớp và thử check-in. |
| `newmember@gymflow.test` | Mua gói bằng Mock, chờ kích hoạt, đặt lớp và nhờ Staff check-in. |
| `expired@gymflow.test` | Kiểm tra việc từ chối đặt lớp và check-in khi gói hết hạn. |

Lệnh seed tạo hai gói tập, ba lớp ngày mai theo giờ Việt Nam và các quyền tập cần cho demo. Các lần chạy lại trong cùng ngày dùng lại dữ liệu mẫu tương ứng. PostgreSQL, RabbitMQ và ba backend chỉ tiếp cận qua mạng Compose. Gateway lắng nghe trên loopback. `docker compose down` dừng stack và giữ dữ liệu trong volume.

## Thanh toán và callback

Cấu hình mặc định `PAYMENT_PROVIDER=MOCK` tại `APP_ENV=development`. Đơn thành công ghi `payment.succeeded` vào PostgreSQL trong cùng transaction. Worker phát sự kiện lên RabbitMQ. Membership consumer kích hoạt hoặc nối hạn gói, rồi ACK sau khi commit. Mở **Gói của tôi** để xem thời gian hiệu lực và các lần gia hạn. Mở **Lịch sử tập** để xem lớp đã đặt và lượt vào phòng.

Để nghiệm thu VNPay Sandbox, thiết lập `PAYMENT_PROVIDER=VNPAY`, `VNPAY_TMN_CODE`, `VNPAY_HASH_SECRET`, `VNPAY_RETURN_URL` và `APP_WEB_BASE_URL` trong `.env`. Dùng địa chỉ frontend mà trình duyệt truy cập được. Nếu cần tunnel HTTPS, trỏ đến cổng callback cục bộ `8081`, nơi Caddy chỉ nhận `GET` cho Return và IPN. Đăng ký `/api/payments/vnpay/ipn` với merchant Sandbox. Khởi động lại Payment và worker bằng `docker compose up -d payment payment-outbox-worker`. [Tài liệu VNPay PAY 2.1.0](https://sandbox.vnpayment.vn/apis/docs/thanh-toan-pay/pay.html)

Giao dịch chưa rõ kết quả vẫn ở `PENDING`. Dùng hướng dẫn vận hành để tra cứu bằng chứng đã xác minh và quyết định đối soát. [Đối soát Payment](services/payment/README.md)

## Ảnh đại diện với Firebase

Giao diện **Hồ sơ** hỗ trợ ảnh JPEG, PNG và WebP tối đa 5 MiB. Membership kiểm tra nội dung ảnh và giữ object ở chế độ riêng tư. Để kết nối bucket của nhóm, thêm `FIREBASE_STORAGE_BUCKET` và `FIREBASE_CREDENTIALS_SOURCE` vào `.env`. Giá trị thứ hai là đường dẫn file JSON service account trên máy, bên ngoài Git. Chạy Compose kèm cấu hình mount khóa riêng vào Membership.

```powershell
docker compose -f compose.yaml -f compose.firebase.yaml up -d --wait
```

Giữ `compose.firebase.yaml` trong các lệnh Compose cho bản cấu hình Firebase. Khi thiếu cấu hình bucket, tính năng ảnh có thể báo kho ảnh chưa sẵn sàng, còn các luồng tập và thanh toán vẫn chạy. [Firebase Admin Storage](https://firebase.google.com/docs/storage/admin/start)

## Nghiệm thu cục bộ

`scripts/demo.py smoke` thử từ đăng nhập và thanh toán tới kích hoạt, đặt lớp, check-in và gia hạn. `scripts/verify_recovery.py` chỉ chạy với dự án kiểm thử `gymflow-mvp-verify` và lần lượt dừng từng thành phần để xác minh phục hồi. Sau khi đã build image, chạy trong một cửa sổ PowerShell riêng:

```powershell
$env:GATEWAY_PORT = '18080'
$env:CALLBACK_PORT = '18081'
$env:APP_WEB_BASE_URL = 'http://127.0.0.1:18080'
$env:APP_ENV = 'test'
$env:PAYMENT_PROVIDER = 'MOCK'
docker compose -p gymflow-mvp-verify up -d --no-build --wait
docker compose -p gymflow-mvp-verify exec -T membership python -m app.seed
python scripts/demo.py smoke
python scripts/verify_recovery.py
docker compose -p gymflow-mvp-verify down
```

Các test riêng nằm trong thư mục `tests` của mỗi service. Booking hỗ trợ `BOOKING_TEST_DATABASE_URL` để chạy các ca PostgreSQL. Xem [biên bản 23–28/11](docs/05-trien-khai-23-28-thang-11.md), [biên bản 29/11–02/12](docs/06-trien-khai-29-11-den-02-12.md) và [hợp đồng API](docs/03-hop-dong-api-su-kien.md).

### Hồi quy bản phát hành thử

Trong bản giải nén hoặc checkout riêng, chạy `pwsh -File scripts/verify_release.ps1` với Docker Desktop đang hoạt động. Script dùng project `gymflow-rc-verify` và cổng 18080–18081. Script áp dụng migration, seed hai lượt, chạy smoke, ca gián đoạn dịch vụ và bộ kiểm thử của ba service. Dùng `-KeepStack` nếu cần giữ bản thử để kiểm tra giao diện.
