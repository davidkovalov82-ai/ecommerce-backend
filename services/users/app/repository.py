"""Слой за достъп до данни (Repository) за потребителите, токените и одит логовете."""

import datetime
from collections.abc import Sequence

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.models import (
    AccountModerationLog,
    AuthSession,
    PasswordResetToken,
    RefreshToken,
    User,
    UserOutboxEvent,
)


class UserRepository:
    """Хранилище за изпълнение на SQL заявки към таблицата users и свързаните записи."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, user_id: int) -> User | None:
        """Връща потребител по ID или None."""
        return self._session.get(User, user_id)

    def get_by_email(self, email: str) -> User | None:
        """Връща потребител по нормализиран имейл или None."""
        stmt = select(User).where(User.email == email)
        return self._session.scalar(stmt)

    def list_users_admin(
        self,
        *,
        limit: int,
        offset: int,
        email: str | None = None,
        role: str | None = None,
        status: str | None = None,
    ) -> tuple[Sequence[User], int]:
        """Връща страница с потребители и общ брой за админ списъка с филтри."""
        conditions = []
        if email is not None and email.strip():
            escaped = (
                email.strip()
                .lower()
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            conditions.append(User.email.ilike(f"%{escaped}%", escape="\\"))
        if role is not None:
            conditions.append(User.role == role)
        if status is not None:
            conditions.append(User.status == status)

        count_stmt = select(func.count(User.id))
        items_stmt = select(User).order_by(User.id.asc()).limit(limit).offset(offset)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            items_stmt = items_stmt.where(*conditions)

        total = int(self._session.scalar(count_stmt) or 0)
        items = self._session.scalars(items_stmt).all()
        return items, total

    def create(self, user: User) -> User:
        """Добавя потребител в текущата сесия и прави flush."""
        self._session.add(user)
        self._session.flush()
        return user

    def acquire_admin_moderation_lock(self) -> None:
        """Сериализира модерацията на администратори в рамките на текущата транзакция."""
        self._session.execute(text("SELECT pg_advisory_xact_lock(74291031)"))

    def count_active_admins(self) -> int:
        """Връща броя на активните администратори."""
        stmt = select(func.count(User.id)).where(
            User.role == "admin",
            User.status == "active",
        )
        return int(self._session.scalar(stmt) or 0)

    def lock_by_id(self, user_id: int) -> User | None:
        """Заключва реда на потребителя с FOR UPDATE и опреснява данните му от БД."""
        stmt = (
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalar(stmt)

    def create_password_reset_token(
        self, token_record: PasswordResetToken
    ) -> PasswordResetToken:
        """Записва нов хеширан токен за възстановяване на парола."""
        self._session.add(token_record)
        self._session.flush()
        return token_record

    def get_password_reset_token_by_hash(
        self, token_hash: str
    ) -> PasswordResetToken | None:
        """Извлича запис на токен за възстановяване по неговия хеш без заключване."""
        stmt = select(PasswordResetToken).where(
            PasswordResetToken.token_hash == token_hash
        )
        return self._session.scalar(stmt)

    def get_password_reset_token_for_update(
        self, token_hash: str
    ) -> PasswordResetToken | None:
        """Извлича и заключва запис на токен за възстановяване по неговия хеш."""
        stmt = (
            select(PasswordResetToken)
            .where(PasswordResetToken.token_hash == token_hash)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalar(stmt)

    def invalidate_user_reset_tokens(self, user_id: int) -> None:
        """Инвалидира всички неизползвани токени за възстановяване на даден потребител."""
        now = datetime.datetime.now(datetime.UTC)
        stmt = (
            update(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == user_id,
                PasswordResetToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        self._session.execute(stmt)
        self._session.flush()

    def create_moderation_log(
        self, log_entry: AccountModerationLog
    ) -> AccountModerationLog:
        """Записва събитие в одитния журнал за модерация."""
        self._session.add(log_entry)
        self._session.flush()
        return log_entry

    def sync_sequences(self) -> None:
        """Синхронизира PostgreSQL sequence броячите, без да ги намалява, ако вече изпреварват max(id)."""
        for table in (
            "users",
            "account_moderation_logs",
            "password_reset_tokens",
            "auth_sessions",
            "refresh_tokens",
        ):
            seq = self._session.scalar(
                text(f"SELECT pg_get_serial_sequence('{table}', 'id')")
            )
            if not seq:
                continue

            max_id = self._session.scalar(text(f"SELECT MAX(id) FROM {table}"))
            if max_id is None:
                continue

            seq_row = (
                self._session.execute(text(f"SELECT last_value, is_called FROM {seq}"))
                .mappings()
                .one()
            )
            curr_val = int(seq_row["last_value"])
            is_called = bool(seq_row["is_called"])

            if max_id > curr_val or (max_id == curr_val and not is_called):
                self._session.execute(
                    text(f"SELECT setval('{seq}', :new_val, true)"),
                    {"new_val": max_id},
                )

    def create_outbox_event(self, event: UserOutboxEvent) -> UserOutboxEvent:
        """Записва ново outbox събитие в същата транзакция."""
        self._session.add(event)
        self._session.flush()
        return event

    def list_pending_outbox_events(self, limit: int = 50) -> Sequence[UserOutboxEvent]:
        """Извлича чакащи за публикуване outbox събития, сортирани по id възходящо."""
        stmt = (
            select(UserOutboxEvent)
            .where(UserOutboxEvent.published_at.is_(None))
            .order_by(UserOutboxEvent.id.asc())
            .limit(limit)
        )
        return self._session.scalars(stmt).all()

    def get_outbox_backlog_stats(self) -> tuple[int, float]:
        """Возвращает (pending_count, oldest_age_seconds) для таблицы user_outbox_events."""
        stmt = select(
            func.count(UserOutboxEvent.id),
            func.min(UserOutboxEvent.occurred_at),
        ).where(UserOutboxEvent.published_at.is_(None))
        count, oldest_dt = self._session.execute(stmt).one()
        pending_count = int(count or 0)
        if pending_count == 0 or oldest_dt is None:
            return (0, 0.0)
        if oldest_dt.tzinfo is None:
            oldest_dt = oldest_dt.replace(tzinfo=datetime.UTC)
        age_seconds = max(
            0.0,
            (datetime.datetime.now(datetime.UTC) - oldest_dt).total_seconds(),
        )
        return (pending_count, age_seconds)

    def mark_outbox_event_published(
        self, event_id: str, published_at: datetime.datetime | None = None
    ) -> None:
        """Отбелязва outbox събитие като публикувано."""
        now = published_at or datetime.datetime.now(datetime.UTC)
        stmt = (
            update(UserOutboxEvent)
            .where(UserOutboxEvent.event_id == event_id)
            .values(published_at=now)
        )
        self._session.execute(stmt)
        self._session.flush()

    def create_auth_session(self, auth_session: AuthSession) -> AuthSession:
        """Записва нова потребителска сесия и прави flush."""
        self._session.add(auth_session)
        self._session.flush()
        return auth_session

    def create_refresh_token(self, refresh_token: RefreshToken) -> RefreshToken:
        """Записва нов хеширан refresh токен и прави flush."""
        self._session.add(refresh_token)
        self._session.flush()
        return refresh_token

    def get_refresh_token_by_hash(self, token_hash: str) -> RefreshToken | None:
        """Извлича refresh токен по неговия SHA-256 хеш без заключване."""
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        return self._session.scalar(stmt)

    def lock_auth_session_by_id(self, session_id: int) -> AuthSession | None:
        """Заключва потребителска сесия с FOR UPDATE и опреснява данните от БД."""
        stmt = (
            select(AuthSession)
            .where(AuthSession.id == session_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalar(stmt)

    def lock_refresh_token_by_id(self, token_id: int) -> RefreshToken | None:
        """Заключва refresh токен с FOR UPDATE и опреснява данните от БД."""
        stmt = (
            select(RefreshToken)
            .where(RefreshToken.id == token_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalar(stmt)

    def revoke_session_tokens(self, session_id: int, now: datetime.datetime) -> None:
        """Отменя всички все още неотменени refresh токени за дадена сесия."""
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.session_id == session_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        self._session.execute(stmt)
        self._session.flush()

    def revoke_all_user_sessions(
        self,
        user_id: int,
        reason: str,
        now: datetime.datetime | None = None,
    ) -> None:
        """Отменя всички активни сесии и техните refresh токени за потребител."""
        ts = now or datetime.datetime.now(datetime.UTC)
        session_stmt = (
            update(AuthSession)
            .where(
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
            )
            .values(revoked_at=ts, revoked_reason=reason)
        )
        token_stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=ts)
        )
        self._session.execute(session_stmt)
        self._session.execute(token_stmt)
        self._session.flush()

    def delete_expired_sessions_batch(
        self,
        now: datetime.datetime,
        batch_size: int,
    ) -> int:
        """Изтрива до batch_size изтекли сесии (с каскадно изтриване на refresh токените)."""
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        subq = (
            select(AuthSession.id)
            .where(AuthSession.expires_at <= now)
            .order_by(AuthSession.expires_at.asc(), AuthSession.id.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
        stmt = delete(AuthSession).where(AuthSession.id.in_(subq))
        result = self._session.execute(stmt)
        self._session.flush()
        return int(result.rowcount or 0)

    def delete_expired_refresh_tokens_batch(
        self,
        now: datetime.datetime,
        batch_size: int,
    ) -> int:
        """Изтрива до batch_size изтекли refresh токени, включително при активни сесии."""
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        subq = (
            select(RefreshToken.id)
            .where(RefreshToken.expires_at <= now)
            .order_by(RefreshToken.expires_at.asc(), RefreshToken.id.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
        stmt = delete(RefreshToken).where(RefreshToken.id.in_(subq))
        result = self._session.execute(stmt)
        self._session.flush()
        return int(result.rowcount or 0)
