"""S3-съвместимо хранилище за медийни файлове (SeaweedFS или облачен S3)."""

from __future__ import annotations

from typing import Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.config import settings


class StorageUnavailableError(Exception):
    """Грешка при връзка или операция с S3 хранилището."""


class MediaStorage(Protocol):
    """Интерфейс на S3 хранилището за изображения."""

    def ensure_bucket(self) -> None: ...

    def put_webp(self, key: str, data: bytes) -> None: ...

    def get_webp(self, key: str) -> bytes | None: ...

    def check_ready(self) -> bool: ...


def _is_not_found_error(exc: ClientError) -> bool:
    err = exc.response.get("Error", {}) if isinstance(exc.response, dict) else {}
    code = str(err.get("Code", ""))
    meta = (
        exc.response.get("ResponseMetadata", {})
        if isinstance(exc.response, dict)
        else {}
    )
    http_status = meta.get("HTTPStatusCode")
    return (
        code in ("NoSuchKey", "NoSuchBucket", "404", "NotFound") or http_status == 404
    )


class S3MediaStorage:
    """Синхронен S3 клиент (boto3), работещ със SeaweedFS или облачен S3."""

    def __init__(
        self,
        *,
        endpoint_url: str | None = None,
        bucket: str | None = None,
        region_name: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self.bucket = bucket or settings.media_s3_bucket
        timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.media_s3_timeout_seconds
        )
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url or settings.media_s3_endpoint,
            aws_access_key_id=access_key or settings.media_s3_access_key,
            aws_secret_access_key=secret_key or settings.media_s3_secret_key,
            region_name=region_name or settings.media_s3_region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=timeout,
                read_timeout=timeout,
                retries={"max_attempts": 2},
            ),
        )
        self._bucket_ensured = False

    def ensure_bucket(self) -> None:
        """Идемпотентно гарантира, че bucket-ът съществува."""
        if self._bucket_ensured:
            return
        try:
            self._client.head_bucket(Bucket=self.bucket)
            self._bucket_ensured = True
            return
        except ClientError as exc:
            if not _is_not_found_error(exc):
                raise StorageUnavailableError(
                    f"S3 head_bucket failed: {type(exc).__name__}"
                ) from exc
        except BotoCoreError as exc:
            raise StorageUnavailableError(
                f"S3 head_bucket failed: {type(exc).__name__}"
            ) from exc

        try:
            self._client.create_bucket(Bucket=self.bucket)
            self._bucket_ensured = True
        except ClientError as exc:
            err_code = str(exc.response.get("Error", {}).get("Code", ""))
            if err_code in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
                self._bucket_ensured = True
                return
            raise StorageUnavailableError(
                f"S3 create_bucket failed: {type(exc).__name__}"
            ) from exc
        except BotoCoreError as exc:
            raise StorageUnavailableError(
                f"S3 create_bucket failed: {type(exc).__name__}"
            ) from exc

    def put_webp(self, key: str, data: bytes) -> None:
        """Записва WebP файл в S3 bucket."""
        self.ensure_bucket()
        try:
            self._client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=data,
                ContentType="image/webp",
                CacheControl="public, max-age=31536000, immutable",
            )
        except (ClientError, BotoCoreError) as exc:
            raise StorageUnavailableError(
                f"S3 put_object failed: {type(exc).__name__}"
            ) from exc

    def get_webp(self, key: str) -> bytes | None:
        """Чете WebP файл от S3 bucket; връща None ако липсва."""
        try:
            resp = self._client.get_object(Bucket=self.bucket, Key=key)
            body = resp["Body"]
            return bytes(body.read())
        except ClientError as exc:
            if _is_not_found_error(exc):
                return None
            raise StorageUnavailableError(
                f"S3 get_object failed: {type(exc).__name__}"
            ) from exc
        except BotoCoreError as exc:
            raise StorageUnavailableError(
                f"S3 get_object failed: {type(exc).__name__}"
            ) from exc

    def check_ready(self) -> bool:
        """Проверява достъпността на S3 и гарантира bucket при нужда."""
        try:
            self.ensure_bucket()
            self._client.head_bucket(Bucket=self.bucket)
            return True
        except (StorageUnavailableError, ClientError, BotoCoreError):
            self._bucket_ensured = False
            return False
