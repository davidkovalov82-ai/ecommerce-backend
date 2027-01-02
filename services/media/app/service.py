"""Бизнес логика за проверка, обработка и съхранение на изображения."""

from __future__ import annotations

import io
import re
import secrets
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import settings
from app.storage import MediaStorage

FILENAME_RE = re.compile(r"^[0-9a-f]{32}\.webp$")
ALLOWED_FORMATS = frozenset({"JPEG", "PNG", "WEBP"})


class UnsupportedMediaTypeError(Exception):
    """Файлът не е поддържано изображение (допустими: JPEG, PNG, WebP)."""


class InvalidImageError(Exception):
    """Файлът е повреден или невалидно изображение."""


class ImageDimensionsTooLargeError(Exception):
    """Изображението надвишава допустимите размери в пиксели."""


class FileTooLargeError(Exception):
    """Файлът надвишава допустимия размер в байтове."""


@dataclass(frozen=True)
class StoredMedia:
    """Метаданни за записаното WebP изображение."""

    id: str
    url: str
    content_type: str
    size: int
    width: int
    height: int


def sniff_image_format(data: bytes) -> str | None:
    """Разпознава формата по magic bytes (без да се доверява на име/MIME от клиента)."""
    if len(data) < 12:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "JPEG"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


def is_valid_media_filename(filename: str) -> bool:
    """Проверява дали името на файла е строго <32 hex>.webp."""
    return bool(FILENAME_RE.fullmatch(filename))


class MediaService:
    """Сервис за обработка и съхранение на потребителски снимки."""

    def __init__(self, storage: MediaStorage) -> None:
        self._storage = storage

    def process_and_store(self, raw_data: bytes) -> StoredMedia:
        """Проверява съдържанието, завърта по EXIF, мащабира, чисти EXIF и пази като WebP."""
        max_bytes = settings.media_max_upload_bytes
        max_dim = settings.media_max_dimension
        max_pixels = settings.media_max_input_pixels
        max_side = settings.media_max_input_side
        quality = settings.media_webp_quality

        if not raw_data:
            raise InvalidImageError("Image file is empty")
        if len(raw_data) > max_bytes:
            raise FileTooLargeError("Image file exceeds maximum allowed size")

        sniffed = sniff_image_format(raw_data)
        if sniffed is None:
            raise UnsupportedMediaTypeError(
                "Only JPEG, PNG, and WebP images are allowed"
            )

        prev_max_pixels = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = max_pixels
        try:
            try:
                with Image.open(io.BytesIO(raw_data)) as opened:
                    fmt = (opened.format or "").upper()
                    if fmt not in ALLOWED_FORMATS or fmt != sniffed:
                        raise UnsupportedMediaTypeError(
                            "Image format does not match allowed types"
                        )
                    width, height = opened.size
                    if width <= 0 or height <= 0:
                        raise InvalidImageError("Image has invalid dimensions")
                    if (
                        width > max_side
                        or height > max_side
                        or width * height > max_pixels
                    ):
                        raise ImageDimensionsTooLargeError(
                            "Image pixel dimensions exceed allowed limit"
                        )
                    opened.load()
                    transposed = ImageOps.exif_transpose(opened)
                    transposed.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                    has_alpha = "A" in transposed.getbands() or transposed.mode in (
                        "LA",
                        "RGBA",
                        "PA",
                    )
                    normalized = transposed.convert("RGBA" if has_alpha else "RGB")
                    out_width, out_height = normalized.size
                    out_buf = io.BytesIO()
                    normalized.save(out_buf, format="WEBP", quality=quality, method=4)
                    webp_bytes = out_buf.getvalue()
            except Image.DecompressionBombError as exc:
                raise ImageDimensionsTooLargeError(
                    "Image pixel dimensions exceed allowed limit"
                ) from exc
            except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
                raise InvalidImageError("Corrupted or invalid image file") from exc
        finally:
            Image.MAX_IMAGE_PIXELS = prev_max_pixels

        media_id = secrets.token_hex(16)
        filename = f"{media_id}.webp"
        self._storage.put_webp(filename, webp_bytes)
        return StoredMedia(
            id=media_id,
            url=f"/media/{filename}",
            content_type="image/webp",
            size=len(webp_bytes),
            width=out_width,
            height=out_height,
        )

    def get_webp(self, filename: str) -> bytes | None:
        """Чете валиден <id>.webp файл от хранилището."""
        if not is_valid_media_filename(filename):
            return None
        return self._storage.get_webp(filename)
