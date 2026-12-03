"""GF210 — Transparent Member Policies (Demo Terms) and Versioned Affirmative Consent API."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from typing import Annotated

from .audit import record_audit
from .auth import SignedIn
from .database import Database
from .errors import ApiError
from .models import MemberPolicyConsent, as_utc, utc_now


router = APIRouter(prefix="/api/policies", tags=["Policies & Consent"])

CURRENT_POLICY_VERSION = "2026.11.v1"
ConsentSource = Literal["REGISTER", "GOOGLE_REGISTER", "PURCHASE_PROMPT", "POLICY_PAGE"]


class PolicySection(BaseModel):
    key: str
    title: str
    summary: str
    bullets: list[str]


class CurrentPolicyView(BaseModel):
    version: str
    effective_date: str
    is_demo_notice: bool = True
    demo_disclaimer: str
    sections: list[PolicySection]


class ConsentRecordView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    policy_version: str
    source: ConsentSource
    accepted_at: datetime


class MemberConsentStatusView(BaseModel):
    current_version: str
    accepted: bool
    accepted_at: datetime | None = None
    source: ConsentSource | None = None
    history: list[ConsentRecordView]


class AcceptPolicyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_version: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
    source: ConsentSource = "POLICY_PAGE"


CURRENT_POLICY = CurrentPolicyView(
    version=CURRENT_POLICY_VERSION,
    effective_date="2026-11-30",
    is_demo_notice=True,
    demo_disclaimer=(
        "Tài liệu này là bộ Điều khoản & Chính sách hội viên bản demo của hệ thống GymFlow 2.0.1 "
        "(môi trường đồ án/kiểm thử). Chủ phòng gym cần rà soát và phê duyệt pháp lý trước khi áp dụng thương mại."
    ),
    sections=[
        PolicySection(
            key="plans_and_entitlements",
            title="1. Gói hội viên & Quyền lợi đặt lớp",
            summary="Mỗi gói có quyền tập và hạn mức đặt lớp minh bạch, được khóa snapshot tại thời điểm mua.",
            bullets=[
                "Basic (300.000đ / 30 ngày): Tập gym tự do; không gồm lớp nhóm (0 suất tương lai, không vào danh sách chờ).",
                "Standard (900.000đ / 90 ngày): Tập gym + lớp nhóm; đặt trước tối đa 7 ngày, giữ tối đa 3 suất lớp tương lai đồng thời, hỗ trợ danh sách chờ.",
                "Premium (1.650.000đ / 180 ngày): Tập gym + lớp nhóm; đặt trước tối đa 14 ngày, giữ tối đa 5 suất lớp tương lai đồng thời, hỗ trợ danh sách chờ.",
                "Thay đổi giá hoặc cấu hình gói về sau không ảnh hưởng tới quyền lợi của các gói hội viên đã thanh toán trước đó.",
            ],
        ),
        PolicySection(
            key="class_addon",
            title="2. Gói bổ sung quyền lớp nhóm (+50.000 VND)",
            summary="Mở nhanh quyền lớp nhóm cho gói Basic đang hiệu lực mà không kéo dài ngày tập gym.",
            bullets=[
                "Hạn mức tương đương gói Standard: đặt trước tối đa 7 ngày, tối đa 3 suất tương lai và hỗ trợ danh sách chờ.",
                "Thời hạn kết thúc đúng theo ngày hết hạn của gói Basic hiện tại, không cộng thêm ngày tập gym và không làm dịch mốc gia hạn gói kế tiếp.",
                "Nếu gói gốc hết hạn ngay trước khi cổng thanh toán xác nhận tiền về, giao dịch vẫn giữ trạng thái Đã thanh toán và chuyển hàng đợi rà soát (REQUIRES_REVIEW) để quầy đối soát hỗ trợ, không tự cấp ngày sai.",
            ],
        ),
        PolicySection(
            key="cancellation_and_strikes",
            title="3. Chính sách hủy lớp, vắng mặt (No-show) và hạn chế 7 ngày",
            summary="Công bằng cho mọi hội viên — hạn chế giữ chỗ ảo nhưng không phạt oan khi có sự cố.",
            bullets=[
                "Hủy miễn phí khi còn từ 4 giờ trở lên trước giờ bắt đầu lớp.",
                "Hủy muộn (dưới 4 giờ trước giờ học) hoặc vắng không điểm danh khi lớp đã diễn ra: ghi nhận 1 điểm vi phạm (hiệu lực 30 ngày).",
                "Tích lũy 3 điểm vi phạm hợp lệ chưa tiêu thụ trong 30 ngày sẽ kích hoạt 1 đợt tạm hạn chế đặt lớp mới đúng 7 ngày (7 × 24 giờ), đồng thời giải phóng các lượt chờ/giữ chỗ chưa xác nhận.",
                "Trong thời gian hạn chế 7 ngày: hội viên vẫn vào phòng tập gym tự do bình thường, vẫn xem/hủy và điểm danh các lớp đã đặt trước đó.",
                "Không tính vi phạm nếu phòng tập hủy lớp, sự cố Kiosk/hệ thống, lớp thiếu bằng chứng điểm danh (chuyển hàng đợi review), hoặc khi quản trị viên điều chỉnh lại điểm danh (đồng thời gỡ đợt hạn chế đang hiệu lực nếu liên quan).",
            ],
        ),
        PolicySection(
            key="waitlist_and_checkin",
            title="4. Danh sách chờ FIFO và điểm danh lớp",
            summary="Ưu tiên đúng thứ tự đăng ký chờ và giữ chỗ công khai.",
            bullets=[
                "Khi có chỗ trống trước mốc đóng lời mời (15 phút trước giờ học), hệ thống giữ chỗ ưu tiên 10 phút cho người đứng đầu danh sách chờ và gửi thông báo trong ứng dụng + email.",
                "Hết hạn giữ chỗ không bị phạt vi phạm; suất tự chuyển sang người tiếp theo.",
                "Điểm danh lớp mở trước 15 phút bằng QR động trên Thẻ hội viên hoặc qua nhân viên quầy.",
            ],
        ),
        PolicySection(
            key="kiosk_and_safety",
            title="5. Kiểm soát vào/ra Kiosk & An toàn lối thoát",
            summary="Hệ thống mô phỏng ghi nhận lượt tập, không điều khiển khóa cửa vật lý.",
            bullets=[
                "Cổng VÀO (ENTRY) chỉ ghi nhận check-in khi gói còn hiệu lực; cổng RA (EXIT) chỉ ghi nhận check-out và không tự đảo chiều nhầm.",
                "Lối thoát vật lý luôn thông thoáng ngay cả khi gói hết hạn, điện thoại hết pin hoặc mất mạng — nhân viên quầy luôn hỗ trợ check-out thủ công có nhật ký kiểm toán.",
            ],
        ),
        PolicySection(
            key="privacy_and_support",
            title="6. Quyền riêng tư, thông báo & Hỗ trợ",
            summary="Thông tin tài khoản được bảo vệ tối thiểu và hội viên chủ động quản lý email.",
            bullets=[
                "Thông báo giao dịch/đặt lớp trong ứng dụng luôn hoạt động; hội viên có thể bật/tắt nhận email thông báo trong mục Hồ sơ (không bắt buộc nhận email quảng cáo).",
                "Mọi đơn thanh toán SePay VietQR (chế độ Test) hoặc tiền mặt tại quầy đều có mã đơn/biên lai đối soát minh bạch; không tự động trừ tiền gia hạn.",
                "Liên hệ hỗ trợ trực tiếp tại quầy lễ tân GymFlow khi cần điều chỉnh điểm danh, xử lý ngoại lệ thanh toán hoặc phục hồi phiên tập.",
            ],
        ),
    ],
)


def record_policy_consent(
    database: Session,
    *,
    member_id: UUID,
    policy_version: str,
    source: ConsentSource,
    correlation_id: str | None = None,
) -> MemberPolicyConsent:
    if policy_version != CURRENT_POLICY_VERSION:
        raise ApiError(
            422,
            "POLICY_VERSION_MISMATCH",
            f"Phiên bản chính sách hiện hành là {CURRENT_POLICY_VERSION}. Vui lòng xem và xác nhận bản mới nhất.",
        )
    existing = database.scalar(
        select(MemberPolicyConsent).where(
            MemberPolicyConsent.member_id == member_id,
            MemberPolicyConsent.policy_version == policy_version,
        )
    )
    if existing is not None:
        return existing

    now = utc_now()
    row = MemberPolicyConsent(
        member_id=member_id,
        policy_version=policy_version,
        source=source,
        accepted_at=now,
    )
    try:
        with database.begin_nested():
            database.add(row)
            database.flush()
            record_audit(
                database,
                actor_id=member_id,
                actor_role="MEMBER",
                action="POLICY_CONSENT_ACCEPTED",
                resource_type="POLICY_CONSENT",
                resource_id=row.id,
                correlation_id=correlation_id or f"consent-{row.id.hex[:12]}",
                after_state={"policy_version": policy_version, "source": source},
            )
        return row
    except IntegrityError:
        existing = database.scalar(
            select(MemberPolicyConsent).where(
                MemberPolicyConsent.member_id == member_id,
                MemberPolicyConsent.policy_version == policy_version,
            )
        )
        assert existing is not None
        return existing


@router.get("/current")
def get_current_policy() -> CurrentPolicyView:
    return CURRENT_POLICY


@router.get("/me/consent")
def get_my_policy_consent(principal: SignedIn, database: Database) -> MemberConsentStatusView:
    rows = list(
        database.scalars(
            select(MemberPolicyConsent)
            .where(MemberPolicyConsent.member_id == principal.user_id)
            .order_by(MemberPolicyConsent.accepted_at.desc(), MemberPolicyConsent.id.desc())
        ).all()
    )
    current = next((r for r in rows if r.policy_version == CURRENT_POLICY_VERSION), None)
    return MemberConsentStatusView(
        current_version=CURRENT_POLICY_VERSION,
        accepted=current is not None,
        accepted_at=as_utc(current.accepted_at) if current is not None else None,
        source=current.source if current is not None else None,
        history=[
            ConsentRecordView(
                policy_version=r.policy_version,
                source=r.source,
                accepted_at=as_utc(r.accepted_at),
            )
            for r in rows
        ],
    )


@router.post("/me/consent")
def accept_my_policy_consent(
    body: AcceptPolicyBody,
    request: Request,
    principal: SignedIn,
    database: Database,
) -> MemberConsentStatusView:
    record_policy_consent(
        database,
        member_id=principal.user_id,
        policy_version=body.policy_version,
        source=body.source,
        correlation_id=request.state.correlation_id,
    )
    database.commit()
    return get_my_policy_consent(principal, database)
