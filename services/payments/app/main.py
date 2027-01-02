"""Входна точка на FastAPI приложението за независимия Payments сервис."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import admin_router, health_router, internal_router, webhook_router
from app.config import get_api_settings
from app.db import db
from app.logging_config import RequestLoggingMiddleware, configure_logging
from app.metrics import register_metrics

configure_logging("payments", "api", only_if_unconfigured=True)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    get_api_settings()
    try:
        yield
    finally:
        db.close()


def create_app() -> FastAPI:
    """Създава и конфигурира Payments FastAPI приложението."""
    application = FastAPI(
        title="Payments Service API",
        version="0.1.0",
        docs_url="/docs",
        lifespan=lifespan,
    )
    application.add_middleware(RequestLoggingMiddleware, service_name="payments")
    register_metrics(application, "payments")
    application.include_router(health_router)
    application.include_router(admin_router)
    application.include_router(internal_router)
    application.include_router(webhook_router)
    return application


app = create_app()
