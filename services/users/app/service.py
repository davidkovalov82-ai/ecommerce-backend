"""Бизнес логика (Service слой) за потребители, профили, пароли и модерация."""

import datetime
import hashlib
import hmac
import logging
import secrets
import smtplib
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from typing import Final

from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.logging_config import get_request_id
from app.mailer import AccountMailer, EmailDeliveryError
from app.models import (
    AccountModerationLog,
    AuthSession,
    PasswordResetToken,
    RefreshToken,
    User,
    UserOutboxEvent,
)
from app.repository import UserRepository
from app.tokens import generate_refresh_token, hash_refresh_token

logger = logging.getLogger(__name__)

_TECHNICAL_ACCOUNT_EMAIL = "legacy-catalog@internal.ecommerce.com"


class _UnsetType:
    """Сентинел за поле, което не е предадено при частично обновяване."""


UNSET: Final = _UnsetType()


class EmailAlreadyExists(Exception):
    """Сигнализира, че потребител с този имейл вече съществува."""


class InvalidCredentials(Exception):
    """Сигнализира за невалиден имейл или парола при опит за автентикация."""


class AccountBlocked(Exception):
    """Сигнализира за опит за автентикация на блокиран потребител."""


class AccountClosed(Exception):
    """Сигнализира за опит за автентикация на окончателно закрит профил."""


class UserNotFound(Exception):
    """Сигнализира, че потребител с посочения идентификатор не съществува."""


class InvalidCurrentPassword(Exception):
    """Сигнализира за грешна текуща парола при опит за смяна на парола."""


class SamePasswordError(Exception):
    """Сигнализира, че новата парола съвпада със старата при опит за смяна."""


class RateLimitExceeded(Exception):
    """Сигнализира за превишен лимит на честотата на заявките."""


class InvalidResetToken(Exception):
    """Сигнализира за невалиден, изтекъл или вече използван токен за възстановяване на парола."""


class InvalidRefreshToken(Exception):
    """Сигнализира за невалиден, изтекъл, отменен или повторно използван refresh токен."""


class SelfModerationForbidden(Exception):
    """Сигнализира за недопустим опит за самомодерация от администратор."""


class TechnicalAccountProtected(Exception):
    """Сигнализира за недопустим опит за модерация на служебен системен профил."""


class LastAdminProtected(Exception):
    """Сигнализира за опит да бъде блокиран или закрит последният активен администратор."""


class InvalidAccountState(Exception):
    """Сигнализира за невалидно текущо състояние на потребителя за исканата модерация."""


# Предварително изчислен валиден Argon2 хеш за предотвратяване на timing attacks при несъществуващ потребител
_DUMMY_HASH: str = PasswordHash.recommended().hash(
    "timing_attack_mitigation_dummy_password"
)


def is_unique_email_violation(exc: IntegrityError) -> bool:
    """Проверява дали грешката е конкретно нарушение на уникалното ограничение uq_users_email."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    if diag and getattr(diag, "constraint_name", None) == "uq_users_email":
        return True
    return "uq_users_email" in str(exc)


class PasswordResetRateLimiter:
    """Ограничител на честотата на заявките за възстановяване на парола (плъзгащ се прозорец)."""

    def __init__(self, max_requests: int = 5, window_seconds: float = 900.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._history: dict[str, list[float]] = {}

    def check_and_record(self, key: str, current_time: float | None = None) -> bool:
        """Връща True ако заявката е позволена и записва опита, иначе False."""
        now = current_time if current_time is not None else time.time()
        cutoff = now - self.window_seconds
        timestamps = [t for t in self._history.get(key, []) if t > cutoff]
        if len(timestamps) >= self.max_requests:
            self._history[key] = timestamps
            return False
        timestamps.append(now)
        self._history[key] = timestamps
        return True

    def clear(self) -> None:
        """Изчиства историята на заявките."""
        self._history.clear()


_default_rate_limiter = PasswordResetRateLimiter()


def cleanup_expired_sessions_batches(
    session_factory: Callable[[], AbstractContextManager[Session]],
    *,
    batch_size: int = 500,
    max_batches: int = 1,
    now: datetime.datetime | None = None,
) -> int:
    """Изтрива изтекли сесии на ограничени порции без да изисква ApiSettings."""
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    if max_batches < 1:
        raise ValueError("max_batches must be >= 1")

    cutoff = now or datetime.datetime.now(datetime.UTC)
    total_deleted = 0
    for _ in range(max_batches):
        with session_factory() as session:
            repo = UserRepository(session)
            try:
                deleted = repo.delete_expired_sessions_batch(
                    now=cutoff,
                    batch_size=batch_size,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        total_deleted += deleted
        if deleted < batch_size:
            break
    return total_deleted


def cleanup_expired_refresh_tokens_batches(
    session_factory: Callable[[], AbstractContextManager[Session]],
    *,
    batch_size: int = 500,
    max_batches: int = 1,
    now: datetime.datetime | None = None,
) -> int:
    """Изтрива изтекли refresh токени (и при активни сесии) на ограничени порции."""
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    if max_batches < 1:
        raise ValueError("max_batches must be >= 1")

    cutoff = now or datetime.datetime.now(datetime.UTC)
    total_deleted = 0
    for _ in range(max_batches):
        with session_factory() as session:
            repo = UserRepository(session)
            try:
                deleted = repo.delete_expired_refresh_tokens_batch(
                    now=cutoff,
                    batch_size=batch_size,
                )
                session.commit()
            except Exception:
                session.rollback()
                raise
        total_deleted += deleted
        if deleted < batch_size:
            break
    return total_deleted


def _as_utc(dt: datetime.datetime) -> datetime.datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.UTC)
    return dt


class UserService:
    """Услуга за регистрация, автентикация, профили, пароли и модерация."""

    def __init__(
        self,
        user_repository: UserRepository,
        session: Session,
        password_hasher: PasswordHash | None = None,
        mailer: AccountMailer | None = None,
        rate_limiter: PasswordResetRateLimiter | None = None,
    ) -> None:
        self._user_repository = user_repository
        self._session = session
        self._password_hasher = password_hasher or PasswordHash.recommended()
        self._mailer = mailer or AccountMailer()
        self._rate_limiter = rate_limiter or _default_rate_limiter

    def get_user_by_id(self, user_id: int) -> User | None:
        """Връща потребител по ID или None ако не съществува."""
        return self._user_repository.get_by_id(user_id)

    def list_users_admin(
        self,
        *,
        limit: int,
        offset: int,
        email: str | None = None,
        role: str | None = None,
        status: str | None = None,
    ) -> tuple[Sequence[User], int]:
        """Връща списък с потребители и общ брой за администраторска проверка."""
        return self._user_repository.list_users_admin(
            limit=limit,
            offset=offset,
            email=email,
            role=role,
            status=status,
        )

    def register_user(self, email: str, password: str) -> User:
        """Сценарий: регистрация на нов потребител (винаги с роля 'customer' и статус 'active')."""
        if self._user_repository.get_by_email(email) is not None:
            raise EmailAlreadyExists(f"User with email '{email}' already exists")

        password_hash = self._password_hasher.hash(password)

        user = User(
            email=email,
            password_hash=password_hash,
            role="customer",
            status="active",
            created_at=datetime.datetime.now(datetime.UTC),
        )

        try:
            self._user_repository.create(user)
            self._session.commit()
            return user
        except IntegrityError as exc:
            self._session.rollback()
            if is_unique_email_violation(exc):
                raise EmailAlreadyExists(
                    f"User with email '{email}' already exists"
                ) from exc
            raise
        except Exception:
            self._session.rollback()
            raise

    def authenticate_user(self, email: str, password: str) -> User:
        """Сценарий: автентикация на потребител с имейл и парола."""
        user = self._user_repository.get_by_email(email)
        if user is None:
            self._password_hasher.verify(password, _DUMMY_HASH)
            raise InvalidCredentials("Invalid email or password")

        try:
            valid = self._password_hasher.verify(password, user.password_hash)
        except (UnknownHashError, ValueError):
            valid = False

        if not valid:
            raise InvalidCredentials("Invalid email or password")

        if user.status == "blocked":
            raise AccountBlocked("Account is blocked")
        if user.status == "closed":
            raise AccountClosed("Account is closed")

        return user

    def login_user(self, email: str, password: str) -> tuple[User, str, int]:
        """Автентикира потребител и създава нова сесия с хеширан refresh токен."""
        user = self.authenticate_user(email=email, password=password)
        verified_password_hash = user.password_hash

        locked_user = self._user_repository.lock_by_id(user.id)
        if locked_user is None:
            self._session.rollback()
            raise InvalidCredentials("Invalid email or password")
        if not hmac.compare_digest(locked_user.password_hash, verified_password_hash):
            self._session.rollback()
            raise InvalidCredentials("Invalid email or password")
        if locked_user.status == "blocked":
            self._session.rollback()
            raise AccountBlocked("Account is blocked")
        if locked_user.status == "closed":
            self._session.rollback()
            raise AccountClosed("Account is closed")

        raw_refresh_token = generate_refresh_token()
        token_hash = hash_refresh_token(raw_refresh_token)
        now = datetime.datetime.now(datetime.UTC)
        ttl = datetime.timedelta(days=settings.refresh_token_expire_days)
        expires_at = now + ttl

        auth_session = AuthSession(
            user_id=locked_user.id,
            created_at=now,
            expires_at=expires_at,
            last_used_at=now,
        )
        try:
            self._user_repository.create_auth_session(auth_session)
            refresh_token = RefreshToken(
                session_id=auth_session.id,
                user_id=locked_user.id,
                token_hash=token_hash,
                created_at=now,
                expires_at=expires_at,
            )
            self._user_repository.create_refresh_token(refresh_token)
            self._session.commit()
            return locked_user, raw_refresh_token, int(ttl.total_seconds())
        except Exception:
            self._session.rollback()
            raise

    def refresh_session(self, raw_refresh_token: str) -> tuple[User, str, int]:
        """Ротира refresh токен в рамките на сесия.

        Строг ред на заключване: User -> AuthSession -> RefreshToken.
        При повторно използване в прозореца REFRESH_REUSE_GRACE_SECONDS (ако сесията е
        активна и неотменена) се издава нова двойка в същата сесия без да се мести used_at.
        Извън прозореца (или при стойност 0) цялата сесия се отменя.
        """
        token_hash = hash_refresh_token(raw_refresh_token)
        initial_token = self._user_repository.get_refresh_token_by_hash(token_hash)
        if initial_token is None:
            raise InvalidRefreshToken("Invalid or expired refresh token")

        user = self._user_repository.lock_by_id(initial_token.user_id)
        auth_session = self._user_repository.lock_auth_session_by_id(
            initial_token.session_id
        )
        token_row = self._user_repository.lock_refresh_token_by_id(initial_token.id)

        if (
            user is None
            or auth_session is None
            or token_row is None
            or auth_session.user_id != user.id
            or token_row.user_id != user.id
            or token_row.session_id != auth_session.id
        ):
            self._session.rollback()
            raise InvalidRefreshToken("Invalid or expired refresh token")

        now = datetime.datetime.now(datetime.UTC)
        if user.status != "active":
            if auth_session.revoked_at is None:
                auth_session.revoked_at = now
                auth_session.revoked_reason = "account_inactive"
                self._user_repository.revoke_session_tokens(auth_session.id, now=now)
                try:
                    self._session.commit()
                except Exception:
                    self._session.rollback()
                    raise
            else:
                self._session.rollback()
            raise InvalidRefreshToken("Invalid or expired refresh token")

        if auth_session.revoked_at is not None or token_row.revoked_at is not None:
            self._session.rollback()
            raise InvalidRefreshToken("Invalid or expired refresh token")

        if _as_utc(auth_session.expires_at) <= now:
            self._session.rollback()
            raise InvalidRefreshToken("Invalid or expired refresh token")

        if token_row.used_at is not None:
            grace_seconds = settings.refresh_reuse_grace_seconds
            elapsed = (now - _as_utc(token_row.used_at)).total_seconds()
            if grace_seconds > 0 and elapsed <= grace_seconds:
                if _as_utc(token_row.expires_at) <= now:
                    self._session.rollback()
                    raise InvalidRefreshToken("Invalid or expired refresh token")

                new_raw_token = generate_refresh_token()
                new_token_hash = hash_refresh_token(new_raw_token)
                ttl = datetime.timedelta(days=settings.refresh_token_expire_days)
                new_expires_at = now + ttl
                try:
                    new_token = RefreshToken(
                        session_id=auth_session.id,
                        user_id=user.id,
                        token_hash=new_token_hash,
                        created_at=now,
                        expires_at=new_expires_at,
                    )
                    self._user_repository.create_refresh_token(new_token)
                    # Не променяме token_row.used_at, за да не се удължава прозорецът безкрайно
                    auth_session.last_used_at = now
                    auth_session.expires_at = max(
                        _as_utc(auth_session.expires_at), new_expires_at
                    )
                    self._session.commit()
                    return user, new_raw_token, int(ttl.total_seconds())
                except Exception:
                    self._session.rollback()
                    raise

            auth_session.revoked_at = now
            auth_session.revoked_reason = "refresh_token_reuse"
            self._user_repository.revoke_session_tokens(auth_session.id, now=now)
            try:
                self._session.commit()
            except Exception:
                self._session.rollback()
                raise
            logger.warning(
                "Refresh token reuse detected; revoked session_id=%s",
                auth_session.id,
            )
            raise InvalidRefreshToken("Invalid or expired refresh token")

        if _as_utc(token_row.expires_at) <= now:
            self._session.rollback()
            raise InvalidRefreshToken("Invalid or expired refresh token")

        new_raw_token = generate_refresh_token()
        new_token_hash = hash_refresh_token(new_raw_token)
        ttl = datetime.timedelta(days=settings.refresh_token_expire_days)
        new_expires_at = now + ttl

        try:
            new_token = RefreshToken(
                session_id=auth_session.id,
                user_id=user.id,
                token_hash=new_token_hash,
                created_at=now,
                expires_at=new_expires_at,
            )
            self._user_repository.create_refresh_token(new_token)
            token_row.used_at = now
            token_row.replaced_by_id = new_token.id
            auth_session.last_used_at = now
            auth_session.expires_at = max(
                _as_utc(auth_session.expires_at), new_expires_at
            )
            self._session.commit()
            return user, new_raw_token, int(ttl.total_seconds())
        except Exception:
            self._session.rollback()
            raise

    def logout_session(self, raw_refresh_token: str) -> None:
        """Прекратява текущата сесия по refresh токен; повторът и неизвестен токен са безопасни.

        Не увеличава token_version: останалите сесии остават активни, а издаденият
        access токен на тази сесия изтича самостоятелно до 15 минути.
        """
        token_hash = hash_refresh_token(raw_refresh_token)
        initial_token = self._user_repository.get_refresh_token_by_hash(token_hash)
        if initial_token is None:
            return

        self._user_repository.lock_by_id(initial_token.user_id)
        auth_session = self._user_repository.lock_auth_session_by_id(
            initial_token.session_id
        )
        if auth_session is None or auth_session.revoked_at is not None:
            return

        now = datetime.datetime.now(datetime.UTC)
        auth_session.revoked_at = now
        auth_session.revoked_reason = "logout"
        self._user_repository.revoke_session_tokens(auth_session.id, now=now)
        try:
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

    def logout_all_sessions(self, user_id: int) -> None:
        """Прекратява всички сесии на потребителя и незабавно инвалидира access токените."""
        user = self._user_repository.lock_by_id(user_id)
        if user is None:
            raise UserNotFound(f"User with id {user_id} not found")

        user.token_version += 1
        self._user_repository.revoke_all_user_sessions(user.id, reason="logout_all")
        try:
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

    def cleanup_expired_sessions(
        self,
        batch_size: int | None = None,
        max_batches: int = 1,
        now: datetime.datetime | None = None,
    ) -> int:
        """Изтрива изтекли сесии на ограничени порции."""
        effective_batch_size = (
            batch_size
            if batch_size is not None
            else settings.session_cleanup_batch_size
        )
        if effective_batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        if max_batches < 1:
            raise ValueError("max_batches must be >= 1")

        cutoff = now or datetime.datetime.now(datetime.UTC)
        total_deleted = 0
        for _ in range(max_batches):
            try:
                deleted = self._user_repository.delete_expired_sessions_batch(
                    now=cutoff,
                    batch_size=effective_batch_size,
                )
                self._session.commit()
            except Exception:
                self._session.rollback()
                raise
            total_deleted += deleted
            if deleted < effective_batch_size:
                break
        return total_deleted

    def cleanup_expired_refresh_tokens(
        self,
        batch_size: int | None = None,
        max_batches: int = 1,
        now: datetime.datetime | None = None,
    ) -> int:
        """Изтрива изтекли refresh токени (и при активни сесии) на ограничени порции."""
        effective_batch_size = (
            batch_size
            if batch_size is not None
            else settings.session_cleanup_batch_size
        )
        if effective_batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        if max_batches < 1:
            raise ValueError("max_batches must be >= 1")

        cutoff = now or datetime.datetime.now(datetime.UTC)
        total_deleted = 0
        for _ in range(max_batches):
            try:
                deleted = self._user_repository.delete_expired_refresh_tokens_batch(
                    now=cutoff,
                    batch_size=effective_batch_size,
                )
                self._session.commit()
            except Exception:
                self._session.rollback()
                raise
            total_deleted += deleted
            if deleted < effective_batch_size:
                break
        return total_deleted

    def get_public_user_profile(self, user_id: int) -> User:
        """Връща активен потребител за публичния профил; иначе UserNotFound."""
        user = self._user_repository.get_by_id(user_id)
        if user is None or user.status != "active":
            raise UserNotFound("User not found")
        return user

    def update_user_profile(
        self,
        user_id: int,
        *,
        display_name: str | None | _UnsetType = UNSET,
        about: str | None | _UnsetType = UNSET,
        avatar: str | None | _UnsetType = UNSET,
        avatar_url: str | None | _UnsetType = UNSET,
    ) -> User:
        """Сценарий: частично обновяване на профила на потребителя."""
        user = self._user_repository.get_by_id(user_id)
        if user is None:
            raise UserNotFound(f"User with id {user_id} not found")

        if not isinstance(display_name, _UnsetType):
            user.display_name = display_name
        if not isinstance(about, _UnsetType):
            user.about = about
        if not isinstance(avatar, _UnsetType):
            user.avatar = avatar
        if not isinstance(avatar_url, _UnsetType):
            user.avatar_url = avatar_url
        try:
            self._session.commit()
            self._session.refresh(user)
            return user
        except Exception:
            self._session.rollback()
            raise

    def change_password(
        self,
        user_id: int,
        current_password: str,
        new_password: str,
    ) -> None:
        """Сценарий: сигурна смяна на паролата с инвалидиране на съществуващи JWT сесии."""
        user = self._user_repository.lock_by_id(user_id)
        if user is None:
            raise UserNotFound(f"User with id {user_id} not found")

        try:
            valid = self._password_hasher.verify(current_password, user.password_hash)
        except (UnknownHashError, ValueError):
            valid = False

        if not valid:
            raise InvalidCurrentPassword("Current password is incorrect")

        if current_password == new_password:
            raise SamePasswordError(
                "New password must be different from current password"
            )

        user.password_hash = self._password_hasher.hash(new_password)
        user.token_version += 1
        self._user_repository.invalidate_user_reset_tokens(user.id)
        self._user_repository.revoke_all_user_sessions(
            user.id, reason="password_changed"
        )

        try:
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

    def request_password_reset(self, email: str, client_ip: str | None = None) -> None:
        """Сценарий: заявка за възстановяване на парола по имейл."""
        if client_ip and not self._rate_limiter.check_and_record(f"ip:{client_ip}"):
            raise RateLimitExceeded(
                "Too many password reset requests. Please try again later."
            )
        if not self._rate_limiter.check_and_record(f"email:{email.lower()}"):
            raise RateLimitExceeded(
                "Too many password reset requests. Please try again later."
            )

        user = self._user_repository.get_by_email(email)
        if user is None:
            return

        if user.email == _TECHNICAL_ACCOUNT_EMAIL or user.password_hash.startswith("!"):
            return

        if user.status != "active":
            return

        locked_user = self._user_repository.lock_by_id(user.id)
        if locked_user is None or locked_user.status != "active":
            return

        plain_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(plain_token.encode("utf-8")).hexdigest()
        expires_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(
            minutes=settings.password_reset_expire_minutes
        )

        token_record = PasswordResetToken(
            user_id=locked_user.id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        try:
            self._user_repository.create_password_reset_token(token_record)
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

        reset_url = f"{settings.password_reset_base_url}?token={plain_token}"
        try:
            self._mailer.send_password_reset_email(
                to_email=locked_user.email,
                token=plain_token,
                reset_url=reset_url,
            )
        except (EmailDeliveryError, OSError, smtplib.SMTPException) as exc:
            error_kind = getattr(exc, "error_kind", type(exc).__name__)
            log_fn = (
                logger.error
                if error_kind in ("auth_error", "tls_error")
                else logger.warning
            )
            log_fn(
                "Failed to deliver password reset email to %s: error_kind=%s error=%s",
                locked_user.email,
                error_kind,
                str(exc) if isinstance(exc, EmailDeliveryError) else type(exc).__name__,
            )
            return

    def confirm_password_reset(self, token: str, new_password: str) -> None:
        """Сценарий: потвърждаване на нова парола с еднократен токен."""
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

        initial_token = self._user_repository.get_password_reset_token_by_hash(
            token_hash
        )
        now = datetime.datetime.now(datetime.UTC)
        if (
            initial_token is None
            or initial_token.used_at is not None
            or initial_token.expires_at < now
        ):
            raise InvalidResetToken("Invalid or expired password reset token")

        user = self._user_repository.lock_by_id(initial_token.user_id)
        if user is None or user.status != "active":
            raise InvalidResetToken("Invalid or expired password reset token")

        token_record = self._user_repository.get_password_reset_token_for_update(
            token_hash
        )
        now_fresh = datetime.datetime.now(datetime.UTC)
        if (
            token_record is None
            or token_record.used_at is not None
            or token_record.expires_at < now_fresh
            or token_record.user_id != user.id
        ):
            raise InvalidResetToken("Invalid or expired password reset token")

        token_record.used_at = now_fresh
        self._user_repository.invalidate_user_reset_tokens(user.id)
        self._user_repository.revoke_all_user_sessions(user.id, reason="password_reset")
        user.password_hash = self._password_hasher.hash(new_password)
        user.token_version += 1

        try:
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

    def block_user(
        self, admin_id: int, target_user_id: int, reason: str | None = None
    ) -> User:
        """Сценарий: администратор блокира потребителски акаунт."""
        if admin_id == target_user_id:
            raise SelfModerationForbidden("Cannot moderate your own account")

        self._user_repository.acquire_admin_moderation_lock()
        target_user = self._user_repository.lock_by_id(target_user_id)
        if target_user is None:
            raise UserNotFound(f"User with id {target_user_id} not found")

        if (
            target_user.email == _TECHNICAL_ACCOUNT_EMAIL
            or target_user.password_hash.startswith("!")
        ):
            raise TechnicalAccountProtected("Cannot moderate technical system account")

        if target_user.status == "closed":
            raise InvalidAccountState("Cannot block an already closed account")

        if (
            target_user.role == "admin"
            and target_user.status == "active"
            and self._user_repository.count_active_admins() <= 1
        ):
            raise LastAdminProtected("Cannot block or close the last active admin")

        target_user.status = "blocked"
        target_user.token_version += 1
        self._user_repository.invalidate_user_reset_tokens(target_user.id)
        self._user_repository.revoke_all_user_sessions(
            target_user.id, reason="account_blocked"
        )

        log_entry = AccountModerationLog(
            user_id=target_user.id,
            admin_id=admin_id,
            action="blocked",
            reason=reason,
        )
        self._user_repository.create_moderation_log(log_entry)

        event_id = str(uuid.uuid4())
        outbox_event = UserOutboxEvent(
            event_id=event_id,
            event_type="user.blocked",
            user_id=target_user.id,
            request_id=get_request_id(),
            payload={
                "event_id": event_id,
                "event_type": "user.blocked",
                "user_id": target_user.id,
                "status": "blocked",
                "action": "blocked",
                "occurred_at": datetime.datetime.now(datetime.UTC).isoformat(),
            },
        )
        self._user_repository.create_outbox_event(outbox_event)

        try:
            self._session.commit()
            return target_user
        except Exception:
            self._session.rollback()
            raise

    def unblock_user(
        self, admin_id: int, target_user_id: int, reason: str | None = None
    ) -> User:
        """Сценарий: администратор отблокира потребителски акаунт."""
        target_user = self._user_repository.lock_by_id(target_user_id)
        if target_user is None:
            raise UserNotFound(f"User with id {target_user_id} not found")

        if (
            target_user.email == _TECHNICAL_ACCOUNT_EMAIL
            or target_user.password_hash.startswith("!")
        ):
            raise TechnicalAccountProtected("Cannot moderate technical system account")

        if target_user.status == "closed":
            raise InvalidAccountState("Closed accounts cannot be unblocked")

        if target_user.status == "active":
            raise InvalidAccountState("Account is already active")

        target_user.status = "active"
        target_user.token_version += 1
        self._user_repository.invalidate_user_reset_tokens(target_user.id)
        self._user_repository.revoke_all_user_sessions(
            target_user.id, reason="account_unblocked"
        )

        log_entry = AccountModerationLog(
            user_id=target_user.id,
            admin_id=admin_id,
            action="unblocked",
            reason=reason,
        )
        self._user_repository.create_moderation_log(log_entry)

        event_id = str(uuid.uuid4())
        outbox_event = UserOutboxEvent(
            event_id=event_id,
            event_type="user.unblocked",
            user_id=target_user.id,
            request_id=get_request_id(),
            payload={
                "event_id": event_id,
                "event_type": "user.unblocked",
                "user_id": target_user.id,
                "status": "active",
                "action": "unblocked",
                "occurred_at": datetime.datetime.now(datetime.UTC).isoformat(),
            },
        )
        self._user_repository.create_outbox_event(outbox_event)

        try:
            self._session.commit()
            return target_user
        except Exception:
            self._session.rollback()
            raise

    def close_user(
        self, admin_id: int, target_user_id: int, reason: str | None = None
    ) -> User:
        """Сценарий: администратор окончателно закрива потребителски акаунт."""
        if admin_id == target_user_id:
            raise SelfModerationForbidden("Cannot moderate your own account")

        self._user_repository.acquire_admin_moderation_lock()
        target_user = self._user_repository.lock_by_id(target_user_id)
        if target_user is None:
            raise UserNotFound(f"User with id {target_user_id} not found")

        if (
            target_user.email == _TECHNICAL_ACCOUNT_EMAIL
            or target_user.password_hash.startswith("!")
        ):
            raise TechnicalAccountProtected("Cannot moderate technical system account")

        if target_user.status == "closed":
            raise InvalidAccountState("Account is already closed")

        if (
            target_user.role == "admin"
            and target_user.status == "active"
            and self._user_repository.count_active_admins() <= 1
        ):
            raise LastAdminProtected("Cannot block or close the last active admin")

        target_user.status = "closed"
        target_user.token_version += 1
        self._user_repository.invalidate_user_reset_tokens(target_user.id)
        self._user_repository.revoke_all_user_sessions(
            target_user.id, reason="account_closed"
        )

        log_entry = AccountModerationLog(
            user_id=target_user.id,
            admin_id=admin_id,
            action="closed",
            reason=reason,
        )
        self._user_repository.create_moderation_log(log_entry)

        event_id = str(uuid.uuid4())
        outbox_event = UserOutboxEvent(
            event_id=event_id,
            event_type="user.closed",
            user_id=target_user.id,
            request_id=get_request_id(),
            payload={
                "event_id": event_id,
                "event_type": "user.closed",
                "user_id": target_user.id,
                "status": "closed",
                "action": "closed",
                "occurred_at": datetime.datetime.now(datetime.UTC).isoformat(),
            },
        )
        self._user_repository.create_outbox_event(outbox_event)

        try:
            self._session.commit()
            return target_user
        except Exception:
            self._session.rollback()
            raise
