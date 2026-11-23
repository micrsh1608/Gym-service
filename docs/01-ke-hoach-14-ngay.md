# GymFlow — Kế hoạch hoàn thành đồ án trong 14 ngày

**Thực hiện 23/11–06/12/2026 · Nộp và bảo vệ 07/12/2026 · Nhóm 3 người.** Đồ án cuối kỳ chiếm 50% điểm học phần. Mục tiêu nghiệm thu là chứng minh được một hội viên có thể mua gói, được kích hoạt qua RabbitMQ, đặt lớp và được nhân viên check-in. Nhóm phải lặp lại được luồng đó trên môi trường sạch và giải thích cách hệ thống xử lý thông báo trùng, tranh chỗ cuối và sự cố dịch vụ.

## Phạm vi phát hành

| Mức | Phạm vi | Điều kiện nghiệm thu |
| --- | --- | --- |
| **P0 — Bắt buộc** | 3 FastAPI service với PostgreSQL và migration riêng. React/Vite/TypeScript/Tailwind, Caddy, RabbitMQ, Docker Compose. Đăng ký, đăng nhập, JWT RS256, RBAC. Quản lý hội viên, gói và lớp. Mua/gia hạn, VNPay adapter, Return/IPN, mock giới hạn ở dev/test. Giữ chỗ, hủy, check-in một lượt/ngày và lịch sử. | Luồng đầy đủ cho Member, Staff và Admin. Test P0 chạy trên commit phát hành, có báo cáo kết quả. |
| **P1 — Chiều sâu kiến trúc** | Transactional Outbox, chống xử lý IPN/event lặp, khóa giao dịch khi tranh chỗ, kiểm thử phục hồi broker/consumer, log có `correlation_id`, avatar Firebase, dashboard Admin cơ bản. | Outbox, chống lặp và tranh chỗ là điều kiện để bảo vệ luồng P0. Đánh dấu riêng các tích hợp bên ngoài chưa được xác minh. |
| **P2 — Sau khi đạt mốc 03/12** | QR động, thống kê nâng cao, email, QueryDR tự động và hoàn tiền. PT riêng, quản lý thiết bị, đa chi nhánh và AI nằm ngoài phạm vi đợt nộp. | Chỉ nhận P2 khi P0 đã xanh, hồ sơ bảo vệ đủ và cả nhóm còn thời gian. |

Chi tiết thiết kế và tiêu chí kỹ thuật nằm trong [Thiết kế nền tảng](02-thiet-ke-nen-tang.md), [Hợp đồng API và sự kiện](03-hop-dong-api-su-kien.md) và [Kiểm thử, phát hành và bảo vệ](04-kiem-thu-va-bao-ve.md).

## Phân công và quỹ giờ

| Chủ trì | Trách nhiệm | Giao diện và phần bảo vệ | Người duyệt chéo |
| --- | --- | --- | --- |
| **TV1** | Membership, JWT/RBAC, subscription, eligibility, consumer, Firebase. Chủ trì Compose, Caddy và cấu hình chung. | Đăng nhập/đăng ký, hồ sơ, gói tập, quản lý hội viên. Trình bày kiến trúc, quyền và kích hoạt gói. | TV3 cho API và nghiệp vụ. TV2 cho event. |
| **TV2** | Payment, VNPay Sandbox, Mock, IPN/Return, Outbox và publisher. Chủ trì xác minh tích hợp thanh toán. | Checkout, kết quả, lịch sử thanh toán. Trình bày đối chiếu callback và khôi phục. | TV1 |
| **TV3** | Booking, Attendance, eligibility client, kiểm thử cạnh tranh. Chủ trì layout, điều hướng, seed và E2E. | Lịch lớp/đặt chỗ, check-in, dashboard Admin cơ bản. Trình bày dữ liệu và demo tranh chỗ. | TV1 cho nghiệp vụ. TV2 cho E2E. |

**Giả định lập lịch:** dùng 4–6 giờ/người/ngày làm kịch bản cơ sở của kế hoạch gốc. Lịch mỗi người có thể khác nhau. Sáng 23/11, ghi giờ thực tế của từng người vào Project Board, kể cả cuối tuần. Khóa trước các phiên ghép nối 28–29/11, 02–04/12 và buổi diễn tập 06/12. Khi một người thiếu giờ, chuyển việc tài liệu, seed hoặc UI có API ổn định cho người rảnh. Giữ một chủ sở hữu cho mỗi migration. Nếu quỹ giờ toàn nhóm thấp, cắt P2 rồi dời dashboard và Firebase trước khi giảm kiểm thử luồng chính.

## Tiến độ từng ngày

| Ngày | TV1 | TV2 | TV3 | Bằng chứng cuối ngày |
| --- | --- | --- | --- | --- |
| **23/11 · T2** | M01/M02. Chốt sơ đồ, ERD Membership, audit FileSpace và chế độ Firebase. | P01/P02. Chuẩn bị đăng ký Sandbox, kiểm tra ba repo mẫu và thiết kế Payment DB. | B01/B08. Chốt Use Case, ERD Booking, luồng màn hình ba vai trò. | Có quỹ giờ theo người, ERD, API/Event v1, backlog có người nhận và trạng thái đăng ký Sandbox. |
| **24/11 · T3** | M01. Tạo monorepo, Caddy, PostgreSQL, broker, seed key cục bộ và Membership `/health`. | P02. FastAPI Payment, Dockerfile, Alembic và `/health`. | B01/B08. FastAPI Booking, Dockerfile, Alembic và React shell. | Toàn bộ container khởi động. Gateway chuyển đúng route và chặn `/internal/*`. |
| **25/11 · T4** | M02/M03. Migrations, constraint, account fixtures và khung JWT. | P03/P04. Payment models, mock có cờ bật riêng và hàm ký có fixture. | B01/B02. Migrations Booking và CRUD lớp cơ bản. | **Mốc 1.** Fresh migrations, health checks, hợp đồng v1 đã duyệt và chốt nhánh demo Mock/Sandbox. |
| **26/11 · T5** | M03/M04. Đăng ký/đăng nhập, phân quyền, quản lý hồ sơ/hội viên, danh sách gói. | P05. API payment order nội bộ, snapshot và idempotency. | B02/B08. CRUD lớp, điều hướng theo vai trò và UI lịch lớp. | Test đăng ký, JWT và truy cập Admin trả đúng quyền. Lặp tạo order chỉ có một bản ghi. |
| **27/11 · T6** | M04/M05. Plan CRUD, tạo gói chờ thanh toán, UI chọn gói. | P03/P06. URL VNPay có chữ ký, Mock checkout, trang kết quả. | B03. Đặt/hủy lớp, khóa chống vượt sức chứa, UI đặt chỗ. | Member tạo được subscription và order. Checkout lấy giá snapshot phía server. |
| **28/11 · T7** | M05/M06. Ghép Payment REST, retry cùng khóa, eligibility API. | P06/P07/P08. IPN/Return, kiểm thử chữ ký và số tiền, ghi trạng thái và Outbox, phát event bản tối thiểu. | B04/B06. Gọi eligibility thật, check-in và lịch sử. | Route nghiệp vụ thông qua Caddy. Return đến trước IPN vẫn hiện đang xác nhận. |
| **29/11 · CN** | M07/M08. Kích hoạt/gia hạn từ event, UI gói của tôi. | P08/P10. Ghép worker, Mock success/failure, kết quả và lịch sử. | B07/B10. UI check-in, seed và E2E luồng chính. | **Mốc 2.** Chạy được đăng nhập → mua → Mock → RabbitMQ → gói có hiệu lực → đặt lớp → check-in. |
| **30/11 · T2** | M07/M08. Dedup, khóa khi gia hạn, ACK sau commit. | P08/P09. Retry/backoff, publisher confirms và kiểm thử IPN lặp. | B05/B07. Kiểm thử PostgreSQL song song và sửa giao diện. | Một callback lặp tạo một event. Hai lượt tranh chỗ cuối chỉ có một booking. |
| **01/12 · T3** | M09. Adapter Firebase, test quyền/định dạng và thử bucket nếu có cấu hình. | P01/P06. Nghiệm thu VNPay Sandbox nếu đã có merchant và URL HTTPS đăng ký được. | B09. Dashboard cơ bản và cập nhật test report. | Có bằng chứng Sandbox từ nhà cung cấp hoặc ghi rõ trạng thái. Avatar không làm gián đoạn luồng mua gói. |
| **02/12 · T4** | M07/M10. Test consumer offline, event trùng và quyền tài nguyên. | P08/P09. Test RabbitMQ offline, phát lại cùng event ID và kiểm tra DLQ. | B05/B06. Test tranh chỗ, check-in trùng và Membership offline. | Có log/ảnh DB trước và sau khi phục hồi, kết quả test kiểm thử cạnh tranh và từ chối cấp quyền khi mất kết nối. |
| **03/12 · T5** | M10. Regression Membership, README cài đặt, rà soát khóa/cấu hình. | P10. Regression Payment, lịch sử và hướng dẫn đối soát thủ công. | B10. E2E ba vai trò, sửa lỗi UI và kiểm thử trên dataset demo. | **Mốc 3.** Luồng chính và các tình huống chịu lỗi đều có bằng chứng, các lỗi còn mở được xếp mức độ. |
| **04/12 · T6** | Rà migration, phân quyền và version triển khai. | Chốt Payment regression và trạng thái Sandbox. | Chạy smoke/E2E trên nhánh tích hợp, tổng hợp kết quả. | **Khóa mã nguồn.** Có `v1.0.0-rc.1` hoặc mã commit tương đương, toàn bộ P0 yêu cầu có kết quả đạt theo chế độ demo đã chọn. |
| **05/12 · T7** | Viết kiến trúc, dữ liệu, bảo mật và README. | Viết phần VNPay, Outbox, trạng thái thử nghiệm và trade-offs. | Ghép báo cáo, sơ đồ, slide, mục lục bằng chứng và video storyboard. | Hồ sơ nhất quán với commit phát hành và phạm vi đã thử. |
| **06/12 · CN** | Dựng từ checkout sạch và kiểm tra migration/health. | Kiểm thử callback/khôi phục trên bản demo, rà thông tin hiển thị trong video. | Seed, diễn tập bấm giờ và quay video dự phòng. | **Mốc 4.** Bản phát hành, báo cáo, slide, video và tài khoản demo đều mở được trên máy dùng để bảo vệ. |
| **07/12 · T2** | Trình bày Membership và kiến trúc. | Trình bày Payment và RabbitMQ. | Trình bày Booking, check-in và kết luận. | Nộp bản đã nghiệm thu, ghi lại commit hoặc tag cùng hồ sơ. |

**Đường găng:** hợp đồng API/event → migrations và hạ tầng → JWT + order snapshot → Outbox/consumer → eligibility → E2E → regression → dựng sạch. Khi một service chặn đường găng, người phụ trách ưu tiên cung cấp hợp đồng và fixture đã kiểm tra để hai người còn lại tiếp tục. Tích hợp thật phải hoàn tất trước mốc 29/11.

## Backlog để tạo GitHub Issues

Mỗi dòng là một issue. Ghi người phụ trách, hạn, mã phụ thuộc, checklist nghiệm thu và PR liên quan. Dùng `main` cho bản ổn định, `develop` để tích hợp và các nhánh `feature/membership`, `feature/payment-vnpay`, `feature/booking` hoặc nhánh ngắn theo issue. Từ 27/11, ghép các thay đổi đã qua test vào `develop` hằng ngày.

| ID | Hạn | Điều kiện nghiệm thu |
| --- | --- | --- |
| M01 | 25/11 | Compose, Caddy, ba `/health`, cấu hình mẫu, DB/broker healthy, internal route bị chặn từ host. |
| M02 | 25/11 | Migration Membership tạo đầy đủ bảng, FK, giá và thời gian hợp lệ, email unique. |
| M03 | 26/11 | Đăng ký Member, login, JWT RS256, API đúng 401/403 và quyền trên tài nguyên. |
| M04 | 27/11 | Admin quản lý gói, quản lý/truy vấn hội viên đúng quyền, Member xem gói công khai và hồ sơ. |
| M05 | 28/11 | Snapshot giá/thời hạn đúng, mua hoặc gia hạn tạo đơn ở Payment, retry không trùng. |
| M06 | 28/11 | Eligibility trả cờ và lý do từ DB, từ chối JWT người dùng trên internal API. |
| M07 | 29/11 | Nhận `payment.succeeded`, cập nhật gói cùng transaction ghi event đã xử lý. |
| M08 | 30/11 | Gia hạn nối tiếp hạn hiện tại, IPN/event lặp và giao dịch song song không cộng kỳ hạn hai lần. |
| M09 | 01/12 | Avatar JPEG/PNG/WebP ≤ 5 MiB, kiểm tra nội dung và quyền, ghi rõ trạng thái xác minh Cloud. |
| M10 | 03/12 | UI hồ sơ, gói, hội viên chạy với API thật. Có test và hướng dẫn khởi động. |
| P01 | 23/11, 01/12 xác minh lại | Ghi trạng thái merchant, HTTPS và quyền đăng ký IPN. Thực hiện Sandbox khi có cấu hình. |
| P02 | 25/11 | FastAPI, Alembic, bảng order/attempt/outbox, unique reference và health check. |
| P03 | 27/11 | URL PAY 2.1.0 ký HMAC-SHA512, thời gian UTC+7, hết hạn, số tiền quy đổi đúng. |
| P04 | 25/11 | Mock được bật rõ ràng trong dev/test. Có fixture thành công, thất bại, timeout. |
| P05 | 26/11 | Order API nội bộ kiểm tra credential và khóa idempotency, bảo toàn giá snapshot. |
| P06 | 28/11 | Return và IPN tách riêng. Chỉ callback xác minh hợp lệ có thể đổi trạng thái. |
| P07 | 28/11 | Test signature, merchant, amount, TxnRef, status, thiếu/trùng tham số. |
| P08 | 29/11, 02/12 hardening | Commit PAID + Outbox, publish confirm, retry và giữ sự kiện khi broker offline. |
| P09 | 02/12 | Hai IPN hợp lệ đồng thời có một lần cập nhật, lưu vết giao dịch chưa xác định và hướng dẫn đối soát. |
| P10 | 03/12 | UI checkout/kết quả/lịch sử, kiểm tra quyền, test và tài liệu Sandbox. |
| B01 | 25/11 | Migration Booking tạo lớp, booking, attendance, có index/constraint đúng. |
| B02 | 26/11 | CRUD/lịch lớp có kiểm tra ngày giờ, sức chứa, phân trang và RBAC. |
| B03 | 27/11 | Đặt/hủy giữ đúng trạng thái, không đặt trùng và không vượt sức chứa. |
| B04 | 28/11 | Gọi Membership qua REST, từ chối người hết hạn, phản hồi 503 khi dependency mất kết nối. |
| B05 | 02/12 | Hai giao dịch PostgreSQL đồng thời tranh chỗ cuối, chỉ một giao dịch thành công. |
| B06 | 28/11 | Nhân viên check-in một lần/ngày theo UTC+7 sau khi xác minh gói. |
| B07 | 29/11 | Member đặt/hủy và xem lịch sử. Staff check-in và xem kết quả. |
| B08 | 26/11 | Layout, routing và điều hướng theo ba vai trò. Hiển thị trạng thái tải và lỗi. |
| B09 | 01/12 | Dashboard Admin hiển thị số liệu thật và có trạng thái rỗng/lỗi. |
| B10 | 03/12 | Seed idempotent, E2E ba vai trò và smoke test từ môi trường sạch. |

Một issue hoàn thành khi PR đã merge, test phù hợp chạy được, người duyệt chéo kiểm tra tiêu chí, và tài liệu được cập nhật nếu hợp đồng hoặc migration thay đổi. Cuối ngày dành 15 phút cập nhật blocker, việc phụ thuộc và bằng chứng mới.

## Tích hợp bên ngoài

**VNPay.** TV2 dùng tài liệu PAY 2.1.0 và trang đăng ký chính thức. Theo dõi trạng thái cấp `vnp_TmnCode` và `vnp_HashSecret` trong ngày 23–25/11, chuẩn bị callback HTTPS trên cổng riêng chỉ cho đường dẫn cần thiết, rồi chạy giao dịch Sandbox có IPN khi đủ cấu hình. Ngày 25/11 chốt phương án demo mặc định. Có thể chuyển sang Sandbox sau khi đã kiểm tra merchant, số tiền, IPN, Outbox và kích hoạt. Chỉ ghi “Sandbox đã nghiệm thu” khi có bằng chứng từ nhà cung cấp. Giữ chế độ Mock cục bộ để chạy tự động và dự phòng. [Đăng ký Sandbox](https://sandbox.vnpayment.vn/devreg) · [VNPay PAY 2.1.0](https://sandbox.vnpayment.vn/apis/docs/thanh-toan-pay/pay.html) · [Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)

| Nguồn | Cách sử dụng |
| --- | --- |
| [FogzxJE](https://github.com/FogzxJE/vnpay-sandbox-python) | Nguồn tham khảo chính cho FastAPI, tách Return/IPN, chuẩn hóa dữ liệu ký và fixture callback. |
| [Rubberduck209](https://github.com/Rubberduck209/VNPAY-SANDBOX) | Tham khảo thiết kế thư viện và tình huống kiểm thử. QueryDR chỉ đưa vào demo khi tài khoản hỗ trợ và đã kiểm chứng. |
| [BaoTraan1209](https://github.com/BaoTraan1209/vnpay) | Đối chiếu tích hợp và quy trình cấu hình IPN Sandbox. |
| [FileSpace](https://github.com/micrsh1608/Firebase_Storage) | Đối chiếu `app/firebase_admin_client.py`, `app/file_service.py` và `app/routes/files.py`. Tái sử dụng phần khởi tạo Admin SDK và thao tác lưu/đọc/xóa trong phạm vi nhóm có quyền sử dụng. GymFlow định danh avatar bằng UUID hội viên và lưu object key trong Membership DB. |

Ba repo VNPay được dùng làm tài liệu tham khảo. Nhóm viết adapter theo tài liệu chính thức vì chưa xác minh được giấy phép tái sử dụng mã của các repo mẫu. Quyết định của nhóm loại iBanking-System khỏi toàn bộ nguồn triển khai GymFlow.

**Firebase.** TV1 xác nhận đúng bucket, quyền IAM của tài khoản backend và Blaze của project. Test upload/xem/xóa trong một prefix riêng và ghi kết quả. Dùng ADC hoặc file khóa mount riêng cho backend. Nếu bucket chưa sẵn sàng, kiểm thử adapter bằng fixture và giữ tài liệu ghi rõ trạng thái Cloud. [Firebase Admin Storage](https://firebase.google.com/docs/storage/admin/start) · [Yêu cầu Blaze cho Cloud Storage](https://firebase.google.com/docs/storage/faqs-storage-changes-announced-sept-2024)

## Điều kiện chuyển mốc

| Mốc | Việc cần chứng minh | Nếu chưa đạt |
| --- | --- | --- |
| **25/11** | Ba service khởi động độc lập, DB đúng chủ sở hữu, migration sạch, API/event v1 đã duyệt. | Sửa foundation trước avatar/dashboard. Ghép REST và event trên fixture thống nhất. |
| **29/11** | MVP Mock chạy xuyên cả ba service, không sửa DB bằng tay để kích hoạt gói. | Dừng mở rộng UI, khoanh lỗi theo `correlation_id`, ưu tiên luồng Payment → RabbitMQ → Membership và eligibility. |
| **03–04/12** | P0 đạt, có log/DB cho callback lặp, event lặp, tranh chỗ và phục hồi. | Chỉ sửa blocker và chạy lại các ca bị ảnh hưởng. Bỏ P2 và các phần trình bày không thiết yếu. |
| **06/12** | Cài được từ checkout sạch, nộp đủ báo cáo/slide, demo bấm giờ thành công và video dùng được. | Giữ commit đã kiểm thử, dùng luồng Mock cục bộ nếu nhà cung cấp chưa sẵn sàng. |

## Kết quả cần có sau buổi đầu

Khởi động bằng một phiên 45 phút. Dành 10 phút xác nhận quỹ giờ, 20 phút duyệt ranh giới, ERD và hợp đồng, 15 phút giao issue và đặt lịch tích hợp. Cuối ngày, mỗi người lưu bằng chứng vào issue tương ứng.

- **TV1** điền người phụ trách và quỹ giờ, duyệt kiến trúc, ERD Membership, checklist audit FileSpace và cấu hình dự kiến cho Compose.
- **TV2** ghi bằng chứng đăng ký hoặc trạng thái chờ Sandbox, duyệt ERD Payment, chốt schema order/event và kịch bản Mock.
- **TV3** duyệt Use Case, ERD Booking, luồng ba vai trò và seed dự kiến. Chuẩn bị tracker từ các mã issue ở trên.
- **Cả nhóm** chốt phiên bản hợp đồng, vai trò, định nghĩa “hoàn thành” và các phiên tích hợp. Ghi thay đổi vào PR hoặc issue để cả ba service và frontend cùng cập nhật.

Mốc và phạm vi dựa trên [đoạn chat GymFlow đã chia sẻ](https://chatgpt.com/share/6b030f43-bad0-83ec-a695-885a925ff9c9).
