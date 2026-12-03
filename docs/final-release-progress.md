# GymFlow v1.0.0 · Tiến độ phát hành

Ngày bắt đầu nghiệm thu 25/11/2026. Baseline tại `4ce196d7f4878e9dae41d277878e42796528e497`, workspace sạch. Tag `v1.0.0-rc.1` tại `9731a77`. Chỉ frontend thay đổi giữa tag RC1 và baseline.

## Baseline G0

| Phần | Đã có trong source | Còn thiếu so với đặc tả |
| --- | --- | --- |
| Membership | Đăng ký/đăng nhập, phân quyền, gói tập, gia hạn, Membership consumer, avatar hội viên | Mã/tìm kiếm hồ sơ, staff, đổi mật khẩu và thu hồi JWT, phân quyền lợi gói, mua tại quầy, sự kiện kết thúc |
| Payment | VNPay adapter, Return/IPN, Mock, review evidence, Outbox worker | Phương thức trên đơn, CASH và biên nhận, nhiều lần thử an toàn, lịch sử đối soát và thống kê |
| Booking | CRUD lớp, đặt/hủy, giới hạn chỗ, lịch sử, một lần check-in mỗi ngày | Trainer, kiểm tra lịch chồng, điểm danh lớp, check-out, nhiều lượt, kiểm tra tài khoản hiện tại |
| Frontend | React/Vite, trang theo vai trò, giao diện đáp ứng, đăng nhập, lịch lớp, lịch sử, thanh toán và hồ sơ | Màn hình cho nghiệp vụ mới và nghiệm thu lại ba vai trò |
| Hạ tầng | PostgreSQL 16 với ba DB, RabbitMQ 3.13, Caddy cổng cục bộ/riêng callback | Định tuyến staff/trainer, khai báo phương thức thanh toán, xác thực liên dịch vụ và cấu hình trainer avatar |

Migration baseline: Membership `0001_membership`, Payment `0002_payment_review_evidence`, Booking `0001_booking`. Máy phát triển có Python 3.13.7, Node 24.4.1 và Docker Compose 5.1.3. Docker dùng Python 3.12, Node 22. Phiên bản ứng dụng đến từ lockfile frontend và `requirements.txt` từng service.

Kiểm thử frontend tại baseline: `npm.cmd run build` trong `frontend`, exit 0. Hồi quy `pwsh -NoProfile -File <bản-sao-tạm>/scripts/verify_release.ps1` tại `4ce196d` đạt exit 0, 49 ca backend (27 Membership, 13 Payment offline + 2 PostgreSQL, 7 Booking PostgreSQL), 8 nhóm smoke và 4 nhóm phục hồi. `alembic check` sạch cho cả ba service. Bản sao tạm chỉ đổi project và cổng thành `gymflow-g0-audit`, 18140–18141. Lần chạy đầu ngừng tại kịch bản phục hồi vì cổng trong `verify_recovery.py` chưa đồng bộ, lần chạy lại đã đồng bộ và đạt. Mọi fixture và dữ liệu nghiệp vụ dùng DB và broker tách riêng.

## Giai đoạn

| Gate | Trạng thái | Hạng mục và bằng chứng |
| --- | --- | --- |
| G0 | DONE | Đã đối chiếu cấu trúc và Git, build frontend, chạy hồi quy Docker baseline và ghi chênh lệch |
| G1 | DONE | M01–M02, P01–P02, B01–B02. `alembic upgrade head` và `alembic check` đạt trên DB PostgreSQL trống và DB fixture RC1. `scripts/verify_migrations.py capture/compare` đạt cho 10 bảng cũ |
| G2 | DONE | M05–M07, P03–P05, P07–P09, I06. Tích hợp Docker đạt 3 nhóm CASH, 8 nhóm smoke và 4 nhóm phục hồi, gồm cả hủy đơn và giữ quyền lợi đã cấp |
| G3 | DONE | M03–M04, B03–B07, B09. Booking G3 đạt 22 ca. Hồi quy Docker tích hợp xác minh thu hồi JWT trên ba dịch vụ, check-out cho hội viên khóa và vào lại cùng ngày |
| G4 | DONE | M08–M10, P06/P10, B08/B10, I02/I05. Build, kiểm thử adapter ảnh và trình duyệt ba vai trò đạt. Các ca Cloud thật có blocker riêng |
| G5 | DONE | 95 ca backend, 20 nhóm tích hợp, trình duyệt ba vai trò và DEP03 đều đạt cục bộ. Ca VNPay/Firebase thật ghi blocker riêng |
| G6 | DONE | I06–I07. Cập nhật README, kiến trúc/ERD, API, QA, kịch bản và slide PowerPoint. Nâng cấp `gymflow` cục bộ sau backup, đóng gói bản nguồn sạch cho nghiệm thu |

### Bằng chứng migration G1

| Service | Revision bổ sung | Kiểm tra dữ liệu |
| --- | --- | --- |
| Membership | `0002_member_profile_and_auth`, `0003_plan_benefits_and_purchase` | Mã hội viên mới, dữ liệu kế thừa giữ kỳ hạn/quyền tập, provider cũ chưa biết có marker `LEGACY` |
| Payment | `0003_payment_methods_attempts`, `0004_payment_receipts_review` | Bảo toàn các khoản đã thu, TxnRef và Outbox. Các attempt chưa rõ kết quả giữ luồng đối soát |
| Booking | `0002_trainers_and_class_schedule`, `0003_class_attendance`, `0004_gym_attendance_sessions` và `0005_require_class_trainer` ở G3 | Map tên trainer từ lớp cũ. Check-in lịch sử giữ nguyên thời gian và chưa có giờ ra. Revision G3 khóa liên kết trainer bắt buộc, kể cả lớp tạo ở bước trung gian |

Các ca `alembic` chạy bằng `docker compose -f <test>/compose.yaml -p <project> run -T --rm --no-deps --entrypoint alembic <service> upgrade head` và `check`. Tên project `gymflow-g1-clean` và `gymflow-g0-audit`. Bản RC1 fixture được sao lưu bằng `pg_dump --no-owner` trước khi nâng cấp. Đối chiếu số bản ghi và digest cột cũ đạt, exit 0. Kiểm thử cục bộ bổ sung ở giai đoạn G1: 29 ca Membership, 15 ca Payment (2 ca chỉ PostgreSQL được bỏ qua lần chạy cục bộ), 4 ca Booking (6 ca chỉ PostgreSQL được bỏ qua lần chạy cục bộ). Stack chính được nâng ở G6, sau khi đã sao lưu.

### G2 và kiểm thử PostgreSQL bổ sung

Trên project `gymflow-final-verify` cục bộ, `python -u scripts/verify_cash.py --url http://127.0.0.1:18150`, `python -u scripts/demo.py smoke` và `python -u scripts/verify_recovery.py --project gymflow-final-verify` đều đạt, exit 0. Đợt đầu với image trung gian thiếu route hủy đơn, trả 404 ở nhánh này. Đã dựng lại image và chạy đủ ba nhóm CASH. Payment chạy riêng `test_payment_postgres.py -v` đạt 3 ca về IPN trùng, cùng mã giao dịch cho hai đơn, và hai thu ngân cùng xác nhận. Kiểm thử ký PAY 2.1.0 dùng fixture offline, không phải chứng từ VNPay.

### G3 và bản sao lưu trước triển khai

Ngày 26/11/2026, qua Caddy ở cổng 18160 vào stack riêng, kiểm tra phiên mở duy nhất, check-out cho hội viên bị khóa, vào lại cùng ngày và thu hồi token trên Membership, Payment, Booking. Đã tạo ba file dump format custom trong thư mục `.secrets/pre-final-backup-20261126-163550` của máy cục bộ trước khi nâng cấp stack `gymflow`. `pg_restore -l` kiểm tra cả ba catalog. Không đưa bản sao lưu vào ZIP hoặc repo.

### G4 và G5

Ngày 27/11/2026, `verify_release.ps1` từ bản nguồn giải nén đạt exit 0. Có 46 ca Membership, 21 Payment offline, 3 Payment đồng thời trên PostgreSQL và 25 Booking (gồm 3 ca avatar HLV), tổng 95 ca và 0 lỗi trong lượt đạt. 20 nhóm tích hợp gồm 8 smoke, 3 CASH, 5 vận hành và 4 phục hồi. Hai lần chạy chưa hoàn chỉnh trước đó được ghi trong báo cáo kiểm thử. PostgreSQL đã đối chiếu lại đủ 10 bảng fixture RC1 khi có thêm revision `0005_require_class_trainer`.

Kiểm thử browser ba vai trò dùng bản demo riêng. Staff xác nhận tiền mặt, thấy biên nhận và ra/vào phòng; Admin thấy tiền mặt 900.000 ₫ riêng với hai phương thức thử và đọc được trang nhân viên/HLV; Member thấy Standard có hiệu lực, đặt Strength Foundation rồi thấy lớp trong lịch sử ở viewport 390 px. Lần bấm check-in ngay sau thu tiền bị từ chối khi gói đang chờ kích hoạt, thao tác thành công khi consumer đã xử lý.

DEP03 giữ số lượng subscription, cash receipt và attendance cùng bản tin DLQ durable sau khi dừng và khởi động cả stack riêng. Lần đầu CLI broker chạy sớm vì healthcheck `ping` chỉ kiểm tra node. Đã đổi sang `rabbitmq-diagnostics -q check_running` và chạy lại thành công.

### G6 và trạng thái phát hành

Đã nâng stack chính ở `http://localhost:8080`. `alembic current` xác nhận ba head `0003_plan_benefits_and_purchase`, `0004_payment_receipts_review` và `0005_require_class_trainer`. Gateway và trang login trả 200, API trả CASH khả dụng và broker chạy ứng dụng. Các luồng thay đổi dữ liệu nghiệp vụ chỉ được chạy trên fixture tách riêng.

Bản phát hành cục bộ đã kiểm thử được lưu trong `deliverables/GymFlow-v1.0.0-source.zip`. Bộ đóng gói kiểm tra ZIP và loại cache, `.env`, `.secrets`, cấu hình JSON riêng và tài liệu trình bày nhị phân.

PowerPoint đã cập nhật 9 slide, gồm demo CASH, quy tắc phiên ra/vào và kết quả kiểm thử. Đã render và kiểm tra bố cục, giữ bảng phục hồi có thể chỉnh sửa. Bìa dành sẵn chỗ điền thông tin của nhóm. Báo cáo Word phản ánh mốc RC1 vì môi trường thiếu LibreOffice để kiểm tra bản render. Báo cáo nghiệm thu mới và kịch bản bảo vệ nằm trong Markdown.

## Các tích hợp bên ngoài

| Ca | Trạng thái | Điều kiện nghiệm thu |
| --- | --- | --- |
| DEP04 · VNPay Sandbox | BLOCKED_EXTERNAL | Cấu hình cục bộ chưa có merchant, secret hoặc Return URL. Cần IPN và callback HTTPS rồi thực hiện giao dịch test có bằng chứng từ provider |
| FB01 · Member avatar | BLOCKED_EXTERNAL | Cấu hình cục bộ chưa có bucket và đường dẫn khóa service account. Cần kiểm tra trực tiếp upload/đọc/thay/xóa |
| FB02 · Trainer avatar | BLOCKED_EXTERNAL | Cấu hình cục bộ chưa có bucket hay đường dẫn cấp quyền riêng cho Booking, cần cùng kịch bản kiểm tra trực tiếp |

Các ca ký callback trong phòng kiểm thử và adapter lưu ảnh giả chỉ xác minh hành vi code. Chúng không xác nhận giao dịch VNPay hay lưu ảnh Firebase Cloud thực tế.
