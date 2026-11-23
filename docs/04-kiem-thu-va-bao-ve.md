# GymFlow — Kiểm thử, phát hành và bảo vệ

Đây là kế hoạch nghiệm thu của nhóm. Kết quả thực thi ban đầu để trống, sau đó ghi theo commit, môi trường và bằng chứng cụ thể. [Tiến độ và phân công](01-ke-hoach-14-ngay.md) · [Hợp đồng API và sự kiện](03-hop-dong-api-su-kien.md)

## Dữ liệu kiểm thử và cách ghi kết quả

- Seed Admin, Staff, hai Member mới để chạy giao dịch demo, hai Member đã có gói để tranh một chỗ cuối và một Member hết hạn. Seed một lớp còn một chỗ, một lớp bình thường, một lớp đã kết thúc, một gói 30 ngày và một gói 90 ngày. Lấy mốc giờ từ UTC và hiển thị lịch theo `Asia/Ho_Chi_Minh`. Mỗi lần chạy thử trên bản sạch, seed phải cho dữ liệu tương đương và chạy lại an toàn.
- Dùng pytest/HTTPX cho backend. Test ràng buộc, khóa và cạnh tranh chạy trên PostgreSQL với transaction và connection tách riêng. Test mất broker hoặc consumer dùng RabbitMQ thật trong Compose. Dùng ít nhất một luồng trình duyệt qua Caddy để kiểm tra form, điều hướng, trạng thái chờ và quyền theo vai trò.
- Mỗi lần thực thi lưu commit/tag, thời điểm UTC+7, chế độ `MOCK` hoặc `VNPAY`, mã ca, Pass/Fail/Blocked, người chạy và đường dẫn bằng chứng. Chụp log có `correlation_id`, ID nghiệp vụ đã rút gọn hoặc dữ liệu tổng hợp trước/sau. Che credentials, token, email cá nhân và tham số nhạy cảm trước khi lưu bằng chứng.

## Ma trận nghiệm thu

| ID | Mức · Chủ trì | Tình huống thực thi | Bằng chứng cần ghi |
| --- | --- | --- | --- |
| T01 | P0 · TV1 | Đăng ký, đăng nhập, truy cập bằng JWT hợp lệ, thử JWT hết hạn. | 201/200 theo luồng thành công, mật khẩu chỉ lưu hash, token hết hạn trả 401. |
| T02 | P0 · TV1 | Member gọi API quản lý gói hoặc tài nguyên riêng của người khác. User JWT gọi endpoint nội bộ. | HTTP 403 khi thiếu quyền theo vai trò, 404 khi tra cứu tài nguyên thuộc người khác, 401 khi service token thiếu/sai. Gateway trả 404 cho `/internal/*`. |
| T03 | P0 · TV1 | Tạo gói giá âm, sửa thời hạn sai và đăng ký email trùng. | Validation hoặc constraint chặn ghi DB, lỗi API đúng hợp đồng. |
| T04 | P0 · TV1/TV2 | Lặp cùng `Idempotency-Key`, gồm timeout sau khi Payment đã tạo order. Gửi cùng khóa với gói khác. | 1 subscription, 1 order cho cùng request. Payload khác bị từ chối 409. |
| T05 | P0 · TV2 | Mua mới, thanh toán Mock thành công, poll subscription. | `PAID`, outbox có một event, consumer nhận và gói có hiệu lực. |
| T06 | P0 · TV2 | Mock thất bại và Mock timeout. | Thất bại giữ gói chưa hiệu lực. Timeout giữ giao dịch chờ xác minh. |
| T07 | P0 · TV2 | VNPay fixture sai chữ ký, sai merchant, thiếu hoặc trùng trường callback. | Từ chối theo IPN contract. Không có UPDATE thanh toán hoặc Outbox. |
| T08 | P0 · TV2 | VNPay fixture hợp lệ về chữ ký nhưng sai số tiền hoặc `vnp_TxnRef` không có trong DB. | JSON `RspCode` tương ứng. Đơn hiện hữu giữ nguyên trạng thái. |
| T09 | P0 · TV2/TV3 | Return hợp lệ đến trước IPN, mở lại kết quả sau IPN. | UI hiện đang xác nhận rồi lấy trạng thái xác thực từ backend. |
| T10 | P0 · TV2 | Gửi lại IPN hợp lệ theo thứ tự và đồng thời, phát lại cùng event ID. | Một lần chuyển `PAID`, một outbox event, một hiệu ứng kích hoạt. |
| T11 | P0 · TV3 | Member hết hạn hoặc chờ thanh toán đặt lớp/check-in. | API từ chối, số booking và attendance giữ nguyên. |
| T12 | P0 · TV3 | Hai Member có gói hợp lệ dùng hai kết nối tranh chỗ cuối. | Một thành công, một 409. Query DB thấy đúng một booking mới. |
| T13 | P0 · TV3 | Staff check-in hai lần cùng ngày Việt Nam. Đối chiếu thời điểm hai phía nửa đêm bằng đồng hồ fixture. | Unique theo Member/ngày. Cùng ngày chỉ một lượt, ngày mới tính riêng. |
| T14 | P0 · TV1/TV3 | Dừng Membership, gọi Booking hoặc check-in hợp lệ hình thức. | 503, dữ liệu Booking/Attendance giữ nguyên. Khởi động lại rồi thử lại. |
| T15 | P1 · TV1/TV2 | Dừng lần lượt RabbitMQ và consumer trong vòng đời thanh toán. | Khi broker dừng, Outbox giữ sự kiện. Khi consumer dừng, hàng đợi bền nhận event. Sau phục hồi gói chỉ kích hoạt một lần. |
| T16 | P1 · TV1 | Upload file không phải ảnh, MIME khai sai hoặc quá 5 MiB. | 413/415 theo hợp đồng, object key cũ giữ nguyên. |
| T17 | P1 · TV1 | Member cố ghi avatar của người khác, sau đó cập nhật avatar của chính mình. | Sai quyền bị chặn, đọc ảnh đúng quyền trả dữ liệu. Nếu có bucket, lưu bằng chứng Cloud. |
| T18 | P0 · TV1/TV3 | Dựng từ checkout và volume mới, chạy migrations, seed hai lần, smoke test. | Health checks đạt, seed ổn định, gọi được luồng chính qua Gateway. |
| T19 | P0 · TV1 | Gia hạn trong lúc gói còn hiệu lực. Phát lại event gia hạn. | Ngày hết hạn cộng đúng thời hạn snapshot, các khoảng hiệu lực nối tiếp, lịch sử mua giữ đủ. |
| T20 | P0 · TV2 | Thành công thật qua VNPay Sandbox với merchant test và IPN HTTPS. | Nếu chọn demo Sandbox, phải có giao dịch, IPN từ nhà cung cấp, bản ghi `PAID` và gói có hiệu lực. Nếu điều kiện chưa đủ, ghi Blocked và dùng T05 cho demo Mock. |
| T21 | P0 · TV3 | Chạy UI theo ba vai trò, thử truy cập route trái quyền và kiểm tra trạng thái tải/rỗng/lỗi. | Member chỉ thấy giao dịch của mình. Staff check-in. Admin quản lý gói/lớp. UI và API nhất quán. |
| T22 | P0 · TV3 | Hủy booking đúng chủ trước giờ lớp, đặt lại chỗ đã giải phóng. Thử hủy của người khác. | Sức chứa được giải phóng và tái sử dụng. Request sai quyền bị từ chối. |

**Vòng kiểm thử 02/12.** Chạy T10, T12, T14, T15 trước trên môi trường riêng. Đầu tiên lưu trạng thái các bảng và queue. Tạo order chờ, dừng broker rồi xác nhận bằng Mock nội bộ. Kiểm tra đơn đã `PAID`, Outbox còn pending và gói vẫn chờ. Khởi động broker và xác nhận publisher gửi thành công. Trong lần chạy riêng, dừng Membership consumer, để RabbitMQ nhận event, khởi động lại rồi kiểm tra activation và dedup. Dùng cùng event ID khi thử phát lại. [Publisher confirms và consumer acknowledgements](https://www.rabbitmq.com/docs/confirms)

## Phát hành và triển khai demo

1. **04/12 — Release candidate.** Chốt tag hoặc commit sau regression. Lưu cấu hình mẫu, log CI, bản migration, danh sách lỗi còn mở và chế độ thanh toán mặc định. Mọi ca P0 áp dụng phải đạt. Trong chế độ Mock, T20 giữ trạng thái Blocked nếu còn thiếu điều kiện Sandbox và phải được ghi rõ trong báo cáo.
2. **05/12 — Hồ sơ.** Đồng bộ README và lệnh cài đặt với repo. Hồ sơ gồm SRS/Use Case, ERD, sơ đồ triển khai và sequence, API/event contract, thiết kế bảo mật, bảng kiểm thử, kết quả đối chiếu Cloud và hướng dẫn demo. Đính kèm source hoặc link repo theo yêu cầu nộp và ghi tag trong báo cáo.
3. **06/12 — Dựng sạch.** Từ checkout mới, tạo `.env` từ mẫu, tạo secrets cục bộ và chạy Compose. README phải cung cấp đúng tên container, lệnh migrate/seed và các cổng đã dùng. Với Docker Compose, cấu hình `healthcheck` và dùng `service_healthy` cho dependency cần sẵn sàng. Dùng một project name riêng để tạo volume mới cho lần kiểm tra mà không ảnh hưởng dữ liệu demo. [Thứ tự khởi động trong Compose](https://docs.docker.com/compose/how-tos/startup-order/)
4. **06/12 — Diễn tập và quay.** Hai máy hoặc hai hồ sơ trình duyệt đăng nhập bằng tài khoản mẫu, một người khác chạy theo README. Quay một lượt với phiên bản đã nghiệm thu. Lưu video MP4 cục bộ, mở lại kiểm tra âm thanh và độ rõ. Nếu mất Internet, chuyển sang profile Mock cục bộ và dùng video có cùng phiên bản.
5. **07/12 — Nộp.** Nộp bản đã diễn tập và giữ một bản dự phòng có source, báo cáo, slide, script demo và video. Nếu phải sửa blocker sau code freeze, chạy lại các test bị ảnh hưởng và ghi tag mới trước khi dùng.

## Kịch bản trình bày 12 phút

| Phút | Người | Trình bày và bằng chứng mở sẵn |
| --- | --- | --- |
| 0–2 | TV1 | Bài toán, ba vai trò, sơ đồ dịch vụ và quyền sở hữu từng DB. Giải thích vì sao eligibility dùng REST còn kích hoạt dùng RabbitMQ. |
| 2–4 | TV1 | Đăng nhập Member, chọn gói, xem trạng thái chờ. Cho thấy Member bị chặn ở thao tác quản trị. Minh họa avatar nếu đã nghiệm thu. |
| 4–7 | TV2 | Checkout theo chế độ đã chọn. Cho thấy Return đọc trạng thái và kết quả IPN được ghi cùng Outbox. Mở log xác nhận qua `correlation_id` và order ID. |
| 7–9 | TV3 | Hai Member tranh chỗ cuối, chỉ một thắng. Cho Staff check-in hội viên và chạy lại cùng ngày để thấy quy tắc chống trùng. |
| 9–11 | TV2 + TV1 | Dùng log hoặc video ngắn của ca phục hồi đã chạy. Chỉ vị trí event được giữ và bằng chứng gói kích hoạt một lần. |
| 11–12 | TV3 | Tóm tắt điều đã kiểm chứng, giới hạn tích hợp bên ngoài và đánh đổi vận hành. |

Nếu Sandbox đã có bằng chứng nhưng callback bên ngoài chậm trong buổi bảo vệ, chiếu bằng chứng Sandbox đã ghi và tiếp tục thao tác trên profile Mock có nhãn rõ ràng. Tuyến demo chính phụ thuộc vào commit đã nghiệm thu, không phụ thuộc vào việc nhận credentials vào phút cuối.

## Dàn ý báo cáo và slide

| Phần | Nội dung cần có | Chủ trì |
| --- | --- | --- |
| Đặt vấn đề và yêu cầu | Một phòng tập, tác nhân, quy tắc mua/gia hạn, đặt lớp, check-in. Nêu rõ phạm vi P0. | TV1 + TV3 |
| Kiến trúc và mô hình dữ liệu | Context, ranh giới ba service, Caddy, ba ERD, REST, RabbitMQ, sơ đồ triển khai, chế độ external integrations. | TV1 |
| Luồng phân tán và bảo mật | Sequence mua gói và booking, snapshot, xác minh IPN, Outbox, trạng thái chờ, idempotency, RS256/RBAC và nội bộ. | TV1 + TV2 |
| Kiểm thử và vận hành | Ma trận kết quả, cách dựng sạch, ảnh/log ca lỗi, concurrency và khôi phục. Ghi phiên bản commit. | Cả nhóm |
| Kết luận | Phạm vi đã chạy, các tích hợp được xác minh, các giới hạn và công việc có thể mở rộng. | TV3 |

Gợi ý 8 slide gồm bài toán, Use Case, kiến trúc và dữ liệu, luồng thanh toán, Booking và cạnh tranh, kết quả test chịu lỗi, demo, giới hạn và kết luận. Mỗi hình chỉ cần sơ đồ hoặc bằng chứng đủ đọc trên màn chiếu. Ba người luyện trả lời về giao dịch cục bộ, phát lại sự kiện, eventual consistency và từ chối cấp quyền khi Membership không phản hồi.

## Checklist trước khi nộp

- [ ] Có một tag/commit dùng chung cho source, báo cáo, slide và video.
- [ ] Compose dựng được trên máy bảo vệ. Ba service có health check, ba database chạy migrations và seed lại an toàn.
- [ ] Member đăng ký, mua và gia hạn. Staff check-in hợp lệ. Admin quản lý hội viên và gói tập.
- [ ] API của ba vai trò, quyền sở hữu tài nguyên, JWT và xác thực nội bộ đã qua kiểm thử.
- [ ] Thanh toán đúng giá snapshot. Return/IPN phân tách và đơn chỉ đổi trạng thái khi đủ điều kiện xác nhận. Chế độ demo được gắn nhãn.
- [ ] REST eligibility và `payment.succeeded` chạy xuyên ba service.
- [ ] Có kết quả và log cho IPN/event lặp, tranh chỗ cuối, check-in trùng và khôi phục khi một thành phần gián đoạn.
- [ ] Avatar có kết quả kiểm thử và ghi rõ trạng thái xác minh Firebase Cloud.
- [ ] Tất cả ca P0 áp dụng đã đạt. Hồ sơ ghi rõ tình trạng ca Sandbox T20.
- [ ] Báo cáo có SRS, Use Case, ERD, kiến trúc/triển khai, sequence, API/event và bằng chứng kiểm thử.
- [ ] README có lệnh cài đặt, chạy, seed và tài khoản demo. Màn hình chính sử dụng dữ liệu từ API thật.
- [ ] Slide, video dự phòng và nội dung thuyết trình đã mở được trên máy bảo vệ.
