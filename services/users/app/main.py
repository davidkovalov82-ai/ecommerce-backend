"""Главно FastAPI приложение за микросервиса Users."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api import admin_router, auth_router, internal_router, router
from app.config import get_api_settings
from app.db import db
from app.logging_config import (
    RequestLoggingMiddleware,
    configure_logging,
    redact_sensitive_text,
)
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


@app.exception_handler(RequestValidationError)
async def sanitized_validation_exception_handler(
    _request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Връща 422 без полето 'input', за да не изтичат пароли или токени в грешките."""
    sanitized = [
        {
            "type": err.get("type"),
            "loc": err.get("loc"),
            "msg": redact_sensitive_text(str(err.get("msg", ""))),
        }
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": sanitized},
    )


app.add_middleware(RequestLoggingMiddleware, service_name="users")
register_metrics(app, "users")

app.include_router(router)
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(internal_router)
