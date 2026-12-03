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

from .errors import ApiError, invalid_input, missing_resource
from .models import Trainer
from .query import Database
from .security import Admin, Authenticated
from .storage import MAX_AVATAR_BYTES, AvatarStorage, StorageCollision, StorageError
from .trainers import lock_trainers


router = APIRouter(prefix="/api/trainers", tags=["Trainer avatar"])
logger = logging.getLogger("uvicorn.error")
AVATAR_PATH = "/{trainer_id}/avatar"
MAX_MULTIPART_BYTES = MAX_AVATAR_BYTES + 16 * 1024
MAX_SIDE = 4096
MAX_DECODED_PIXELS = 16_000_000
MAX_FRAMES = 128
IMAGE_TYPES = {"JPEG": ("image/jpeg", "jpg"), "PNG": ("image/png", "png"), "WEBP": ("image/webp", "webp")}
MEDIA_TYPES = {extension: mime for mime, extension in IMAGE_TYPES.values()}
MULTIPART_SCHEMA = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "required": ["file"], "properties": {"file": {"type": "string", "format": "binary"}},
}}}}}


class MultipartTooLarge(MultiPartException):
    pass


def too_large() -> ApiError:
    return ApiError(413, "AVATAR_TOO_LARGE", "Ảnh đại diện không được vượt quá 5 MiB.")


def invalid_image() -> ApiError:
    return ApiError(415, "INVALID_AVATAR_TYPE", "Ảnh phải là JPEG, PNG hoặc WebP hợp lệ, trong giới hạn kích thước.")


def storage_unavailable() -> ApiError:
    return ApiError(503, "STORAGE_UNAVAILABLE", "Kho ảnh huấn luyện viên chưa sẵn sàng.")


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


async def read_upload(request: Request) -> tuple[bytes, str]:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    invalid_form = invalid_input("Vui lòng gửi tệp trong trường file.")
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
        return data, (file.content_type or "").strip().lower()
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


def get_storage(request: Request) -> AvatarStorage:
    storage = getattr(request.app.state, "trainer_avatar_storage", None)
    if storage is None:
        raise storage_unavailable()
    return storage


def object_prefix(trainer_id: UUID) -> str:
    return f"gymflow/trainers/{trainer_id}/avatars/"


def remove_object(storage: AvatarStorage, trainer_id: UUID, key: str, correlation_id: str) -> None:
    if not key.startswith(object_prefix(trainer_id)):
        return
    try:
        storage.delete(key)
    except StorageError:
        logger.warning("service=booking trainer_avatar_cleanup=storage_failed correlation_id=%s", correlation_id)


def trainer_avatar_key(db: Session, trainer_id: UUID, *, active_only: bool = False) -> str | None:
    with db.begin():
        trainer = db.get(Trainer, trainer_id)
        if trainer is None or (active_only and not trainer.is_active):
            raise missing_resource()
        return trainer.avatar_object_key


def replace_avatar(request: Request, db: Session, trainer_id: UUID, data: bytes, media_type: str) -> None:
    data, extension = prepare_image(data, media_type)
    trainer_avatar_key(db, trainer_id)
    storage = get_storage(request)
    correlation_id = request.state.correlation_id
    new_key = f"{object_prefix(trainer_id)}{uuid4()}.{extension}"
    try:
        storage.put(new_key, data, media_type)
    except StorageCollision as error:
        raise storage_unavailable() from error
    except StorageError as error:
        remove_object(storage, trainer_id, new_key, correlation_id)
        raise storage_unavailable() from error

    try:
        with db.begin():
            trainer = lock_trainers(db, trainer_id)[trainer_id]
            previous_key = trainer.avatar_object_key
            trainer.avatar_object_key = new_key
    except (ApiError, SQLAlchemyError):
        try:
            # The metadata commit may have reached PostgreSQL even if the response was lost.
            with db.begin():
                attached_key = db.scalar(select(Trainer.avatar_object_key).where(Trainer.id == trainer_id).with_for_update())
            if attached_key != new_key:
                remove_object(storage, trainer_id, new_key, correlation_id)
        except SQLAlchemyError:
            logger.warning("service=booking trainer_avatar_cleanup=database_unavailable correlation_id=%s", correlation_id)
        raise
    if previous_key:
        remove_object(storage, trainer_id, previous_key, correlation_id)


@router.put(AVATAR_PATH, openapi_extra=MULTIPART_SCHEMA)
async def upload_trainer_avatar(trainer_id: UUID, request: Request, actor: Admin, db: Database) -> dict[str, str]:
    data, content_type = await read_upload(request)
    await run_in_threadpool(replace_avatar, request, db, trainer_id, data, content_type)
    return {"avatar_url": f"/api/trainers/{trainer_id}/avatar"}


@router.get(AVATAR_PATH, response_class=Response)
def read_trainer_avatar(trainer_id: UUID, request: Request, actor: Authenticated, db: Database) -> Response:
    active_only = actor.role == "MEMBER"
    key = trainer_avatar_key(db, trainer_id, active_only=active_only)
    if not key or not key.startswith(object_prefix(trainer_id)):
        raise missing_resource()
    storage = get_storage(request)
    try:
        data = storage.get(key)
        if data is None:
            latest_key = trainer_avatar_key(db, trainer_id, active_only=active_only)
            if latest_key and latest_key != key and latest_key.startswith(object_prefix(trainer_id)):
                key = latest_key
                data = storage.get(key)
    except StorageError as error:
        raise storage_unavailable() from error
    if data is None:
        raise missing_resource()
    media_type = MEDIA_TYPES.get(key.rpartition(".")[2])
    if not media_type or not data or len(data) > MAX_AVATAR_BYTES:
        raise storage_unavailable()
    return Response(data, media_type=media_type, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })


@router.delete(AVATAR_PATH, status_code=204)
def delete_trainer_avatar(trainer_id: UUID, request: Request, actor: Admin, db: Database) -> Response:
    with db.begin():
        trainer = lock_trainers(db, trainer_id)[trainer_id]
        key = trainer.avatar_object_key
        if key is None:
            return Response(status_code=204)
        storage = get_storage(request)
        trainer.avatar_object_key = None
    remove_object(storage, trainer_id, key, request.state.correlation_id)
    return Response(status_code=204)
