# GymFlow — Triển khai và nghiệm thu 23–28/11/2026

Phạm vi theo [kế hoạch 14 ngày](01-ke-hoach-14-ngay.md). TV1, TV2 và TV3 là mã vai trò trong backlog. Quỹ giờ theo người do nhóm xác nhận.

| Ngày | Kết quả bàn giao |
| --- | --- |
| **23/11** | Thiết kế, ba ERD, API/event v1 và backlog đã có trong thư mục `docs`. Đã đọc mã FileSpace và đối chiếu nguồn VNPay. Biên bản tích hợp bên dưới ghi điều kiện cần cho merchant. |
| **24/11** | Workspace được khởi tạo Git với nhánh `main`. Docker Compose chạy Caddy, React, ba FastAPI service, PostgreSQL và RabbitMQ. Mỗi service có `/health` và `/ready`. Caddy chặn đường dẫn dành cho service nội bộ. |
| **25/11** | Alembic áp dụng ba migration trên PostgreSQL mới. JWT RS256 dùng khóa riêng tại Membership và khóa công khai ở service nhận. Có seed tài khoản, dữ liệu gói và lớp. Chế độ demo mặc định là Mock. |
| **26/11** | Đăng ký, đăng nhập, hồ sơ, phân quyền và tra cứu hội viên. Payment tạo đơn theo snapshot qua REST nội bộ với idempotency. Staff và Admin quản lý lịch lớp. |
| **27/11** | Admin quản lý gói. Member mua gói, mở checkout, đặt lớp và hủy chỗ. Adapter VNPay tạo URL ký HMAC-SHA512. Giao diện Mock có kết quả thành công, thất bại và timeout. |
| **28/11** | Booking và Attendance gọi eligibility. Đặt chỗ cuối dùng khóa PostgreSQL. Staff check-in tối đa một lượt/ngày theo giờ Việt Nam. Return chỉ đọc, IPN kiểm tra chữ ký và số tiền. Payment ghi Outbox trong transaction và worker phát event vào RabbitMQ. |

## Audit FileSpace và VNPay

- FileSpace dùng Firebase Admin với ADC hoặc file chứng thực phía server, cấu hình bucket theo môi trường và phân biệt Emulator/Cloud. GymFlow có thể áp dụng cách khởi tạo Admin SDK tại Membership với cấu hình bucket và kiểm tra quyền riêng. [Firebase Admin Client của FileSpace](https://github.com/micrsh1608/Firebase_Storage/blob/feature/firebase-setup/app/firebase_admin_client.py)
- `file_service.py` xử lý object riêng tư cùng hạn mức và metadata SQLite. `routes/files.py` tách xác thực, kiểm tra kích thước và gọi Storage từ backend. Phần avatar GymFlow dùng UUID hội viên, metadata PostgreSQL và giới hạn 5 MiB theo thiết kế. Kiểm tra bucket và IAM bằng tài khoản nhóm là đầu việc mốc avatar. [FileService của FileSpace](https://github.com/micrsh1608/Firebase_Storage/blob/feature/firebase-setup/app/file_service.py) · [File routes của FileSpace](https://github.com/micrsh1608/Firebase_Storage/blob/feature/firebase-setup/app/routes/files.py)
- Nguồn tham khảo VNPay gồm FastAPI và IPN từ FogzxJE, thư viện chữ ký và QueryDR từ Rubberduck209, và cách cấu hình callback của BaoTraan1209. Adapter được viết theo VNPay PAY 2.1.0. Chế độ Mock chạy cục bộ và callback VNPay được kiểm tra bằng dữ liệu có chữ ký kiểm thử. Nghiệm thu giao dịch Sandbox qua nhà cung cấp phụ thuộc vào merchant test, hash secret và cấu hình IPN HTTPS. [VNPay PAY](https://sandbox.vnpayment.vn/apis/docs/thanh-toan-pay/pay.html) · [Đăng ký Sandbox](https://sandbox.vnpayment.vn/devreg) · [FogzxJE](https://github.com/FogzxJE/vnpay-sandbox-python) · [Rubberduck209](https://github.com/Rubberduck209/VNPAY-SANDBOX) · [BaoTraan1209](https://github.com/BaoTraan1209/vnpay)

## Kết quả đã kiểm tra

| Kiểm thử | Kết quả |
| --- | --- |
| React/TypeScript/Vite | Build production thành công trên Windows và trong Docker. |
| Membership | 5/5, gồm JWT, vai trò, seed, retry tạo order, snapshot và eligibility. |
| Payment | 7/7, gồm ký URL, Return trước IPN, callback sai merchant/chữ ký/số tiền, IPN lặp, Mock và xác nhận publish của worker. |
| Booking | 7/7 trên container, gồm 4 ca dùng PostgreSQL thật. Đã kiểm tra tranh chỗ cuối và check-in tại ranh giới nửa đêm Việt Nam. |
| Smoke test qua Caddy | 5 nhóm kiểm tra đạt trên stack có volume riêng. Có đăng ký, đăng nhập, RBAC, quyền chủ đơn, Mock, đặt/hủy chỗ và check-in. |
| Trình duyệt | Đã đăng ký hội viên thử, tải giá gói từ API và xem đơn Mock chuyển sang “Đã thanh toán”. |
| RabbitMQ | Hàng đợi `membership.payment-succeeded` nhận hai sự kiện thử từ luồng trình duyệt và smoke test. Hàng đợi dead-letter còn 0. |

Hướng dẫn chạy và tài khoản mẫu có trong [README](../README.md). Đăng ký merchant Sandbox và tạo PR/issue trên GitHub cần tài khoản hoặc repository đích của nhóm. Việc kích hoạt gói từ RabbitMQ thuộc mốc 29/11.

## Ảnh giao diện

Ảnh đăng nhập được tạo bằng ImageGen tích hợp và lưu tại [`frontend/public/gym-interior.webp`](../frontend/public/gym-interior.webp).

> Photorealistic editorial photograph for the right-hand panel of a premium Vietnamese gym membership web app, portrait crop 4:5. A modern athletic training gym with midnight navy walls, rows of racks and barbells in receding perspective, small touches of warm amber ceiling lighting, an adult Southeast Asian athlete seen from the rear in the middle distance preparing a barbell in a rack. Wide-angle architectural photography, subtle grain, dramatic but realistic, environment is the main subject. Rich low-key contrast and visible midtones with generous dark floor area in the lower quarter for web text overlay. No text, no lettering, no logos, no watermark, no interface.
