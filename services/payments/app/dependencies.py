"""FastAPI зависимости и автентикация на вътрешните операции в Payments."""

import hmac
from collections.abc import Generator
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.repository import PaymentRepository
from app.service import PaymentService
from app.stripe_client import StripeClient
from app.tokens import InvalidToken, TokenData, decode_access_token
from app.users_client import (
    UsersClient,
    UsersServiceAuthError,
    UsersServiceUnavailableError,
)

oauth2_scheme = HTTPBearer(auto_error=False)
_users_client: UsersClient | None = None


def get_users_client() -> UsersClient:
    """Връща клиент към Users сервиса."""
    global _users_client
    if _users_client is None:
        _users_client = UsersClient()
    return _users_client


def get_db_session() -> Generator[Session]:
    """Отваря и гарантирано затваря синхронна SQLAlchemy сесия за една HTTP заявка."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_db_session)]


def get_stripe_client() -> StripeClient:
    """Фабрика за StripeClient (лесна за подмяна в тестове)."""
    return StripeClient()


def get_payment_repository(session: DbSession) -> PaymentRepository:
    return PaymentRepository(session)


def get_payment_service(
    session: DbSession,
    repository: Annotated[PaymentRepository, Depends(get_payment_repository)],
    stripe_client: Annotated[StripeClient, Depends(get_stripe_client)],
) -> PaymentService:
    return PaymentService(
        repository=repository,
        session=session,
        stripe_client=stripe_client,
    )


PaymentServiceDep = Annotated[PaymentService, Depends(get_payment_service)]


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(oauth2_scheme)],
    users_client: Annotated[UsersClient, Depends(get_users_client)],
) -> TokenData:
    """Верифицира RS256 JWT токен и проверява статус, роля и token_version в Users."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "AUTHENTICATION_REQUIRED",
                "message": "Authentication required",
            },
        )

    try:
        token_data = decode_access_token(
            credentials.credentials,
            algorithm=settings.jwt_algorithm,
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
        )
    except InvalidToken as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": str(exc)},
        ) from exc

    try:
        remote_user = users_client.get_user_status(token_data.user_id)
    except (UsersServiceUnavailableError, UsersServiceAuthError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "USERS_SERVICE_UNAVAILABLE",
                "message": "Users service is unavailable",
            },
        )

    if remote_user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "USER_NOT_FOUND", "message": "User not found"},
        )

    if remote_user.token_version != token_data.token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Token has been revoked"},
        )

    if remote_user.status == "blocked":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ACCOUNT_BLOCKED", "message": "Account is blocked"},
        )
    if remote_user.status == "closed":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ACCOUNT_CLOSED", "message": "Account is closed"},
        )
    if remote_user.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ACCOUNT_INACTIVE", "message": "Account is inactive"},
        )

    return TokenData(
        user_id=remote_user.id,
        role=remote_user.role,
        email=remote_user.email,
        token_version=remote_user.token_version,
    )


CurrentUserDep = Annotated[TokenData, Depends(get_current_user)]


def get_admin_user(current_user: CurrentUserDep) -> TokenData:
    """Проверява дали потребителят е активен администратор."""
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN", "message": "Admin privileges required"},
        )
    return current_user


AdminUserDep = Annotated[TokenData, Depends(get_admin_user)]


def require_internal_auth(
    x_internal_token: Annotated[str | None, Header(alias="X-Internal-Token")] = None,
) -> None:
    """Защитава вътрешните endpoints на Payments от произволни външни клиенти."""
    expected = settings.internal_auth_token
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "INTERNAL_AUTH_NOT_CONFIGURED",
                "message": "Internal payment service token is not configured",
            },
        )
    if not x_internal_token or not hmac.compare_digest(x_internal_token, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "INVALID_INTERNAL_TOKEN",
                "message": "Unauthorized internal request",
            },
        )
