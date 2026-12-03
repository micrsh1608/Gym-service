import os
import unittest
from io import BytesIO
from uuid import uuid4

from PIL import Image
from sqlalchemy.orm import Session

from app.database import Base, session
from app.errors import ApiError
from app.main import app
from app.models import Trainer
from app.storage import MAX_AVATAR_BYTES, StorageError
from app.trainer_avatar import image_extension, prepare_image
from test_booking import AuthenticatedCase, isolated_postgresql


def image_bytes(size=(12, 8), color="green"):
    output = BytesIO()
    Image.new("RGB", size, color).save(output, format="PNG")
    return output.getvalue()


class MemoryStorage:
    def __init__(self):
        self.objects = {}
        self.unavailable = False

    def put(self, key, data, _media_type):
        if self.unavailable:
            raise StorageError
        self.objects[key] = data

    def get(self, key):
        if self.unavailable:
            raise StorageError
        return self.objects.get(key)

    def delete(self, key):
        self.objects.pop(key, None)


class TrainerImageValidation(unittest.TestCase):
    def test_phone_mpo_is_normalized_to_primary_jpeg(self):
        output = BytesIO()
        Image.new("RGB", (32, 24), "blue").save(
            output, format="MPO", save_all=True, append_images=[Image.new("RGB", (16, 12), "red")],
        )
        payload, extension = prepare_image(output.getvalue(), "image/jpeg")
        self.assertEqual(extension, "jpg")
        with Image.open(BytesIO(payload)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (32, 24))
        with self.assertRaises(ApiError):
            prepare_image(output.getvalue(), "image/png")

    def test_real_png_type_and_limits(self):
        self.assertEqual(image_extension(image_bytes(), "image/png"), "png")
        for payload, media_type in (
            (b"fake image", "image/png"), (image_bytes(), "image/jpeg"),
            (image_bytes((4100, 2)), "image/png"),
        ):
            with self.subTest(media_type=media_type), self.assertRaises(ApiError) as raised:
                image_extension(payload, media_type)
            self.assertEqual(raised.exception.status, 415)


@unittest.skipUnless(os.getenv("BOOKING_TEST_DATABASE_URL"), "isolated PostgreSQL required")
class TrainerAvatarIntegration(AuthenticatedCase):
    def setUp(self):
        super().setUp()
        self.allow_fixture_actors()
        self.admin = self.authorization("ADMIN", uuid4())
        self.engine = isolated_postgresql(self)
        Base.metadata.create_all(self.engine)
        self.identifier = uuid4()
        with Session(self.engine) as db, db.begin():
            db.add(Trainer(id=self.identifier, trainer_code="TRQA001", full_name="GymFlow QA", specialization="Yoga"))

        def connect():
            with Session(self.engine, expire_on_commit=False) as db:
                yield db

        app.dependency_overrides[session] = connect
        self.addCleanup(app.dependency_overrides.pop, session)
        self.storage = MemoryStorage()
        app.state.trainer_avatar_storage = self.storage
        self.addCleanup(delattr, app.state, "trainer_avatar_storage")
        self.path = f"/api/trainers/{self.identifier}/avatar"

    def upload(self, payload, headers=None):
        return self.client.put(self.path, headers=headers or self.admin, files={"file": ("avatar.png", payload, "image/png")})

    def test_private_create_replace_read_delete(self):
        self.assertEqual(self.upload(image_bytes(), self.staff).status_code, 403)
        self.assertEqual(self.upload(image_bytes(), self.member).status_code, 403)
        self.assertEqual(self.client.get(self.path).status_code, 401)
        self.assertEqual(self.upload(image_bytes()).json(), {"avatar_url": self.path})
        first_key, = self.storage.objects
        self.assertTrue(first_key.startswith(f"gymflow/trainers/{self.identifier}/avatars/"))
        image = self.client.get(self.path, headers=self.member)
        self.assertEqual(image.content, image_bytes())
        self.assertEqual(image.headers["Cache-Control"], "private, no-store")
        replacement = image_bytes(color="blue")
        self.assertEqual(self.upload(replacement).status_code, 200)
        self.assertNotIn(first_key, self.storage.objects)
        self.assertEqual(self.client.get(self.path, headers=self.member).content, replacement)
        with Session(self.engine) as db, db.begin():
            db.get(Trainer, self.identifier).is_active = False
        self.assertEqual(self.client.get(self.path, headers=self.member).status_code, 404)
        self.assertEqual(self.client.get(self.path, headers=self.staff).status_code, 200)
        self.assertEqual(self.client.delete(self.path, headers=self.admin).status_code, 204)
        self.assertEqual(self.client.delete(self.path, headers=self.admin).status_code, 204)
        self.assertFalse(self.storage.objects)

    def test_invalid_upload_or_cloud_outage_preserves_profile(self):
        self.assertEqual(self.upload(b"fake avatar").status_code, 415)
        self.assertEqual(self.upload(bytes(MAX_AVATAR_BYTES + 1)).status_code, 413)
        self.assertEqual(self.upload(image_bytes()).status_code, 200)
        key, = self.storage.objects
        self.storage.unavailable = True
        self.assertEqual(self.upload(image_bytes(color="blue")).status_code, 503)
        self.assertIn(key, self.storage.objects)
        self.assertEqual(self.client.get(self.path, headers=self.member).status_code, 503)
        self.assertEqual(self.client.get(f"/api/trainers/{self.identifier}", headers=self.member).status_code, 200)
        self.assertEqual(self.client.get("/health").status_code, 200)
