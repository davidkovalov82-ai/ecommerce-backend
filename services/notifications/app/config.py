"""Конфигурация на Notifications сервиса чрез Pydantic Settings (разделена по роли)."""

from functools import lru_cache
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
    db_user: str = "notifications"
    db_password: str
    db_name: str = "notifications"

    # Админ данни само за автоматично създаване на изолирана тестова БД в pytest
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
        """Синхронен PostgreSQL URL за собствената база данни на notifications."""
        return (
            f"postgresql+psycopg://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def admin_database_url(self) -> str:
        """Административен URL само за инициализация на изолираната тестова БД."""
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
    """Настройки за notifications worker (БД + RabbitMQ + SMTP + SMS)."""

    # RabbitMQ брокер
    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_user: str
    rabbitmq_password: str
    rabbitmq_vhost: str = "/"
    rabbitmq_exchange: str = "commerce.events"
    rabbitmq_events_queue: str = "notifications.events"
    rabbitmq_dlx_exchange: str = "notifications.dlx"
    rabbitmq_dlq_queue: str = "notifications.events.dlq"
    rabbitmq_dlq_routing_key: str = "notifications.events.dead"
    rabbitmq_prefetch_count: int = 10

    # SMTP / Mailpit
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_from: str = "noreply@example.com"
    smtp_security: Literal["none", "starttls", "tls"] = "none"
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_ca_file: str | None = None
    smtp_timeout_seconds: float = 5.0
    mailpit_web_url: str = "http://localhost:8025"

    # SMS провайдър (Twilio REST адаптер; по подразбиране безопасен тестов режим)
    sms_mode: Literal["test", "live"] = "test"
    sms_api_base_url: str | None = None
    sms_account_sid: str = "AC00000000000000000000000000000000"
    sms_auth_token: str = ""
    sms_from_number: str = "+359888000000"
    sms_timeout_seconds: float = 5.0

    # Политики за повторни опити и лезинг на задачите по канали
    email_max_attempts: int = 5
    email_retry_delay_seconds: int = 5
    sms_max_attempts: int = 3
    sms_retry_delay_seconds: int = 2
    delivery_lease_seconds: int = 60
    worker_poll_interval_seconds: float = 0.5

    @field_validator("rabbitmq_user", "rabbitmq_password")
    @classmethod
    def validate_rabbitmq_credentials(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("RABBITMQ_USER and RABBITMQ_PASSWORD must not be empty")
        return v

    @field_validator("smtp_ca_file", mode="before")
    @classmethod
    def normalize_smtp_ca_file(cls, v: Any) -> str | None:
        if v is None:
            return None
        text = str(v).strip()
        return text or None

    @model_validator(mode="after")
    def validate_smtp_configuration(self) -> "WorkerSettings":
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

    @model_validator(mode="after")
    def validate_timeouts_and_lease(self) -> "WorkerSettings":
        """Съгласува таймаутите към провайдърите със срока на захвата (lease)."""
        if self.smtp_timeout_seconds <= 0 or self.sms_timeout_seconds <= 0:
            raise ValueError("Provider timeouts must be positive")
        max_provider_timeout = max(self.smtp_timeout_seconds, self.sms_timeout_seconds)
        if self.delivery_lease_seconds < max_provider_timeout * 3:
            raise ValueError(
                "DELIVERY_LEASE_SECONDS must be at least 3x the maximum provider timeout"
            )
        return self

    @model_validator(mode="after")
    def validate_sms_configuration(self) -> "WorkerSettings":
        """Гарантира сигурна конфигурация на SMS провайдъра в live и test режим."""
        if self.sms_mode == "live":
            if not self.sms_api_base_url or not self.sms_api_base_url.startswith(
                "https://"
            ):
                raise ValueError(
                    "In live mode, SMS_API_BASE_URL must start with 'https://'"
                )
            if not self.sms_account_sid or self.sms_account_sid.startswith("AC0000"):
                raise ValueError("In live mode, real SMS_ACCOUNT_SID is required")
            if (
                not self.sms_auth_token.strip()
                or self.sms_auth_token == "test-twilio-auth-token"
            ):
                raise ValueError("In live mode, real SMS_AUTH_TOKEN is required")
            if (
                not self.sms_from_number.strip()
                or self.sms_from_number.strip() == "+359888000000"
            ):
                raise ValueError("In live mode, real SMS_FROM_NUMBER is required")
        return self


Settings = WorkerSettings


@lru_cache(maxsize=1)
def get_db_settings() -> DatabaseSettings:
    return DatabaseSettings()


@lru_cache(maxsize=1)
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()


class _LazySettingsProxy:
    def __getattr__(self, name: str) -> Any:
        return getattr(get_worker_settings(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(get_worker_settings(), name, value)

    def __delattr__(self, name: str) -> None:
        target = get_worker_settings()
        if name in type(target).model_fields:
            field = type(target).model_fields[name]
            if not field.is_required():
                setattr(target, name, field.default)
                return
        delattr(target, name)


settings: Any = _LazySettingsProxy()
