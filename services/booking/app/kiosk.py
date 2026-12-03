"""Admin Kiosk device management and Gym/Class Dynamic QR scanning endpoints."""

from datetime import datetime, timedelta
import hashlib
import os
import secrets
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response
from fastapi.responses import JSONResponse
import jwt
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .attendance import gym_timezone, lock_member
from .audit import record_audit
from .classes import lock_class
from .eligibility import ensure_eligible
from .errors import ApiError, invalid_input, missing_resource
from .membership_client import fetch_membership
from .models import (
    Attendance,
    Booking,
    ConsumedQrJti,
    GymClass,
    KioskActivationCode,
    KioskDevice,
    KioskScanRequest,
    OPEN_SESSION_PREDICATE,
)
from .query import Database
from .schemas import (
    KioskActivateBody,
    KioskActivationIssueView,
    KioskDeviceCreate,
    KioskDeviceMeView,
    KioskDevicePatch,
    KioskDeviceView,
    KioskScanBody,
    KioskScanResultView,
    now_utc,
)
from . import security
from .security import Admin, LiveAccount


router = APIRouter(prefix="/api/kiosk", tags=["Kiosk"])

KIOSK_COOKIE_NAME = "gymflow_kiosk_device"
KIOSK_COOKIE_PATH = "/api/kiosk"
PASS_QR_ISSUER = "gymflow-membership"
PASS_QR_AUDIENCE = "gymflow-kiosk-qr"
ACTIVATION_CODE_TTL_MINUTES = 15
DEVICE_CREDENTIAL_TTL_DAYS = 30
SCAN_IDEMPOTENCY_TTL_HOURS = 24
SCAN_DEBOUNCE_SECONDS = 10
CLASS_CHECKIN_EARLY_MINUTES = 15


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _is_https(request: Request) -> bool:
    forwarded = request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
    if forwarded == "https" or request.url.scheme == "https":
        return True
    return os.environ.get("APP_WEB_BASE_URL", "").strip().lower().startswith("https://")


def _normalize_origin(raw: str) -> str | None:
    parsed = urlsplit(raw.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _enforce_kiosk_origin(request: Request) -> None:
    sec_fetch = request.headers.get("Sec-Fetch-Site", "").strip().lower()
    if sec_fetch and sec_fetch not in {"same-origin", "none"}:
        raise ApiError(403, "CSRF_ORIGIN_MISMATCH", "Yêu cầu Kiosk từ nguồn không hợp lệ.")
    origin = request.headers.get("Origin")
    if origin is None:
        return
    normalized = _normalize_origin(origin)
    allowed: set[str] = set()
    configured = _normalize_origin(os.environ.get("APP_WEB_BASE_URL", ""))
    if configured:
        allowed.add(configured)
    host = request.headers.get("Host") or request.url.netloc
    if host:
        scheme = "https" if _is_https(request) else request.url.scheme or "http"
        for candidate in (f"{scheme}://{host}", f"{request.url.scheme}://{host}"):
            norm = _normalize_origin(candidate)
            if norm:
                allowed.add(norm)
    if not normalized or normalized not in allowed:
        raise ApiError(403, "CSRF_ORIGIN_MISMATCH", "Nguồn gốc yêu cầu Kiosk không được phép.")


def _read_idempotency_key(raw: str | None) -> UUID:
    if not raw or not raw.strip():
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "Thiếu header Idempotency-Key dạng UUID.")
    try:
        return UUID(raw.strip())
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", "Idempotency-Key phải là UUID hợp lệ.") from exc


def _device_view(db: Session, device: KioskDevice) -> KioskDeviceView:
    class_name = None
    if device.assigned_class_id is not None:
        class_name = db.scalar(select(GymClass.name).where(GymClass.id == device.assigned_class_id))
    return KioskDeviceView(
        id=device.id,
        name=device.name,
        scope=device.scope,
        access_mode=device.access_mode,
        assigned_class_id=device.assigned_class_id,
        assigned_class_name=class_name,
        status=device.status,
        activated_at=device.activated_at,
        last_seen_at=device.last_seen_at,
        revoked_at=device.revoked_at,
        created_at=device.created_at,
    )


def _require_kiosk_device(db: Session, request: Request, expected_scope: Literal["GYM", "CLASS"] | None = None) -> KioskDevice:
    raw_cred = request.cookies.get(KIOSK_COOKIE_NAME)
    if not raw_cred:
        raise ApiError(401, "KIOSK_AUTH_REQUIRED", "Thiết bị Kiosk chưa được kích hoạt.")
    now = now_utc()
    device = db.scalar(select(KioskDevice).where(KioskDevice.credential_hash == _digest(raw_cred)))
    if (
        device is None
        or device.status != "ACTIVE"
        or device.revoked_at is not None
        or device.credential_expires_at is None
        or device.credential_expires_at <= now
    ):
        raise ApiError(401, "KIOSK_DEVICE_REVOKED", "Phiên thiết bị Kiosk không hợp lệ hoặc đã bị thu hồi.")
    if expected_scope is not None and device.scope != expected_scope:
        raise ApiError(403, "KIOSK_SCOPE_MISMATCH", "Thiết bị Kiosk không được cấp quyền cho chế độ quét này.")
    return device


def _verify_qr_jwt(qr_token: str, expected_purpose: Literal["GYM_ACCESS", "GROUP_CLASS"]) -> dict:
    try:
        claims = jwt.decode(
            qr_token.strip(),
            security.public_key(),
            algorithms=["RS256"],
            issuer=PASS_QR_ISSUER,
            audience=PASS_QR_AUDIENCE,
            options={"require": ["iss", "aud", "sub", "jti", "iat", "exp", "purpose"], "strict_aud": True},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ApiError(401, "QR_EXPIRED", "Mã QR đã hết hạn. Vui lòng dùng mã mới trên thẻ hội viên.") from exc
    except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
        raise ApiError(401, "QR_INVALID", "Mã QR không hợp lệ.") from exc
    except OSError as exc:
        raise ApiError(503, "MEMBERSHIP_UNAVAILABLE", "Chưa thể xác minh chữ ký mã QR.") from exc

    purpose = claims.get("purpose")
    if purpose != expected_purpose:
        raise ApiError(409, "QR_WRONG_PURPOSE", "Mã QR không đúng mục đích cho Kiosk này.")
    try:
        UUID(claims["sub"])
        UUID(claims["jti"])
        if claims.get("sid") is not None:
            UUID(claims["sid"])
        if claims.get("class_id") is not None:
            UUID(claims["class_id"])
    except (ValueError, TypeError) as exc:
        raise ApiError(401, "QR_INVALID", "Thông tin trong mã QR không hợp lệ.") from exc
    return claims


def _verify_live_member_session(member_id: UUID, session_id: UUID | None, correlation_id: str) -> None:
    params = {"sid": str(session_id)} if session_id is not None else None
    account = fetch_membership(
        f"/internal/accounts/{member_id}/status",
        correlation_id,
        LiveAccount,
        params=params,
        allow_missing=True,
    )
    if account is None or account.account_id != member_id or account.role != "MEMBER":
        raise ApiError(403, "MEMBER_INACTIVE", "Không tìm thấy tài khoản hội viên hợp lệ.")
    if not account.is_active:
        raise ApiError(403, "MEMBER_INACTIVE", "Tài khoản hội viên đang bị khóa.")
    if session_id is not None and account.session_active is False:
        raise ApiError(401, "QR_SESSION_REVOKED", "Phiên đăng nhập phát hành mã QR đã bị thu hồi.")


def _check_idempotent_replay(
    db: Session,
    device_id: UUID,
    idempotency_key: UUID,
    fingerprint: str,
) -> JSONResponse | None:
    existing = db.scalar(
        select(KioskScanRequest).where(
            KioskScanRequest.device_id == device_id,
            KioskScanRequest.idempotency_key == idempotency_key,
        )
    )
    if existing is None:
        return None
    if existing.request_fingerprint != fingerprint:
        raise ApiError(409, "IDEMPOTENCY_CONFLICT", "Idempotency-Key đã được sử dụng cho mã QR khác.")
    return JSONResponse(status_code=existing.response_status, content=existing.response_body)


def _save_scan_idempotency(
    db: Session,
    *,
    device_id: UUID,
    idempotency_key: UUID,
    fingerprint: str,
    status_code: int,
    body: dict,
    now: datetime,
) -> None:
    db.add(
        KioskScanRequest(
            device_id=device_id,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            response_status=status_code,
            response_body=body,
            created_at=now,
            expires_at=now + timedelta(hours=SCAN_IDEMPOTENCY_TTL_HOURS),
        )
    )


def _consume_qr_jti(
    db: Session,
    *,
    issuer: str,
    jti: str,
    device_id: UUID,
    member_id: UUID,
    purpose: str,
    consumed_at: datetime,
    expires_at: datetime,
) -> bool:
    inserted = db.scalar(
        insert(ConsumedQrJti)
        .values(
            issuer=issuer,
            jti=jti,
            device_id=device_id,
            member_id=member_id,
            purpose=purpose,
            consumed_at=consumed_at,
            expires_at=expires_at,
        )
        .on_conflict_do_nothing(constraint="uq_consumed_qr_issuer_jti")
        .returning(ConsumedQrJti.id)
    )
    return inserted is not None


# --- Admin Kiosk Device Management ---


@router.get("/devices")
def list_kiosk_devices(db: Database, _actor: Admin) -> list[KioskDeviceView]:
    devices = db.scalars(select(KioskDevice).order_by(KioskDevice.created_at.desc(), KioskDevice.id)).all()
    return [_device_view(db, dev) for dev in devices]


@router.post("/devices", status_code=201)
def create_kiosk_device(body: KioskDeviceCreate, db: Database, actor: Admin, request: Request) -> KioskDeviceView:
    with db.begin():
        if body.scope == "GYM" and body.assigned_class_id is not None:
            raise invalid_input("Kiosk phòng tập không gắn lớp học.")
        if body.assigned_class_id is not None:
            if db.get(GymClass, body.assigned_class_id) is None:
                raise missing_resource()
        now = now_utc()
        effective_mode = (body.access_mode or "BIDIRECTIONAL") if body.scope == "GYM" else None
        device = KioskDevice(
            name=body.name,
            scope=body.scope,
            access_mode=effective_mode,
            assigned_class_id=body.assigned_class_id,
            status="PENDING",
            created_by=actor.id,
            created_at=now,
            updated_at=now,
        )
        db.add(device)
        db.flush()
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="KIOSK_DEVICE_CREATED",
            resource_type="KIOSK_DEVICE",
            resource_id=device.id,
            correlation_id=request.state.correlation_id,
            after_state={
                "name": device.name,
                "scope": device.scope,
                "access_mode": device.access_mode,
                "assigned_class_id": str(device.assigned_class_id) if device.assigned_class_id else None,
            },
        )
    return _device_view(db, device)


@router.patch("/devices/{device_id}")
def update_kiosk_device(
    device_id: UUID,
    body: KioskDevicePatch,
    db: Database,
    actor: Admin,
    request: Request,
) -> KioskDeviceView:
    changes = body.model_dump(exclude_unset=True)
    with db.begin():
        device = db.scalar(select(KioskDevice).where(KioskDevice.id == device_id).with_for_update())
        if device is None:
            raise missing_resource()
        before = {
            "name": device.name,
            "access_mode": device.access_mode,
            "assigned_class_id": str(device.assigned_class_id) if device.assigned_class_id else None,
            "status": device.status,
        }
        if "name" in changes and changes["name"] is not None:
            device.name = changes["name"]
        if "access_mode" in changes:
            if device.scope != "GYM":
                raise invalid_input("Chỉ thiết bị Kiosk phòng tập (GYM) mới hỗ trợ access_mode.")
            if changes["access_mode"] is None:
                raise invalid_input("access_mode không được rỗng cho Kiosk phòng tập.")
            device.access_mode = changes["access_mode"]
        if "assigned_class_id" in changes:
            if device.scope == "GYM" and changes["assigned_class_id"] is not None:
                raise invalid_input("Kiosk phòng tập không gắn lớp học.")
            if changes["assigned_class_id"] is not None and db.get(GymClass, changes["assigned_class_id"]) is None:
                raise missing_resource()
            device.assigned_class_id = changes["assigned_class_id"]
        if "status" in changes and changes["status"] == "REVOKED":
            now = now_utc()
            device.status = "REVOKED"
            device.credential_hash = None
            device.credential_expires_at = None
            device.revoked_at = now
        elif "status" in changes and changes["status"] == "ACTIVE" and device.status == "REVOKED":
            # Reactivating a revoked device puts it back to PENDING until activated with a fresh code.
            device.status = "PENDING"
            device.revoked_at = None
        device.updated_at = now_utc()
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="KIOSK_DEVICE_UPDATED",
            resource_type="KIOSK_DEVICE",
            resource_id=device.id,
            correlation_id=request.state.correlation_id,
            before_state=before,
            after_state={
                "name": device.name,
                "access_mode": device.access_mode,
                "assigned_class_id": str(device.assigned_class_id) if device.assigned_class_id else None,
                "status": device.status,
            },
        )
    return _device_view(db, device)


@router.post("/devices/{device_id}/activation", status_code=201)
def issue_activation_code(device_id: UUID, db: Database, actor: Admin, request: Request) -> KioskActivationIssueView:
    with db.begin():
        device = db.scalar(select(KioskDevice).where(KioskDevice.id == device_id).with_for_update())
        if device is None:
            raise missing_resource()
        now = now_utc()
        expires_at = now + timedelta(minutes=ACTIVATION_CODE_TTL_MINUTES)
        # Revoke prior open activation codes for this device.
        db.execute(
            update(KioskActivationCode)
            .where(
                KioskActivationCode.device_id == device.id,
                KioskActivationCode.used_at.is_(None),
                KioskActivationCode.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        raw_code = f"KIO-{secrets.token_hex(4).upper()}"
        db.add(
            KioskActivationCode(
                device_id=device.id,
                code_hash=_digest(raw_code),
                created_by=actor.id,
                created_at=now,
                expires_at=expires_at,
            )
        )
        if device.status == "REVOKED":
            device.status = "PENDING"
            device.revoked_at = None
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="KIOSK_ACTIVATION_CODE_ISSUED",
            resource_type="KIOSK_DEVICE",
            resource_id=device.id,
            correlation_id=request.state.correlation_id,
            after_state={"expires_at": expires_at.isoformat()},
        )
    return KioskActivationIssueView(device_id=device.id, activation_code=raw_code, expires_at=expires_at)


@router.post("/devices/{device_id}/revoke")
def revoke_kiosk_device(device_id: UUID, db: Database, actor: Admin, request: Request) -> KioskDeviceView:
    with db.begin():
        device = db.scalar(select(KioskDevice).where(KioskDevice.id == device_id).with_for_update())
        if device is None:
            raise missing_resource()
        now = now_utc()
        device.status = "REVOKED"
        device.credential_hash = None
        device.credential_expires_at = None
        device.revoked_at = now
        device.updated_at = now
        db.execute(
            update(KioskActivationCode)
            .where(
                KioskActivationCode.device_id == device.id,
                KioskActivationCode.used_at.is_(None),
                KioskActivationCode.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        record_audit(
            db,
            actor_id=actor.id,
            actor_role=actor.role,
            action="KIOSK_DEVICE_REVOKED",
            resource_type="KIOSK_DEVICE",
            resource_id=device.id,
            correlation_id=request.state.correlation_id,
            after_state={"status": "REVOKED"},
        )
    return _device_view(db, device)


# --- Public / Device Kiosk Endpoints ---


@router.post("/activate")
def activate_kiosk_device(
    body: KioskActivateBody,
    request: Request,
    response: Response,
    db: Database,
) -> KioskDeviceMeView:
    _enforce_kiosk_origin(request)
    normalized_code = body.activation_code.strip().upper()
    now = now_utc()
    with db.begin():
        code_row = db.scalar(
            select(KioskActivationCode)
            .where(KioskActivationCode.code_hash == _digest(normalized_code))
            .with_for_update()
        )
        if (
            code_row is None
            or code_row.used_at is not None
            or code_row.revoked_at is not None
            or code_row.expires_at <= now
        ):
            raise ApiError(401, "KIOSK_ACTIVATION_INVALID", "Mã kích hoạt không hợp lệ hoặc đã hết hạn.")

        device = db.scalar(select(KioskDevice).where(KioskDevice.id == code_row.device_id).with_for_update())
        if device is None:
            raise ApiError(401, "KIOSK_ACTIVATION_INVALID", "Thiết bị Kiosk không tồn tại.")

        code_row.used_at = now
        raw_credential = secrets.token_urlsafe(48)
        cred_expires = now + timedelta(days=DEVICE_CREDENTIAL_TTL_DAYS)
        device.status = "ACTIVE"
        device.credential_hash = _digest(raw_credential)
        device.credential_expires_at = cred_expires
        device.activated_at = now
        device.last_seen_at = now
        device.revoked_at = None
        device.updated_at = now

        class_name = (
            db.scalar(select(GymClass.name).where(GymClass.id == device.assigned_class_id))
            if device.assigned_class_id
            else None
        )
        record_audit(
            db,
            actor_id=device.id,
            actor_role="KIOSK_DEVICE",
            action="KIOSK_DEVICE_ACTIVATED",
            resource_type="KIOSK_DEVICE",
            resource_id=device.id,
            correlation_id=request.state.correlation_id,
            after_state={"scope": device.scope, "status": "ACTIVE"},
        )

    response.set_cookie(
        key=KIOSK_COOKIE_NAME,
        value=raw_credential,
        max_age=DEVICE_CREDENTIAL_TTL_DAYS * 86400,
        path=KIOSK_COOKIE_PATH,
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
    )
    return KioskDeviceMeView(
        device_id=device.id,
        name=device.name,
        scope=device.scope,
        access_mode=device.access_mode,
        assigned_class_id=device.assigned_class_id,
        assigned_class_name=class_name,
        status=device.status,
    )


@router.get("/me")
def get_kiosk_me(request: Request, db: Database) -> KioskDeviceMeView:
    device = _require_kiosk_device(db, request)
    class_name = (
        db.scalar(select(GymClass.name).where(GymClass.id == device.assigned_class_id))
        if device.assigned_class_id
        else None
    )
    return KioskDeviceMeView(
        device_id=device.id,
        name=device.name,
        scope=device.scope,
        access_mode=device.access_mode,
        assigned_class_id=device.assigned_class_id,
        assigned_class_name=class_name,
        status=device.status,
    )


@router.post("/gym/scan")
def kiosk_gym_scan(
    body: KioskScanBody,
    request: Request,
    db: Database,
    idempotency_key_header: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    _enforce_kiosk_origin(request)
    idem_key = _read_idempotency_key(idempotency_key_header)
    fingerprint = _digest(f"GYM|{body.qr_token.strip()}")

    # 1. Authenticate device & check committed idempotent replay (works even if QR expired since!).
    with db.begin():
        device = _require_kiosk_device(db, request, expected_scope="GYM")
        device_id = device.id
        device_mode = device.access_mode or "BIDIRECTIONAL"
        replay = _check_idempotent_replay(db, device_id, idem_key, fingerprint)
        if replay is not None:
            return replay

    # 2. Verify Dynamic QR JWT + live account/session via Membership (outside long DB lock).
    claims = _verify_qr_jwt(body.qr_token, expected_purpose="GYM_ACCESS")
    member_id = UUID(claims["sub"])
    jti = claims["jti"]
    sid = UUID(claims["sid"]) if claims.get("sid") else None
    qr_exp = datetime.fromtimestamp(claims["exp"], tz=now_utc().tzinfo)
    try:
        _verify_live_member_session(member_id, sid, request.state.correlation_id)
    except ApiError as exc:
        if exc.status == 503 and device_mode == "EXIT":
            raise ApiError(
                503,
                "MEMBERSHIP_UNAVAILABLE",
                "Hệ thống xác minh đang gián đoạn. Lối thoát vật lý luôn thông thoáng — vui lòng báo nhân viên quầy ghi nhận check-out thủ công.",
            ) from exc
        raise

    # Pre-read whether member currently has an open session so we only check GYM_ACCESS eligibility when entering.
    with db.begin():
        has_open_before = (
            db.scalar(select(Attendance.id).where(Attendance.member_id == member_id, text(OPEN_SESSION_PREDICATE)))
            is not None
        )
    eligibility_checked = False
    if device_mode != "EXIT" and not has_open_before:
        ensure_eligible(member_id, now_utc(), request.state.correlation_id, purpose="GYM_ACCESS")
        eligibility_checked = True

    # 3. Execute atomic scan transaction under shared per-member lock!
    with db.begin():
        device = _require_kiosk_device(db, request, expected_scope="GYM")
        device_mode = device.access_mode or "BIDIRECTIONAL"
        replay = _check_idempotent_replay(db, device.id, idem_key, fingerprint)
        if replay is not None:
            return replay

        lock_member(db, member_id)
        now = now_utc()
        device.last_seen_at = now

        # Check open session under lock (authoritative state).
        open_visit = db.scalar(
            select(Attendance)
            .where(Attendance.member_id == member_id, text(OPEN_SESSION_PREDICATE))
            .with_for_update()
        )
        if device_mode != "EXIT" and open_visit is None and not eligibility_checked:
            # Rare race where Staff closed the open session between pre-read and lock: verify eligibility now!
            ensure_eligible(member_id, now, request.state.correlation_id, purpose="GYM_ACCESS")

        # Consume JTI uniquely across all devices in the exact same transaction.
        if not _consume_qr_jti(
            db,
            issuer=PASS_QR_ISSUER,
            jti=jti,
            device_id=device.id,
            member_id=member_id,
            purpose="GYM_ACCESS",
            consumed_at=now,
            expires_at=max(qr_exp, now + timedelta(minutes=5)),
        ):
            err_body = {
                "error": {
                    "code": "QR_ALREADY_USED",
                    "message": "Mã QR này đã được sử dụng. Vui lòng đợi mã mới trên thẻ hội viên.",
                    "correlation_id": request.state.correlation_id,
                }
            }
            _save_scan_idempotency(
                db, device_id=device.id, idempotency_key=idem_key, fingerprint=fingerprint,
                status_code=409, body=err_body, now=now,
            )
            return JSONResponse(status_code=409, content=err_body)

        # GF209: Dedicated ENTRY gate must NEVER flip an open session into check-out.
        if device_mode == "ENTRY" and open_visit is not None:
            err_body = {
                "error": {
                    "code": "ALREADY_CHECKED_IN",
                    "message": "Bạn đã check-in vào phòng tập. Để ra về, vui lòng quét tại cổng RA hoặc báo nhân viên quầy.",
                    "correlation_id": request.state.correlation_id,
                }
            }
            _save_scan_idempotency(
                db, device_id=device.id, idempotency_key=idem_key, fingerprint=fingerprint,
                status_code=409, body=err_body, now=now,
            )
            return JSONResponse(status_code=409, content=err_body)

        # GF209: Dedicated EXIT gate must NEVER create a check-in when no session is open.
        if device_mode == "EXIT" and open_visit is None:
            err_body = {
                "error": {
                    "code": "NO_OPEN_SESSION",
                    "message": "Không có lượt tập đang mở để check-out. Để vào phòng tập, vui lòng quét tại cổng VÀO.",
                    "correlation_id": request.state.correlation_id,
                }
            }
            _save_scan_idempotency(
                db, device_id=device.id, idempotency_key=idem_key, fingerprint=fingerprint,
                status_code=409, body=err_body, now=now,
            )
            return JSONResponse(status_code=409, content=err_body)

        # Debounce check (10s) on BIDIRECTIONAL gate: prevent rapid double-tap from flipping IN -> OUT.
        if device_mode == "BIDIRECTIONAL":
            last_event_at = db.scalar(
                select(func.max(func.coalesce(Attendance.closed_at, Attendance.checked_in_at)))
                .where(Attendance.member_id == member_id)
            )
            if last_event_at is not None and (now - last_event_at).total_seconds() < SCAN_DEBOUNCE_SECONDS:
                err_body = {
                    "error": {
                        "code": "SCAN_DEBOUNCED",
                        "message": "Vừa ghi nhận lượt quét cách đây vài giây. Vui lòng chờ giây lát trước khi quét lại.",
                        "correlation_id": request.state.correlation_id,
                    }
                }
                _save_scan_idempotency(
                    db, device_id=device.id, idempotency_key=idem_key, fingerprint=fingerprint,
                    status_code=409, body=err_body, now=now,
                )
                return JSONResponse(status_code=409, content=err_body)

        if open_visit is not None:
            # Allow check-out even if plan just expired during the workout!
            if now < open_visit.checked_in_at:
                raise ApiError(409, "GYM_SESSION_CLOCK_CONFLICT", "Thời gian check-out không hợp lệ.")
            open_visit.checked_out_at = now
            open_visit.closed_at = now
            open_visit.closure_kind = "NORMAL"
            open_visit.check_out_source = "KIOSK"
            open_visit.check_out_device_id = device.id
            open_visit.check_out_staff_id = None
            open_visit.closed_by = None
            outcome: Literal["CHECKED_IN", "CHECKED_OUT"] = "CHECKED_OUT"
            message = "Check-out thành công. Hẹn gặp lại bạn!"
            audit_action = "KIOSK_GYM_CHECK_OUT"
            visit_id = open_visit.id
        else:
            new_visit = Attendance(
                member_id=member_id,
                staff_id=None,
                check_in_source="KIOSK",
                check_in_device_id=device.id,
                checked_in_at=now,
                local_date=now.astimezone(gym_timezone).date(),
            )
            db.add(new_visit)
            db.flush()
            outcome = "CHECKED_IN"
            message = "Check-in thành công. Chúc bạn buổi tập hiệu quả!"
            audit_action = "KIOSK_GYM_CHECK_IN"
            visit_id = new_visit.id

        result = KioskScanResultView(
            outcome=outcome,
            occurred_at=now,
            correlation_id=request.state.correlation_id,
            message=message,
        )
        payload = result.model_dump(mode="json")
        _save_scan_idempotency(
            db, device_id=device.id, idempotency_key=idem_key, fingerprint=fingerprint,
            status_code=200, body=payload, now=now,
        )
        record_audit(
            db,
            actor_id=device.id,
            actor_role="KIOSK_DEVICE",
            action=audit_action,
            resource_type="ATTENDANCE",
            resource_id=visit_id,
            correlation_id=request.state.correlation_id,
            after_state={
                "member_id": str(member_id),
                "outcome": outcome,
                "device_id": str(device.id),
                "access_mode": device_mode,
            },
        )
    return JSONResponse(status_code=200, content=payload)


@router.post("/class/scan")
def kiosk_class_scan(
    body: KioskScanBody,
    request: Request,
    db: Database,
    idempotency_key_header: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    _enforce_kiosk_origin(request)
    idem_key = _read_idempotency_key(idempotency_key_header)
    fingerprint = _digest(f"CLASS|{body.qr_token.strip()}")

    # 1. Authenticate Class Kiosk device & check idempotent replay.
    with db.begin():
        device = _require_kiosk_device(db, request, expected_scope="CLASS")
        if device.assigned_class_id is None:
            raise ApiError(409, "KIOSK_CLASS_NOT_ASSIGNED", "Thiết bị Kiosk lớp chưa được gán vào lớp nào.")
        device_id = device.id
        assigned_class_id = device.assigned_class_id
        replay = _check_idempotent_replay(db, device_id, idem_key, fingerprint)
        if replay is not None:
            return replay
        class_snapshot = db.execute(
            select(GymClass.id, GymClass.status, GymClass.starts_at, GymClass.ends_at)
            .where(GymClass.id == assigned_class_id)
        ).one_or_none()
        if class_snapshot is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy lớp học được gán cho Kiosk.")

    # 2. Verify Dynamic QR JWT (`purpose=GROUP_CLASS`, `class_id == assigned_class_id`).
    claims = _verify_qr_jwt(body.qr_token, expected_purpose="GROUP_CLASS")
    qr_class_id = UUID(claims["class_id"]) if claims.get("class_id") else None
    if qr_class_id != assigned_class_id:
        raise ApiError(409, "QR_WRONG_CLASS", "Mã QR này thuộc lớp học khác.")

    member_id = UUID(claims["sub"])
    jti = claims["jti"]
    sid = UUID(claims["sid"]) if claims.get("sid") else None
    qr_exp = datetime.fromtimestamp(claims["exp"], tz=now_utc().tzinfo)

    # Check class attendance window: [starts_at - 15m, ends_at).
    now_check = now_utc()
    window_open = class_snapshot.starts_at - timedelta(minutes=CLASS_CHECKIN_EARLY_MINUTES)
    if class_snapshot.status != "SCHEDULED" or now_check < window_open or now_check >= class_snapshot.ends_at:
        raise ApiError(409, "CLASS_CHECKIN_WINDOW_CLOSED", "Chưa tới hoặc đã qua khung giờ điểm danh lớp (mở trước 15 phút đến hết buổi).")

    # Verify live account/session AND GROUP_CLASS entitlement across the full class schedule.
    _verify_live_member_session(member_id, sid, request.state.correlation_id)
    ensure_eligible(
        member_id,
        class_snapshot.starts_at,
        request.state.correlation_id,
        purpose="GROUP_CLASS",
        until=class_snapshot.ends_at,
    )

    # 3. Atomic booking attendance marking under class lock + consumed JTI.
    with db.begin():
        device = _require_kiosk_device(db, request, expected_scope="CLASS")
        if device.assigned_class_id != assigned_class_id:
            raise ApiError(409, "QR_WRONG_CLASS", "Lớp học trên Kiosk vừa thay đổi.")
        replay = _check_idempotent_replay(db, device.id, idem_key, fingerprint)
        if replay is not None:
            return replay

        gym_class = lock_class(db, assigned_class_id)
        now = now_utc()
        device.last_seen_at = now
        if (
            gym_class.status != "SCHEDULED"
            or now < (gym_class.starts_at - timedelta(minutes=CLASS_CHECKIN_EARLY_MINUTES))
            or now >= gym_class.ends_at
        ):
            raise ApiError(409, "CLASS_CHECKIN_WINDOW_CLOSED", "Ngoài khung giờ điểm danh lớp.")

        if not _consume_qr_jti(
            db,
            issuer=PASS_QR_ISSUER,
            jti=jti,
            device_id=device.id,
            member_id=member_id,
            purpose="GROUP_CLASS",
            consumed_at=now,
            expires_at=max(qr_exp, now + timedelta(minutes=5)),
        ):
            err_body = {
                "error": {
                    "code": "QR_ALREADY_USED",
                    "message": "Mã QR này đã được sử dụng.",
                    "correlation_id": request.state.correlation_id,
                }
            }
            _save_scan_idempotency(
                db, device_id=device.id, idempotency_key=idem_key, fingerprint=fingerprint,
                status_code=409, body=err_body, now=now,
            )
            return JSONResponse(status_code=409, content=err_body)

        booking = db.scalar(
            select(Booking)
            .where(Booking.class_id == assigned_class_id, Booking.member_id == member_id, Booking.status != "CANCELLED")
            .order_by(Booking.booked_at.desc(), Booking.id.desc())
            .with_for_update()
        )
        if booking is None:
            err_body = {
                "error": {
                    "code": "BOOKING_NOT_FOUND",
                    "message": "Hội viên chưa đặt chỗ cho lớp học này.",
                    "correlation_id": request.state.correlation_id,
                }
            }
            _save_scan_idempotency(
                db, device_id=device.id, idempotency_key=idem_key, fingerprint=fingerprint,
                status_code=404, body=err_body, now=now,
            )
            return JSONResponse(status_code=404, content=err_body)

        if booking.status == "RELEASED_UNCLAIMED":
            err_body = {
                "error": {
                    "code": "BOOKING_RELEASED_UNCLAIMED",
                    "message": "Suất đặt trước của bạn đã được giải phóng do chưa điểm danh trước giờ mở lớp. Vui lòng liên hệ nhân viên quầy để kiểm tra chỗ trống.",
                    "correlation_id": request.state.correlation_id,
                }
            }
            _save_scan_idempotency(
                db, device_id=device.id, idempotency_key=idem_key, fingerprint=fingerprint,
                status_code=409, body=err_body, now=now,
            )
            return JSONResponse(status_code=409, content=err_body)

        if booking.status == "ATTENDED":
            outcome: Literal["CLASS_ATTENDED", "ALREADY_ATTENDED"] = "ALREADY_ATTENDED"
            message = "Bạn đã được điểm danh có mặt cho lớp này."
        elif booking.status == "BOOKED":
            booking.status = "ATTENDED"
            booking.attended_at = now
            booking.marked_at = now
            booking.marked_by = None
            booking.attendance_source = "KIOSK"
            booking.attendance_device_id = device.id
            outcome = "CLASS_ATTENDED"
            message = "Điểm danh lớp thành công!"
            record_audit(
                db,
                actor_id=device.id,
                actor_role="KIOSK_DEVICE",
                action="KIOSK_CLASS_ATTENDED",
                resource_type="BOOKING",
                resource_id=booking.id,
                correlation_id=request.state.correlation_id,
                after_state={"class_id": str(assigned_class_id), "member_id": str(member_id), "device_id": str(device.id)},
            )
        else:
            raise ApiError(409, "BOOKING_NOT_MARKABLE", "Trạng thái lượt đặt không thể điểm danh.")

        result = KioskScanResultView(
            outcome=outcome,
            occurred_at=now,
            correlation_id=request.state.correlation_id,
            message=message,
        )
        payload = result.model_dump(mode="json")
        _save_scan_idempotency(
            db, device_id=device.id, idempotency_key=idem_key, fingerprint=fingerprint,
            status_code=200, body=payload, now=now,
        )
    return JSONResponse(status_code=200, content=payload)
