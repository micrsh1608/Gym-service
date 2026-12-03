import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol
from uuid import uuid4


MAX_AVATAR_BYTES = 5 * 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 256 * 1024
STORAGE_TIMEOUT = 5
logger = logging.getLogger("uvicorn.error")


class StorageError(Exception):
    pass


class StorageCollision(StorageError):
    pass


class AvatarStorage(Protocol):
    def put(self, key: str, data: bytes, media_type: str) -> None: ...
    def get(self, key: str) -> bytes | None: ...
    def delete(self, key: str) -> None: ...


@contextmanager
def configured_avatar_storage() -> Iterator[AvatarStorage | None]:
    bucket_name = os.getenv("FIREBASE_STORAGE_BUCKET", "").strip()
    credential_file = os.getenv("FIREBASE_CREDENTIALS_FILE", "").strip()
    if not bucket_name or not credential_file:
        yield None
        return

    import firebase_admin
    from firebase_admin import credentials, storage
    from google.api_core.exceptions import GoogleAPIError, NotFound, PreconditionFailed
    from google.auth.exceptions import GoogleAuthError
    from google.resumable_media.common import DataCorruption, InvalidResponse
    from requests.exceptions import RequestException
    from urllib3.exceptions import HTTPError as TransportError

    storage_errors = (GoogleAPIError, GoogleAuthError, RequestException, TransportError, DataCorruption, InvalidResponse)
    try:
        firebase_app = firebase_admin.initialize_app(
            credentials.Certificate(credential_file),
            {"storageBucket": bucket_name},
            name=f"gymflow-trainer-avatar-{uuid4()}",
        )
    except (OSError, TypeError, ValueError, GoogleAuthError):
        logger.warning("service=booking trainer_avatar_storage=invalid_configuration")
        yield None
        return

    try:
        try:
            bucket = storage.bucket(app=firebase_app)
        except (ValueError, *storage_errors):
            logger.warning("service=booking trainer_avatar_storage=invalid_configuration")
            yield None
            return

        class FirebaseStorage:
            def put(self, key: str, data: bytes, media_type: str) -> None:
                try:
                    bucket.blob(key).upload_from_string(
                        data,
                        content_type=media_type,
                        if_generation_match=0,
                        timeout=STORAGE_TIMEOUT,
                        retry=None,
                    )
                except PreconditionFailed as error:
                    raise StorageCollision from error
                except storage_errors as error:
                    raise StorageError from error

            def get(self, key: str) -> bytes | None:
                try:
                    blob = bucket.blob(key)
                    blob.reload(timeout=STORAGE_TIMEOUT, retry=None)
                    if blob.size is None or blob.size > MAX_AVATAR_BYTES:
                        raise StorageError
                    chunks = []
                    for start in range(0, blob.size, DOWNLOAD_CHUNK_BYTES):
                        end = min(start + DOWNLOAD_CHUNK_BYTES, blob.size) - 1
                        chunk = blob.download_as_bytes(
                            start=start, end=end, if_generation_match=blob.generation,
                            timeout=STORAGE_TIMEOUT, retry=None, raw_download=True,
                        )
                        if len(chunk) != end - start + 1:
                            raise StorageError
                        chunks.append(chunk)
                    return b"".join(chunks)
                except NotFound:
                    return None
                except storage_errors as error:
                    raise StorageError from error

            def delete(self, key: str) -> None:
                try:
                    bucket.blob(key).delete(timeout=STORAGE_TIMEOUT, retry=None)
                except NotFound:
                    return
                except storage_errors as error:
                    raise StorageError from error

        yield FirebaseStorage()
    finally:
        firebase_admin.delete_app(firebase_app)
