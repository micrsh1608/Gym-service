# GYMFLOW 2.0 — REAL-WORLD BUSINESS HARDENING

**Đặc tả triển khai trực tiếp dành cho Antigravity**  
Baseline: `final_SOA.zip` (bản GymFlow v2.0.0 được nhóm gửi ngày 30/11/2026)  
Đích đề xuất: GymFlow v2.0.1 — Business & Customer Experience Hardening  
Deadline đồ án: 07/12/2026 | Nhóm 3 thành viên | Môn Kiến trúc hướng dịch vụ

> Đây là đặc tả bổ sung cho sản phẩm đã hoạt động, không phải yêu cầu xây dựng lại. Tài liệu này thay thế các chỉ thị cũ khi mâu thuẫn về nghiệp vụ trong phạm vi hardening. Những quyết định mới được ghi rõ là chính sách đề xuất; nếu phát hiện chúng mâu thuẫn dữ liệu/hợp đồng thực tế, ghi blocker và xin quyết định thay vì tự ý đổi quyền lợi khách hàng.

## 0. Chỉ thị cho Antigravity

Bạn là Senior Software Engineer, Business Analyst, Software Architect và QA Lead. Hãy **trực tiếp đọc, sửa source, tạo migration, chạy kiểm thử và sửa lỗi**. Không dừng ở phân tích, mockup hoặc danh sách TODO. Tối ưu cho phòng gym một chi nhánh có tập tự do và lớp nhóm. Mục tiêu không phải thêm thật nhiều tính năng mà là đảm bảo quyền lợi, công bằng, an toàn, khả năng tự phục vụ và xử lý sự cố cho hội viên trả tiền.

- Giữ Membership, Payment, Booking Microservices; PostgreSQL database riêng, FastAPI, React/TypeScript, RabbitMQ, Transactional Outbox, Caddy, Docker Compose, Firebase Storage, Google Identity Services và Gmail SMTP hiện có. Không thêm service/framework mới nếu không cần; không sử dụng iBanking-System.
- Giữ đăng ký/đăng nhập, xác minh email, reset password, refresh rotation, RBAC, VietQR/SePay Test mode, CASH, audit, Firebase, QR chống replay, waitlist, trainer/room, PWA đang hoạt động. Giữ dữ liệu giao dịch VNPay lịch sử; không mở lại VNPay cho giao dịch mới.
- `.env` đã được người dùng khôi phục ở bước trước. Kiểm tra sự hiện diện/cấu hình bằng `docker compose ... config --quiet` và kết nối thực tế; không thay thế `.env`, không tự tạo mật khẩu mới, không reset volume, không dùng `down -v`. Nếu thiếu biến hoặc credentials hết hạn, ghi tên biến và blocker, không ghi giá trị. Chỉ thay khóa/mật khẩu khi người sở hữu thực hiện có kiểm soát, đồng bộ DB và các service.
- Không gửi secrets, QR JWT, session cookie, payment payload chứa PII, Firebase JSON hoặc database dump vào log/tài liệu/commit; không dùng dữ liệu khách hàng thật để demo. Không đọc/in secrets ngoài nhu cầu runtime. Tạo backup bảo mật và thử restore trên stack cô lập trước migration.
- Không làm thay đổi quyền lợi của subscription đã mua mà không có chính sách chuyển tiếp. Không tạo giao dịch tiền thật. Không xóa test cũ vì test fail; cập nhật test cũ chỉ khi quy tắc đã thay đổi rõ ràng.
- Mỗi bước phải có evidence (lệnh đã chạy, số test pass/fail, kết quả thực tế, commit/file thay đổi). Phân biệt PASS, FAIL, BLOCKED, NOT RUN. Không suy luận PASS từ có source code, HTTP mock hoặc tài liệu cũ.
- Làm P0 trước P1; P2 không mở rộng trong tuần cuối. Nếu thiếu thời gian, khóa bản chạy ổn định, ghi rõ backlog. Cập nhật `docs/gymflow-2-business-hardening-progress.md` sau mỗi milestone.

## 1. Baseline đã kiểm tra và khoảng trống cần sửa

Đã mở lại `final_SOA.zip` và đối chiếu source. Đây là kiểm tra tĩnh; chưa chạy lại Docker/tests trong lần tạo tài liệu này. `docs/gymflow-2-progress.md` báo cáo 125/125 backend, 20/20 live/recovery; đó là kết quả lịch sử, phải chạy lại trên commit mới. Đọc lại source trước sửa nếu workspace đã có commit khác.

| ID | Bằng chứng ở baseline | Khoảng trống | Mức |
|---|---|---|---|
| GF201 | `services/booking/app/strikes.py`: `STRIKE_WINDOW_DAYS=30`, `STRIKE_RESTRICTION_THRESHOLD=3`, `ensure_not_restricted`, `my_strikes` | Khóa theo số strike còn hiệu lực, không phải đúng 7 ngày | P0 |
| GF202/203 | `services/membership/app/models.py`: Plan/Subscription snapshot quyền gym/lớp; `services/booking/app/eligibility.py`, `classes.py::book_class` | Chưa có cửa sổ đặt trước và giới hạn số lịch tương lai theo gói | P0 |
| GF204 | `services/booking/app/class_attendance.py::complete_class`; `waitlist_worker.py` | No-show phụ thuộc Staff complete; worker chưa tự hoàn thành lớp | P0 |
| GF205 | `services/membership/app/payment_events.py::activate_subscription` khoảng dòng 133–160 | Upgrade target hết hạn có fallback cấp thêm thời gian từ now | P0 |
| GF206 | `services/booking/app/kiosk.py::kiosk_class_scan`; `waitlist.py::occupied_seat_count` | Chưa release chỗ trước lớp; đếm mọi booking khác CANCELLED sẽ sai khi thêm trạng thái release | P1 |
| GF207/208 | `waitlist.py` (mặc định 15 phút), `strikes.py` (hủy muộn 2 giờ); `membership/app/auth_email.py` | Cần thông báo lời mời, nhắc lớp/gói; thống nhất 10 phút và 4 giờ theo chính sách đã chốt | P1 |
| GF209 | `services/booking/app/kiosk.py::kiosk_gym_scan`, `models.py`, `frontend/src/kiosk.tsx` | Kiosk chung tự đảo vào/ra; bổ sung ENTRY/EXIT và fallback | P1 |
| GF210 | `services/membership/app/accounts.py`, `frontend/src/session.tsx` | Cần điều khoản hội viên, chính sách minh bạch và consent version | P1 |
| GF211/GF212/GF213 | `docs/gymflow-2-progress.md` bảng tích hợp ngoài | Dashboard SePay webhook trực tiếp, Google popup thật, PWA/camera điện thoại còn BLOCKED; SMTP chỉ xác thực/NOOP | P0 nghiệm thu |
| GF214/GF215 | `scripts/verify_release.ps1`, `scripts/package_release.py` | Hồi quy, cập nhật tài liệu và phát hành sạch | P0 |

Migrations đã có trong ZIP: Membership `services/membership/alembic/versions/0007_class_upgrade.py`; Booking `services/booking/migrations/versions/0008_waitlist_and_strikes.py`; Payment `services/payment/alembic/versions/0006_sepay.py`. Xác minh `revision`/`down_revision` thực tế trước khi tạo migration tiếp theo, không sửa migration đã áp dụng.

## 2. Chính sách kinh doanh mục tiêu (single source of truth)

| Quyền lợi | Basic | Standard | Premium |
|---|---|---|---|
| Tập gym tự do | Có | Có | Có |
| Lớp nhóm | Không | Có | Có |
| Đặt trước tối đa (rolling từ giờ hiện tại) | 0 | 7 ngày | 14 ngày |
| Số suất lớp tương lai đang chiếm (BOOKED + ACTIVE HOLD) | 0 | 3 | 5 |
| Danh sách chờ | Không | Có | Có |

- Giá/duration gói đang có giữ nguyên; không suy ra quyền lợi chỉ từ tên gói. Admin chọn entitlement rõ ràng, có kiểm tra cấu hình. Các con số Standard/Premium trên là quy tắc đã chốt cho GymFlow 2.0; gói lịch sử khác phải mapping tường minh.
- Hủy không phạt nếu thời gian còn lại >= 4 giờ; hủy muộn khi 0 < thời gian còn lại < 4 giờ: 1 strike. Không hủy qua luồng thông thường sau khi lớp bắt đầu. Không tính strike nếu gym hủy lớp, đổi lịch gây xung đột, sự cố hệ thống hoặc điều chỉnh hợp lệ.
- 3 strike hợp lệ chưa được dùng để kích hoạt một đợt khóa, trong cửa sổ rolling 30 ngày, tạo hạn chế đặt lớp **7 ngày**. Không khóa quyền gym, không vô hiệu hóa QR gym, không hủy booking đã có chỉ vì đạt ngưỡng. Không dùng lại strike đã tiêu thụ để phạt liên tục.
- Waitlist FIFO, giữ chỗ mặc định 10 phút hoặc đến cutoff của offer (mục 5). Hết hạn không phạt; nhắc người tiếp theo. Dùng giờ server UTC và hiển thị Asia/Ho_Chi_Minh; không tin thời gian client. Config có validation; một nơi tính rule, không hard-code riêng từng frontend.
- Chính sách đề xuất cần ghi rõ trong UI: mở điểm danh trước 15 phút; giữ suất đặt trước đến 5 phút trước giờ bắt đầu; giải phóng suất chưa điểm danh chỉ khi hệ thống xác định kiosk/điểm danh hoạt động bình thường và có khách standby. Không phạt người bị mất chỗ do hệ thống. Đây là chính sách mới cần opt-in/hiển thị trước khi áp dụng; mặc định giữ chỗ theo hành vi cũ nếu chưa có khả năng standby an toàn (xem GF206).
- Mọi trạng thái liên quan thanh toán, đặt chỗ và penalty phải được quyết định backend; frontend chỉ hiển thị và gửi hành động. Không cho client tự sửa status, member_id, amount, thời hạn hoặc quyền lợi.

## 3. GF201 — Booking restriction 7 ngày (P0)

### Quy tắc chính xác

1. Mỗi late cancellation/no-show hợp lệ chỉ tạo tối đa một strike trên một booking/lý do; trạng thái không thể đồng thời vừa CANCELLED do late vừa NO_SHOW. Dùng unique constraint và idempotency, giữ audit đã có.
2. Strike có `occurred_at` (thời điểm vi phạm), `expires_at=occurred_at+30d`, trạng thái active/reversed. Tại thời điểm tạo strike thứ ba chưa tiêu thụ và chưa hết hạn, tạo restriction bắt đầu tại thời điểm ghi nhận quyết định, kết thúc sau đúng 7 x 24h. Không tạo restriction hồi tố từ strike đã quá 30 ngày.
3. Chính sách đề xuất để tránh phạt chồng: khi đang có restriction, vẫn ghi nhận strike mới nếu khách vi phạm booking cũ, nhưng không kéo dài/đổi ends_at tự động; những strike mới chưa tiêu thụ có thể được xét ở lần vi phạm hợp lệ tiếp theo **sau** khi restriction kết thúc. Không tự khóa lại chỉ vì còn 3 strike cũ; khi ngưỡng mới đạt và không có đợt active thì tạo đợt mới. Tài liệu hóa cách chọn 3 strike cũ nhất còn hợp lệ chưa tiêu thụ. Không phạt lại cùng bộ strike.
4. Chặn direct booking, join waitlist, promotion và confirm hold mới trong đợt khóa. Cho phép cancel booking cũ, điểm danh booking hợp lệ đã có, gym access, xem lịch/strike, thanh toán/gia hạn. Khi restriction kích hoạt, giải phóng active offer chưa xác nhận và đóng entry WAITING/OFFERED của member, không strike bổ sung; thực hiện idempotently không gây deadlock. Khi được mở khóa, khách tự tham gia waitlist lại.
5. Admin correction phải kèm lý do, actor, before/after. Khi strike thuộc bộ kích hoạt bị reverse và không còn đủ 3 strike hợp lệ trong bộ, revoke đợt đang active (không dùng strike khác thay thế ngầm); không phục hồi booking/hold đã giải phóng. Không xóa lịch sử. Không tạo đợt khóa mới vì correction hồi tố nếu không có vi phạm mới hiện hành theo rule; thống nhất test cho correction NO_SHOW.
6. `my_strikes` trả `active_count`, `eligible_unconsumed_count`, `is_restricted`, `restricted_until`, reason, history. UI hiện thời gian mở khóa thực tế, không lấy expiry của strike làm ends_at. Hiển thị riêng strike còn trong 30 ngày và đợt khóa 7 ngày.

### Data, API, migration

- Booking DB: tạo `booking_restrictions` (UUID, member_id, starts_at, ends_at, trigger_strike_id, status/revoked_at, revoked_by, reversal_reason, created_at); bảng mapping `booking_restriction_strikes` (restriction_id, strike_id unique) để audit bộ strike đã dùng. Check ends_at>starts_at; index member_id + ends_at; constraint chống 2 restriction chưa kết thúc bằng lock + thiết kế DB phù hợp (không dùng `now()` trong predicate index). Nếu dùng `ACTIVE` status, reconcile expiry trong transaction.
- Lock theo member hiện có (`attendance.lock_member`), cùng transaction với record/reverse/restriction. Kiểm tra toàn bộ caller và đổi lock order đồng nhất; class completion hiện lock class trước, không gọi member lock ngược thứ tự trong cùng transaction. Chia completion thành jobs nhỏ hoặc acquire member locks có thứ tự trước class lock, revalidate. Không rely vào in-memory lock giữa replica.
- Migration dữ liệu cũ: giữ nguyên strike và lịch sử, tạo báo cáo số member đang bị chặn theo rule cũ; không tự áp thêm 7 ngày từ ngày deploy. Đề xuất chuyển tiếp: nếu thời điểm strike thứ ba còn trong 7 ngày thì tạo restriction đến đúng thời điểm thứ ba +7d; nếu đã qua thì không khóa mới, đánh dấu bộ strike đã tiêu thụ hoặc migration marker. Xác nhận mapping trên backup, tránh phạt lại; ghi audit migration. Không tự ghi lịch sử giả.
- Files: `booking/app/strikes.py`, `models.py`, `schemas.py`, `classes.py`, `waitlist.py`, `class_attendance.py`, worker, `frontend/src/booking.tsx`, migrations, tests. Giữ endpoint `GET /api/bookings/me/strikes` tương thích; thêm fields không phá client.

### Acceptance

- Strike ngày 01, 03, 05/12: nếu thứ ba ghi nhận 05/12 09:00 thì khóa đến 12/12 09:00 giờ Việt Nam. 12/12 08:59:59 bị chặn, đúng 09:00 được đặt nếu đủ quyền dù 3 strike cũ chưa hết 30 ngày. 2 strike không khóa; strike hết hạn đúng boundary không tính.
- Race 2 request tạo strike, repeat completion, scheduler restart, correction, đảo trạng thái: không double penalty. Đảo strike triggering revoke active restriction đúng; khách vẫn vào gym và điểm danh booking đã xác nhận.

## 4. GF202/GF203 — Quyền lợi đặt lớp theo gói (P0)

### Nguồn dữ liệu

- Membership sở hữu `Plan`: thêm `booking_advance_days`, `max_future_bookings` và nếu cần `allows_waitlist`. Snapshot vào Subscription khi mua, renew hoặc add-on. Ràng buộc Basic không có lớp thì 0/0; gói có lớp giới hạn dương. Giá, duration và quyền lợi cũ phải giữ. API CRUD gói và preview mua trả quyền lợi; không sửa snapshot của subscription đã kích hoạt khi Admin đổi Plan.
- Migration: thêm fields nullable rồi backfill dựa theo mapping gói có kiểm soát. Với gói cũ chưa phân loại, báo cáo và yêu cầu quyết định, không tự giảm quyền lợi đã bán. Có thể dùng entitlement legacy tường minh cho hợp đồng cũ, không áp giới hạn mới hồi tố. Gói demo Standard/Premium mới phải đúng 7/3 và 14/5; Basic 0/0. Chỉ set NOT NULL sau backfill nếu mọi giá trị đã xác định.
- `services/membership/app/subscriptions.py::get_eligibility`, `subscription_eligibility` trả kết quả gồm subscription_id, begins/ends_at, checked_at, quyền lớp, cửa sổ, cap, version; `services/booking/app/eligibility.py::ensure_eligible` trả typed entitlement thay vì chỉ None, validate toàn bộ. Cả quyền lớp và hiệu lực bao phủ từ bắt đầu đến kết thúc lớp. Không lấy entitlement từ gói chưa trả tiền, không trust browser. Khi có add-on, chọn quyền hợp lệ theo rule Membership xác định, không cộng nhiều quota một cách tùy ý.

### Thực thi

- `class.starts_at <= db_now + advance_days*24h`, đồng thời starts_at > now và class.ends_at <= entitlement.ends_at. Hạn đúng boundary được phép. Gói đã mua cho tương lai chỉ cho phép đặt lớp nằm trong khoảng hiệu lực, nhưng phải có thanh toán xác nhận và chính sách công bố; giữ logic hiện tại nếu phù hợp. Booking API revalidate snapshot thời gian/status/cap sau khi lock, kiểm tra thay đổi schedule.
- Cap tính toàn bộ BOOKED chưa diễn ra + ACTIVE HOLD chưa hết hạn của member (không tính cùng hold hai lần khi chuyển CONFIRMED, không tính WAITING thuần, không tính cancelled/completed/no-show/released). Waiting không chiếm suất nhưng join cũng cần điều kiện đủ cap ở thời điểm join; nếu full cap khi đến lượt, bỏ qua/đóng entry có lý do và thông báo, không phạt. Hạn mức áp dụng trên tất cả lớp khác nhau, không chỉ mỗi class. Lịch đã bắt đầu không tính là future, giữ logic conflict hiện tại.
- Tái sử dụng lock theo member trước lock class, transaction lock để count và insert/convert atomically; kiểm tra capacity `BOOKED/ATTENDED có giữ suất + ACTIVE HOLD` theo giai đoạn. Chống 2 request vào 2 class cùng lúc vượt cap và 2 user giành ghế cuối. Promotion FIFO phải kiểm tra quyền/cap/strike lại dưới lock; confirm hold loại trừ hold hiện tại khỏi count; không giữ lock DB trong lúc gọi HTTP liên service nếu tránh được; lấy snapshot eligibility rồi revalidate và fail closed với dữ liệu mâu thuẫn. Ghi giới hạn nhất quán của distributed snapshot, không claim ACID xuyên DB.
- Khi khách hết hạn/gói bị thu hồi hoặc đổi lịch, revalidate ở thời điểm confirm/check-in; nếu gym không còn có thể cung cấp dịch vụ, Staff xử lý lịch và thông báo, không strike khách do lỗi hệ thống. Không tự hủy booking đã trả quyền nếu chưa có chính sách rõ.
- Response codes ví dụ `BOOKING_ADVANCE_LIMIT`, `FUTURE_BOOKING_LIMIT`, `MEMBERSHIP_BENEFIT_REQUIRED`, `BOOKING_RESTRICTED`; kèm data an toàn limit/current/available_at. UI plan card, booking dashboard, upgrade preview hiển thị giới hạn và số suất còn lại. Không chỉ disable button.
- Files: Membership `models.py`, `schemas.py`, `plans.py`, `subscriptions.py`, `seed.py`, `payment_events.py`; Booking `eligibility.py`, `classes.py`, `waitlist.py`, `schemas.py`, `models.py`; `frontend/src/commerce.tsx`, `booking.tsx`, `overview.tsx`.

### Acceptance

Basic bị từ chối API dù bypass UI; Standard đặt trước đúng 7 ngày thành công nhưng +1s bị từ chối; Premium 14 ngày; Standard có 3 suất, request thứ 4 fail; Premium 5. Hủy 1 suất giải phóng quota, hold hết hạn giải phóng quota, confirm hold không double count. Hai request parallel khi còn 1 quota chỉ một thành công, chạy trên PostgreSQL thực và 2 DB sessions. Gói không đủ hiệu lực tới end lớp bị từ chối; chỉnh Plan không đổi snapshot đã bán; service mất kết nối không cấp quyền bừa.

## 5. GF204/GF206 — Vòng đời lớp, no-show và khai thác ghế trống

### P0: tự động hoàn thành lớp

- Mở rộng `services/booking/app/waitlist_worker.py` hoặc scheduler trong cùng Booking Service/DB. Tách domain function từ `class_attendance.py::complete_class` để Staff và SYSTEM dùng chung; giữ endpoint cũ. Dùng DB time, worker polling cấu hình, index status/ends_at, batch giới hạn. Khi class SCHEDULED và now >= ends_at, tự chuyển COMPLETED, expire hold/waitlist, xử lý từng booking còn BOOKED thành NO_SHOW chỉ khi có bằng chứng lớp đã diễn ra và không có sự cố điểm danh chưa xử lý. Dùng `marked_by` nullable cho SYSTEM hoặc actor system theo schema, audit actor_role=SYSTEM; không giả danh Staff. Bảo toàn ATTENDED, CANCELLED; không thay dữ liệu lịch sử đã hoàn thành.
- Thiết kế guard chống phạt khi trainer/lớp hủy, lớp không thực sự diễn ra, kiosk/network/service gặp lỗi. Tối thiểu có Staff báo incident/đánh dấu lớp cần review, có tín hiệu attendance hợp lệ hoặc Staff xác nhận lớp đã diễn ra; thiếu bằng chứng hoặc có incident → trạng thái finalization/review riêng, không tự strike. Staff có thể xác minh attendance rồi finalize kèm lý do. Không đánh đồng không có log QR với khách vắng. Nếu toàn bộ vắng và chưa có xác nhận, đưa vào review, không phạt tự động.
- Idempotent job, restart catch-up, không lặp strike/notification; review và completion chạy cạnh tranh với kiosk scan/correction an toàn. Worker không ôm class lock rồi member lock theo thứ tự ngược. Có retry/backoff/structured log correlation_id, metrics số job due/processed/review. Nếu crash giữa job, tiếp tục được mà không mất booking. Không dùng cron bên ngoài nếu worker đã đủ.
- Lớp bị gym cancel: đóng holds/entries và booking theo semantics hiện có, không strike, notify mọi member liên quan. Reschedule có conflict/entitlement change phải thông báo và cho hủy không phạt; tránh silently đổi lịch đã mua.

### P1: giữ suất tới cutoff và standby tại phòng

Không triển khai giải phóng chỗ kiểu đơn giản rồi cho overbook. Chỉ bật `CLASS_STANDBY_RELEASE_ENABLED` sau khi thực hiện đủ điều kiện sau:

1. Normal waitlist: offer TTL 10 phút, expiry `min(now+10m, class.starts_at-15m)`; chỉ tạo online offer trước cutoff và nếu còn đủ thời gian phản hồi đã công bố. Gần giờ mở điểm danh, hết offer online phải đưa sang standby tại phòng (hoặc đóng entry theo policy đã công bố); không cấp offer vô nghĩa có vài giây. Trước cutoff, khách có thể confirm từ xa, sau cutoff chỉ Staff/kiosk xác minh có mặt. TTL/cutoff thống nhất API/UI.
2. Điểm danh mở T-15 phút. T-5 phút, Staff hoặc scheduler có bằng chứng kiosk khỏe, lớp sẽ diễn ra, khách standby thực sự có mặt và đủ entitlement mới release suất BOOKED chưa check-in. Nếu không có standby thì giữ nguyên booking; nếu kiosk lỗi/không đủ bằng chứng thì không release. Không tự release khi scan đang xử lý; transaction lock class/member nhất quán.
3. Dùng trạng thái `RELEASED_UNCLAIMED` (tên đề xuất, chọn phù hợp enum) hoặc attendance/reservation state tách riêng; lưu released_at/reason. Không xóa booking. Ghế release không tính occupied; class attendance/list/stats/constraints phải hiểu trạng thái mới. Standby xác nhận presence + được cấp chỗ atomically, theo FIFO các người có mặt; không vượt capacity. Nếu không có UI/flow standby đáng tin cậy, giữ feature flag OFF và ghi P1 deferred.
4. Người bị release có thể được nhận lại nếu còn ghế và Staff xác minh, không đẩy người đã được cấp chỗ. Không cho phép QR của booking release tự ghi ATTENDED. Đến sau cutoff hiển thị lý do, hỗ trợ quầy; no-show chỉ xác định khi kết thúc và có bằng chứng, không tạo strike ngay tại release. Nếu khách xuất hiện và bị từ chối vì gym đã cấp chỗ thì xử lý review theo chính sách đã công bố, không mặc định phạt khi lỗi gym. Không tính cả late cancellation và no-show cho một booking.
5. Quyền vào lớp trước/sau start phải nhất quán với policy đến muộn; nếu standby OFF giữ current QR window T-15 đến trước ends_at và chỉ finalization sau end. Nếu bật, xác định late arrival grace rõ ràng và không gây vượt capacity. UI hiển thị rõ trước khi đặt.

Files: `waitlist_worker.py`, `class_attendance.py`, `classes.py`, `waitlist.py` (đặc biệt `occupied_seat_count` hiện đếm status != CANCELLED), `kiosk.py`, `models.py`, `schemas.py`, `frontend/src/booking.tsx`, `kiosk.tsx`. Cập nhật migration/check constraints cho trạng thái mới, capacity report và room/trainer scheduling.

Acceptance: lớp đã end tự hoàn thành không Staff; repeat và 2 worker chỉ ghi một strike; lớp hủy không phạt; mất kiosk/không có evidence -> review; Staff sửa ATTENDED reverse strike; deadline no-show anchor ends_at; giữ sức chứa 20 dù concurrent QR + promote + confirm; stale offer không giữ chỗ; FIFO, không skip trái rule; không có standby/incident thì không release; standby có mặt nhận ghế hợp lệ, người bị release không overbook. Test boundary T-15/T-5/T, clock timezone, restart và outage.

## 6. GF205 — Add-on quyền lớp không được kéo dài gói gốc (P0)

Baseline `subscriptions.py::save_class_upgrade` ghi `upgrade_target_subscription_id`; `payment_events.py::activate_subscription` có fallback `now + duration_days` khi target hết hạn. Đây là lỗi cần sửa, không chỉ đổi UI.

- Add-on gắn đúng member và target đã trả tiền, target cho gym nhưng chưa có quyền lớp, còn hiệu lực tại activation; validate member_id, status, target entitlement, starts/ends, order snapshot, amount. Khóa member/target/subscription trong order nhất quán và xử lý event idempotent.
- Khi eligible, `starts_at=activation_now`, `ends_at=target.ends_at`, snapshot quota quyền lớp theo sản phẩm add-on (đề xuất Standard 7/3; xác nhận mapping rõ). Không cấp thêm ngày gym, không chen vào chuỗi gia hạn, không dùng add-on làm mốc kéo dài gói renewal ngoài gói gốc; kiểm tra query latest_end bỏ qua add-on nếu cần. Nếu target hết hạn/hủy/không còn hợp lệ, **không** tạo entitlement mới, không tự sửa payment thành FAILED khi tiền đã thu.
- Đề xuất thêm trạng thái fulfillment tách khỏi payment_status: `PENDING`, `FULFILLED`, `REQUIRES_REVIEW`, `RESOLVED` (điều chỉnh theo schema). Payment vẫn PAID; Membership ghi reason `ADDON_TARGET_EXPIRED`/`ADDON_TARGET_INVALID`, không có active entitlement, tạo record review có unique order/event ID, UI hiện tiền đã nhận và đang xử lý. Consumer ack sau commit lưu review, không ném retry vô hạn. Staff/Admin có quy trình review và hỗ trợ khách; hoàn tiền chỉ khi có bằng chứng giao dịch thực tế/đối soát, không tự gọi API chuyển tiền hoặc claim refunded. Nếu cần event notification dùng outbox; giữ Payment DB là nguồn trạng thái thu tiền. Thêm audit reason và correlation_id.
- Mức giá 50.000 VND đang hardcode; không tự thay giá khi sửa P0. P1 nếu còn thời gian: Admin-configured add-on product/price version, snapshot đơn giá, hiển thị còn bao nhiêu ngày và thời điểm hết hạn trước khi trả tiền. Có thể giữ fixed price nếu công bố rõ. Không tự prorate hay auto-refund. Không thay order snapshot đã phát hành.
- Files: `membership/app/subscriptions.py`, `payment_events.py`, `models.py`, `schemas.py`, `consumer.py`, `frontend/src/commerce.tsx`, `finance.tsx` (nếu cần), `test_class_upgrade.py`, `test_payment_events.py`; Payment chỉ mở rộng review contract khi cần, không sửa dữ liệu lịch sử.

Acceptance: target còn 5 ngày → add-on kết thúc đúng target; target vừa hết hạn trước event → PAID + review, không access; target sai member hoặc duplicate event không cấp quyền; retry/outbox không kích hoạt lại; renew không kéo dài do add-on; giá được snapshot. Staff không được tự cấp ngày hoặc đánh dấu hoàn tiền không evidence.

## 7. GF207/GF208 — Thông báo và chăm sóc hội viên (P1)

Mục tiêu: khách không phải liên tục mở lịch để kiểm tra suất trống, biết quyền lợi và thời điểm cần hành động. Không thêm SMS/Zalo/push provider mới trong deadline. Dùng thông báo trong app + SMTP đã có; email là kênh bổ sung, không làm thất bại transaction booking.

| Trigger | Người nhận | Nội dung/hành động | Dedup key đề xuất |
|---|---|---|---|
| Waitlist được mời | Hội viên | Lớp, giờ, cutoff, nút xác nhận/từ chối | hold_id + offered |
| Hold hết hạn/đóng | Hội viên | Lý do, có thể đặt lại nếu phù hợp | hold_id + terminal_status |
| Booking xác nhận/hủy/đổi lịch | Hội viên | Thời gian, phòng, chính sách hủy | booking_id + event/version |
| Lớp sắp diễn ra | Hội viên có booking | Nhắc trước 24h, nhắc hạn hủy trước 4h (gửi trước cutoff đủ thời gian) | booking_id + schedule_version + reminder_type |
| Gym hủy lớp | Member có booking/waitlist liên quan | Lý do, không phạt, hỗ trợ chọn lớp khác | class_id + change_version + member_id |
| Strike/restriction | Hội viên | Lý do, thời gian, mở khóa, yêu cầu kiểm tra | strike_id/restriction_id + event |
| Gói sắp hết hạn | Hội viên | 7 ngày, 3 ngày, 1 ngày; gia hạn tự nguyện | subscription_id + expiry_version + offset |
| Thanh toán thành công/review | Hội viên | Trạng thái, mã đơn, hướng dẫn hỗ trợ | order_id + state_version |

- Giữ service ownership: Booking sinh notification intents cho booking/strike; Membership cho subscription, account/consent. Tái sử dụng RabbitMQ + transactional outbox; nếu Booking chưa có outbox thì thêm local outbox tối thiểu, dispatcher/retry, event schema version và idempotent consumer trong Membership. Không ghi trực tiếp DB service khác. Không phụ thuộc SMTP khi xác nhận booking hoặc thanh toán. Consumer chỉ ack sau commit, retry giới hạn + DLQ, replay dedupe. Không gửi quá hạn lời mời; check `expires_at` trước gửi, UI luôn lấy trạng thái hold hiện tại. Không log nội dung nhạy cảm.
- Membership có `notifications` (id, member_id, type, title, body/template data, safe route, created_at, read_at, expires_at, dedup_key unique) và `notification_deliveries`/job (channel, status, attempts, next_retry_at, sent_at, error_code sanitized). Đặt unique dedup ở DB. SMTP sử dụng timeout và cấu hình hiện có; chỉ gửi sau commit. Không claim exactly-once email nếu SMTP ack mất; hạn chế trùng best-effort và ghi nhận trạng thái không chắc chắn. Nội dung email chỉ link về origin được cấu hình, không tự xác nhận booking từ GET link, không chứa token QR. Không gửi địa chỉ mail qua event nếu có thể lấy từ Membership. Chỉ gửi email verified và theo preference; phân biệt transactional và marketing, không quảng cáo tự động.
- API đề xuất `GET /api/notifications/me?limit=&offset=`, `GET /api/notifications/me/unread-count`, `POST /api/notifications/{id}/read`, `POST /api/notifications/me/read-all`; scope user server side, không leak qua IDOR. UI bell/unread badge, trang inbox, CTA về booking/purchase, trạng thái loading/error/empty và expiry. Polling vừa phải, không cần websocket. Khi offline hiển thị trạng thái cũ có nhãn, không giả xác nhận booking.
- Reminder scheduler phải recheck class/schedule/booking status, member preference và subscription validity trước tạo job. Không gửi reminder cho booking đã hủy; không spam nhắc lại sau restart. Email Gia hạn chỉ nhắc, không auto debit, không cấp gói nếu chưa có thanh toán.
- Nếu deadline ngắn, làm trước in-app waitlist offer/cancel/strike và email offer; reminder gia hạn sau, các kênh khác deferred. Tái sử dụng template/email sender trong `membership/app/auth_email.py` nhưng không lẫn action token authentication với notification jobs.

Acceptance: offer hiển thị đúng member và countdown server; 2 event cùng ID chỉ tạo một notification; email lỗi không mất booking, retry không tạo nhiều notification; hold hết hạn thì CTA không xác nhận được; no reminder booking đã hủy/đổi lịch; gói hết hạn/renew không spam; user A không đọc được inbox B; gửi test email thật đến inbox và ghi bằng chứng đã che thông tin.

## 8. GF209 — Smart Access an toàn và phù hợp phòng gym (P1)

- `services/booking/app/kiosk.py::kiosk_gym_scan` hiện xác định vào/ra theo session OPEN. Thêm mode `ENTRY`, `EXIT`, `BIDIRECTIONAL` cho thiết bị scope GYM. Migration backfill thiết bị GYM hiện có thành BIDIRECTIONAL để không phá demo; CLASS giữ scope CLASS, không được scan gym. Admin tạo/sửa mode, audit, giao diện kiosk luôn hiện cổng vào/ra; mode lấy từ thiết bị đã xác thực, không do request body tự khai.
- ENTRY: không có OPEN + đủ quyền gym -> tạo OPEN; đã OPEN -> `ALREADY_CHECKED_IN` hoặc no-op có trạng thái hiện tại, **không** check-out. EXIT: có OPEN -> đóng phiên; không có OPEN -> `NO_OPEN_SESSION`, **không** check-in. BIDIRECTIONAL giữ behavior cũ có cảnh báo/confirmation phù hợp tại quầy, debounce 10s. Giữ signed QR, exp 30s, purpose, JTI, live session, device auth, replay protection/idempotency hiện tại. Không nới auth cho mọi người chỉ để sửa EXIT.
- Phân biệt an toàn vật lý và phần mềm: GymFlow chỉ mô phỏng kiểm soát vào/ra và ghi lịch sử, không điều khiển khóa cửa thật. Không ngăn người rời phòng khi gói hết hạn, account bị khóa, kiosk mất mạng, thiết bị lỗi. Nếu QR không thể xác minh live session, Staff ghi nhận check-out thủ công sau xác minh tại quầy; không cấp access offline thiếu entitlement. Trường hợp membership service unavailable: fail closed với ENTRY; EXIT không thể xác minh thì hướng dẫn Staff ghi nhận ra, lối thoát vật lý luôn thông thoáng. Không lưu QR JWT/credential camera ở log/service-worker cache.
- Staff fallback: tra cứu mã hội viên, xác minh danh tính tối thiểu phù hợp chính sách gym, tạo check-in/out thủ công với reason + actor + source + timestamp, không bypass gói hết hạn cho ENTRY; admin sửa phiên bất thường có audit và phân quyền. Không tự sửa lịch sử bằng DELETE, tránh check-out hộ người khác. Hiện trạng OPEN ở dashboard để Staff hỗ trợ; nếu làm mật độ phòng tập, chỉ hiển thị ước tính theo OPEN và nhãn dữ liệu, không claim số người vật lý chính xác; không lộ danh sách member cho khách.
- Files: `booking/app/kiosk.py`, `attendance.py`, `models.py`, `schemas.py`, `frontend/src/kiosk.tsx`, `pass.tsx`, `overview.tsx`, `test_kiosk.py`, `test_operations.py`, migration. Verify API device scope và gateway; giữ session auth/CSRF/device revoke hiện có.

Acceptance: scan ENTRY hai lần (QR mới sau 10s) không tự checkout; EXIT lần hai không tạo checkin; GYM/CLASS scope sai bị từ chối; QR hết hạn/replay/tamper bị từ chối; device revoked bị từ chối; 2 kiosk scan đồng thời không tạo 2 OPEN; hết gói vẫn hỗ trợ ghi nhận ra; phone hết pin/camera lỗi có fallback Staff; kiosk không truy cập được admin API.

## 9. GF210 — Minh bạch quyền lợi, UI/UX và hỗ trợ khách (P1)

- Tạo điều khoản sử dụng bản demo, chính sách hủy/no-show, waitlist, gói/giá/hạn, quyền truy cập, cách liên hệ hỗ trợ và privacy notice. Không tự nhận tuân thủ pháp luật hoặc tạo nội dung pháp lý doanh nghiệp chưa duyệt. Ghi rõ điều khoản demo cần chủ phòng gym xác nhận trước thương mại. Consent phiên bản: `policy_version`, `accepted_at`, `member_id`, source; server ghi nhận sau affirmative action, áp dụng khi đăng ký email/Google mới và khi policy thay đổi trọng yếu; khách cũ không tự động bị đánh dấu đã đồng ý, hiển thị yêu cầu đọc/chấp nhận trước giao dịch mới; không cản quyền truy cập/thoát hoặc lịch sử đã mua một cách vô lý. Không yêu cầu consent marketing để sử dụng dịch vụ.
- Trong plan/checkout: giá tổng VND, duration, ngày hiệu lực dự kiến, quyền lớp, max future/cửa sổ booking, điều khoản add-on, hạn đơn. Khi thanh toán chưa xác nhận, hiện pending và hướng dẫn, không cấp gói trên client. Review/late/unmatched payment có thông tin tra cứu mã đơn; Admin có hàng đợi review, lý do, bằng chứng, trạng thái; không tự động hoàn tiền giả.
- Trong booking: rõ số ghế/hold, quyền gói, thời hạn hủy, waitlist position ước tính, deadline offer; khi bị giới hạn hiện reason và thời điểm mở khóa, khi lỗi có retry an toàn. Khi hủy muộn có xác nhận trước hành động, không tạo strike chỉ vì mở dialog. Lịch của tôi có Upcoming/History/Waitlist, filter hợp lý, hiển thị ATTENDED/NO_SHOW/CANCELLED và giải thích. Booking bị gym đổi/hủy phải có notice và quyền hủy không phạt theo policy.
- Member dashboard: thẻ hội viên QR dễ mở, gói hiện tại, quota, lịch gần nhất, thông báo, nút renew. Admin/Staff: dashboard class due, review/no-show correction, outstanding payment, device health, abnormal sessions. Không thêm chart với số giả. Trainer/room quản lý hiện có giữ nguyên; PT booking riêng chưa thuộc scope.
- Responsive 360/390/768/desktop, keyboard focus, contrast, nút scan dễ dùng, thông báo trạng thái không chỉ dựa vào màu; loading, empty, network error; timezone hiển thị nhất quán. PWA offline chỉ cache static shell phù hợp; không cache auth/payment/QR/private avatar/member APIs; hành động thay đổi dữ liệu cần mạng và phản hồi server. Logout xóa cache dữ liệu riêng tư nếu có. Test hai vai trò đăng nhập thay nhau trên máy dùng chung.
- Files: `membership/app/accounts.py`, `schemas.py`, `models.py`, `frontend/src/session.tsx`, `commerce.tsx`, `booking.tsx`, `overview.tsx`, `pass.tsx`, `components.tsx`, `main.tsx`, `pwa.ts`, service worker hiện có. Kiểm tra API routes trong Caddy và RBAC.

## 10. Tích hợp ngoài và nghiệm thu có bằng chứng (GF211/GF212/GF213, P0)

### Chuẩn bị

- Kiểm tra `compose.yaml`, overrides Firebase hiện có, `.env` đã khôi phục, Caddyfile, healthchecks. Chạy `docker compose -f compose.yaml -f compose.firebase.yaml -f compose.booking-firebase.yaml config --quiet` nếu tên file đúng workspace; xác minh `docker compose ... ps`; không in `config` đầy đủ chứa secrets. Kiểm tra base URLs/allowed origins, SMTP TLS và credentials path được mount đúng. Nếu localhost:8080/8081 không đáp ứng, sửa local trước khi tạo tunnel.
- Dùng HTTPS cho website 8080 và webhook 8081; callback chỉ public endpoint cần thiết, không mở DB/MQ/internal endpoints/dev tools. Quick Tunnel URL có thể thay đổi; update SePay dashboard webhook, `APP_WEB_BASE_URL`, allowed origins, OAuth authorized JavaScript origins theo URL thực sự chạy. Không dùng URL callback cho Google Login. Nếu Google không chấp nhận domain, test Google trên localhost đã đăng ký hoặc domain HTTPS thuộc quyền quản lý; ghi blocker, không fake login. Không đưa secret hoặc callback URL ephemeral vào tài liệu public. Khi kết thúc demo có thể đóng tunnel. Chỉ public demo sau khi rotate credentials đã chia sẻ và có data test.

| Kịch bản | Bước nghiệm thu | PASS thực tế cần có |
|---|---|---|
| SePay Test mode | Hội viên mua gói; tạo order VietQR; kích giao dịch mô phỏng từ Dashboard đúng mã/số tiền; webhook Internet vào cổng 8081 | Dashboard delivery success, backend xác minh HMAC, order PAID, outbox/consumer kích hoạt đúng 1 subscription; không chuyển tiền thật |
| SePay ngoại lệ | duplicate, sai HMAC, sai amount/account/code, late, replay | Không cấp quyền sai; review audit; duplicate không tạo subscription thứ hai; dùng test fixture nội bộ khi Dashboard không hỗ trợ |
| Google | Origin đã đăng ký, tài khoản thật do người dùng tự chọn; popup/GIS callback backend xác minh | Đăng nhập thật, đúng role/member; không lộ ID token; không auto-link theo email; test lỗi cancel, expired, origin mismatch |
| SMTP | Đăng ký email test -> nhận verify link, reset password -> nhận link | Hộp thư thực sự nhận; link HTTPS đúng origin, one-use/expiry; token cũ bị vô hiệu; không chỉ SMTP NOOP |
| Firebase | Upload/thay/xóa member avatar và trainer avatar, RBAC, invalid MIME/size | Object thật trong bucket, ảnh hiển thị lại; xóa đúng, không public object ngoài policy; không lộ private key |
| QR/PWA | Mở website HTTPS trên điện thoại, cài PWA nếu browser hỗ trợ; kiosk webcam laptop scan QR động | Check-in, class attendance, check-out thật; camera permission/error; QR exp/replay; scan log đã redacted |

Các mục cần tương tác Google/SePay Dashboard, inbox, điện thoại thật phải có người dùng hỗ trợ. Agent không được giả thao tác người dùng hoặc claim PASS chỉ từ Playwright mock. Nếu thiếu quyền, ghi BLOCKED, hướng dẫn tối thiểu để user thực hiện và tiếp tục các bài test không phụ thuộc. Bằng chứng chỉ lưu screenshot đã che token, email/PII, QR, mã nhạy cảm; không copy toàn `.env` hoặc credentials.

## 11. Thiết kế kỹ thuật chung và chất lượng dữ liệu

- Migrations additive, Alembic riêng từng service; đọc heads thực tế, backup/restore test trên DB copy, upgrade fresh và v2.0.0 -> v2.0.1, kiểm tra số dòng/tổng tiền/trạng thái lịch sử, rollback plan nếu migration lỗi. Không dùng `Base.metadata.create_all` để thay thế migrations production; không downgrade mất dữ liệu. Seed idempotent, không reset production volume. Nếu thêm enum/check constraint, xử lý dữ liệu legacy trước khi enforce.
- Dùng DB time UTC; unique/index/FK trong cùng service; không cross-database foreign key/join. API internal authenticated bằng token hiện có và typed contracts; không expose internal endpoint qua Caddy. Timeouts/fail-closed với eligibility; transaction outbox và retry/recovery, consumer dedupe unique event ID; version schema tương thích cũ. Không giữ lock DB qua SMTP/HTTP/RabbitMQ khi tránh được. Thứ tự lock thống nhất (member trước class, sorted UUID khi nhiều member), revalidate class/hold state sau lock; dùng PostgreSQL tests thay SQLite giả concurrency. Mọi API thay đổi trạng thái phải kiểm tra ownership/RBAC, CSRF khi cookie auth, rate limit đúng chỗ, audit/correlation ID. Không thêm distributed transaction giả hoặc claim exactly-once cross-service.
- Cập nhật OpenAPI, API error envelope hiện có và `docs/03-hop-dong-api-su-kien.md`; mô tả event version, producer, consumer, dedup key, payload tối thiểu, delivery semantics. Ví dụ event đề xuất `booking.waitlist.offered`, `booking.class.cancelled`, `booking.restriction.created`, `membership.addon.review_required`; chọn tên khớp convention source. Không đổi contract cũ mà không compatibility path.
- Bảo toàn code auth hiện tại: RS256, refresh rotation, revoke, verify email, Google challenge/token verification, password reset, role checks; kiểm thử regression, không thay auth vì tiện demo. Không nới CSP/CORS wildcard/disable TLS/HMAC để qua test. Không nhận amount, role, entitlement, state do client tự khai. Redact log, rate limit, không log raw payment/body chứa PII hoặc QR JWT. Không auto refund khi chưa có cơ chế thật.

## 12. Test matrix bắt buộc

Tạo hoặc mở rộng test hiện có: Booking `test_booking.py`, `test_waitlist.py`, `test_kiosk.py`, `test_operations.py`, `test_hardening.py`; Membership `test_class_upgrade.py`, `test_payment_events.py`, `test_schema_upgrade.py`, `test_account_management.py`, `test_auth_sessions.py`, `test_purchase_methods.py`; Payment `test_sepay.py`, `test_payment_postgres.py`, `test_reconciliation.py`. Đọc fixture setup để dùng DB test riêng; không chạy reset vào DB người dùng.

| TC | Scenario | Expected |
|---|---|---|
| STR-01 | 2 strike trong 30 ngày | Không khóa |
| STR-02 | Strike thứ ba | Restriction đúng 7 ngày; gym vẫn vào |
| STR-03 | Boundary expiry 7 ngày, strike cũ còn 30 ngày | Được đặt lại, không tái phạt |
| STR-04 | Reverse strike triggering/repeat event | Revoke đúng, audit, không double penalty |
| STR-05 | Hủy đúng 4h và 3h59m59s | Không phạt / 1 strike tương ứng |
| STR-06 | 2 worker hoặc 2 request đồng thời | Một restriction, không reuse strike |
| ENT-01 | Basic direct API/Waitlist/confirm | Từ chối quyền lớp |
| ENT-02 | Standard 7d/3, Premium 14d/5 | Boundary đúng, UI khớp server |
| ENT-03 | 2 bookings song song khi còn 1 quota | Chỉ 1 thành công |
| ENT-04 | Hold expires/confirm/cancel | Giải phóng quota, không double count |
| ENT-05 | Plan thay đổi / gói hết hạn trong lớp | Snapshot giữ nguyên; quyền sai bị chặn |
| WAIT-01 | Lớp đầy, FIFO, ghế cuối race | Không vượt capacity, thứ tự đúng |
| WAIT-02 | Offer expired/declined / restricted user | Offer tiếp, không phạt expiry |
| WAIT-03 | Trùng lịch hoặc hết entitlement sau join | Không cấp hold/confirm sai; notice |
| CLS-01 | Lớp diễn ra, end passed, không Staff click complete | Scheduler hoàn thành, strike người vắng đủ evidence |
| CLS-02 | Lớp gym hủy, đổi lịch hoặc incident | Không phạt sai, review/notice |
| CLS-03 | Worker restart / correction race | Idempotent; ATTENDED không bị overwrite |
| CLS-04 | Standby OFF/on có guard, release cạnh tranh scan | Không mất chỗ oan, không overbook |
| ADD-01 | Target còn hiệu lực / hết hạn trước event | End đúng target / PAID + review không entitlement |
| ADD-02 | Duplicate event, target sai member, renewal | Không cấp sai hoặc kéo dài gói |
| KSK-01 | ENTRY lặp, EXIT lặp, wrong device scope | Không đảo chiều sai |
| KSK-02 | QR expired, replay, revoked device, 2 scans | Reject đúng, chỉ một open session |
| KSK-03 | Phone hết pin, Membership offline, exit | Staff fallback, egress an toàn |
| NTF-01 | Offer duplicate, retry, SMTP down | 1 in-app notice, booking không fail |
| NTF-02 | Reminder stale, unread IDOR | Không spam/cross-member leak |
| PAY-01 | SePay Test Dashboard / HMAC / duplicate | End-to-end thật; 1 activation |
| PAY-02 | CASH, review, under/over/late, historic VNPay | Không regression, không thu tiền thật |
| AUTH-01 | Verify/reset/Google/refresh reuse/RBAC | Session đúng, token an toàn |
| EXT-01 | Firebase 2 roles, PWA mobile webcam | Nghiệm thu thực tế hoặc ghi BLOCKED |
| MIG-01 | Fresh DB + upgrade copy v2.0.0 | Data/migrations đúng, không mất dữ liệu |
| REC-01 | RabbitMQ down, consumer down, retry/DLQ/replay | Phục hồi, không xử lý lặp |

Chạy các tests theo hướng dẫn repo và `scripts/verify_release.ps1` sau khi xem script có thao tác destructive hay không. Nếu cần run riêng, dùng `scripts/demo.py smoke`, `verify_cash.py`, `verify_operations.py`, `verify_recovery.py`, `verify_migrations.py` trên môi trường test phù hợp; ghi rõ tham số, service names và exit codes. Frontend build/typecheck/lint theo package.json, browser E2E cho Member/Admin/Staff/Kiosk, desktop và mobile. Không giảm test count để đạt xanh. Kết quả cũ 125/125 + 20/20 chỉ baseline tham khảo, không reuse làm báo cáo phiên bản mới.

## 13. Lộ trình 30/11–07/12/2026 và Definition of Done

| Giai đoạn | Deadline nội bộ | Deliverables |
|---|---|---|
| G0 Baseline | 30/11 | Kiểm tra source/branch/compose config, backup, baseline tests, xác minh env không sửa, backlog cụ thể |
| G1 Entitlement & penalty | 30/11–01/12 | GF201–203: migrations, API, locking, UI, tests P0 |
| G2 Class & add-on | 01–02/12 | GF204–205: scheduler/review, add-on fulfillment, migration, regression |
| G3 Customer experience | 02–03/12 | GF206–210 theo thứ tự notification offer, kiosk mode, policy UI; standby chỉ khi đủ guard, có thể deferred |
| G4 Integration & QA | 03–04/12 | GF211–214: external acceptance, concurrency, recovery, migration, code freeze |
| G5 Final release | 05–06/12 | Báo cáo/slide, sơ đồ, release notes, source ZIP sạch, diễn tập 3 kịch bản |
| Nộp bài | 07/12 | Release ổn định, evidence, blocker/deferred trung thực |

Phân công đề xuất cho nhóm 3: thành viên A Membership/entitlement/add-on/auth; B Booking/strike/scheduler/waitlist/kiosk; C Payment integration, frontend/customer UX, QA & release. Cả nhóm review API contracts và test cross-service. Không tự ý đổi phân công chính thức. P0 bắt buộc trước code freeze; nếu P1 chưa đủ an toàn thì tắt feature flag/ghi deferred, không cố bật demo lỗi. P2 không triển khai: multi-branch, PT 1-1, freeze membership, referral, AI, biometric, auto debit, auto refund và IoT physical gate; chỉ mô tả roadmap.

Definition of Done:

- [ ] GF201–205 đúng chính sách và migration, tests có boundary/race/recovery.
- [ ] P1 hoàn thành hoặc deferred minh bạch, UI và API không mâu thuẫn.
- [ ] Không regression auth, payment CASH/SePay, membership, booking, Firebase, QR/PWA.
- [ ] Dữ liệu lịch sử, DB volumes, cấu hình `.env` và credentials không bị xóa hoặc thay thế.
- [ ] External acceptance có evidence PASS thật hoặc BLOCKED rõ người cần thao tác; không gọi sản phẩm production-ready khi còn test mode/blocker.
- [ ] `docs/gymflow-2-business-hardening-progress.md` ghi từng ID, code files/migration, test commands/results, decision và blocker; cập nhật `docs/gymflow-2-progress.md`, API/Event contracts, README, release notes v2.0.1.
- [ ] Sơ đồ architecture 3 services, ERD mới, Use Case, Sequence: purchase SePay -> outbox -> activation; direct booking entitlement/lock; waitlist offer; strike->restriction; scheduler/review; kiosk entry/exit; addon exception. Báo cáo/slide phải phản ánh đúng tính năng thực sự có, không ghi P1 deferred là đã hoàn thành.
- [ ] Dùng `scripts/package_release.py` (kiểm tra exclusion) tạo `deliverables/GymFlow-v2.0.1-source.zip` hoặc version đã thống nhất. Không chứa `.env`, `.secrets/`, `.git/`, JSON private keys, *.pem private, dumps, node_modules, .venv, dist/cache, archive cũ hoặc log có PII; giữ `.env.example` placeholder, dependencies lock, migrations, scripts, tests, docs. Scan nội dung archive và filename; không tự xóa backup/workspace secrets. Tạo checksum SHA256 và verify extract vào thư mục mới; setup reproducible với test credentials do người dùng cấp.

## 14. Prompt khởi động (dành cho người dùng copy vào Antigravity)

> Hãy đọc toàn bộ `GymFlow_2.0_RealWorld_Business_Hardening_Antigravity.md` trong thư mục gốc. Đây là đặc tả hardening mới nhất dựa trên sản phẩm GymFlow v2.0.0 đã hoàn thành. Bắt đầu G0, kiểm tra source và môi trường hiện có, sau đó trực tiếp sửa GF201–205 P0, kiểm thử và tiếp tục GF206–215 theo thứ tự ưu tiên. `.env` đã được khôi phục, chỉ kiểm tra, không ghi đè. Giữ nguyên ba Microservices, dữ liệu, Firebase, auth, SePay Test mode, CASH, QR và PWA. Không xóa volume, không commit secrets, không giả kết quả. Chỉ yêu cầu tôi hỗ trợ khi cần tương tác bên ngoài, quyền truy cập hoặc quyết định ảnh hưởng dữ liệu/quyền lợi đã bán. Cập nhật `docs/gymflow-2-business-hardening-progress.md`, chạy regression và tạo release sạch. Deadline 07/12/2026. Không dừng ở kế hoạch: hãy trực tiếp triển khai, build, test và báo cáo evidence thực tế.

---

**Phạm vi xác minh của tài liệu:** dựa trên mã nguồn và tài liệu trong ZIP mới nhất, không phải kết quả chạy lại ứng dụng. Chính sách chuyển tiếp strike, quota add-on, trạng thái fulfillment, notifications, standby feature flag và consent version là đề xuất triển khai chi tiết; chủ phòng gym/nhóm cần xác nhận trước áp dụng thương mại. Chưa có xác nhận quyền truy cập dịch vụ ngoài hoặc môi trường thật. Không có giá trị credentials trong tài liệu này.
