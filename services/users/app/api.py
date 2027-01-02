"""HTTP обработчици (FastAPI Routers) за Users: регистрация, вход, профил, пароли и модерация."""

import contextlib
import datetime
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Body,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.dependencies import (
    AdminUserDep,
    CurrentUserDep,
    DbSession,
    UserServiceDep,
    require_internal_auth,
)
from app.schemas import (
    AdminRoleFilter,
    AdminStatusFilter,
    AdminUserItem,
    AdminUserListResponse,
    ChangePasswordRequest,
    CookieTokenResponse,
    HealthResponse,
    InternalUserResponse,
    LogoutRequest,
    ModerationActionResponse,
    ModerationRequest,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    PasswordResetRequestResponse,
    PublicUserProfileResponse,
    RefreshTokenRequest,
    TokenResponse,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
    UserUpdateRequest,
)
from app.service import (
    UNSET,
    AccountBlocked,
    AccountClosed,
    EmailAlreadyExists,
    InvalidAccountState,
    InvalidCredentials,
    InvalidCurrentPassword,
    InvalidRefreshToken,
    InvalidResetToken,
    LastAdminProtected,
    RateLimitExceeded,
    SamePasswordError,
    SelfModerationForbidden,
    TechnicalAccountProtected,
    UserNotFound,
)
from app.tokens import create_access_token

router = APIRouter(tags=["users"])
auth_router = APIRouter(prefix="/auth", tags=["auth"])
admin_router = APIRouter(prefix="/admin", tags=["admin-users"])
internal_router = APIRouter(prefix="/internal/users", tags=["internal-users"])


@router.get("/health", response_model=HealthResponse)
def health_check(session: DbSession) -> HealthResponse:
    """Проверка за работоспособността на сервиза и достъпа до базата данни."""
    try:
        session.execute(text("SELECT 1"))
        return HealthResponse(status="ok", database="ok")
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "DATABASE_UNAVAILABLE",
                "message": f"Database check failed: {exc}",
            },
        ) from exc


@router.get("/health/live")
def health_live() -> dict[str, str]:
    """Liveness проверка без външни зависимости."""
    return {"status": "ok"}


@router.get("/health/ready", response_model=HealthResponse)
def health_ready(session: DbSession) -> HealthResponse:
    """Readiness проверка с кратка заявка SELECT 1 към PostgreSQL."""
    try:
        session.execute(text("SET LOCAL statement_timeout = '2000'"))
        session.execute(text("SELECT 1"))
        session.rollback()
        return HealthResponse(status="ok", database="ok")
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        with contextlib.suppress(SQLAlchemyError):
            session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "unavailable", "database": "unavailable"},
        ) from exc


@router.post(
    "/users",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    request: UserRegisterRequest,
    user_service: UserServiceDep,
) -> UserResponse:
    """HTTP обработчик за регистрация на нов потребител (винаги с роля customer)."""
    try:
        user = user_service.register_user(
            email=request.email,
            password=request.password,
        )
        return UserResponse.model_validate(user)
    except EmailAlreadyExists:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "EMAIL_ALREADY_EXISTS",
                "message": "User with this email already exists",
            },
        )


@router.get("/users/me", response_model=UserResponse)
def get_me(
    current_user: CurrentUserDep,
) -> UserResponse:
    """HTTP обработчик за извличане на данните на текущия автентикиран потребител."""
    return UserResponse.model_validate(current_user)


@router.patch("/users/me", response_model=UserResponse)
def update_me(
    request: UserUpdateRequest,
    current_user: CurrentUserDep,
    user_service: UserServiceDep,
) -> UserResponse:
    """HTTP обработчик за частично редактиране на профила на текущия потребител."""
    fields = request.model_fields_set
    try:
        user = user_service.update_user_profile(
            user_id=current_user.id,
            display_name=request.display_name if "display_name" in fields else UNSET,
            about=request.about if "about" in fields else UNSET,
            avatar=request.avatar if "avatar" in fields else UNSET,
            avatar_url=request.avatar_url if "avatar_url" in fields else UNSET,
        )
        return UserResponse.model_validate(user)
    except UserNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "USER_NOT_FOUND",
                "message": "User not found",
            },
        )


@router.get("/users/{user_id}/profile", response_model=PublicUserProfileResponse)
def get_public_profile(
    user_id: int,
    user_service: UserServiceDep,
) -> PublicUserProfileResponse:
    """Публичен профил без автентикация; блокиран, закрит и несъществуващ връщат еднакъв 404."""
    try:
        user = user_service.get_public_user_profile(user_id)
    except UserNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "USER_NOT_FOUND",
                "message": "User not found",
            },
        )
    created_at = user.created_at
    if created_at is not None and created_at.tzinfo is not None:
        created_at = created_at.astimezone(datetime.UTC)
    return PublicUserProfileResponse(
        id=user.id,
        display_name=user.display_name,
        about=user.about,
        avatar=user.avatar,
        avatar_url=user.avatar_url,
        registered_year=created_at.year if created_at is not None else None,
        registered_month=created_at.month if created_at is not None else None,
    )


@router.post(
    "/users/me/change-password",
    status_code=status.HTTP_204_NO_CONTENT,
)
def change_password(
    request: ChangePasswordRequest,
    current_user: CurrentUserDep,
    user_service: UserServiceDep,
) -> None:
    """HTTP обработчик за сигурна смяна на парола на текущия потребител."""
    try:
        user_service.change_password(
            user_id=current_user.id,
            current_password=request.current_password,
            new_password=request.new_password,
        )
    except InvalidCurrentPassword:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "INVALID_CURRENT_PASSWORD",
                "message": "Current password is incorrect",
            },
        )
    except SamePasswordError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "SAME_PASSWORD",
                "message": "New password must be different from current password",
            },
        )


def _resolve_cookie_mode(x_auth_mode: str | None) -> bool:
    """Връща True само при изричен заголовок X-Auth-Mode: cookie."""
    if x_auth_mode is None:
        return False
    mode = x_auth_mode.strip().lower()
    if mode in ("", "json"):
        return False
    if mode == "cookie":
        return True
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={
            "code": "INVALID_AUTH_MODE",
            "message": "Unsupported X-Auth-Mode header value",
        },
    )


def _set_refresh_cookie(
    response: Response,
    raw_refresh_token: str,
    max_age: int,
) -> None:
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=raw_refresh_token,
        max_age=max_age,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite="strict",
        path="/api/auth",
        domain=None,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value="",
        max_age=0,
        expires=0,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite="strict",
        path="/api/auth",
        domain=None,
    )


def _build_token_response(
    user_id: int,
    role: str,
    email: str,
    token_version: int,
    raw_refresh_token: str,
    refresh_expires_in: int,
    response: Response,
    *,
    cookie_mode: bool = False,
) -> TokenResponse | CookieTokenResponse:
    """Създава JSON или cookie отговор и забранява кеширането на отговора с токени."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    private_key = settings.get_private_key()
    access_token = create_access_token(
        user_id=user_id,
        role=role,
        email=email,
        token_version=token_version,
        private_key=private_key,
        algorithm=settings.jwt_algorithm,
        expire_minutes=settings.jwt_access_token_expire_minutes,
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )
    expires_in = settings.jwt_access_token_expire_minutes * 60
    if cookie_mode:
        _set_refresh_cookie(response, raw_refresh_token, refresh_expires_in)
        return CookieTokenResponse(
            access_token=access_token,
            token_type="bearer",
            expires_in=expires_in,
            refresh_expires_in=refresh_expires_in,
        )
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=expires_in,
        refresh_token=raw_refresh_token,
        refresh_expires_in=refresh_expires_in,
    )


def _invalid_refresh_response(*, clear_cookie: bool) -> JSONResponse:
    resp = JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={
            "detail": {
                "code": "INVALID_REFRESH_TOKEN",
                "message": "Invalid or expired refresh token",
            }
        },
        headers={
            "WWW-Authenticate": "Bearer",
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
        },
    )
    if clear_cookie:
        _clear_refresh_cookie(resp)
    return resp


@auth_router.post(
    "/login",
    response_model=TokenResponse | CookieTokenResponse,
)
def login(
    request: UserLoginRequest,
    response: Response,
    user_service: UserServiceDep,
    x_auth_mode: Annotated[str | None, Header(alias="X-Auth-Mode")] = None,
) -> TokenResponse | CookieTokenResponse:
    """HTTP обработчик за вход на потребител и издаване на двойка access + refresh токени."""
    cookie_mode = _resolve_cookie_mode(x_auth_mode)
    try:
        user, raw_refresh_token, refresh_expires_in = user_service.login_user(
            email=request.email,
            password=request.password,
        )
    except InvalidCredentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "INVALID_CREDENTIALS",
                "message": "Invalid email or password",
            },
            headers={"WWW-Authenticate": "Bearer"},
        )
    except AccountBlocked:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "ACCOUNT_BLOCKED",
                "message": "Account is blocked",
            },
        )
    except AccountClosed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "ACCOUNT_CLOSED",
                "message": "Account is closed",
            },
        )

    return _build_token_response(
        user_id=user.id,
        role=user.role,
        email=user.email,
        token_version=user.token_version,
        raw_refresh_token=raw_refresh_token,
        refresh_expires_in=refresh_expires_in,
        response=response,
        cookie_mode=cookie_mode,
    )


@auth_router.post(
    "/refresh",
    response_model=TokenResponse | CookieTokenResponse,
)
def refresh_tokens(
    request: Request,
    response: Response,
    user_service: UserServiceDep,
    body: Annotated[Any, Body()] = None,
    x_auth_mode: Annotated[str | None, Header(alias="X-Auth-Mode")] = None,
) -> TokenResponse | CookieTokenResponse | JSONResponse:
    """Ротира refresh токен (от cookie при X-Auth-Mode: cookie, иначе от JSON тяло)."""
    cookie_mode = _resolve_cookie_mode(x_auth_mode)
    if cookie_mode:
        raw_refresh_token = request.cookies.get(settings.refresh_cookie_name)
        if not raw_refresh_token or not raw_refresh_token.strip():
            return _invalid_refresh_response(clear_cookie=True)
    else:
        if body is None:
            raise RequestValidationError(
                [{"type": "missing", "loc": ("body",), "msg": "Field required"}]
            )
        try:
            parsed = RefreshTokenRequest.model_validate(body)
        except ValidationError as exc:
            raise RequestValidationError(exc.errors()) from exc
        raw_refresh_token = parsed.refresh_token

    try:
        user, new_refresh_token, refresh_expires_in = user_service.refresh_session(
            raw_refresh_token=raw_refresh_token
        )
    except InvalidRefreshToken:
        return _invalid_refresh_response(clear_cookie=cookie_mode)

    return _build_token_response(
        user_id=user.id,
        role=user.role,
        email=user.email,
        token_version=user.token_version,
        raw_refresh_token=new_refresh_token,
        refresh_expires_in=refresh_expires_in,
        response=response,
        cookie_mode=cookie_mode,
    )


@auth_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    user_service: UserServiceDep,
    body: Annotated[Any, Body()] = None,
    x_auth_mode: Annotated[str | None, Header(alias="X-Auth-Mode")] = None,
) -> None:
    """Прекратява текущата сесия по refresh токен (от cookie само при X-Auth-Mode: cookie).

    Повторно извикване е безопасно. Вече издаденият access токен може да остане
    валиден до изтичане на срока му (до 15 минути).
    """
    cookie_mode = _resolve_cookie_mode(x_auth_mode)
    if cookie_mode:
        raw_refresh_token = request.cookies.get(settings.refresh_cookie_name)
        if raw_refresh_token and raw_refresh_token.strip():
            user_service.logout_session(raw_refresh_token=raw_refresh_token)
        _clear_refresh_cookie(response)
        return

    if body is None:
        raise RequestValidationError(
            [{"type": "missing", "loc": ("body",), "msg": "Field required"}]
        )
    try:
        parsed = LogoutRequest.model_validate(body)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc
    user_service.logout_session(raw_refresh_token=parsed.refresh_token)


@auth_router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
def logout_all(
    response: Response,
    current_user: CurrentUserDep,
    user_service: UserServiceDep,
) -> None:
    """Прекратява всички сесии, изтрива refresh cookie и инвалидира access токените чрез token_version."""
    user_service.logout_all_sessions(user_id=current_user.id)
    _clear_refresh_cookie(response)


@auth_router.post(
    "/password-reset/request",
    response_model=PasswordResetRequestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def request_password_reset(
    body: PasswordResetRequest,
    request: Request,
    user_service: UserServiceDep,
) -> PasswordResetRequestResponse:
    """HTTP обработчик за заявяване на линк/токен за възстановяване на парола."""
    client_ip = request.client.host if request.client else None
    try:
        user_service.request_password_reset(email=body.email, client_ip=client_ip)
    except RateLimitExceeded:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "RATE_LIMIT_EXCEEDED",
                "message": "Too many password reset requests. Please try again later.",
            },
        )

    return PasswordResetRequestResponse(
        message="If the account exists and is eligible, password reset instructions have been sent."
    )


@auth_router.post(
    "/password-reset/confirm",
    status_code=status.HTTP_204_NO_CONTENT,
)
def confirm_password_reset(
    body: PasswordResetConfirmRequest,
    user_service: UserServiceDep,
) -> None:
    """HTTP обработчик за потвърждаване на нова парола с еднократен токен."""
    try:
        user_service.confirm_password_reset(
            token=body.token,
            new_password=body.new_password,
        )
    except InvalidResetToken:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "INVALID_RESET_TOKEN",
                "message": "Invalid or expired password reset token",
            },
        )


@router.post("/users/{user_id}/block", response_model=ModerationActionResponse)
def block_user(
    user_id: int,
    current_admin: AdminUserDep,
    user_service: UserServiceDep,
    request: ModerationRequest | None = None,
) -> ModerationActionResponse:
    """Администраторски обработчик за блокиране на потребител."""
    reason = request.reason if request else None
    try:
        user = user_service.block_user(
            admin_id=current_admin.id,
            target_user_id=user_id,
            reason=reason,
        )
        return ModerationActionResponse(
            id=user.id,
            email=user.email,
            status=user.status,
            message="Account has been blocked",
        )
    except SelfModerationForbidden:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "SELF_MODERATION_FORBIDDEN",
                "message": "Cannot moderate your own account",
            },
        )
    except LastAdminProtected:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "LAST_ADMIN_PROTECTED",
                "message": "Cannot moderate the last active admin",
            },
        )
    except TechnicalAccountProtected:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "TECHNICAL_ACCOUNT_PROTECTED",
                "message": "Cannot moderate technical system account",
            },
        )
    except UserNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "USER_NOT_FOUND",
                "message": f"User with id {user_id} not found",
            },
        )
    except InvalidAccountState as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "INVALID_ACCOUNT_STATE",
                "message": str(e),
            },
        )


@router.post("/users/{user_id}/unblock", response_model=ModerationActionResponse)
def unblock_user(
    user_id: int,
    current_admin: AdminUserDep,
    user_service: UserServiceDep,
    request: ModerationRequest | None = None,
) -> ModerationActionResponse:
    """Администраторски обработчик за отблокиране на потребител."""
    reason = request.reason if request else None
    try:
        user = user_service.unblock_user(
            admin_id=current_admin.id,
            target_user_id=user_id,
            reason=reason,
        )
        return ModerationActionResponse(
            id=user.id,
            email=user.email,
            status=user.status,
            message="Account has been unblocked",
        )
    except TechnicalAccountProtected:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "TECHNICAL_ACCOUNT_PROTECTED",
                "message": "Cannot moderate technical system account",
            },
        )
    except UserNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "USER_NOT_FOUND",
                "message": f"User with id {user_id} not found",
            },
        )
    except InvalidAccountState as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "INVALID_ACCOUNT_STATE",
                "message": str(e),
            },
        )


@router.post("/users/{user_id}/close", response_model=ModerationActionResponse)
def close_user(
    user_id: int,
    current_admin: AdminUserDep,
    user_service: UserServiceDep,
    request: ModerationRequest | None = None,
) -> ModerationActionResponse:
    """Администраторски обработчик за окончателно закриване на потребителски акаунт."""
    reason = request.reason if request else None
    try:
        user = user_service.close_user(
            admin_id=current_admin.id,
            target_user_id=user_id,
            reason=reason,
        )
        return ModerationActionResponse(
            id=user.id,
            email=user.email,
            status=user.status,
            message="Account has been closed",
        )
    except SelfModerationForbidden:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "SELF_MODERATION_FORBIDDEN",
                "message": "Cannot moderate your own account",
            },
        )
    except LastAdminProtected:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "LAST_ADMIN_PROTECTED",
                "message": "Cannot moderate the last active admin",
            },
        )
    except TechnicalAccountProtected:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "TECHNICAL_ACCOUNT_PROTECTED",
                "message": "Cannot moderate technical system account",
            },
        )
    except UserNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "USER_NOT_FOUND",
                "message": f"User with id {user_id} not found",
            },
        )
    except InvalidAccountState as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "INVALID_ACCOUNT_STATE",
                "message": str(e),
            },
        )


@auth_router.get("/public-key")
def get_public_key() -> dict[str, str]:
    """Връща публичния ключ на Users за локална верификация от други микросервизи."""
    return {
        "public_key": settings.get_public_key(),
        "algorithm": settings.jwt_algorithm,
        "issuer": settings.jwt_issuer,
        "audience": settings.jwt_audience,
    }


@admin_router.get("/users", response_model=AdminUserListResponse)
def list_admin_users(
    _current_admin: AdminUserDep,
    user_service: UserServiceDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    email: str | None = Query(default=None, max_length=255),
    role: Annotated[AdminRoleFilter | None, Query()] = None,
    user_status: Annotated[AdminStatusFilter | None, Query(alias="status")] = None,
) -> AdminUserListResponse:
    """Администраторски списък с потребители (пагинация, търсене по email, филтри)."""
    items, total = user_service.list_users_admin(
        limit=limit,
        offset=offset,
        email=email,
        role=role,
        status=user_status,
    )
    return AdminUserListResponse(
        items=[AdminUserItem.model_validate(u) for u in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@internal_router.get(
    "/{user_id}",
    response_model=InternalUserResponse,
    dependencies=[Depends(require_internal_auth)],
)
def get_internal_user(
    user_id: int,
    user_service: UserServiceDep,
) -> InternalUserResponse:
    """Вътрешен маршрут за валидация на потребител от други микросервизи (напр. Commerce)."""
    user = user_service.get_user_by_id(user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "USER_NOT_FOUND",
                "message": f"User with id {user_id} not found",
            },
        )
    return InternalUserResponse.model_validate(user)
