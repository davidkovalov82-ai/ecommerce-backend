"""Главен модул за стартиране на FastAPI приложението на Media."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import health_router, media_router
from app.config import get_settings
from app.logging_config import RequestLoggingMiddleware, configure_logging
from app.metrics import register_metrics

configure_logging("media", "api", only_if_unconfigured=True)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Валидира конфигурацията при стартиране на Media сервиса."""
    get_settings()
    yield


def create_app() -> FastAPI:
    """Фабрична функция за създаване на Media FastAPI приложението."""
    app = FastAPI(
        title="Media API",
        version="0.1.0",
        docs_url="/docs",
        lifespan=lifespan,
    )
    app.add_middleware(RequestLoggingMiddleware, service_name="media")
    register_metrics(app, "media")
    app.include_router(health_router)
    app.include_router(media_router)
    return app


app = create_app()
