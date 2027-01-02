"""Pydantic схеми за API на Users."""

import datetime
import re
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

AvatarPreset = Literal["plant", "camera", "mug", "headphones", "sneaker"]
AVATAR_URL_RE = re.compile(r"^/media/[0-9a-f]{32}\.webp$")


class UserRegisterRequest(BaseModel):
    """Схема за входните данни при регистрация на потребител."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=15, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, v: object) -> object:
        """Валидира и нормализира имейл адреса: премахва външни интервали и прави буквите малки."""
        if isinstance(v, str):
            return v.strip().lower()
        return v


class UserLoginRequest(BaseModel):
    """Схема за входните данни при вход (логин) на потребител."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, v: object) -> object:
        """Нормализира имейл адреса (strip и lowercase), без да променя интервалите в паролата."""
        if isinstance(v, str):
            return v.strip().lower()
        return v


class CookieTokenResponse(BaseModel):
    """Схема за отговор в браузърен cookie режим (refresh токенът е само в HttpOnly cookie)."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    refresh_expires_in: int


class TokenResponse(CookieTokenResponse):
    """Схема за отговор в JSON режим с издадена двойка access + refresh токени."""

    refresh_token: str


class RefreshTokenRequest(BaseModel):
    """Схема за заявка за обновяване на токените чрез refresh токен."""

    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=1, max_length=512)

    @field_validator("refresh_token")
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("refresh_token must not be empty")
        return v


class LogoutRequest(BaseModel):
    """Схема за изход от текущата сесия по refresh токен."""

    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=1, max_length=512)

    @field_validator("refresh_token")
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("refresh_token must not be empty")
        return v


class UserResponse(BaseModel):
    """Публична схема за отговор с данни на текущия потребител (без парола или хеш)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    role: str
    display_name: str | None = None
    about: str | None = None
    avatar: AvatarPreset | None = None
    avatar_url: str | None = None
    created_at: datetime.datetime | None = None


class PublicUserProfileResponse(BaseModel):
    """Публичен профил без имейл, роля, статус и точна дата на регистрация."""

    id: int
    display_name: str | None = None
    about: str | None = None
    avatar: AvatarPreset | None = None
    avatar_url: str | None = None
    registered_year: int | None = None
    registered_month: int | None = None


class UserUpdateRequest(BaseModel):
    """Схема за частично редактиране на потребителски профил."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = None
    about: str | None = None
    avatar: AvatarPreset | None = None
    avatar_url: str | None = None

    @field_validator("avatar_url")
    @classmethod
    def validate_avatar_url(cls, v: str | None) -> str | None:
        """Приема само null или строго /media/<32hex>.webp."""
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return None
        if not AVATAR_URL_RE.fullmatch(cleaned):
            raise ValueError("avatar_url must match /media/<id>.webp")
        return cleaned

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, v: str | None) -> str | None:
        """Нормализира и валидира display_name.

        Явен null връща None (изчистване на името).
        За низове премахва външните интервали и изисква дължина между 1 и 80 знака.
        Отхвърля нулеви символи (\0) с 422.
        """
        if v is None:
            return None
        if "\0" in v or "\x00" in v:
            raise ValueError("display_name cannot contain null characters")
        cleaned = v.strip()
        if not (1 <= len(cleaned) <= 80):
            raise ValueError("display_name must be between 1 and 80 characters")
        return cleaned

    @field_validator("about")
    @classmethod
    def validate_about(cls, v: str | None) -> str | None:
        """Нормализира и валидира about (до 300 символа; празно/null изчиства)."""
        if v is None:
            return None
        if "\0" in v or "\x00" in v:
            raise ValueError("about cannot contain null characters")
        normalized = v.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not normalized:
            return None
        if len(normalized) > 300:
            raise ValueError("about must be at most 300 characters")
        return normalized


class ChangePasswordRequest(BaseModel):
    """Схема за заявка за смяна на парола на текущия потребител."""

    model_config = ConfigDict(extra="forbid")

    current_password: str
    new_password: str = Field(min_length=15, max_length=128)

    @model_validator(mode="after")
    def verify_passwords_differ(self) -> "ChangePasswordRequest":
        """Проверява дали новата парола се различава от текущата."""
        if self.current_password == self.new_password:
            raise ValueError("New password must be different from current password")
        return self


class PasswordResetRequest(BaseModel):
    """Схема за заявка за изпращане на имейл за възстановяване на парола."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, v: object) -> object:
        """Нормализира имейл адреса: премахва празни пространства и прави буквите малки."""
        if isinstance(v, str):
            return v.strip().lower()
        return v


class PasswordResetConfirmRequest(BaseModel):
    """Схема за потвърждаване на възстановяването на парола с еднократен токен."""

    model_config = ConfigDict(extra="forbid")

    token: str
    new_password: str = Field(min_length=15, max_length=128)


class PasswordResetRequestResponse(BaseModel):
    """Схема за отговор при заявка за възстановяване на парола (202 Accepted)."""

    message: str


class ModerationRequest(BaseModel):
    """Схема за входни данни при администраторска модерация (блокиране/затваряне)."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = None


class ModerationActionResponse(BaseModel):
    """Схема за резултат от административно модераторско действие."""

    id: int
    email: str
    status: str
    message: str


class InternalUserResponse(BaseModel):
    """Схема за вътрешна валидация на потребител между микросервизи."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    role: str
    status: str
    token_version: int
    display_name: str | None = None


class AdminUserItem(BaseModel):
    """Публично за админа представяне на потребител (без парола, хеш и token_version)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    role: str
    status: str
    display_name: str | None = None


class AdminUserListResponse(BaseModel):
    """Странициран отговор за администраторския списък с потребители."""

    items: list[AdminUserItem]
    total: int
    limit: int
    offset: int


AdminRoleFilter = Literal["customer", "admin"]
AdminStatusFilter = Literal["active", "blocked", "closed"]


class HealthResponse(BaseModel):
    """Схема за отговор от health endpoint."""

    status: str = "ok"
    database: str = "ok"
