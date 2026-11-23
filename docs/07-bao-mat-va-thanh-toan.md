# GymFlow — Rà soát bảo mật và đối soát thanh toán

Tài liệu bàn giao mốc 03–05/12/2026. Các ca hồi quy dùng khóa và dữ liệu thử. Phạm vi VNPay của bản phát hành là Sandbox.

## Ranh giới xác thực

| Ranh giới | Cơ chế đang dùng | Kết quả cần kiểm tra |
| --- | --- | --- |
| Trình duyệt → API | Membership băm mật khẩu bằng Argon2id và phát JWT RS256 với hạn 30 phút. Mỗi service tự kiểm tra chữ ký, `iss`, `aud`, `exp`, `sub` và `role`. Payment yêu cầu đúng một Bearer token và audience `gymflow-api`. | Token thiếu, hết hạn, sai issuer hoặc audience trả `401`. Staff gọi API thanh toán của Member trả `403`. Member đọc đơn của hội viên khác trả `404`. |
| Service → service | Membership dùng `MEMBERSHIP_PAYMENT_TOKEN` để tạo order. Booking dùng `BOOKING_MEMBERSHIP_TOKEN` để hỏi eligibility. Hai luồng dùng credential riêng. Payment chỉ nhận đúng một header `X-Service-Token` và so sánh giá trị theo thời gian hằng. | JWT hội viên gửi trực tiếp tới internal API thiếu credential service trả `401`. Gateway từ chối đường dẫn `/internal/*` và lược `X-Service-Token` khỏi request từ bên ngoài. |
| Callback VNPay → Payment | Gateway callback chỉ định tuyến `GET` cho Return và IPN. Payment kiểm tra HMAC-SHA512, mã merchant, tham chiếu và số tiền snapshot trước khi đọc hoặc ghi kết quả. Response callback đặt `Cache-Control: no-store` và `Referrer-Policy: no-referrer`. | Return hợp lệ điều hướng tới origin đã cấu hình, chưa đổi trạng thái. IPN sai chữ ký hoặc sai số tiền giữ nguyên đơn. Hai IPN đồng thời chỉ tạo một event thành công. [Đặc tả VNPay PAY 2.1.0](https://sandbox.vnpayment.vn/apis/docs/thanh-toan-pay/pay.html) |
| Checkout Mock → Payment | Provider cố định theo order. API xác nhận Mock yêu cầu đúng chủ đơn và chỉ hoạt động trong `development` hoặc `test` với `PAYMENT_PROVIDER=MOCK`. | Lịch sử hiển thị `MOCK`. Route xác nhận trả `404` ngoài môi trường được phép. Cổng callback công khai chỉ có hai route VNPay. |

JWT đã cấp có thể còn hiệu lực đến hết 30 phút kể cả sau khi tài khoản bị vô hiệu hóa. Frontend lưu phiên trong `sessionStorage` để duy trì luồng chuyển hướng thanh toán. Payment chỉ nạp khóa công khai RSA tối thiểu 2048 bit. Một lỗi đọc hoặc định dạng khóa trả `503`, còn token không hợp lệ trả `401`. [Cách PyJWT xác minh claims](https://pyjwt.readthedocs.io/en/2.10.1/api.html)

## Bí mật và cấu hình phát hành

- Chạy `python scripts/setup_dev.py` để sinh `.env` và cặp JWT cục bộ nếu chưa có. `git check-ignore -v -- .env .secrets/jwt-private.pem .secrets/firebase-admin.json` xác minh quy tắc ignore. `git ls-files -- .env .secrets` kiểm tra các tệp nhạy cảm đã được Git theo dõi. Không in nội dung `.env`, khóa riêng, DSN hay biến chứa token vào log và báo cáo.
- JWT private key được mount cho Membership. Payment và Booking dùng public key. Các database có tài khoản riêng. `VNPAY_HASH_SECRET` dùng cho adapter Payment. Đường dẫn Firebase service account nằm ngoài source hoặc trong `.secrets` và Compose override chỉ mount cho Membership.
- Khi nghiệm thu Sandbox với tài khoản được cấp, đặt `PAYMENT_PROVIDER=VNPAY`, `VNPAY_TMN_CODE`, `VNPAY_HASH_SECRET` và URL Return HTTPS. `APP_WEB_BASE_URL` phải trỏ về origin frontend của môi trường demo. Payment chỉ tạo checkout tới endpoint Sandbox chính thức. Nếu thiếu cấu hình xác thực hoặc URL Return không hợp lệ, checkout trả `503 PAYMENT_UNAVAILABLE` và không tạo attempt. Dùng cổng callback 8081 làm đích tunnel dành riêng cho Return/IPN. [Thiết lập tích hợp PAY](https://sandbox.vnpayment.vn/apis/docs/thanh-toan-pay/pay.html)
- Payment ghi log theo route, HTTP status và `correlation_id`. Log callback lược query string, chữ ký và dữ liệu ngân hàng. Khi đối chiếu giữa service, dùng `correlation_id`, `payment_order_id` và `event_id` với dữ liệu mẫu.

## Đối soát giao dịch chưa rõ kết quả

1. Tra `payment_orders.status` theo order ID. `PAID` chỉ xuất hiện sau IPN được xác minh hoặc Mock thành công trong môi trường thử. Nếu frontend báo đã thanh toán và gói còn chờ, đối chiếu `outbox_events.published_at` và `processed_events.event_id` ở service tương ứng trước khi kết luận mất dữ liệu.
2. Với đơn VNPay `PENDING`, lấy số tiền snapshot, `txn_ref`, thời điểm tạo attempt, trạng thái và mã callback gần nhất bằng truy vấn chỉ đọc trong README Payment. Checkout hết hạn trả `PAYMENT_REVIEW_REQUIRED`. Callback bị đảo, đáng ngờ, mâu thuẫn hoặc có mã giao dịch đã được ghi ở đơn khác được giữ chờ đối soát. [Truy vấn vận hành Payment](../services/payment/README.md#giao-dịch-vnpay-chờ-đối-soát)
3. Khi nhóm có quyền truy cập merchant Sandbox, đối chiếu theo `txn_ref`, `amount_vnd` và thời điểm tạo attempt. QueryDR có schema và chữ ký riêng, dùng giờ GMT+7 từ lúc tạo attempt. Bản phát hành ghi nhận kết quả qua IPN đã xác minh. Ghi nhận trường hợp cần kiểm tra trong biên bản, giữ nguyên trạng thái cho đến khi có kết quả có thể xác minh. [Đặc tả QueryDR](https://sandbox.vnpayment.vn/apis/docs/truy-van-hoan-tien/querydr%26refund.html)

## Bằng chứng hồi quy

Chạy `python -m pytest -q` trong `services/payment`. Kết quả cục bộ của lượt rà soát là 13 đạt và 2 bỏ qua do chưa cấp DSN PostgreSQL cho tiến trình kiểm thử. Các ca bổ sung kiểm tra credential trùng, JWT sai claim/hết hạn, cấu hình khóa lỗi, URL checkout, bảo mật header callback và giữ trạng thái đơn. Hai ca PostgreSQL chạy riêng theo README Payment, sử dụng schema tạm cho callback lặp và hai đơn tranh cùng mã giao dịch. [Cách chạy kiểm thử Payment](../services/payment/README.md#kiểm-thử)

Bản nghiệm thu 29/11–02/12 đã chạy hai ca PostgreSQL và thử phục hồi qua PostgreSQL/RabbitMQ thật trong Compose. Các ca VNPay sử dụng callback có chữ ký kiểm thử. Nghiệm thu merchant Sandbox và Firebase Cloud phụ thuộc cấu hình dịch vụ được cấp. [Biên bản nghiệm thu giai đoạn trước](06-trien-khai-29-11-den-02-12.md#nghiệm-thu-trên-stack-riêng)
