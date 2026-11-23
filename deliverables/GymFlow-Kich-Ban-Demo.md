# GymFlow — Kịch bản bảo vệ và storyboard video

Bản đối chiếu `v1.0.0-rc.1`. Demo chạy ở chế độ thanh toán Mock cục bộ. Cách dựng và tài khoản mẫu nằm trong [README](../README.md). Giữ hai tài khoản hội viên còn hiệu lực để thử tranh chỗ và một tài khoản chưa mua để trình bày kích hoạt gói.

## Buổi bảo vệ 12 phút

| Thời gian | Người | Nội dung trên màn hình | Điểm cần nói rõ |
| --- | --- | --- | --- |
| 0–2 phút | TV1 | Slide bài toán và kiến trúc | Ba service sở hữu database riêng. Caddy chỉ định tuyến API công khai. Booking xác minh quyền tập qua Membership REST. |
| 2–4 phút | TV1 | Đăng nhập hội viên và chọn gói | Giá lấy từ snapshot phía server. Đơn có hai trạng thái quan sát được, thanh toán và hiệu lực gói. |
| 4–7 phút | TV2 | Checkout Mock, trang kết quả và RabbitMQ | Payment ghi đơn và Outbox cùng transaction. Worker phát event có ID cố định. Consumer ghi nhận rồi ACK sau commit. |
| 7–9 phút | TV3 | Hai hội viên tranh một chỗ và Staff check-in | PostgreSQL khóa bản ghi lớp. Một lượt đặt thành công. Check-in trùng theo ngày Việt Nam bị từ chối. |
| 9–11 phút | TV2 và TV1 | Biên bản phục hồi có kết quả trước/sau | Broker dừng thì event nằm trong Outbox. Sau phục hồi, event đã phát và xử lý một lần. Khi Membership gián đoạn, Booking trả 503. |
| 11–12 phút | TV3 | Tổng quan Admin và trang kết luận | Chốt chức năng đã kiểm chứng. Giao dịch VNPay và Firebase Cloud là hai phần còn chờ môi trường tích hợp. |

## Storyboard video dự phòng

| Cảnh | Thời lượng | Hình ảnh dự định quay | Lời dẫn |
| --- | --- | --- | --- |
| 1 | 15 giây | Trang đăng nhập và tiêu đề GymFlow | “Đây là GymFlow, ứng dụng quản lý hội viên và lịch tập với ba microservice.” |
| 2 | 60 giây | Member chọn gói, thanh toán Mock, thấy gói còn hiệu lực | “Payment ghi sự kiện và Membership kích hoạt gói sau khi xử lý qua RabbitMQ.” |
| 3 | 50 giây | Đặt lớp và xem lịch sử. Staff thực hiện check-in rồi thử lại. | “Hội viên đủ điều kiện mới được đặt lớp. Mỗi ngày chỉ có một check-in hợp lệ.” |
| 4 | 40 giây | Hai hội viên tranh một chỗ hoặc kết quả test song song | “Khóa PostgreSQL bảo vệ sức chứa. Một yêu cầu thành công, yêu cầu còn lại trả 409.” |
| 5 | 45 giây | Bằng chứng Outbox và Membership trước/sau phục hồi | “Event giữ nguyên ID qua lần gửi lại. Hạn gói và số bản ghi xử lý chứng minh việc xử lý lặp được kiểm soát.” |
| 6 | 20 giây | Trang tổng quan Admin và slide phạm vi nghiệm thu | “Bản demo dùng Mock. Môi trường VNPay Sandbox và Firebase Cloud cần cấu hình của nhóm.” |

Thời lượng mục tiêu khoảng 4 phút. Quay bản cùng tag với báo cáo. Dùng tài khoản mẫu, ẩn dòng `DEMO_PASSWORD`, Bearer token, JSON service account và khóa ký khỏi vùng quay. Quay và diễn tập thực tế theo mốc 06/12.
