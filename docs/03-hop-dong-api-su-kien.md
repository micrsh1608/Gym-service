# GymFlow · Hợp đồng API và sự kiện v1

Đặc tả dùng để ba nhóm công việc phát triển và kiểm thử song song. Các route, DTO và mã lỗi dưới đây là thiết kế v1. Các ví dụ sử dụng UUID và dữ liệu giả. Lịch phân công và ranh giới service nằm trong [Kế hoạch 14 ngày](01-ke-hoach-14-ngay.md) và [Thiết kế nền tảng](02-thiet-ke-nen-tang.md).

## Quy ước chung

- JSON dùng `snake_case`. ID dùng UUID. Mốc thời gian dùng RFC 3339 UTC. `local_date` là ngày địa phương theo `Asia/Ho_Chi_Minh` ở phía server. `amount_vnd` là số nguyên dương bằng đơn vị VND. Client không gửi số tiền khi mua gói hoặc mở checkout.
- `Authorization: Bearer <access_token>` dành cho người dùng. Membership ký RS256 và kiểm tra tài khoản tại lúc đăng nhập. Mỗi service xác minh chữ ký, `iss=gymflow-membership`, `aud=gymflow-api`, `sub` là UUID, `exp` và `role` thuộc `MEMBER`, `STAFF`, `ADMIN`. Khóa riêng chỉ nằm ở Membership. Khi thay vai trò hoặc vô hiệu hóa tài khoản, access token đã cấp có thể còn hiệu lực đến `exp`. Dùng TTL 30 phút cho demo và kiểm thử giới hạn này.
- API nội bộ kiểm tra `X-Service-Token` theo cặp service và quyền trên route. Membership được tạo đơn ở Payment. Booking được kiểm tra điều kiện ở Membership. Gateway bỏ header nội bộ trên yêu cầu từ ngoài và chỉ định tuyến `/api/auth`, `/api/plans`, `/api/subscriptions`, `/api/profile`, `/api/members`, `/api/payments`, `/api/classes`, `/api/bookings`, `/api/attendance` đến service sở hữu. `/internal/*` chỉ hoạt động trên mạng Compose. JWT người dùng không cấp quyền nội bộ.
- Gateway tạo hoặc chuẩn hóa `X-Correlation-ID`. Các service truyền ID này qua REST và event. Response lỗi trả cùng giá trị trong `error.correlation_id`. Log chỉ ghi ID, route, trạng thái, thời gian và sự kiện nghiệp vụ cần thiết. Lược bỏ mật khẩu, token, chữ ký và query callback khỏi log.
- Danh sách có `items`, `limit`, `offset`, `total` cho tập kết quả đã lọc. Mặc định `limit=20`, tối đa 100, `offset=0`. Dùng thứ tự xác định và UUID làm khóa phụ khi thời gian trùng nhau. Dữ liệu riêng tư tra theo ID trả `404` nếu tài nguyên thuộc người khác, kể cả khi ID hợp lệ.
- Service cung cấp `GET /health` trả `200` khi tiến trình sống và `GET /ready` trả `200` khi database đã sẵn sàng, `503` nếu chưa sẵn sàng. Trạng thái RabbitMQ theo dõi riêng cho consumer và worker. Một lần gián đoạn broker vẫn cho phép Payment ghi Outbox.

Lỗi ứng dụng có một cấu trúc ổn định. `details` là mảng tùy chọn theo field để frontend hiển thị validation.

```json
{
  "error": {
    "code": "MEMBERSHIP_REQUIRED",
    "message": "Hội viên cần gói có hiệu lực vào thời điểm yêu cầu.",
    "correlation_id": "b0db4bdc-b885-43ab-b360-6b116dbe9ad4"
  }
}
```

| HTTP | Mã ứng dụng | Khi trả về |
| --- | --- | --- |
| 400 | `IDEMPOTENCY_KEY_REQUIRED`, `INVALID_PAYMENT_RETURN` | Thiếu khóa bắt buộc hoặc Return không qua xác minh |
| 401 | `AUTH_REQUIRED`, `INVALID_CREDENTIALS`, `INVALID_TOKEN`, `INVALID_SERVICE_TOKEN` | Thiếu hoặc sai xác thực |
| 403 | `FORBIDDEN`, `MEMBERSHIP_REQUIRED` | Vai trò hoặc điều kiện tập không phù hợp |
| 404 | `RESOURCE_NOT_FOUND` | Tài nguyên không tồn tại, không thuộc người gọi hoặc route Mock bị tắt |
| 409 | `EMAIL_TAKEN`, `PLAN_UNAVAILABLE`, `CLASS_FULL`, `CLASS_UNAVAILABLE`, `ALREADY_BOOKED`, `ALREADY_CHECKED_IN`, `PAYMENT_NOT_CHECKOUTABLE`, `PAYMENT_REVIEW_REQUIRED`, `IDEMPOTENCY_CONFLICT`, `ORDER_ALREADY_EXISTS` | Trạng thái hoặc dữ liệu hiện tại xung đột |
| 413 | `AVATAR_TOO_LARGE` | Ảnh vượt 5 MiB |
| 415 | `INVALID_AVATAR_TYPE` | Định dạng ảnh không nằm trong JPEG, PNG, WebP hoặc không giải mã được |
| 422 | `VALIDATION_ERROR` | Sai kiểu, thiếu field, dữ liệu ngoài miền hoặc có field ngoài schema ghi |
| 503 | `PAYMENT_UNAVAILABLE`, `MEMBERSHIP_UNAVAILABLE`, `STORAGE_UNAVAILABLE` | Tạm thời không xác minh hoặc xử lý được qua dependency |

Service giữ nguyên cấu trúc lỗi trên khi chuyển lỗi validation của FastAPI. IPN dùng định dạng phản hồi của VNPay.

## Membership

| Method và route | Ai được dùng | Request và response chính |
| --- | --- | --- |
| `POST /api/auth/register` | Công khai | `{email,password,display_name}` → `201 User`; luôn tạo `MEMBER` |
| `POST /api/auth/login` | Công khai | `{email,password}` → `200 {access_token,token_type,expires_in,user}` |
| `GET /api/profile/me` | Đã đăng nhập | `200 User` |
| `PATCH /api/profile/me` | Chủ hồ sơ | `{display_name}` → `200 User` |
| `GET /api/members` | `ADMIN`, `STAFF` | `q` tùy chọn theo tên/email, danh sách `User` có phân trang |
| `GET /api/members/{member_id}` | `ADMIN`, `STAFF` | `200 User` của hội viên |
| `PATCH /api/members/{member_id}` | `ADMIN` | `{display_name?,is_active?}` → `200 User`; chỉ áp dụng tài khoản `MEMBER` |
| `PUT /api/profile/me/avatar` | Chủ hồ sơ | `multipart/form-data` trường `file` → `200 {avatar_url}` |
| `GET /api/profile/me/avatar` | Chủ hồ sơ | `200` nội dung ảnh và MIME; `404` nếu chưa có |
| `DELETE /api/profile/me/avatar` | Chủ hồ sơ | `204`, có thể gọi lại |
| `GET /api/members/{member_id}/avatar` | `ADMIN`, `STAFF` | `200` ảnh của hội viên hoặc `404` |
| `GET /api/plans` | Công khai | `200` danh sách `Plan` đang bán; `include_inactive=true` chỉ dành cho `ADMIN` |
| `POST /api/plans` | `ADMIN` | `{name,amount_vnd,duration_days,is_active}` → `201 Plan` |
| `PATCH /api/plans/{plan_id}` | `ADMIN` | Ít nhất một field có thể ghi → `200 Plan` |
| `DELETE /api/plans/{plan_id}` | `ADMIN` | Ngừng bán → `204`; giữ gói và lịch sử đã bán |
| `POST /api/subscriptions/purchases` | `MEMBER` | `{plan_id}`, header `Idempotency-Key` → `201 Purchase`; replay thành công trả `200` |
| `GET /api/subscriptions/me` | `MEMBER` | `200` danh sách `Purchase` của chủ tài khoản |
| `GET /api/subscriptions/me/{purchase_id}` | `MEMBER` | `200 Purchase` của chủ tài khoản. `404` nếu không thấy hoặc thuộc người khác. Dùng để theo dõi kích hoạt. |
| `GET /internal/members/{member_id}/eligibility?at=…` | Booking | `200 Eligibility` kể cả khi hội viên không hợp lệ |

`User` gồm `id`, `email`, `display_name`, `role`, `is_active`, `avatar_url` có thể null. `Plan` gồm `id`, `name`, `amount_vnd`, `duration_days`, `is_active`. Việc đổi giá hoặc thời lượng chỉ ảnh hưởng lượt mua mới. API kiểm tra giá nhân 100 vẫn nằm trong dải 12 chữ số của VNPay PAY. Email được chuẩn hóa trước khi lưu và tra cứu. Mật khẩu được hash và lược bỏ khỏi response. `avatar_url` là đường dẫn API được bảo vệ. Frontend tải ảnh có kèm Bearer token và thu hồi object URL tạm khi rời màn hình. Backend kiểm tra nội dung thật của ảnh, tạo object key theo UUID phía server và cập nhật con trỏ metadata sau khi tải lên thành công. [Kiểu dữ liệu VNPay PAY](https://sandbox.vnpayment.vn/apis/docs/thanh-toan-pay/pay.html).

`POST /api/subscriptions/purchases` nhận `plan_id` và đọc `member_id` từ JWT. Gia hạn dùng cùng endpoint. Membership giữ snapshot tên, giá và thời lượng. Ví dụ response trước khi thanh toán thành công.

```json
{
  "id": "2d63b327-5c7d-4c52-8904-d3768d8df552",
  "plan_id": "45d40fee-ccef-4184-92bf-08546f700df1",
  "plan_name": "Gói 30 ngày",
  "amount_vnd": 300000,
  "currency": "VND",
  "duration_days": 30,
  "status": "PENDING_PAYMENT",
  "starts_at": null,
  "ends_at": null,
  "payment_order_id": "d4e1f1ba-a55f-45e1-bf55-5c1453447c84"
}
```

`status` nhận `PENDING_PAYMENT`, `SCHEDULED`, `ACTIVE`, `EXPIRED`. Ba trạng thái sau được suy ra từ khoảng hiệu lực đã thanh toán `[starts_at, ends_at)`. Gói đang có hiệu lực được gia hạn từ `ends_at` của chuỗi gói đã cấp. Đơn thất bại có thể tiếp tục hiện là `PENDING_PAYMENT` trong Membership. UI đọc Payment để báo thất bại đối với đơn đó. Khi Payment đã `PAID` và sự kiện đang chờ xử lý, UI hiện “Đã thanh toán · đang kích hoạt”.

`Eligibility` gồm `member_id`, `eligible`, `reason`, `checked_at`, `subscription_id` có thể null, `ends_at` có thể null. `reason` gồm `ELIGIBLE`, `MEMBER_NOT_FOUND`, `MEMBER_INACTIVE`, `NO_VALID_SUBSCRIPTION`. `at` bắt buộc là thời điểm Booking muốn kiểm tra. `checked_at` bằng thời điểm `at` đã chuẩn hóa. Booking gửi giờ bắt đầu lớp khi đặt chỗ và giờ server khi check-in. Lỗi timeout hoặc `5xx` trả `503 MEMBERSHIP_UNAVAILABLE` ở Booking và giao dịch không ghi dữ liệu.

### Tạo đơn một lần và khôi phục lỗi mạng

1. Client tạo một `Idempotency-Key` UUID trước khi gửi, dùng lại key đó cho cùng lượt mua khi timeout hoặc `503`. Nút xác nhận cho lượt mua mới tạo key mới.
2. Membership áp ràng buộc duy nhất theo `member_id + idempotency_key`. Cùng key, cùng `plan_id` dùng lại subscription và snapshot đã lưu. Cùng key, khác `plan_id` trả `409 IDEMPOTENCY_CONFLICT`. Lưu subscription trước khi gọi Payment để phục hồi được khi crash.
3. Membership gọi `POST /internal/payment-orders` với key là UUID subscription. Payment áp ràng buộc duy nhất trên `subscription_id` và lưu fingerprint DTO. Lặp cùng key và DTO trả lại đơn hiện có. Cùng key khác DTO trả `409 IDEMPOTENCY_CONFLICT`. Một yêu cầu với key khác cho cùng subscription trả `409 ORDER_ALREADY_EXISTS`.
4. Nếu Membership chưa nhận phản hồi Payment, trả `503 PAYMENT_UNAVAILABLE`. Khi gọi lại, Membership hoàn tất liên kết đơn đang có. Nếu đơn chưa liên kết, `GET /api/subscriptions/me` hiện `payment_order_id=null`. Frontend giữ key của lượt mua đang chờ qua lần tải lại trang để người dùng thử lại. Nếu event đến trong lúc liên kết chưa được lưu, consumer có thể gắn `payment_order_id` từ event sau khi khóa subscription và đối chiếu snapshot.

## Payment

| Method và route | Ai được dùng | Request và response chính |
| --- | --- | --- |
| `POST /internal/payment-orders` | Membership | Header `Idempotency-Key`, DTO snapshot → `201 PaymentOrder`; replay trả `200` |
| `GET /api/payments/me` | `MEMBER` | `200` danh sách đơn của chủ tài khoản |
| `GET /api/payments/{id}` | Chủ đơn | `200 PaymentOrder` |
| `POST /api/payments/{id}/checkout` | Chủ đơn | Body rỗng → `200 {payment_order_id,provider,checkout_url,expires_at}` |
| `GET /api/payments/vnpay/return` | VNPay chuyển hướng trình duyệt | Callback query → `303` tới `{APP_WEB_BASE_URL}/payments/{id}/result` khi xác minh thành công, `400` nếu sai |
| `GET /api/payments/vnpay/ipn` | VNPay server | Callback query → JSON `{RspCode,Message}` theo protocol |
| `POST /api/payments/{id}/mock/confirm` | Chủ đơn Mock trong dev/test | `{outcome}` với `SUCCESS`, `FAILURE` hoặc `TIMEOUT` → `200 PaymentOrder` |

Đăng ký route tĩnh như `/api/payments/me` và `/api/payments/vnpay/*` trước route UUID `/{id}`. `POST /internal/payment-orders` nhận chính xác snapshot sau.

```json
{
  "subscription_id": "2d63b327-5c7d-4c52-8904-d3768d8df552",
  "member_id": "8254cd4f-e8fe-4256-9357-4a6e835b0844",
  "plan_id": "45d40fee-ccef-4184-92bf-08546f700df1",
  "amount_vnd": 300000,
  "currency": "VND"
}
```

`PaymentOrder` gồm `id`, các field snapshot trên, `provider`, `status`, `created_at`, `paid_at` có thể null. Provider nhận `VNPAY` hoặc `MOCK`, được chọn ở Payment lúc tạo đơn và lưu cố định. Status nhận `PENDING`, `PAID`, `FAILED`. `FAILED` chỉ dùng khi có kết quả thất bại đã xác minh và kết thúc. Timeout, giao dịch chưa rõ kết quả hoặc bất nhất thông tin giữ `PENDING` để đối soát. UI đọc trạng thái từ endpoint của chủ đơn. Nếu chờ quá thời gian polling, hiển thị “Đang chờ xác nhận” và cho tải lại.

Checkout khóa hàng đơn và tạo một attempt theo chính sách P0. Lần gọi lại khi attempt còn hạn trả cùng URL. Đơn `PAID` hoặc `FAILED` trả `409 PAYMENT_NOT_CHECKOUTABLE`. Attempt hết hạn với kết quả chưa rõ trả `409 PAYMENT_REVIEW_REQUIRED`. Giao dịch thử với kết quả thất bại dứt điểm có thể bắt đầu lại từ lượt mua mới. Thiết kế attempt riêng giúp mở rộng sau khi có quy tắc đối soát và retry đã kiểm chứng.

### VNPay Sandbox 2.1.0

- Adapter sinh `vnp_TxnRef` duy nhất cho attempt, có thể dùng UUID hex. Tham số gồm `vnp_Amount=amount_vnd*100`, `vnp_CurrCode=VND`, `vnp_Command=pay`, `vnp_Version=2.1.0`, `vnp_CreateDate`, `vnp_ExpireDate`, `vnp_TmnCode`, `vnp_ReturnUrl`, `vnp_OrderInfo`, `vnp_OrderType`, `vnp_Locale` và `vnp_IpAddr`. Hai mốc thời gian gửi VNPay ở GMT+7 theo `yyyyMMddHHmmss`. URL và merchant lấy từ cấu hình server. Thiếu cấu hình VNPay trả `503 PAYMENT_UNAVAILABLE`. Lấy IP khách từ kết nối hoặc header do proxy tin cậy thiết lập. Tạo chuỗi tham số theo thứ tự và cách URL-encode được tài liệu 2.1.0 quy định trước khi ký HMAC-SHA512. Mức 300.000 VND thành `30000000`. [Tài liệu PAY 2.1.0](https://sandbox.vnpayment.vn/apis/docs/thanh-toan-pay/pay.html), [Hướng dẫn checksum](https://sandbox.vnpayment.vn/apis/docs/chuyen-doi-thuat-toan/changeTypeHash.html).
- Return và IPN đọc query đa giá trị để phát hiện field `vnp_*` lặp trước khi chuẩn hóa. Kiểm tra HMAC, merchant, tham chiếu, số tiền và các trường bắt buộc của callback. So sánh digest bằng hàm constant-time và bỏ `vnp_SecureHash` khỏi chuỗi xác minh. IPN xét cả `vnp_ResponseCode` và `vnp_TransactionStatus`. Chỉ kết quả `00` trên cả hai trường được ghi `PAID`. Return xác minh xong chỉ chuyển về giao diện để đọc trạng thái đã lưu, ngay cả khi callback browser có mã thành công. `APP_WEB_BASE_URL` là origin tuyệt đối tin cậy từ cấu hình server. Ghép UUID đơn đã tra trong DB vào đường dẫn cố định để trình duyệt về đúng frontend, kể cả khi Return đến qua tunnel chỉ dành cho callback. [Tài liệu PAY 2.1.0](https://sandbox.vnpayment.vn/apis/docs/thanh-toan-pay/pay.html).
- IPN tra `txn_ref` để xác định đơn rồi khóa hàng order trước, attempt sau, đọc lại trạng thái dưới khóa. Dùng cùng thứ tự khóa ở checkout, IPN, mock và đối soát. Ràng buộc `txn_ref` duy nhất và unique theo provider cho mã giao dịch nhà cung cấp đủ điều kiện lưu. Ghi kết quả xác minh và bản ghi Outbox trong cùng transaction khi chuyển `PAID`. Callback hợp lệ lặp trả mã `02` sau khi thấy kết quả đã ghi. Khi kết quả chưa xác định, lưu thông tin đối soát và giữ `PENDING`. Nếu bổ sung QueryDR, dùng schema và chuỗi ký riêng, chỉ áp dụng kết quả đã xác minh qua cùng đường ghi trạng thái idempotent của IPN. [Tài liệu QueryDR](https://sandbox.vnpayment.vn/apis/docs/truy-van-hoan-tien/querydr%26refund.html).

| IPN `RspCode` | Ý nghĩa phía GymFlow |
| --- | --- |
| `00` | Đã commit cập nhật hợp lệ của giao dịch, gồm cả kết quả thất bại đã xác minh |
| `01` | Tham chiếu giao dịch không tồn tại |
| `02` | Giao dịch đã xác nhận trước đó |
| `04` | Số tiền không khớp snapshot |
| `97` | Chữ ký hoặc danh tính merchant không hợp lệ |
| `99` | Payload thiếu field bắt buộc, kết quả chưa thể xác nhận hoặc lỗi xử lý |

Ví dụ body IPN có HTTP `200` và `Content-Type: application/json`. IPN kiểm tra giá trị `RspCode` để quyết định retry theo đặc tả. [Quy tắc IPN và retry](https://sandbox.vnpayment.vn/apis/docs/chuyen-doi-thuat-toan/changeTypeHash.html).

```json
{"RspCode":"00","Message":"Confirm Success"}
```

### Mock dành cho dev/test

Các tùy chọn Mock chỉ bật khi cả `APP_ENV` thuộc `development` hoặc `test` và `PAYMENT_PROVIDER=MOCK`. Route xác nhận kiểm tra Bearer token, quyền chủ đơn, provider cố định của đơn và attempt do checkout tạo. `SUCCESS` và `FAILURE` dùng cùng đường cập nhật nghiệp vụ như kết quả đã xác minh. `TIMEOUT` giữ `PENDING` để mô phỏng tình huống chưa có kết quả. Kết quả và lịch sử gắn nhãn “Thanh toán mô phỏng”. Trong cấu hình công khai cho HTTPS callback, gateway từ chối route Mock và chỉ cho phép hai đường callback VNPay được công khai.

## Booking và Attendance

| Method và route | Ai được dùng | Request và response chính |
| --- | --- | --- |
| `GET /api/classes` | Công khai | `from`, `to` UTC tùy chọn theo `starts_at`, phân trang; danh sách lớp `SCHEDULED` |
| `GET /api/classes/{id}` | Công khai | `200 GymClass`; lớp `CANCELLED` chỉ hiện với `ADMIN` hoặc `STAFF` |
| `POST /api/classes` | `ADMIN`, `STAFF` | `{name,instructor,starts_at,ends_at,capacity}` → `201 GymClass` |
| `PATCH /api/classes/{id}` | `ADMIN`, `STAFF` | Ít nhất một field có thể ghi → `200 GymClass` |
| `DELETE /api/classes/{id}` | `ADMIN`, `STAFF` | Hủy lớp và các booking còn hiệu lực → `204` |
| `POST /api/classes/{id}/book` | `MEMBER` | Body rỗng → `201 Booking` |
| `DELETE /api/classes/{id}/book` | `MEMBER` | Hủy chỗ của chủ tài khoản trước giờ bắt đầu → `204`; đã hủy thì `204`, chưa từng đặt thì `404` |
| `GET /api/classes/{id}/bookings` | `ADMIN`, `STAFF` | `200` danh sách booking của lớp |
| `GET /api/classes/stats` | `ADMIN` | P1, `from`, `to` UTC theo giờ bắt đầu lớp → `200 {scheduled_class_count,booked_count}` |
| `GET /api/bookings/me` | `MEMBER` | `200` lịch sử booking của chủ tài khoản, kèm `gym_class` với tên, huấn luyện viên, giờ bắt đầu/kết thúc và trạng thái lớp |
| `POST /api/attendance/check-in` | `ADMIN`, `STAFF` | `{member_id}` → `201 Attendance` |
| `GET /api/attendance/me` | `MEMBER` | `200` lịch sử check-in của chủ tài khoản |
| `GET /api/attendance` | `ADMIN`, `STAFF` | `date`, `member_id` tùy chọn, `200` danh sách phân trang |

`GymClass` gồm `id`, `name`, `instructor`, `starts_at`, `ends_at`, `capacity`, `booked_count`, `status`. `status` nhận `SCHEDULED` hoặc `CANCELLED`. `Booking` gồm `id`, `class_id`, `member_id`, `status`, `booked_at`, `cancelled_at` có thể null. `status` nhận `BOOKED` hoặc `CANCELLED`. `Attendance` gồm `id`, `member_id`, `staff_id`, `checked_in_at`, `local_date`. Đăng ký route thống kê trước route UUID của lớp. Dashboard dùng số liệu lớp trong khoảng `[from, to)` và `total` từ endpoint hội viên hoặc điểm danh theo quyền.

- `capacity>0` và `ends_at>starts_at`. Lớp mới bắt đầu trong tương lai. Khi còn booking hiệu lực, từ chối đổi giờ bằng `409 CLASS_UNAVAILABLE`. Khi giảm sức chứa, kiểm tra giá trị mới không dưới số chỗ đang giữ. Hủy lớp trước giờ bắt đầu và hủy chỗ trong cùng transaction.
- Booking chỉ ghi sau khi Membership xác minh điều kiện. Khóa hàng lớp trong PostgreSQL khi kiểm tra trạng thái lớp, đếm chỗ, thêm/hủy chỗ hoặc cập nhật sức chứa. Nếu thời gian lớp thay đổi sau khi hỏi Membership, trả `409 CLASS_UNAVAILABLE` để UI tải lại lịch và người dùng xác nhận giờ mới. Dùng unique index theo `class_id, member_id` cho trạng thái `BOOKED`. Hai request cho chỗ cuối tạo đúng một booking. Kiểm tra đã đặt trước khi kiểm tra lớp đầy để hai request cùng hội viên trả một `201` và một `409 ALREADY_BOOKED`. Luồng hủy chỗ tìm booking theo cả lớp và chủ tài khoản lấy từ JWT.
- Check-in hỏi Membership theo thời điểm thực tế. Dùng `UNIQUE(member_id, local_date)` theo giờ Việt Nam để chặn hai lượt cùng ngày, kể cả khi request đồng thời. `staff_id` lấy từ `sub` của người thao tác. Đây là lượt vào phòng gym, áp dụng cả ngày không có lớp.

## Event `payment.succeeded` v1

Payment phát event sau khi xác nhận thành công. Cấu hình RabbitMQ đề xuất `gymflow.events` exchange kiểu topic, routing key `payment.succeeded`, queue durable `membership.payment-succeeded` và dead-letter queue `membership.payment-succeeded.dlq`. Publisher và consumer khai báo topology tương thích. Queue phải đã bind trước lần publish đầu để event giữ được khi consumer chưa chạy.

```json
{
  "event_id": "50290434-668c-4f74-8a32-b3a121afe689",
  "event_type": "payment.succeeded",
  "schema_version": 1,
  "occurred_at": "2026-11-29T03:05:01Z",
  "correlation_id": "b0db4bdc-b885-43ab-b360-6b116dbe9ad4",
  "data": {
    "payment_order_id": "d4e1f1ba-a55f-45e1-bf55-5c1453447c84",
    "subscription_id": "2d63b327-5c7d-4c52-8904-d3768d8df552",
    "member_id": "8254cd4f-e8fe-4256-9357-4a6e835b0844",
    "plan_id": "45d40fee-ccef-4184-92bf-08546f700df1",
    "amount_vnd": 300000,
    "currency": "VND",
    "provider": "MOCK",
    "paid_at": "2026-11-29T03:05:00Z"
  }
}
```

| Bước | Hợp đồng xử lý |
| --- | --- |
| Ghi | Payment khóa đơn, cập nhật `PAID` và lưu payload Outbox trong một transaction. Unique theo `event_id` và `payment_order_id + event_type`. `event_id` sinh một lần và giữ nguyên khi retry. |
| Phát | Worker lấy bản ghi đến hạn bằng cơ chế khóa an toàn cho nhiều worker. Dùng message persistent, `message_id=event_id`, publish mandatory, chờ broker confirm và kiểm tra unroutable trước khi ghi `published_at`. Lỗi giữ nguyên record để retry theo backoff có mức trần. |
| Nhận | Membership xác minh phiên bản, kiểu dữ liệu và đối chiếu order, subscription, member, plan, số tiền, đơn vị tiền với bản ghi của mình. Trong một transaction, khóa tài khoản theo `member_id`, cập nhật khoảng hiệu lực và ghi `processed_events.event_id` duy nhất. Event trùng hoặc subscription đã được cấp từ cùng đơn được ACK idempotent. |
| Khôi phục | ACK sau commit. Lỗi tạm thời như database offline được thử lại với backoff. Lỗi schema, phiên bản chưa hỗ trợ hoặc sai snapshot đưa vào DLQ để điều tra. Nếu dùng queue retry riêng, chỉ ACK bản tin gốc sau khi publish bản retry nhận broker confirm. Giữ `event_id` khi replay. |

Giao nhận theo mô hình at-least-once. Publisher có thể gửi lặp nếu process dừng giữa hai bước broker confirm và ghi `published_at`. Consumer có thể nhận lại cùng event nếu mất kết nối sau commit. Transaction và khóa duy nhất bảo đảm mỗi đơn hợp lệ cấp quyền tập một lần.

## Điều kiện khóa hợp đồng

- Membership và Payment chạy chung bộ fixture với cùng UUID, snapshot, header idempotency và event. Xác nhận mua lặp không sinh đơn mới. Payment thành công trước khi Membership online phải được tiêu thụ sau khi service lên lại.
- Booking đọc `Eligibility` và dùng `503` khi Membership lỗi. Dùng PostgreSQL cho test đặt chỗ đồng thời và check-in trùng. Kiểm tra phân quyền cả API public, route private và callback.
- Frontend dùng `status`, `code` và provider để hiển thị. Kiểm tra các trạng thái lỗi, đang chờ xác nhận, đã thanh toán đang kích hoạt, gia hạn đã lên lịch và lớp đã hết chỗ.
- Trước khi merge thay đổi hợp đồng, cập nhật schema FastAPI `/openapi.json`, fixture JSON, type TypeScript và kiểm thử của bên gọi trong cùng đợt. Ghi rõ thay đổi event không tương thích bằng phiên bản mới.
