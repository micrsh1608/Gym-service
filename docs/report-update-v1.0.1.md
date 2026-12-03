# Nội dung cập nhật Báo cáo Word (`GymFlow-Bao-Cao.docx`) & Slide bảo vệ (`GymFlow-Bao-Ve.pptx`) — Phiên bản v1.0.1

> **Ghi chú công cụ (minh bạch)**: Môi trường hiện tại không cài đặt `python-docx`, `python-pptx` hoặc LibreOffice (`soffice`) để chỉnh sửa và kiểm định trực quan file nhị phân `.docx`/`.pptx`. Nhằm tránh làm hỏng định dạng/bố cục của `deliverables/GymFlow-Bao-Cao.docx` và `deliverables/GymFlow-Bao-Ve.pptx`, hai tệp gốc được giữ nguyên vẹn và toàn bộ nội dung thay thế/bổ sung cho **GymFlow v1.0.1** được chuẩn hóa sẵn theo đúng từng chương và từng slide bên dưới để chép trực tiếp trước buổi nộp/bảo vệ.

---

## Phần A · Nội dung cập nhật cho `deliverables/GymFlow-Bao-Cao.docx`

### 1. Chương Tổng quan & Phạm vi đề tài (Cập nhật v1.0.1)
- **Phiên bản**: GymFlow v1.0.1 — Business Hardening & Final QA (nâng cấp tương thích ngược từ v1.0.0 RC1).
- **Kiến trúc**: 3 business microservices (**Membership**, **Payment**, **Booking & Attendance**), React/Vite/TypeScript, FastAPI, 3 PostgreSQL database riêng biệt, RabbitMQ (Transactional Outbox + Idempotent Consumer + DLQ), Caddy Gateway 2 cổng (`8080` ứng dụng, `8081` callback-only cho VNPay).
- **Năng lực vận hành phòng gym đã hoàn thiện trong v1.0.1**:
  1. Đối soát **VNPay QueryDR 2.1.0** có xác minh chữ ký nối `|` 15 trường, rate limit cooldown, đồng bộ khóa `FOR UPDATE` với IPN và ghi nhận xử lý ngoại lệ đối soát (không có nút ép `PAID` thủ công).
  2. Phục hồi lượt mua chưa liên kết đơn (`/resume`) khi gián đoạn mạng giữa Membership và Payment.
  3. Bảo vệ nghiệp vụ gói tập: cấm mở bán gói không có quyền vào phòng gym ở cả UI, API và DB constraint (`ck_plans_active_benefits`).
  4. Xem trước kỳ hạn dự kiến và cảnh báo gia hạn nối tiếp (`/preview`) trước khi tạo đơn.
  5. Quản lý phòng tập (`training_rooms`) gắn với lớp nhóm, khóa tất định chống trùng phòng + trùng HLV đồng thời và kiểm tra sức chứa.
  6. Phát hiện phiên tập mở quá hạn (`stale`) và đóng bất thường theo 2 chế độ (`ADMIN_KNOWN_TIME` / `ADMIN_UNKNOWN_TIME` — không bịa giờ ra).
  7. Admin hiệu chỉnh điểm danh lớp (`ATTENDED <-> NO_SHOW`) kèm lý do bắt buộc và audit log.
  8. Bảo mật & Kiểm toán: rate limit đăng nhập bền vững trong PostgreSQL (`login_rate_limits`), Admin cấp lại mật khẩu tạm thu hồi JWT tức thời, và bảng nhật ký kiểm toán nguyên tử ở cả 3 service.
  9. Vận hành Tài chính & Hồ sơ hợp nhất không join xuyên DB: tìm giao dịch theo mã hội viên `GF...`, thống kê thu tiền mặt theo nhân viên, hiển thị backlog đối soát toàn thời gian.

### 2. Chương Thiết kế cơ sở dữ liệu (Cập nhật bảng & Migration Heads)
- **Membership** (`0004_plans_security_audit`): bổ sung constraint `ck_plans_active_benefits`, bảng `login_rate_limits` và `membership_audit_logs`.
- **Payment** (`0005_querydr_review_audit`): bổ sung `provider_transaction_date`, `last_reconciled_at`, `last_reconcile_outcome` trên `payment_attempts`; `source`, `resolution_status`, `resolved_at`, `resolved_by`, `resolution_note`, `resolution_evidence_ref` trên `payment_review_records`; và bảng `payment_audit_logs`.
- **Booking** (`0006_sessions_rooms_audit`): bổ sung `closed_at`, `closure_kind`, `closed_by`, `closure_reason` + constraint `ck_attendance_closure_state` trên `attendance_records`; bảng `training_rooms` + `gym_classes.room_id`; và bảng `booking_audit_logs`.
- *(Chèn lại 3 sơ đồ ERD và 2 sơ đồ Sequence mới từ `docs/02-thiet-ke-nen-tang.md`.)*

### 3. Chương Kiểm thử, Nghiệm thu & Giới hạn (Thay bảng số liệu RC1)
- **Tổng số bài test tự động backend**: **110/110 PASS** (`51` Membership pytest + `26` Payment pytest + `4` Payment PostgreSQL concurrency + `29` Booking PostgreSQL unittest).
- **Tổng số kịch bản tích hợp live qua Caddy**: **27/27 PASS** (`8` smoke, `3` CASH, `5` vận hành, `4` phục hồi outage, `7` hardening v1.0.1).
- **Schema & Restart Persistence**: `alembic check` 0 drift trên cả 3 DB; nâng cấp từ RC1 bảo toàn 100% dữ liệu cũ; **DEP03** restart toàn stack giữ nguyên 100% số hàng ở cả 3 DB.
- **Kiểm thử trình duyệt thực tế (Browser QA)**: Thực hiện end-to-end đầy đủ cho cả 3 vai trò (Member, Staff, Admin) ở cả desktop `1280x800` và mobile `390x844` với **0 console errors**, **0 failed HTTP 4xx/5xx**, và đã khắc phục triệt để 2 lỗi UX phát hiện trong quá trình kiểm thử (`NEW-08`).
- **Hạng mục phụ thuộc hạ tầng ngoài (`BLOCKED_EXTERNAL`)**: `FB01`/`FB02` (Firebase Storage thật) và `DEP04` (VNPay Sandbox merchant + IPN/QueryDR thật) chưa chạy trên môi trường thật do thiếu credentials; toàn bộ adapter, chữ ký và kiểm tra bảo mật đã được kiểm chứng đầy đủ bằng test offline/mock.

---

## Phần B · Nội dung cập nhật cho `deliverables/GymFlow-Bao-Ve.pptx` (9 Slides)

| Slide | Tiêu đề đề xuất | Nội dung chính cập nhật cho v1.0.1 |
| --- | --- | --- |
| **1** | GymFlow v1.0.1 — Hệ thống quản lý phòng gym kiến trúc Microservices | Điền tên trường, môn học SOA, danh sách thành viên, giảng viên hướng dẫn; mốc phiên bản **v1.0.1 — Business Hardening & Final QA** |
| **2** | Phạm vi nghiệp vụ thực tế & 3 vai trò | Một phòng tập duy nhất; Admin / Staff / Member (HLV không đăng nhập); bổ sung quản lý phòng tập, xem trước gia hạn nối tiếp, đóng phiên quên check-out & kiểm toán |
| **3** | Kiến trúc tổng thể & Database-per-Service | 3 service (Membership, Payment, Booking), 3 PostgreSQL DB riêng, Caddy 2 cổng (`8080` app, `8081` callback-only), RabbitMQ Outbox/Consumer, UI hợp nhất không join xuyên DB |
| **4** | Bảo vệ nghiệp vụ Gói tập, Mua/Gia hạn & Bảo mật | Chặn mở bán gói không có quyền gym (`ck_plans_active_benefits`), xem trước gia hạn `/preview`, phục hồi đơn treo `/resume`, rate limit đăng nhập bền vững (PG) & Admin reset mật khẩu thu hồi JWT |
| **5** | Thanh toán Tiền mặt, VNPay QueryDR 2.1.0 & Đối soát | CASH 1 biên nhận + thống kê thu theo nhân viên; VNPay IPN + **Admin QueryDR 2.1.0** (ký nối `|` 15 trường, khóa `FOR UPDATE` chống phát trùng event, không ép `PAID`), backlog đối soát toàn thời gian |
| **6** | Vận hành Lớp nhóm, Phòng tập & Ra/Vào phòng gym | `training_rooms` chống trùng lịch phòng & HLV đồng thời; hiệu chỉnh điểm danh Admin có audit; phát hiện phiên `stale` & đóng bất thường `ADMIN_UNKNOWN_TIME` không bịa giờ ra |
| **7** | Độ tin cậy phân tán & Kiểm toán 3 service | Kết quả `verify_recovery.py` (gián đoạn RabbitMQ, Consumer, DLQ, fail-closed khi Membership dừng), `DEP03` restart giữ nguyên 100% DB rows, bảng audit nguyên tử ở cả 3 service |
| **8** | Kết quả Kiểm thử v1.0.1 & Minh bạch phạm vi ngoài | **110/110 test backend**, **27/27 tích hợp live**, **0 drift Alembic**, **Browser QA 3 vai trò (0 lỗi console/HTTP, mobile 390px)**; nêu rõ 3 ca `BLOCKED_EXTERNAL` (`FB01`, `FB02`, `DEP04`) |
| **9** | Demo trực tiếp 3 vai trò & Hỏi đáp | Luồng demo live: Admin (Phòng tập/Gói/Tài chính/Audit) → Member (Preview/Mua/Đặt lớp) → Staff (Thu ngân/Biên nhận/Check-in/Đóng phiên bất thường) |
