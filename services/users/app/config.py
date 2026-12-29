"""Конфигурация на услугата Users чрез Pydantic Settings (разделена по роли)."""

from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class _BaseServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


class DatabaseSettings(_BaseServiceSettings):
    """Минимални настройки за миграции и достъп до БД."""

    db_host: str = "localhost"
    db_port: int = 5432
    db_user: str = "users"
    db_password: str
    db_name: str = "users"

    # Администраторски данни само за изолирани тестови бази в pytest
    db_admin_user: str | None = None
    db_admin_password: str | None = None
    db_admin_name: str | None = None

    @field_validator("db_password")
    @classmethod
    def validate_db_password(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("DB_PASSWORD must not be empty")
        return v

    @property
    def database_url(self) -> str:
        """Синхронен PostgreSQL URL с psycopg драйвер."""
        return (
            f"postgresql+psycopg://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def admin_database_url(self) -> str:
        """Администраторски URL за подготовка на тестовата база."""
        if not self.db_admin_user or not self.db_admin_password:
            raise ValueError(
                "DB_ADMIN_USER and DB_ADMIN_PASSWORD must be configured for admin DB operations"
            )
        admin_name = self.db_admin_name or self.db_admin_user
        return (
            f"postgresql+psycopg://{self.db_admin_user}:{self.db_admin_password}"
            f"@{self.db_host}:{self.db_port}/{admin_name}"
        )


class WorkerSettings(DatabaseSettings):
    """Настройки за фоновия users-outbox worker (БД + RabbitMQ)."""

    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_user: str
    rabbitmq_password: str
    rabbitmq_vhost: str = "/"
    rabbitmq_exchange: str = "users.events"
    rabbitmq_user_events_queue: str = "commerce.user_events"
    rabbitmq_socket_timeout_seconds: float = 5.0

    @field_validator("rabbitmq_user", "rabbitmq_password")
    @classmethod
    def validate_rabbitmq_credentials(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("RABBITMQ_USER and RABBITMQ_PASSWORD must not be empty")
        return v


class ApiSettings(DatabaseSettings):
    """Настройки за HTTP API процеса на Users (без RabbitMQ)."""

    app_port: int = 8002

    # Задължителен таен токен за междусервизен вътрешен достъп (/internal/users/*)
    internal_auth_token: str

    # JWT настройки
    jwt_algorithm: str = "RS256"
    jwt_access_token_expire_minutes: int = 15
    jwt_issuer: str = "ecommerce-users"
    jwt_audience: str = "ecommerce"

    # Асиметрични RSA ключове: директно като PEM текст или път към файл
    jwt_private_key: str = ""
    jwt_public_key: str = ""
    jwt_private_key_path: str = ""
    jwt_public_key_path: str = ""

    # SMTP настройки за имейл известия
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_from: str = "noreply@example.com"

    # Настройки за възстановяване на парола
    password_reset_expire_minutes: int = 15
    password_reset_base_url: str = "http://localhost:8002/auth/password-reset/confirm"

    @field_validator("internal_auth_token")
    @classmethod
    def validate_internal_auth_token(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("INTERNAL_AUTH_TOKEN must not be empty")
        return v.strip()

    def get_private_key(self) -> str:
        """Извлича частния ключ за подписване на JWT токени."""
        if self.jwt_private_key.strip():
            return self.jwt_private_key.replace("\\n", "\n").strip()
        if self.jwt_private_key_path:
            p = Path(self.jwt_private_key_path)
            if p.is_file():
                return p.read_text(encoding="utf-8").strip()
        raise ValueError(
            "JWT private key is not configured. Set JWT_PRIVATE_KEY or JWT_PRIVATE_KEY_PATH."
        )

    def get_public_key(self) -> str:
        """Извлича публичния ключ за верификация на JWT токени."""
        if self.jwt_public_key.strip():
            return self.jwt_public_key.replace("\\n", "\n").strip()
        if self.jwt_public_key_path:
            p = Path(self.jwt_public_key_path)
            if p.is_file():
                return p.read_text(encoding="utf-8").strip()
        raise ValueError(
            "JWT public key is not configured. Set JWT_PUBLIC_KEY or JWT_PUBLIC_KEY_PATH."
        )


Settings = ApiSettings


@lru_cache(maxsize=1)
def get_db_settings() -> DatabaseSettings:
    return DatabaseSettings()


@lru_cache(maxsize=1)
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()


@lru_cache(maxsize=1)
def get_api_settings() -> ApiSettings:
    return ApiSettings()


class _LazySettingsProxy:
    def __getattr__(self, name: str) -> Any:
        return getattr(get_api_settings(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(get_api_settings(), name, value)

    def __delattr__(self, name: str) -> None:
        target = get_api_settings()
        if name in type(target).model_fields:
            field = type(target).model_fields[name]
            if not field.is_required():
                setattr(target, name, field.default)
                return
        delattr(target, name)


settings: Any = _LazySettingsProxy()
