"""Конфигурация на услугата Media чрез Pydantic Settings."""

from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class MediaSettings(BaseSettings):
    """Настройки за HTTP API процеса на Media."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_port: int = 8005
    log_level: str = "INFO"

    # Връзка с Users за верификация на статус, права и token_version
    users_base_url: str = "http://localhost:8002"
    users_internal_auth_token: str
    users_timeout_seconds: float = 5.0

    # JWT настройки за верификация на токени, издадени от Users
    jwt_algorithm: str = "RS256"
    jwt_issuer: str = "ecommerce-users"
    jwt_audience: str = "ecommerce"
    jwt_public_key: str = ""
    jwt_public_key_path: str = ""

    # S3-съвместимо хранилище (SeaweedFS или облачен S3)
    media_s3_endpoint: str = "http://seaweedfs:8333"
    media_s3_bucket: str = "polka-media"
    media_s3_region: str = "us-east-1"
    media_s3_access_key: str
    media_s3_secret_key: str
    media_s3_timeout_seconds: float = 5.0

    # Лимити за обработка на изображения
    media_max_upload_bytes: int = 10 * 1024 * 1024
    media_max_dimension: int = 1600
    media_max_input_pixels: int = 25_000_000
    media_max_input_side: int = 10_000
    media_webp_quality: int = 85

    @field_validator(
        "users_internal_auth_token",
        "media_s3_access_key",
        "media_s3_secret_key",
        "media_s3_bucket",
    )
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Setting must not be empty")
        return v.strip()

    def get_public_key_pem(self) -> str:
        """Извлича публичния RSA ключ като PEM низ (от променлива или файл)."""
        if self.jwt_public_key and self.jwt_public_key.strip():
            return self.jwt_public_key.strip()

        candidate_paths: list[Path] = []
        if self.jwt_public_key_path:
            candidate_paths.append(Path(self.jwt_public_key_path))
        candidate_paths.extend(
            [
                Path("jwt_public.pem"),
                Path("/app/jwt_public.pem"),
                Path(__file__).resolve().parent.parent / "jwt_public.pem",
                Path(__file__).resolve().parent.parent.parent
                / "users"
                / "jwt_public.pem",
            ]
        )

        for path in candidate_paths:
            if path.exists() and path.is_file():
                content = path.read_text(encoding="utf-8").strip()
                if content:
                    return content

        return ""


Settings = MediaSettings


@lru_cache(maxsize=1)
def get_settings() -> MediaSettings:
    return MediaSettings()


class _LazySettingsProxy:
    def __getattr__(self, name: str) -> Any:
        return getattr(get_settings(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(get_settings(), name, value)

    def __delattr__(self, name: str) -> None:
        target = get_settings()
        if name in type(target).model_fields:
            field = type(target).model_fields[name]
            if not field.is_required():
                setattr(target, name, field.default)
                return
        delattr(target, name)


settings: Any = _LazySettingsProxy()
