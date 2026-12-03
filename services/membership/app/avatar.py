import logging
from collections.abc import AsyncIterator
from io import BytesIO
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from PIL import Image, ImageOps
from python_multipart.exceptions import MultipartParseError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from .accounts import account_by_id, member_by_id
from .auth import Principal, SignedIn, invalid_token, require_role
from .database import Database
from .errors import ApiError
from .models import User
from .storage import MAX_AVATAR_BYTES, AvatarStorage, StorageCollision, StorageError

router = APIRouter(tags=["Avatar"])
logger = logging.getLogger("uvicorn.error")
AVATAR_URL = "/api/profile/me/avatar"
MAX_MULTIPART_BYTES = MAX_AVATAR_BYTES + 16 * 1024
MAX_SIDE = 4096
MAX_DECODED_PIXELS = 16_000_000
MAX_FRAMES = 128
IMAGE_TYPES = {"JPEG": ("image/jpeg", "jpg"), "PNG": ("image/png", "png"), "WEBP": ("image/webp", "webp")}
MEDIA_TYPES = {extension: mime for mime, extension in IMAGE_TYPES.values()}
MULTIPART_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {"multipart/form-data": {"schema": {
            "type": "object",
            "required": ["file"],
            "properties": {"file": {"type": "string", "format": "binary"}},
        }}},
    }
}


class MultipartTooLarge(MultiPartException):
    pass


def too_large() -> ApiError:
    return ApiError(413, "AVATAR_TOO_LARGE", "Ảnh đại diện không được vượt quá 5 MiB.")


def invalid_image() -> ApiError:
    return ApiError(415, "INVALID_AVATAR_TYPE", "Ảnh phải là JPEG, PNG hoặc WebP hợp lệ, trong giới hạn kích thước.")


def missing_avatar() -> ApiError:
    return ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy ảnh đại diện.")


def storage_unavailable() -> ApiError:
    return ApiError(503, "STORAGE_UNAVAILABLE", "Kho ảnh đại diện chưa sẵn sàng.")


async def limited_upload(request: Request) -> AsyncIterator[bytes]:
    received = 0
    try:
        async for chunk in request.stream():
            received += len(chunk)
            if received > MAX_MULTIPART_BYTES:
                raise MultipartTooLarge("Avatar exceeds request limit")
            yield chunk
    except ClientDisconnect as error:
        raise MultiPartException("Upload disconnected") from error


async def uploaded_image(request: Request) -> tuple[bytes, str]:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    invalid_form = ApiError(422, "VALIDATION_ERROR", "Vui lòng gửi tệp trong trường file.")
    if media_type != "multipart/form-data":
        raise invalid_form
    parser = MultiPartParser(request.headers, limited_upload(request), max_files=1, max_fields=0)
    try:
        form = await parser.parse()
    except MultipartTooLarge as error:
        raise too_large() from error
    except (MultiPartException, MultipartParseError) as error:
        raise invalid_form from error

    try:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise invalid_form
        data = await file.read(MAX_AVATAR_BYTES + 1)
        if len(data) > MAX_AVATAR_BYTES:
            raise too_large()
        content_type = (file.content_type or "").strip().lower()
        return data, content_type
    finally:
        await form.close()


def image_extension(data: bytes, content_type: str) -> str:
    if content_type not in MEDIA_TYPES.values():
        raise invalid_image()
    try:
        with Image.open(BytesIO(data), formats=list(IMAGE_TYPES)) as image:
            detected_type = IMAGE_TYPES.get("JPEG" if image.format == "MPO" else image.format)
            if detected_type is None:
                raise invalid_image()
            mime, extension = detected_type
            if mime != content_type:
                raise invalid_image()
            width, height = image.size
            # Phone JPEGs can include auxiliary MPO images. Avatars use the primary image.
            frames = 1 if image.format == "MPO" else getattr(image, "n_frames", 1)
            if max(width, height) > MAX_SIDE or frames > MAX_FRAMES or width * height * frames > MAX_DECODED_PIXELS:
                raise invalid_image()
            image.verify()
        with Image.open(BytesIO(data), formats=list(IMAGE_TYPES)) as image:
            for index in range(frames):
                image.seek(index)
                image.load()
    except (EOFError, OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        raise invalid_image() from error
    return extension


def prepare_image(data: bytes, content_type: str) -> tuple[bytes, str]:
    extension = image_extension(data, content_type)
    with Image.open(BytesIO(data), formats=list(IMAGE_TYPES)) as image:
        if image.format == "MPO":
            output = BytesIO()
            ImageOps.exif_transpose(image).convert("RGB").save(output, format="JPEG", quality=90)
            data = output.getvalue()
            if len(data) > MAX_AVATAR_BYTES:
                raise too_large()
    return data, extension


def object_prefix(user_id: UUID, role: str) -> str:
    folder = {"MEMBER": "members", "STAFF": "staff", "ADMIN": "admins"}[role]
    return f"gymflow/{folder}/{user_id}/avatars/"


def get_storage(request: Request) -> AvatarStorage:
    storage = request.app.state.avatar_storage
    if storage is None:
        raise storage_unavailable()
    return storage


def remove_object(storage: AvatarStorage, key: str, correlation_id: str) -> None:
    try:
        storage.delete(key)
    except StorageError:
        logger.warning("service=membership avatar_cleanup=storage_failed correlation_id=%s", correlation_id)


def lock_account(database: Session, user_id: UUID) -> User:
    statement = select(User).where(User.id == user_id).with_for_update()
    user = database.scalar(statement.execution_options(populate_existing=True))
    if user is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "Không tìm thấy tài khoản.")
    return user


def current_key(database: Session, user_id: UUID, *, member_only: bool = False) -> str | None:
    with database.begin():
        user = member_by_id(database, user_id) if member_only else account_by_id(database, user_id)
        return user.avatar_object_key


def replace_avatar(request: Request, database: Session, principal: Principal, data: bytes, media_type: str) -> None:
    data, extension = prepare_image(data, media_type)
    user_id = principal.user_id
    with database.begin():
        if not principal.matches_account(account_by_id(database, user_id)):
            raise invalid_token()
    storage = get_storage(request)
    correlation_id = request.state.correlation_id
    new_key = f"{object_prefix(user_id, principal.role)}{uuid4()}.{extension}"
    try:
        storage.put(new_key, data, media_type)
    except StorageCollision as error:
        raise storage_unavailable() from error
    except StorageError as error:
        remove_object(storage, new_key, correlation_id)
        raise storage_unavailable() from error

    try:
        with database.begin():
            user = lock_account(database, user_id)
            if not principal.matches_account(user):
                raise invalid_token()
            previous_key = user.avatar_object_key
            user.avatar_object_key = new_key
    except (ApiError, SQLAlchemyError):
        try:
            # A database commit can succeed even when the connection drops before its response.
            statement = select(User.avatar_object_key).where(User.id == user_id).with_for_update()
            with database.begin():
                attached_key = database.scalar(statement)
            if attached_key != new_key:
                remove_object(storage, new_key, correlation_id)
        except SQLAlchemyError:
            logger.warning("service=membership avatar_cleanup=database_unavailable correlation_id=%s", correlation_id)
        raise

    if previous_key:
        remove_object(storage, previous_key, correlation_id)


def read_avatar(request: Request, database: Session, user_id: UUID, *, member_only: bool = False) -> Response:
    key = current_key(database, user_id, member_only=member_only)
    if key is None:
        raise missing_avatar()
    storage = get_storage(request)
    try:
        data = storage.get(key)
        if data is None:
            latest_key = current_key(database, user_id, member_only=member_only)
            if latest_key and latest_key != key:
                key = latest_key
                data = storage.get(key)
    except StorageError as error:
        raise storage_unavailable() from error
    if data is None:
        raise missing_avatar()

    media_type = MEDIA_TYPES.get(key.rpartition(".")[2])
    if not media_type or not data or len(data) > MAX_AVATAR_BYTES:
        raise storage_unavailable()
    return Response(data, media_type=media_type, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })


@router.put(AVATAR_URL, openapi_extra=MULTIPART_SCHEMA)
async def upload_avatar(request: Request, principal: SignedIn, database: Database) -> dict[str, str]:
    data, content_type = await uploaded_image(request)
    await run_in_threadpool(replace_avatar, request, database, principal, data, content_type)
    return {"avatar_url": AVATAR_URL}


@router.get(AVATAR_URL, response_class=Response)
def own_avatar(request: Request, principal: SignedIn, database: Database) -> Response:
    return read_avatar(request, database, principal.user_id)


@router.delete(AVATAR_URL, status_code=204)
def delete_avatar(request: Request, principal: SignedIn, database: Database) -> Response:
    with database.begin():
        user = lock_account(database, principal.user_id)
        if not principal.matches_account(user):
            raise invalid_token()
        key = user.avatar_object_key
        if key is None:
            return Response(status_code=204)
        storage = get_storage(request)
        user.avatar_object_key = None
    remove_object(storage, key, request.state.correlation_id)
    return Response(status_code=204)


@router.get("/api/members/{member_id}/avatar", response_class=Response)
def member_avatar(member_id: UUID, request: Request, principal: SignedIn, database: Database) -> Response:
    require_role(principal, "ADMIN", "STAFF")
    return read_avatar(request, database, member_id, member_only=True)
