# GymFlow v1.0.1 · Báo cáo kiểm thử chi tiết (QA-01 → QA-26)

- **Ngày thực thi**: 27/11/2026
- **Môi trường kiểm thử**: Windows 11 + Docker Desktop (Linux containers, PostgreSQL 16, RabbitMQ 3, Caddy 2, Python 3.12, Node 22)
- **Project kiểm thử cô lập**: `gymflow-final-verify-a1b2c3d4` (cổng `18150` / `18151`, không chạm stack `gymflow` chính và không xóa backup `.secrets/pre-final-backup-20261126-163550`)

## 1. Tóm tắt số liệu thực thi thực tế

| Bộ kiểm thử | Lệnh chạy | Số ca / Nhóm | Exit code | Kết quả |
| --- | --- | --- | --- | --- |
| Alembic Schema Drift Check | `docker compose -p gymflow-final-verify-a1b2c3d4 exec -T <svc> alembic check` (×3) | 3/3 services | 0 | **PASS** |
| Idempotent Seed (×2) | `app.seed` + `scripts/demo.py seed-classes` (2 lượt) | 2/2 lượt | 0 | **PASS** |
| Membership pytest | `pytest -q -p no:cacheprovider tests` (container `gymflow-membership`) | **51 passed** | 0 | **PASS** |
| Payment pytest | `pytest -q -p no:cacheprovider tests/test_payment.py tests/test_payment_migrations.py tests/test_reconciliation.py` | **26 passed** | 0 | **PASS** |
| Payment PostgreSQL concurrency | `PAYMENT_TEST_DATABASE_URL=$DATABASE_URL PYTHONPATH=/app python /tmp/gymflow-test-payment.py -v` | **4 passed** | 0 | **PASS** |
| Booking PostgreSQL unittest | `BOOKING_TEST_DATABASE_URL=$DATABASE_URL PYTHONPATH=/service python -m unittest discover -s /service/tests -v` | **29 passed** | 0 | **PASS** |
| Live Integration (`smoke`, `cash`, `ops`, `recovery`) | `demo.py smoke`, `verify_cash.py`, `verify_operations.py`, `verify_recovery.py` | **20/20 PASS** | 0 | **PASS** |
| Live v1.0.1 Gateway Hardening | `verify_hardening_live.py http://127.0.0.1:18150` | **7/7 PASS** | 0 | **PASS** |
| Caddy Config Validate | `caddy validate --config /etc/caddy/Caddyfile` | Valid | 0 | **PASS** |
| DEP03 Restart Persistence | `docker compose stop` → `up -d --no-build --wait` + so sánh row counts 3 DB | 100% khớp | 0 | **PASS** |
| Frontend TypeScript + Vite Build | `cd frontend && npm run build` | 0 lỗi TS/Vite | 0 | **PASS** |
| Real Browser QA (Member, Staff, Admin + 390px) | Trình duyệt thực tế tại `http://127.0.0.1:18150` (2 lượt: full E2E + re-verify UX fix) | 0 console/HTTP errors | 0 | **PASS** |
| External Cloud / Sandbox (`FB01`, `FB02`, `DEP04`) | Yêu cầu credentials Firebase thật & VNPay Sandbox merchant thật | 3 ca ngoài | N/A | **BLOCKED_EXTERNAL** |

## 2. Ma trận kiểm thử chi tiết QA-01 → QA-26

| Mã QA | Nội dung kiểm tra | Bằng chứng / Ca test tương ứng | Trạng thái |
| --- | --- | --- | --- |
| **QA-01** | VNPay QueryDR request/response checksum nối `|` đúng chuẩn 2.1.0 & từ chối response sai chữ ký | `tests/test_reconciliation.py::test_querydr_checksum_vectors_and_invalid_response_signature` | **PASS** |
| **QA-02** | QueryDR xác nhận `00/00` chuyển `REVIEW -> PAID` và phát đúng 1 Outbox event `payment.succeeded` | `tests/test_reconciliation.py::test_querydr_confirmed_paid_transitions_order_and_emits_outbox` | **PASS** |
| **QA-03** | QueryDR xác nhận `00/02` (thất bại chắc chắn) chuyển attempt `FAILED`, mở đơn `PENDING` để retry bằng `txn_ref` mới | `tests/test_reconciliation.py::test_querydr_confirmed_not_paid_reopens_retry_with_new_txn_ref` | **PASS** |
| **QA-04** | QueryDR mã `91` (not found), `01` (incomplete), `04` (reversed), `07` (fraud) hoặc mất mạng giữ nguyên `REVIEW` | `tests/test_reconciliation.py::test_querydr_unknown_codes_and_outage_keep_review` | **PASS** |
| **QA-05** | Đua lệnh đồng thời QueryDR vs IPN trên PostgreSQL 16 chỉ commit `PAID` và phát đúng 1 Outbox event | `tests/test_payment_postgres.py::ConcurrentVNPayTest::test_concurrent_querydr_and_ipn_confirm_once` | **PASS** |
| **QA-06** | QueryDR báo thành công sau khi đơn đã chốt sinh `CONFLICT` + `payment_review_records(source=QUERYDR)`, không phát event lần 2 | `tests/test_reconciliation.py::test_querydr_late_success_after_closed_records_conflict` | **PASS** |
| **QA-07** | Quyền Admin-only cho `/reconcile`, cooldown rate-limit `429` + `Retry-After`, và review resolution (`ACKNOWLEDGED` / `RESOLVED_WITH_EVIDENCE` có `evidence_ref`, không ép `PAID`) | `tests/test_reconciliation.py::test_reconcile_rate_limit_review_resolution_and_all_time_backlog` | **PASS** |
| **QA-08** | Phục hồi đơn treo (`POST /subscriptions/.../resume`) tra cứu Payment trước khi tạo lại, chống tạo đơn trùng, giữ quyền RBAC Staff=CASH | `services/membership/tests/test_hardening.py::test_fix03_purchase_resume_recovery_and_rbac` | **PASS** |
| **QA-09** | Gói active không có quyền gym (`is_active=true, allows_gym=false`) bị chặn 422 ở POST/PATCH và ràng buộc DB `ck_plans_active_benefits`; bản nháp inactive được phép | `test_hardening.py::test_fix04_active_plan_requires_gym_and_migration_deactivates_legacy` + `verify_hardening_live.py` + Browser QA | **PASS** |
| **QA-10** | Xem trước mua/gia hạn nối tiếp (`/preview`) tính đúng mốc dự kiến, cảnh báo nối tiếp & cảnh báo nâng quyền lớp nhóm không tức thời | `test_hardening.py::test_fix05_purchase_and_renewal_preview` + `verify_hardening_live.py` + Browser QA | **PASS** |
| **QA-11** | Phát hiện phiên mở quá hạn (`stale_only=true`) & đóng bất thường `ADMIN_KNOWN_TIME` / `ADMIN_UNKNOWN_TIME` (không bịa `checked_out_at`/`duration_seconds`) + đua lệnh check-out vs admin close | `services/booking/tests/test_hardening.py::test_fix06_*` + `verify_hardening_live.py` + Browser QA | **PASS** |
| **QA-12** | Báo cáo tài chính tách CASH / VNPay Sandbox / Mock và giữ `review_backlog_count` toàn thời gian không bị cắt bởi bộ lọc ngày | `test_reconciliation.py` + `verify_hardening_live.py` + Browser QA | **PASS** |
| **QA-13** | Login rate limit bền vững (`login_rate_limits`) trả `429` + `Retry-After` không lộ tồn tại email; Admin reset mật khẩu thu hồi JWT tức thời & buộc đổi mật khẩu | `services/membership/tests/test_hardening.py::test_fix08_*` + `verify_hardening_live.py` + Browser QA | **PASS** |
| **QA-14** | Audit logs ở cả 3 service ghi nguyên tử trong transaction, chỉ Admin đọc (403 Staff/Member), không lộ secret | `test_hardening.py` (Membership & Booking) + `test_reconciliation.py` (Payment) + `verify_hardening_live.py` + Browser QA | **PASS** |
| **QA-15** | Quản lý phòng tập (`training_rooms`): trùng tên 409, trùng lịch phòng đồng thời 409, lớp tiếp giáp cho phép, vượt sức chứa 422/409, chặn ngừng phòng khi còn lớp sắp tới | `services/booking/tests/test_hardening.py::test_fix10_*` + `verify_hardening_live.py` + Browser QA | **PASS** |
| **QA-16** | Admin hiệu chỉnh điểm danh lớp (`ATTENDED <-> NO_SHOW`) kèm lý do & audit; Staff/Member bị 403; không sửa được `CANCELLED` | `services/booking/tests/test_hardening.py::test_fix11_*` | **PASS** |
| **QA-17** | Tra cứu Tài chính theo mã hội viên `GF...`, thống kê thu tiền mặt theo nhân viên (`cash-by-staff`) và hồ sơ chi tiết hội viên hợp nhất không join xuyên DB | `test_reconciliation.py::test_cash_by_staff_summary_and_audit` + `verify_hardening_live.py` + Browser QA | **PASS** |
| **QA-18** | Chống vô hiệu hóa HLV khi lớp đang diễn ra (`ends_at > now`, `NEW-04`) và chuẩn hóa SĐT HLV (`NEW-05`) | `services/booking/tests/test_operations.py` + `test_booking.py` (29/29 PASS) | **PASS** |
| **QA-19** | Luồng CASH end-to-end (tạo đơn, thu đồng thời 1 biên nhận, hủy an toàn, kích hoạt qua RabbitMQ) | `scripts/verify_cash.py` (3/3 PASS) + `test_two_cashiers_create_one_receipt_and_event` + Browser QA | **PASS** |
| **QA-20** | Phục hồi outage RabbitMQ, Membership Consumer, Replay/DLQ và fail-closed khi Membership API ngừng | `scripts/verify_recovery.py` (4/4 PASS) | **PASS** |
| **QA-21** | Nâng cấp schema từ RC1 lên v1.0.1 không mất dữ liệu cũ, không bịa giờ ra cho bản ghi legacy và `alembic check` 0 drift | `test_schema_upgrade.py` + `test_payment_migrations.py` + `test_rc1_upgrade_preserves_legacy_rows_and_never_invents_checkout` + `alembic check` ×3 | **PASS** |
| **QA-22** | DEP03 Restart persistence toàn bộ stack giữ nguyên 100% số bản ghi cả 3 PostgreSQL DB | `docker compose stop` → `up -d --no-build --wait` (`42 \| 14\|13\|2 \| 10\|4\|5 \| 4\|5\|4\|6` trước = sau) | **PASS** |
| **QA-23** | Kiểm thử trình duyệt thực tế cho cả 3 vai trò (Member, Staff, Admin), viewport mobile 390px, 0 console errors & 0 failed HTTP 4xx/5xx | Browser QA 2 lượt tại `http://127.0.0.1:18150` (xác nhận lại cả 2 bản sửa UX `NEW-08`) | **PASS** |
| **QA-24** | FB01: Upload/read/replace/delete ảnh đại diện hội viên trên Firebase Storage thật | Đã PASS 100% trên fake adapter (`test_avatar.py`), nhưng `.env` cục bộ thiếu `FIREBASE_STORAGE_BUCKET` và JSON service account | **BLOCKED_EXTERNAL** |
| **QA-25** | FB02: Upload/read/replace/delete ảnh HLV trên Firebase Storage thật | Đã PASS 100% trên fake adapter (`test_trainer_avatar.py`), nhưng `.env` cục bộ thiếu `BOOKING_FIREBASE_*` | **BLOCKED_EXTERNAL** |
| **QA-26** | DEP04: Giao dịch VNPay Sandbox thật kèm HTTPS tunnel IPN & QueryDR thật lên `sandbox.vnpayment.vn` | Đã PASS 100% offline/concurrency theo đặc tả 2.1.0, nhưng `.env` cục bộ có `VNPAY_TMN_CODE`, `VNPAY_HASH_SECRET`, `VNPAY_RETURN_URL` rỗng | **BLOCKED_EXTERNAL** |
