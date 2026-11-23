# GymFlow — Triển khai và nghiệm thu 29/11–02/12/2026

| Mốc | Kết quả bàn giao |
| --- | --- |
| **29/11** | Một hội viên mới có thể mua gói bằng Mock. Payment phát `payment.succeeded` qua RabbitMQ, Membership kích hoạt gói, Booking cho phép đặt lớp và Staff check-in. Màn hình kết quả phân biệt đã thanh toán với đã kích hoạt. **Gói của tôi** và **Lịch sử tập** hiển thị dữ liệu của hội viên. |
| **30/11** | Membership ghi nhận event và kích hoạt trong một transaction, ACK sau commit. Gia hạn nối vào hạn hiện tại. Cùng event hoặc cùng giao dịch được xử lý lặp mà không cộng thêm ngày. Payment giữ `event_id` khi gửi lại và chỉ đánh dấu đã phát sau publisher confirm. |
| **01/12** | Hồ sơ hỗ trợ ảnh riêng tư JPEG/PNG/WebP tối đa 5 MiB. Adapter Firebase có cấu hình Compose riêng và bộ lưu trữ giả để kiểm thử. Tổng quan Admin lấy số hội viên, lớp sắp tới, chỗ đã đặt và check-in hôm nay từ các API. |
| **02/12** | Có kịch bản chạy lại khi RabbitMQ, consumer hoặc Membership API bị dừng. Callback VNPay chưa rõ kết quả giữ `PENDING` và bằng chứng để đối soát. Các ca callback đồng thời, tranh chỗ cuối, check-in trùng và sự kiện sai dữ liệu đã được đưa vào bộ nghiệm thu. |

## Nghiệm thu trên stack riêng

`gymflow-mvp-verify` dùng PostgreSQL và RabbitMQ thật với volume riêng. [Lệnh chạy lại](../README.md#nghiệm-thu-cục-bộ)

Đạt 46 ca tự động, gồm 26 ca Membership (10 ca avatar), 13 ca Payment và 7 ca Booking. Build TypeScript/Vite thành công. `alembic check` trên ba database của bản demo chính không phát hiện sai lệch schema.

| Ca thực thi | Kết quả quan sát |
| --- | --- |
| Smoke test qua Caddy | 8 nhóm kiểm tra đạt. Có đăng ký, RBAC, giữ giá khi thử lại, Mock timeout, Mock thành công, kích hoạt, đặt/hủy lớp, check-in, gia hạn nối tiếp và thống kê Admin. |
| Hai callback VNPay đồng thời | 2/2 ca PostgreSQL đạt. Cùng IPN xác nhận một lần. Hai đơn dùng cùng mã giao dịch nhà cung cấp chỉ có một đơn thành công. Callback do bộ kiểm thử ký bằng khóa thử. |
| Booking và Attendance | 7/7 ca đạt, gồm 4 ca PostgreSQL. Hai người tranh chỗ cuối chỉ có một lượt đặt thành công. Check-in trùng bị chặn theo ngày Việt Nam. |
| Consumer dừng rồi hoạt động lại | Event `4c9068d3-770d-49c6-b1ce-7206698c5d6a` đã nằm trong queue, số bản ghi xử lý bằng 0. Sau khi consumer chạy lại, gói kích hoạt và số bản ghi xử lý bằng 1. |
| RabbitMQ dừng rồi hoạt động lại | Event `aff9c487-f160-478e-87af-092c4d4849c6` nằm trong Outbox với `published=false`. Khi broker phục hồi, giữ nguyên ID, ghi `published=true`, xử lý một lần và gia hạn nối đúng mốc hết hạn trước đó. |
| Phát lại và DLQ | Phát lại event đã xử lý giữ nguyên hạn gói và số bản ghi xử lý bằng 1. Sự kiện có giá lệch snapshot đi vào DLQ. |
| Membership API ngừng hoạt động | Đặt lớp và check-in cùng trả `503 MEMBERSHIP_UNAVAILABLE`. PostgreSQL ghi 0 bản ghi cho các thao tác đó. Sau khi Membership API chạy lại, cả hai thao tác trả `201`. |
| Avatar | 10 ca kiểm tra quyền, nội dung ảnh, kích thước, thay/xóa và lỗi lưu trữ. Các ca dùng bộ lưu trữ giả hoặc Firebase SDK đã mô phỏng. |
| Trình duyệt | Đã đăng ký hội viên, mua gói bằng Mock, thấy thanh toán thành công và gói còn hiệu lực. Lớp Yoga phục hồi xuất hiện trong lịch sử sau khi đặt chỗ. |

## Tích hợp bên ngoài

VNPay Sandbox thực tế chưa được nghiệm thu. Workspace thiếu merchant, hash secret và cấu hình HTTPS Return/IPN. Dữ liệu callback từ bộ kiểm thử xác nhận hành vi backend. Tra cứu giao dịch chưa rõ theo hướng dẫn Payment. [VNPay Sandbox](https://sandbox.vnpayment.vn/devreg) · [Hướng dẫn đối soát](../services/payment/README.md)

Firebase Cloud chưa được nghiệm thu. Workspace chưa cấu hình bucket hay khóa service account. Bộ kiểm thử xác nhận dữ liệu ảnh và phân quyền trong môi trường cục bộ. [Cấu hình Firebase](../README.md#ảnh-đại-diện-với-firebase) · [Firebase Admin Storage](https://firebase.google.com/docs/storage/admin/start)
