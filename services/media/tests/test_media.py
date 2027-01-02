"""Тестове за Media сервиса (валидация по съдържание, размери, EXIF, достъп и S3 грешки)."""

from __future__ import annotations

import datetime
import io
import os
import re
from collections.abc import Generator

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from PIL import Image

os.environ.setdefault("USERS_INTERNAL_AUTH_TOKEN", "test-internal-users-token")
os.environ.setdefault("MEDIA_S3_ACCESS_KEY", "test-access-key")
os.environ.setdefault("MEDIA_S3_SECRET_KEY", "test-secret-key")
os.environ.setdefault("MEDIA_S3_BUCKET", "polka-media")

from app.config import get_settings
from app.dependencies import get_media_storage, get_users_client
from app.main import create_app
from app.storage import StorageUnavailableError
from app.users_client import RemoteUserInfo

URL_RE = re.compile(r"^/media/[0-9a-f]{32}\.webp$")


class InMemoryStorage:
    """In-memory хранилище за unit тестове."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.fail = False

    def ensure_bucket(self) -> None:
        if self.fail:
            raise StorageUnavailableError("storage down")

    def put_webp(self, key: str, data: bytes) -> None:
        if self.fail:
            raise StorageUnavailableError("storage down")
        self.objects[key] = data

    def get_webp(self, key: str) -> bytes | None:
        if self.fail:
            raise StorageUnavailableError("storage down")
        return self.objects.get(key)

    def check_ready(self) -> bool:
        return not self.fail


class FakeUsersClient:
    """Фейков Users клиент с конфигурируеми статуси."""

    def __init__(self, users: dict[int, RemoteUserInfo]) -> None:
        self.users = users

    def get_user_status(self, user_id: int) -> RemoteUserInfo | None:
        return self.users.get(user_id)


@pytest.fixture(scope="module")
def rsa_keys() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub = (
        key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )
    return priv, pub


def _make_token(priv_pem: str, user_id: int = 1, token_version: int = 0) -> str:
    now = datetime.datetime.now(datetime.UTC)
    payload = {
        "sub": str(user_id),
        "role": "customer",
        "email": f"u{user_id}@example.com",
        "token_version": token_version,
        "iat": int(now.timestamp()),
        "exp": int((now + datetime.timedelta(minutes=15)).timestamp()),
        "iss": "ecommerce-users",
        "aud": "ecommerce",
    }
    return jwt.encode(payload, priv_pem, algorithm="RS256")


def _make_image_bytes(
    fmt: str,
    size: tuple[int, int] = (200, 100),
    color: tuple[int, int, int] = (20, 120, 60),
    exif: bytes | None = None,
) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    kwargs: dict[str, object] = {}
    if exif is not None:
        kwargs["exif"] = exif
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


@pytest.fixture()
def media_env(
    rsa_keys: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[TestClient, InMemoryStorage, FakeUsersClient, str]]:
    priv, pub = rsa_keys
    get_settings.cache_clear()
    monkeypatch.setenv("JWT_PUBLIC_KEY", pub)
    get_settings.cache_clear()

    storage = InMemoryStorage()
    users = FakeUsersClient(
        {
            1: RemoteUserInfo(1, "active@example.com", "customer", "active", 0),
            2: RemoteUserInfo(2, "blocked@example.com", "customer", "blocked", 0),
        }
    )
    app = create_app()
    app.dependency_overrides[get_media_storage] = lambda: storage
    app.dependency_overrides[get_users_client] = lambda: users

    with TestClient(app) as client:
        yield client, storage, users, priv

    get_settings.cache_clear()


@pytest.mark.parametrize(
    "fmt,mime,ext",
    [
        ("JPEG", "image/jpeg", "jpg"),
        ("PNG", "image/png", "png"),
        ("WEBP", "image/webp", "webp"),
    ],
)
def test_upload_valid_formats_and_public_get_headers(
    media_env: tuple[TestClient, InMemoryStorage, FakeUsersClient, str],
    fmt: str,
    mime: str,
    ext: str,
) -> None:
    client, storage, _users, priv = media_env
    token = _make_token(priv, user_id=1)
    raw = _make_image_bytes(fmt, size=(400, 300))

    res = client.post(
        "/media",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": (f"my-secret-photo.{ext}", raw, mime)},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert URL_RE.fullmatch(body["url"])
    assert "my-secret-photo" not in body["url"]
    assert body["content_type"] == "image/webp"
    assert len(storage.objects) == 1

    # Публичный GET без токена
    get_res = client.get(body["url"])
    assert get_res.status_code == 200
    assert get_res.headers["content-type"] == "image/webp"
    assert "max-age=31536000" in get_res.headers["cache-control"]
    assert "immutable" in get_res.headers["cache-control"]
    assert get_res.headers["x-content-type-options"] == "nosniff"
    with Image.open(io.BytesIO(get_res.content)) as out_img:
        assert out_img.format == "WEBP"
        assert out_img.size == (400, 300)


def test_exif_rotation_resize_and_strip(
    media_env: tuple[TestClient, InMemoryStorage, FakeUsersClient, str],
) -> None:
    client, _storage, _users, priv = media_env
    token = _make_token(priv, user_id=1)

    # EXIF Orientation=6 (поворот на 90° по часовой): 2400x1200 -> 1200x2400 -> 800x1600
    img = Image.new("RGB", (2400, 1200), (10, 100, 200))
    exif = Image.Exif()
    exif[274] = 6  # Orientation
    exif[271] = "SecretCamera"  # Make
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())

    res = client.post(
        "/media",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("camera.jpg", buf.getvalue(), "image/jpeg")},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["width"] == 800
    assert body["height"] == 1600

    got = client.get(body["url"])
    assert got.status_code == 200
    with Image.open(io.BytesIO(got.content)) as out_img:
        assert out_img.size == (800, 1600)
        assert not out_img.info.get("exif")
        assert len(out_img.getexif()) == 0
    assert b"SecretCamera" not in got.content


def test_rejects_svg_gif_spoofed_extension_and_corrupted(
    media_env: tuple[TestClient, InMemoryStorage, FakeUsersClient, str],
) -> None:
    client, _storage, _users, priv = media_env
    headers = {"Authorization": f"Bearer {_make_token(priv, user_id=1)}"}

    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    r_svg = client.post(
        "/media", headers=headers, files={"file": ("pic.jpg", svg, "image/jpeg")}
    )
    assert r_svg.status_code == 415
    assert r_svg.json()["detail"]["code"] == "MEDIA_UNSUPPORTED_TYPE"

    gif = _make_image_bytes("GIF", size=(10, 10))
    r_gif = client.post(
        "/media", headers=headers, files={"file": ("anim.png", gif, "image/png")}
    )
    assert r_gif.status_code == 415
    assert r_gif.json()["detail"]["code"] == "MEDIA_UNSUPPORTED_TYPE"

    txt = b"not an image at all"
    r_txt = client.post(
        "/media", headers=headers, files={"file": ("fake.webp", txt, "image/webp")}
    )
    assert r_txt.status_code == 415

    corrupt_jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 64
    r_bad = client.post(
        "/media",
        headers=headers,
        files={"file": ("broken.jpg", corrupt_jpg, "image/jpeg")},
    )
    assert r_bad.status_code == 422
    assert r_bad.json()["detail"]["code"] == "MEDIA_INVALID_IMAGE"


def test_rejects_oversized_bytes_and_huge_pixel_dimensions(
    media_env: tuple[TestClient, InMemoryStorage, FakeUsersClient, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _storage, _users, priv = media_env
    headers = {"Authorization": f"Bearer {_make_token(priv, user_id=1)}"}

    oversized = b"\xff\xd8\xff" + b"a" * (10 * 1024 * 1024 + 1)
    r_big = client.post(
        "/media",
        headers=headers,
        files={"file": ("big.jpg", oversized, "image/jpeg")},
    )
    assert r_big.status_code == 413
    assert r_big.json()["detail"]["code"] == "MEDIA_FILE_TOO_LARGE"

    # Понижаем лимит пикселей в тесте, чтобы проверить защиту без аллокации гигабайт памяти
    monkeypatch.setenv("MEDIA_MAX_INPUT_PIXELS", "10000")
    get_settings.cache_clear()
    too_many_px = _make_image_bytes("PNG", size=(200, 200))
    r_px = client.post(
        "/media",
        headers=headers,
        files={"file": ("bomb.png", too_many_px, "image/png")},
    )
    assert r_px.status_code == 422
    assert r_px.json()["detail"]["code"] == "MEDIA_IMAGE_TOO_LARGE_DIMENSIONS"


def test_auth_blocked_user_and_storage_unavailable(
    media_env: tuple[TestClient, InMemoryStorage, FakeUsersClient, str],
) -> None:
    client, storage, _users, priv = media_env
    raw = _make_image_bytes("PNG", size=(64, 64))

    r_unauth = client.post("/media", files={"file": ("a.png", raw, "image/png")})
    assert r_unauth.status_code == 401

    blocked_token = _make_token(priv, user_id=2)
    r_blocked = client.post(
        "/media",
        headers={"Authorization": f"Bearer {blocked_token}"},
        files={"file": ("a.png", raw, "image/png")},
    )
    assert r_blocked.status_code == 403
    assert r_blocked.json()["detail"]["code"] == "ACCOUNT_BLOCKED"

    storage.fail = True
    assert client.get("/health/ready").status_code == 503
    active_token = _make_token(priv, user_id=1)
    r_503 = client.post(
        "/media",
        headers={"Authorization": f"Bearer {active_token}"},
        files={"file": ("a.png", raw, "image/png")},
    )
    assert r_503.status_code == 503
    assert r_503.json()["detail"]["code"] == "MEDIA_STORAGE_UNAVAILABLE"

    r_get_503 = client.get(f"/media/{'a' * 32}.webp")
    assert r_get_503.status_code == 503

    storage.fail = False
    assert client.get("/health/ready").status_code == 200


def test_get_rejects_invalid_paths(
    media_env: tuple[TestClient, InMemoryStorage, FakeUsersClient, str],
) -> None:
    client, _storage, _users, _priv = media_env
    assert client.get("/media/not-a-valid-id.webp").status_code == 404
    assert client.get("/media/photo.png").status_code == 404
    assert client.get(f"/media/{'b' * 32}.webp").status_code == 404
