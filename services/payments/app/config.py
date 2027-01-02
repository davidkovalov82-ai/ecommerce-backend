"""Конфигурация на независимия Payments сервис чрез Pydantic Settings (разделена по роли)."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# По подразбиране Stripe съхранява idempotency ключовете 24 часа; пазим минимум 1 час запас.
MAX_SAFE_STRIPE_IDEMPOTENCY_WINDOW_SECONDS = 23 * 3600
DEFAULT_REFUND_RETRY_MAX_DELAY_SECONDS = 3600.0
MIN_REFUND_RETRY_WINDOW_SECONDS = 3 * 86400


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
    db_user: str = "payments"
    db_password: str
    db_name: str = "payments"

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
        """Синхронен PostgreSQL URL за собствената база данни на payments."""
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
    """Настройки за payments-outbox worker (БД + RabbitMQ + Stripe за обработка на refunds)."""

    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_user: str
    rabbitmq_password: str
    rabbitmq_vhost: str = "/"
    rabbitmq_exchange: str = "payments.events"
    rabbitmq_commerce_queue: str = "commerce.payment_events"
    rabbitmq_dlx_exchange: str = "commerce.payments.dlx"
    rabbitmq_dlq_queue: str = "commerce.payment_events.dlq"
    rabbitmq_dlq_routing_key: str = "commerce.payment_events.dead"
    rabbitmq_socket_timeout_seconds: float = 5.0

    stripe_mode: Literal["test", "live"] = "test"
    stripe_secret_key: str | None = None
    stripe_api_base: str | None = None
    stripe_timeout_seconds: float = 10.0
    stripe_idempotency_window_seconds: int = MAX_SAFE_STRIPE_IDEMPOTENCY_WINDOW_SECONDS
    refund_retry_delay_seconds: float = 5.0
    refund_retry_max_delay_seconds: float = DEFAULT_REFUND_RETRY_MAX_DELAY_SECONDS
    refund_retry_window_seconds: int = MIN_REFUND_RETRY_WINDOW_SECONDS

    @model_validator(mode="after")
    def validate_worker_refund_policy(self) -> "WorkerSettings":
        if self.stripe_timeout_seconds <= 0:
            raise ValueError("STRIPE_TIMEOUT_SECONDS must be positive")
        if self.stripe_idempotency_window_seconds <= 0:
            raise ValueError("STRIPE_IDEMPOTENCY_WINDOW_SECONDS must be positive")
        if (
            self.stripe_idempotency_window_seconds
            > MAX_SAFE_STRIPE_IDEMPOTENCY_WINDOW_SECONDS
        ):
            raise ValueError(
                f"STRIPE_IDEMPOTENCY_WINDOW_SECONDS must not exceed {MAX_SAFE_STRIPE_IDEMPOTENCY_WINDOW_SECONDS}s"
            )
        if self.refund_retry_delay_seconds <= 0:
            raise ValueError("REFUND_RETRY_DELAY_SECONDS must be positive")
        if (
            self.refund_retry_max_delay_seconds < self.refund_retry_delay_seconds
            or self.refund_retry_max_delay_seconds
            > DEFAULT_REFUND_RETRY_MAX_DELAY_SECONDS
        ):
            raise ValueError(
                "REFUND_RETRY_MAX_DELAY_SECONDS must be between REFUND_RETRY_DELAY_SECONDS and 3600s"
            )
        if self.refund_retry_window_seconds < MIN_REFUND_RETRY_WINDOW_SECONDS:
            raise ValueError(
                f"REFUND_RETRY_WINDOW_SECONDS must be at least {MIN_REFUND_RETRY_WINDOW_SECONDS}s (3 days)"
            )
        return self

    @field_validator("rabbitmq_user", "rabbitmq_password")
    @classmethod
    def validate_rabbitmq_credentials(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("RABBITMQ_USER and RABBITMQ_PASSWORD must not be empty")
        return v


class ApiSettings(DatabaseSettings):
    """Настройки за HTTP API процеса на Payments (без RabbitMQ)."""

    # Задължителен вътрешен споделен токен за защита на /internal/payments/*
    internal_auth_token: str = Field(
        validation_alias=AliasChoices(
            "PAYMENTS_INTERNAL_AUTH_TOKEN",
            "INTERNAL_AUTH_TOKEN",
            "internal_auth_token",
        )
    )

    # Stripe настройки (изолирани единствено в payments)
    stripe_mode: Literal["test", "live"] = "test"
    stripe_secret_key: str | None = None
    stripe_webhook_secret: str | None = None
    stripe_api_base: str | None = None
    stripe_success_url: str = (
        "http://localhost:3000/checkout/success?order_id={order_id}"
    )
    stripe_cancel_url: str = "http://localhost:3000/checkout/cancel?order_id={order_id}"
    stripe_timeout_seconds: float = 10.0
    stripe_idempotency_window_seconds: int = MAX_SAFE_STRIPE_IDEMPOTENCY_WINDOW_SECONDS
    refund_retry_delay_seconds: float = 5.0
    refund_retry_max_delay_seconds: float = DEFAULT_REFUND_RETRY_MAX_DELAY_SECONDS
    refund_retry_window_seconds: int = MIN_REFUND_RETRY_WINDOW_SECONDS

    # Връзка с Users и RS256 JWT за администраторските маршрути (/admin/*)
    users_base_url: str = "http://localhost:8002"
    users_internal_auth_token: str = ""
    users_timeout_seconds: float = 5.0
    jwt_algorithm: str = "RS256"
    jwt_issuer: str = "ecommerce-users"
    jwt_audience: str = "ecommerce"
    jwt_public_key: str = ""
    jwt_public_key_path: str = ""

    def get_public_key_pem(self) -> str:
        """Извлича публичния RSA ключ като PEM низ (от променлива или файл)."""
        if self.jwt_public_key and self.jwt_public_key.strip():
            return self.jwt_public_key.replace("\\n", "\n").strip()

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

    @field_validator("internal_auth_token")
    @classmethod
    def validate_internal_token(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("PAYMENTS_INTERNAL_AUTH_TOKEN must not be empty")
        return v.strip()

    @model_validator(mode="after")
    def validate_stripe_configuration(self) -> "ApiSettings":
        """Валидира конфигурацията на Stripe спрямо избрания режим (test vs live)."""
        if self.stripe_timeout_seconds <= 0:
            raise ValueError("STRIPE_TIMEOUT_SECONDS must be positive")
        if self.stripe_idempotency_window_seconds <= 0:
            raise ValueError("STRIPE_IDEMPOTENCY_WINDOW_SECONDS must be positive")
        if (
            self.stripe_idempotency_window_seconds
            > MAX_SAFE_STRIPE_IDEMPOTENCY_WINDOW_SECONDS
        ):
            raise ValueError(
                f"STRIPE_IDEMPOTENCY_WINDOW_SECONDS must not exceed {MAX_SAFE_STRIPE_IDEMPOTENCY_WINDOW_SECONDS}s (safety margin below Stripe 24h retention)"
            )
        if self.refund_retry_delay_seconds <= 0:
            raise ValueError("REFUND_RETRY_DELAY_SECONDS must be positive")
        if (
            self.refund_retry_max_delay_seconds < self.refund_retry_delay_seconds
            or self.refund_retry_max_delay_seconds
            > DEFAULT_REFUND_RETRY_MAX_DELAY_SECONDS
        ):
            raise ValueError(
                "REFUND_RETRY_MAX_DELAY_SECONDS must be between REFUND_RETRY_DELAY_SECONDS and 3600s"
            )
        if self.refund_retry_window_seconds < MIN_REFUND_RETRY_WINDOW_SECONDS:
            raise ValueError(
                f"REFUND_RETRY_WINDOW_SECONDS must be at least {MIN_REFUND_RETRY_WINDOW_SECONDS}s (3 days)"
            )

        if self.stripe_mode == "live":
            if self.stripe_api_base:
                raise ValueError(
                    "In live mode, STRIPE_API_BASE override is not allowed"
                )
            if not self.stripe_secret_key:
                raise ValueError("In live mode, STRIPE_SECRET_KEY must be set")
            if not self.stripe_secret_key.startswith("sk_live_"):
                raise ValueError(
                    "In live mode, STRIPE_SECRET_KEY must start with 'sk_live_'"
                )
            if not self.stripe_webhook_secret or not self.stripe_webhook_secret.strip():
                raise ValueError("In live mode, STRIPE_WEBHOOK_SECRET must be set")
            if not self.stripe_success_url.startswith("https://"):
                raise ValueError(
                    "In live mode, STRIPE_SUCCESS_URL must start with 'https://'"
                )
            if not self.stripe_cancel_url.startswith("https://"):
                raise ValueError(
                    "In live mode, STRIPE_CANCEL_URL must start with 'https://'"
                )
        elif self.stripe_mode == "test" and (
            self.stripe_secret_key is not None
            and self.stripe_secret_key.startswith("sk_live_")
        ):
            raise ValueError(
                "Live key (sk_live_...) cannot be used in test mode (STRIPE_MODE=test)"
            )
        return self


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
