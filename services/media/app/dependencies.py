"""FastAPI зависимости за Media."""

from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.service import MediaService
from app.storage import MediaStorage, S3MediaStorage
from app.tokens import InvalidToken, TokenData, decode_access_token
from app.users_client import (
    UsersClient,
    UsersServiceAuthError,
    UsersServiceUnavailableError,
)

oauth2_scheme = HTTPBearer(auto_error=False)
_users_client: UsersClient | None = None
_media_storage: MediaStorage | None = None


def get_users_client() -> UsersClient:
    """Връща клиент към Users сервиса."""
    global _users_client
    if _users_client is None:
        _users_client = UsersClient()
    return _users_client


def get_media_storage() -> MediaStorage:
    """Връща S3 хранилище за медия."""
    global _media_storage
    if _media_storage is None:
        _media_storage = S3MediaStorage()
    return _media_storage


def get_media_service(
    storage: Annotated[MediaStorage, Depends(get_media_storage)],
) -> MediaService:
    """Фабрика за MediaService."""
    return MediaService(storage=storage)


MediaStorageDep = Annotated[MediaStorage, Depends(get_media_storage)]
MediaServiceDep = Annotated[MediaService, Depends(get_media_service)]


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(oauth2_scheme)],
    users_client: Annotated[UsersClient, Depends(get_users_client)],
) -> TokenData:
    """Извлича и верифицира потребителя по RS256 JWT и проверява статуса му в Users."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "AUTHENTICATION_REQUIRED",
                "message": "Authentication required",
            },
        )

    try:
        token_data = decode_access_token(credentials.credentials)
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
            detail={
                "code": "USER_NOT_FOUND",
                "message": "User not found",
            },
        )

    if remote_user.token_version != token_data.token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "INVALID_TOKEN",
                "message": "Token has been revoked",
            },
        )

    if remote_user.status == "blocked":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "ACCOUNT_BLOCKED",
                "message": "Account is blocked",
            },
        )
    if remote_user.status == "closed":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "ACCOUNT_CLOSED",
                "message": "Account is closed",
            },
        )
    if remote_user.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "ACCOUNT_INACTIVE",
                "message": "Account is inactive",
            },
        )

    return TokenData(
        user_id=remote_user.id,
        role=remote_user.role,
        email=remote_user.email,
        token_version=remote_user.token_version,
    )


CurrentUserDep = Annotated[TokenData, Depends(get_current_user)]
