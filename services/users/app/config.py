"""Конфигурация на услугата Users чрез Pydantic Settings (разделена по роли)."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import field_validator, model_validator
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

    # Размер на порцията при периодично изчистване на изтекли сесии
    session_cleanup_batch_size: int = 500

    @field_validator("session_cleanup_batch_size")
    @classmethod
    def validate_session_cleanup_batch_size(cls, v: int) -> int:
        if v < 1:
            raise ValueError("SESSION_CLEANUP_BATCH_SIZE must be >= 1")
        return v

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
    session_cleanup_interval_seconds: float = 300.0

    @field_validator("session_cleanup_interval_seconds")
    @classmethod
    def validate_session_cleanup_interval_seconds(cls, v: float) -> float:
        if v < 0:
            raise ValueError("SESSION_CLEANUP_INTERVAL_SECONDS must be >= 0")
        return v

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
    refresh_token_expire_days: int = 30
    refresh_reuse_grace_seconds: int = 10
    refresh_cookie_name: str = "refresh_token"
    refresh_cookie_secure: bool = True
    jwt_issuer: str = "ecommerce-users"
    jwt_audience: str = "ecommerce"

    @field_validator("jwt_access_token_expire_minutes")
    @classmethod
    def validate_jwt_access_token_expire_minutes(cls, v: int) -> int:
        if v < 1:
            raise ValueError("JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be >= 1")
        return v

    @field_validator("refresh_token_expire_days")
    @classmethod
    def validate_refresh_token_expire_days(cls, v: int) -> int:
        if v < 1:
            raise ValueError("REFRESH_TOKEN_EXPIRE_DAYS must be >= 1")
        return v

    @field_validator("refresh_reuse_grace_seconds")
    @classmethod
    def validate_refresh_reuse_grace_seconds(cls, v: int) -> int:
        if v < 0:
            raise ValueError("REFRESH_REUSE_GRACE_SECONDS must be >= 0")
        return v

    @field_validator("refresh_cookie_name")
    @classmethod
    def validate_refresh_cookie_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("REFRESH_COOKIE_NAME must not be empty")
        return cleaned

    # Асиметрични RSA ключове: директно като PEM текст или път към файл
    jwt_private_key: str = ""
    jwt_public_key: str = ""
    jwt_private_key_path: str = ""
    jwt_public_key_path: str = ""

    # SMTP настройки за имейл известия
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_from: str = "noreply@example.com"
    smtp_security: Literal["none", "starttls", "tls"] = "none"
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_ca_file: str | None = None
    smtp_timeout_seconds: float = 10.0

    # Настройки за възстановяване на парола
    password_reset_expire_minutes: int = 15
    password_reset_base_url: str = "http://localhost:8002/auth/password-reset/confirm"

    @field_validator("smtp_ca_file", mode="before")
    @classmethod
    def normalize_smtp_ca_file(cls, v: Any) -> str | None:
        if v is None:
            return None
        text = str(v).strip()
        return text or None

    @model_validator(mode="after")
    def validate_smtp_configuration(self) -> "ApiSettings":
        """Запрещает отправку логина и пароля SMTP без шифрования."""
        has_user = bool(self.smtp_username.strip())
        has_pass = bool(self.smtp_password.strip())
        if has_user != has_pass:
            raise ValueError(
                "SMTP_USERNAME and SMTP_PASSWORD must both be set or both be empty"
            )
        if (has_user or has_pass) and self.smtp_security == "none":
            raise ValueError(
                "SMTP authentication (SMTP_USERNAME/SMTP_PASSWORD) is forbidden "
                "when SMTP_SECURITY=none; use 'starttls' or 'tls'"
            )
        return self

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
