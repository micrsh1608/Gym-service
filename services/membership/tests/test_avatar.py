from io import BytesIO
from unittest.mock import Mock
from uuid import UUID

import pytest
from PIL import Image
from sqlalchemy.exc import OperationalError

from app import avatar
from app.models import User
from app.seed import demo_id
from app.storage import MAX_AVATAR_BYTES, StorageError, configured_avatar_storage
from test_membership import ADMIN, MEMBER, NEW_MEMBER, STAFF, auth, context, error_code, jwt_files


class MemoryStorage:
    def __init__(self):
        self.objects = {}
        self.fail_put_after_write = False
        self.before_get = None

    def put(self, key, data, media_type):
        self.objects[key] = (data, media_type)
        if self.fail_put_after_write:
            raise StorageError("temporary upload failure")

    def get(self, key):
        if self.before_get:
            self.before_get()
        entry = self.objects.get(key)
        return entry[0] if entry else None

    def delete(self, key):
        self.objects.pop(key, None)


@pytest.fixture()
def offline_context(request, monkeypatch):
    monkeypatch.delenv("FIREBASE_STORAGE_BUCKET", raising=False)
    monkeypatch.delenv("FIREBASE_CREDENTIALS_FILE", raising=False)
    return request.getfixturevalue("context")


@pytest.fixture()
def avatar_context(offline_context):
    client, application = offline_context
    storage = MemoryStorage()
    application.state.avatar_storage = storage
    return client, application, storage


def picture(format="PNG", size=(8, 8), color="blue"):
    image = Image.new("RGB", size, color)
    buffer = BytesIO()
    image.save(buffer, format=format)
    return buffer.getvalue()


def upload(client, headers, data, content_type="image/png"):
    return client.put(avatar.AVATAR_URL, headers=headers, files={"file": ("uploaded-image", data, content_type)})


def stored_key(application):
    with application.state.sessions() as database:
        return database.get(User, demo_id(MEMBER)).avatar_object_key


@pytest.mark.parametrize(("image_format", "media_type"), [("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp")])
def test_formats_upload_and_authenticated_read(avatar_context, image_format, media_type):
    client, application, storage = avatar_context
    headers = auth(client, MEMBER)
    raw = picture(image_format)
    assert upload(client, {}, raw).status_code == 401
    assert client.get(avatar.AVATAR_URL, headers=headers).status_code == 404
    assert upload(client, headers, raw, media_type).json() == {"avatar_url": avatar.AVATAR_URL}
    key = stored_key(application)
    folder, owner_id, name = key.split("/")
    assert folder == "avatars" and UUID(owner_id) == demo_id(MEMBER)
    UUID(name.split(".")[0])
    assert list(storage.objects) == [key]

    response = client.get(avatar.AVATAR_URL, headers=headers)
    assert response.content == raw
    assert response.headers["content-type"] == media_type
    assert response.headers["cache-control"] == "private, no-store"
    assert client.get(avatar.AVATAR_URL).status_code == 401
    assert client.get("/api/profile/me", headers=headers).json()["avatar_url"] == avatar.AVATAR_URL

    member_path = f"/api/members/{demo_id(MEMBER)}/avatar"
    assert client.get(member_path, headers=auth(client, NEW_MEMBER)).status_code == 403
    for email in (STAFF, ADMIN):
        viewer = auth(client, email)
        assert client.get(member_path, headers=viewer).content == raw
        assert client.put(member_path, headers=viewer).status_code == 405
        assert client.get(member_path.removesuffix("/avatar"), headers=viewer).json()["avatar_url"] == member_path


def test_invalid_images_preserve_existing_avatar(avatar_context):
    client, application, storage = avatar_context
    headers = auth(client, MEMBER)
    assert upload(client, headers, picture()).status_code == 200
    old_objects = storage.objects.copy()
    old_key = stored_key(application)

    cases = (
        (b"not an image", "image/png", 415, "INVALID_AVATAR_TYPE"),
        (picture(), "image/jpeg", 415, "INVALID_AVATAR_TYPE"),
        (picture(size=(avatar.MAX_SIDE + 1, 1)), "image/png", 415, "INVALID_AVATAR_TYPE"),
        (b"x" * (MAX_AVATAR_BYTES + 1), "image/png", 413, "AVATAR_TOO_LARGE"),
        (b"x" * (avatar.MAX_MULTIPART_BYTES + 1), "image/png", 413, "AVATAR_TOO_LARGE"),
    )
    for content, media_type, status, code in cases:
        response = upload(client, headers, content, media_type)
        assert response.status_code == status and error_code(response) == code, response.text
    wrong_field = client.put(avatar.AVATAR_URL, headers=headers, files={"wrong": ("avatar.png", picture(), "image/png")})
    assert wrong_field.status_code == 422 and error_code(wrong_field) == "VALIDATION_ERROR"
    assert storage.objects == old_objects and stored_key(application) == old_key


def test_replace_delete_and_retry_keep_database_and_storage_in_sync(avatar_context):
    client, application, storage = avatar_context
    headers = auth(client, MEMBER)
    assert upload(client, headers, picture()).status_code == 200
    old_key = stored_key(application)
    replacement = picture(color="red")
    assert upload(client, headers, replacement).status_code == 200
    new_key = stored_key(application)
    assert new_key != old_key and list(storage.objects) == [new_key]
    assert client.get(avatar.AVATAR_URL, headers=headers).content == replacement

    assert client.delete(avatar.AVATAR_URL, headers=headers).status_code == 204
    assert client.delete(avatar.AVATAR_URL, headers=headers).status_code == 204
    assert not storage.objects and stored_key(application) is None
    assert client.get(avatar.AVATAR_URL, headers=headers).status_code == 404


def test_cloud_and_database_errors_do_not_replace_current_avatar(avatar_context, monkeypatch):
    client, application, storage = avatar_context
    headers = auth(client, MEMBER)
    assert upload(client, headers, picture()).status_code == 200
    old_key = stored_key(application)
    storage.fail_put_after_write = True
    failed_upload = upload(client, headers, picture(color="red"))
    assert failed_upload.status_code == 503 and error_code(failed_upload) == "STORAGE_UNAVAILABLE"
    assert list(storage.objects) == [old_key] and stored_key(application) == old_key
    storage.fail_put_after_write = False

    def reject_lock(*_):
        raise OperationalError(None, None, RuntimeError("test database failure"))

    with monkeypatch.context() as patch:
        patch.setattr(avatar, "lock_account", reject_lock)
        failed_database = upload(client, headers, picture(color="yellow"))
    assert failed_database.status_code == 503
    assert list(storage.objects) == [old_key] and stored_key(application) == old_key


def test_read_retries_new_pointer_if_previous_object_removed(avatar_context):
    client, _, storage = avatar_context
    headers = auth(client, MEMBER)
    assert upload(client, headers, picture()).status_code == 200
    replacement = picture(color="red")

    def replace_during_read():
        storage.before_get = None
        assert upload(client, headers, replacement).status_code == 200

    storage.before_get = replace_during_read
    assert client.get(avatar.AVATAR_URL, headers=headers).content == replacement


def test_disabled_storage_keeps_core_service_healthy(offline_context):
    client, application = offline_context
    headers = auth(client, MEMBER)
    assert application.state.avatar_storage is None and client.get("/ready").status_code == 200
    response = upload(client, headers, picture())
    assert response.status_code == 503 and error_code(response) == "STORAGE_UNAVAILABLE"
    assert stored_key(application) is None
    assert client.delete(avatar.AVATAR_URL, headers=headers).status_code == 204


def test_missing_credential_file_disables_optional_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("FIREBASE_STORAGE_BUCKET", "gymflow-test.firebasestorage.app")
    monkeypatch.setenv("FIREBASE_CREDENTIALS_FILE", str(tmp_path / "absent.json"))
    with configured_avatar_storage() as storage:
        assert storage is None


def test_firebase_adapter_prevents_overwrites_and_handles_missing_objects(monkeypatch):
    import firebase_admin
    from firebase_admin import credentials, storage
    from google.api_core.exceptions import NotFound, PreconditionFailed

    from app.storage import StorageCollision

    certificate, firebase_app, blob = Mock(), Mock(), Mock()
    bucket = Mock()
    bucket.blob.return_value = blob
    monkeypatch.setenv("FIREBASE_STORAGE_BUCKET", "gymflow-test.firebasestorage.app")
    monkeypatch.setenv("FIREBASE_CREDENTIALS_FILE", "test-account.json")
    monkeypatch.setattr(credentials, "Certificate", Mock(return_value=certificate))
    monkeypatch.setattr(firebase_admin, "initialize_app", Mock(return_value=firebase_app))
    monkeypatch.setattr(firebase_admin, "delete_app", Mock())
    monkeypatch.setattr(storage, "bucket", Mock(return_value=bucket))

    with configured_avatar_storage() as adapter:
        key = "avatars/test/image.png"
        adapter.put(key, b"image", "image/png")
        bucket.blob.assert_called_with(key)
        assert blob.upload_from_string.call_args.kwargs["if_generation_match"] == 0
        blob.upload_from_string.side_effect = PreconditionFailed("Object already exists")
        with pytest.raises(StorageCollision):
            adapter.put(key, b"image", "image/png")
        blob.download_as_bytes.side_effect = NotFound("Object missing")
        assert adapter.get(key) is None
        blob.delete.side_effect = NotFound("Object already deleted")
        adapter.delete(key)
    firebase_admin.delete_app.assert_called_once_with(firebase_app)
