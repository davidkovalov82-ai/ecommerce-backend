"""HTTP обработчици за Media сервиса."""

from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.dependencies import CurrentUserDep, MediaServiceDep, MediaStorageDep
from app.service import (
    FileTooLargeError,
    ImageDimensionsTooLargeError,
    InvalidImageError,
    UnsupportedMediaTypeError,
    is_valid_media_filename,
)
from app.storage import StorageUnavailableError

health_router = APIRouter(tags=["health"])
media_router = APIRouter(prefix="/media", tags=["media"])

CHUNK_SIZE = 64 * 1024
CACHE_CONTROL_HEADER = "public, max-age=31536000, immutable"


class MediaUploadResponse(BaseModel):
    """Отговор след успешно качване и преобразуване на изображение."""

    id: str
    url: str
    content_type: str
    size: int
    width: int
    height: int


@health_router.get("/health")
def health() -> dict[str, str]:
    """Проверка за работоспособност на Media сервиса."""
    return {"status": "ok"}


@health_router.get("/health/live")
def health_live() -> dict[str, str]:
    """Liveness проверка без външни зависимости."""
    return {"status": "ok"}


@health_router.get("/health/ready")
def health_ready(storage: MediaStorageDep) -> dict[str, str]:
    """Readiness проверка с достъпност на S3 хранилището."""
    if not storage.check_ready():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "unavailable", "storage": "unavailable"},
        )
    return {"status": "ok", "storage": "ok"}


@media_router.post(
    "",
    response_model=MediaUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_media(
    current_user: CurrentUserDep,
    media_service: MediaServiceDep,
    file: Annotated[UploadFile, File()],
) -> MediaUploadResponse:
    """Качва едно изображение (JPEG/PNG/WebP до 10 МБ) и връща /media/<id>.webp."""
    max_bytes = settings.media_max_upload_bytes
    buf = bytearray()
    try:
        while True:
            chunk = await file.read(CHUNK_SIZE)
            if not chunk:
                break
            if len(buf) + len(chunk) > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail={
                        "code": "MEDIA_FILE_TOO_LARGE",
                        "message": "Uploaded file exceeds 10 MB limit",
                    },
                )
            buf.extend(chunk)
    finally:
        await file.close()

    try:
        stored = await run_in_threadpool(media_service.process_and_store, bytes(buf))
    except FileTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail={
                "code": "MEDIA_FILE_TOO_LARGE",
                "message": "Uploaded file exceeds 10 MB limit",
            },
        ) from exc
    except UnsupportedMediaTypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail={
                "code": "MEDIA_UNSUPPORTED_TYPE",
                "message": "Only JPEG, PNG, and WebP images are supported",
            },
        ) from exc
    except ImageDimensionsTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "MEDIA_IMAGE_TOO_LARGE_DIMENSIONS",
                "message": "Image pixel dimensions exceed allowed limit",
            },
        ) from exc
    except InvalidImageError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "MEDIA_INVALID_IMAGE",
                "message": "Uploaded image is invalid or corrupted",
            },
        ) from exc
    except StorageUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "MEDIA_STORAGE_UNAVAILABLE",
                "message": "Media storage is temporarily unavailable",
            },
        ) from exc

    return MediaUploadResponse(
        id=stored.id,
        url=stored.url,
        content_type=stored.content_type,
        size=stored.size,
        width=stored.width,
        height=stored.height,
    )


@media_router.get("/{filename}")
def get_media(
    filename: str,
    media_service: MediaServiceDep,
) -> Response:
    """Публично четене на WebP файл по строго валидирано случайно име."""
    if not is_valid_media_filename(filename):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "MEDIA_NOT_FOUND", "message": "Media file not found"},
        )
    try:
        data = media_service.get_webp(filename)
    except StorageUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "MEDIA_STORAGE_UNAVAILABLE",
                "message": "Media storage is temporarily unavailable",
            },
        ) from exc

    if data is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "MEDIA_NOT_FOUND", "message": "Media file not found"},
        )

    return Response(
        content=data,
        media_type="image/webp",
        headers={
            "Cache-Control": CACHE_CONTROL_HEADER,
            "X-Content-Type-Options": "nosniff",
        },
    )
