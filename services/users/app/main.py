"""Главно FastAPI приложение за микросервиса Users."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import auth_router, internal_router, router
from app.config import get_api_settings
from app.db import db
from app.logging_config import RequestLoggingMiddleware, configure_logging
from app.metrics import register_metrics

configure_logging("users", "api", only_if_unconfigured=True)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Управление на ресурсите при стартиране и спиране на Users."""
    get_api_settings()
    yield
    db.close()


app = FastAPI(
    title="Users Service",
    description="Микросервис за регистрация, автентикация и управление на потребители.",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(RequestLoggingMiddleware, service_name="users")
register_metrics(app, "users")

app.include_router(router)
app.include_router(auth_router)
app.include_router(internal_router)
