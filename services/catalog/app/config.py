"""Конфигурация на услугата Catalog чрез Pydantic Settings (разделена по роли)."""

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
    db_user: str = "catalog"
    db_password: str
    db_name: str = "catalog"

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
        """Генерира стандартен SQLAlchemy URL адрес за връзка с PostgreSQL."""
        return (
            f"postgresql+psycopg://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def admin_database_url(self) -> str:
        """Администраторски URL адрес за подготовка на тестовата база в pytest."""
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
    """Настройки за catalog-user-consumer worker (БД + RabbitMQ)."""

    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_user: str
    rabbitmq_password: str
    rabbitmq_vhost: str = "/"
    rabbitmq_users_exchange: str = "users.events"
    rabbitmq_users_queue: str = "catalog.user_events"
    rabbitmq_management_port: int = 15672
    rabbitmq_dlx_exchange: str = "catalog.dlx"
    rabbitmq_dlq_queue: str = "catalog.user_events.dlq"
    rabbitmq_dlq_routing_key: str = "catalog.user_events.dead"
    rabbitmq_dlx_policy_name: str = "catalog-user-events-dlx"
    rabbitmq_prefetch_count: int = 10

    @field_validator("rabbitmq_user", "rabbitmq_password")
    @classmethod
    def validate_rabbitmq_credentials(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("RABBITMQ_USER and RABBITMQ_PASSWORD must not be empty")
        return v


class ApiSettings(DatabaseSettings):
    """Настройки за HTTP API процеса на Catalog (без RabbitMQ)."""

    app_port: int = 8003

    # Задължителен таен токен за междусервизен вътрешен достъп (/internal/*)
    internal_auth_token: str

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

    @field_validator("internal_auth_token", "users_internal_auth_token")
    @classmethod
    def validate_tokens(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Internal auth tokens must not be empty")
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
