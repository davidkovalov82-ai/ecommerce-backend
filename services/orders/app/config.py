"""Конфигурация на услугата Orders чрез Pydantic Settings (разделена по роли)."""

import os
from functools import lru_cache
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
    db_user: str = "commerce_app"
    db_password: str
    db_name: str = "commerce"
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
        """Синхронен PostgreSQL URL за SQLAlchemy с psycopg v3 драйвер."""
        return (
            f"postgresql+psycopg://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def admin_database_url(self) -> str:
        """Административен URL само за управление на изолирани тестови БД/роли."""
        admin_user = self.db_admin_user or self.db_user
        admin_password = (
            self.db_admin_password
            if self.db_admin_password is not None
            else self.db_password
        )
        admin_name = self.db_admin_name or self.db_name
        return (
            f"postgresql+psycopg://{admin_user}:{admin_password}"
            f"@{self.db_host}:{self.db_port}/{admin_name}"
        )


class CatalogClientSettings(_BaseServiceSettings):
    """Настройки за вътрешния клиент към Catalog."""

    catalog_base_url: str = "http://localhost:8003"
    catalog_internal_auth_token: str
    catalog_timeout_seconds: float = 5.0

    @field_validator("catalog_internal_auth_token")
    @classmethod
    def validate_token(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("CATALOG_INTERNAL_AUTH_TOKEN must not be empty")
        return v.strip()


class CartClientSettings(_BaseServiceSettings):
    """Настройки за вътрешния клиент към Cart."""

    cart_base_url: str = "http://localhost:8004"
    cart_internal_auth_token: str
    cart_timeout_seconds: float = 5.0

    @field_validator("cart_internal_auth_token")
    @classmethod
    def validate_token(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("CART_INTERNAL_AUTH_TOKEN must not be empty")
        return v.strip()


class OutboxWorkerSettings(DatabaseSettings):
    """Настройки за orders-outbox worker (БД + RabbitMQ + Cart + Catalog)."""

    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_user: str
    rabbitmq_password: str
    rabbitmq_vhost: str = "/"
    rabbitmq_exchange: str = "commerce.events"
    rabbitmq_notifications_queue: str = "notifications.events"
    rabbitmq_dlx_exchange: str = "notifications.dlx"
    rabbitmq_dlq_queue: str = "notifications.events.dlq"
    rabbitmq_dlq_routing_key: str = "notifications.events.dead"
    rabbitmq_socket_timeout_seconds: float = 5.0

    cart_base_url: str = "http://localhost:8004"
    cart_internal_auth_token: str
    cart_timeout_seconds: float = 5.0

    catalog_base_url: str = "http://localhost:8003"
    catalog_internal_auth_token: str
    catalog_timeout_seconds: float = 5.0

    payments_base_url: str = "http://localhost:8001"
    payments_internal_auth_token: str | None = None
    payments_timeout_seconds: float = 10.0

    @field_validator("rabbitmq_user", "rabbitmq_password")
    @classmethod
    def validate_rabbitmq_credentials(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("RABBITMQ_USER and RABBITMQ_PASSWORD must not be empty")
        return v

    @field_validator("cart_internal_auth_token", "catalog_internal_auth_token")
    @classmethod
    def validate_tokens(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Worker internal auth tokens must not be empty")
        return v.strip()


class PaymentConsumerSettings(DatabaseSettings):
    """Настройки за orders-payment-consumer worker (БД + RabbitMQ + Catalog)."""

    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_user: str
    rabbitmq_password: str
    rabbitmq_vhost: str = "/"
    rabbitmq_payments_exchange: str = "payments.events"
    rabbitmq_payments_queue: str = "commerce.payment_events"
    rabbitmq_payments_dlx_exchange: str = "commerce.payments.dlx"
    rabbitmq_payments_dlq_queue: str = "commerce.payment_events.dlq"
    rabbitmq_payments_dlq_routing_key: str = "commerce.payment_events.dead"
    rabbitmq_prefetch_count: int = 10

    catalog_base_url: str = "http://localhost:8003"
    catalog_internal_auth_token: str
    catalog_timeout_seconds: float = 5.0

    @field_validator("rabbitmq_user", "rabbitmq_password")
    @classmethod
    def validate_rabbitmq_credentials(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("RABBITMQ_USER and RABBITMQ_PASSWORD must not be empty")
        return v

    @field_validator("catalog_internal_auth_token")
    @classmethod
    def validate_tokens(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("CATALOG_INTERNAL_AUTH_TOKEN must not be empty")
        return v.strip()


class ApiSettings(DatabaseSettings):
    """Настройки за HTTP API процеса на Orders (без RabbitMQ, SMTP и JWT_SECRET)."""

    jwt_public_key: str = ""
    jwt_public_key_path: str = ""
    jwt_algorithm: str = "RS256"
    jwt_issuer: str = "ecommerce-users"
    jwt_audience: str = "ecommerce"
    jwt_access_token_expire_minutes: int = 15

    # Независим Users сервис
    users_base_url: str = "http://localhost:8002"
    users_internal_auth_token: str
    users_timeout_seconds: float = 2.0

    # Независим Catalog сервис
    catalog_base_url: str = "http://localhost:8003"
    catalog_internal_auth_token: str
    catalog_timeout_seconds: float = 5.0

    # Независим Cart сервис
    cart_base_url: str = "http://localhost:8004"
    cart_internal_auth_token: str
    cart_timeout_seconds: float = 5.0

    # Независим Payments сервис
    payments_base_url: str = "http://localhost:8001"
    payments_internal_auth_token: str
    payments_timeout_seconds: float = 10.0
    order_reserve_timeout_minutes: int = 30

    def get_public_key(self) -> str:
        """Връща съдържанието на публичния RSA ключ за проверка на JWT токени от Users."""
        key = self.jwt_public_key.strip()
        if not key and self.jwt_public_key_path:
            key = self.jwt_public_key_path.strip()
        if not key:
            return ""
        if os.path.exists(key):
            with open(key, encoding="utf-8") as f:
                return f.read().replace("\\n", "\n").strip()
        return key.replace("\\n", "\n").strip()

    @field_validator(
        "users_internal_auth_token",
        "catalog_internal_auth_token",
        "cart_internal_auth_token",
        "payments_internal_auth_token",
    )
    @classmethod
    def validate_internal_tokens(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Internal auth tokens must not be empty")
        return v.strip()

    @field_validator("payments_timeout_seconds")
    @classmethod
    def validate_payments_timeout(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("PAYMENTS_TIMEOUT_SECONDS must be positive")
        return v


Settings = ApiSettings


@lru_cache(maxsize=1)
def get_db_settings() -> DatabaseSettings:
    return DatabaseSettings()


@lru_cache(maxsize=1)
def get_catalog_client_settings() -> CatalogClientSettings:
    return CatalogClientSettings()


@lru_cache(maxsize=1)
def get_cart_client_settings() -> CartClientSettings:
    return CartClientSettings()


@lru_cache(maxsize=1)
def get_outbox_settings() -> OutboxWorkerSettings:
    return OutboxWorkerSettings()


@lru_cache(maxsize=1)
def get_payment_consumer_settings() -> PaymentConsumerSettings:
    return PaymentConsumerSettings()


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
