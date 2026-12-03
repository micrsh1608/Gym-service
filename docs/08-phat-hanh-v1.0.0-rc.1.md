# GymFlow — Hồ sơ nghiệm thu bản v1.0.0-rc.1

Bản phát hành thử dành cho phần bảo vệ mốc 03–05/12. Demo mặc định dùng Mock ở cấu hình cục bộ. Tag được lưu trong Git của workspace.

| Mục | Giá trị |
| --- | --- |
| Tag | `v1.0.0-rc.1` |
| Commit mã nguồn | `9731a777ac1bf690e6ce61021f307140ecd1880a` |
| Git tree đã kiểm thử | `458fd844ddf189d5c2a9be137411f2f04049a69b` |
| SHA-256 của ZIP | `3f3359f771d7f02b64aae06819f6435c93e0ef087e100a92f98a553235e78ac5` |
| Bản dựng demo | [GymFlow cục bộ](http://localhost:8080) |
| Mã nguồn | [GymFlow-v1.0.0-rc.1-source.zip](../deliverables/GymFlow-v1.0.0-rc.1-source.zip) |
| Hồ sơ đi kèm | [Báo cáo Word RC1](../deliverables/GymFlow-Bao-Cao.docx) · [Log chọn lọc](../deliverables/GymFlow-Ket-Qua-RC1.txt) |

Bản slide và kịch bản dùng cho RC1 có trong commit `4ce196d`. Hồ sơ bảo vệ hiện tại dùng [kịch bản và kết quả nghiệm thu v1.0.0](../deliverables/GymFlow-Kich-Ban-Demo.md).

## Kết quả hồi quy

Mã nguồn được giải nén từ đúng Git tree của bản phát hành. Stack nghiệm thu có khóa JWT, PostgreSQL và RabbitMQ riêng. `alembic check` đạt với cả ba database. Seed chạy hai lượt. Build TypeScript/Vite và `caddy validate` thành công.

| Nhóm | Kết quả |
| --- | --- |
| Membership | **27 đạt**, gồm JWT, truy cập tài nguyên, snapshot, kích hoạt, gia hạn, retry và avatar với bộ lưu trữ thử. |
| Payment | **15 đạt**, gồm 13 ca thông thường và 2 ca đồng thời trên PostgreSQL. Có callback ký bằng khóa thử và kiểm tra giới hạn trạng thái đối soát. |
| Booking | **7 đạt**, gồm 4 ca PostgreSQL. Hai yêu cầu tranh chỗ cuối chỉ có một yêu cầu thành công. |
| Smoke qua Caddy | **8 nhóm đạt**, gồm phân quyền, giá snapshot, idempotency, Mock, kích hoạt, lịch sử, check-in và dashboard. |
| Phục hồi | **4 nhóm đạt**. Consumer phục hồi, broker phục hồi, phát lại và DLQ, Membership API phục hồi. |
| Trình duyệt | **3 vai trò đạt**. Admin xem tổng quan và tạo gói. Member bị chặn trang Admin, thấy đơn chờ khi Mock timeout, mở lại đơn rồi kích hoạt và đặt lớp. Staff check-in thành công, lượt trùng bị chặn. Khi Membership dừng, trang gói hiển thị lỗi và lấy lại dữ liệu khi tải lại sau phục hồi. |

## Đối chiếu ma trận nghiệm thu

| Ca | Trạng thái và bằng chứng |
| --- | --- |
| T01–T04 | **Pass**. Hồi quy xác thực, JWT hết hạn, role, quyền chủ tài nguyên, seed, validation và tạo đơn lặp. |
| T05–T06 | **Pass**. Mock thành công kích hoạt gói. Mock thất bại hoặc timeout chưa cấp quyền tập. |
| T07–T09 | **Pass với fixture cục bộ**. IPN sai chữ ký hoặc dữ liệu bị từ chối. Return đến trước IPN giữ `PENDING`. Trạng thái chờ của giao diện được kiểm tra bằng Mock timeout. |
| T10 | **Pass**. IPN đồng thời trả xác nhận một lần. Event lặp giữ nguyên hạn gói. |
| T11–T14 | **Pass**. Các ca chưa có gói hoặc hết hạn bị chặn, tranh chỗ chỉ một người thành công, check-in trùng không ghi thêm, Membership mất kết nối trả `503` và không ghi dữ liệu. |
| T15 | **Pass**. Sự kiện được giữ trong Outbox khi RabbitMQ dừng. Consumer xử lý đúng một lần khi phục hồi. |
| T16–T17 | **Pass với lưu trữ thử**. Avatar sai loại hoặc kích thước bị từ chối. Đọc và ghi theo quyền đã kiểm tra. |
| T18–T19 | **Pass**. Dựng từ snapshot sạch và chạy migration, seed hai lượt. Gia hạn nối tiếp thời gian hiện tại. |
| T20 | **Blocked trên Sandbox**. Workspace chưa có merchant, hash secret và URL HTTPS Return/IPN của nhóm. Luồng demo phát hành dùng T05 ở chế độ Mock. |
| T21–T22 | **Pass**. UI ba vai trò, trạng thái thanh toán chờ, phản hồi khi dịch vụ gián đoạn, hủy đúng chủ và đặt lại chỗ đã giải phóng. |

## Phạm vi bàn giao

- Firebase Cloud cần thông tin bucket và khóa service account của nhóm để nghiệm thu trực tiếp. Bộ lưu trữ thử đã xác nhận kiểm tra ảnh và phân quyền. [Cấu hình Firebase](../README.md#ảnh-đại-diện-với-firebase)
- Giao dịch VNPay chưa rõ giữ `PENDING` và bằng chứng callback. Tài liệu đối soát mô tả cách xem dữ liệu và xác minh với merchant. [Bảo mật và đối soát](07-bao-mat-va-thanh-toan.md)
- Thông tin trường, giảng viên và thành viên trên bìa báo cáo và slide là trường có thể điền. Storyboard dành cho buổi quay và diễn tập 06/12.

Chạy lại bằng `pwsh -File scripts/verify_release.ps1` trong bản giải nén. Xem [hướng dẫn dựng và tài khoản demo](../README.md) và [ma trận nghiệm thu ban đầu](04-kiem-thu-va-bao-ve.md).
