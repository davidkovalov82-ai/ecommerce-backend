from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_db_settings


class Database:
    """Управлява жизнения цикъл на връзката с базата данни и сесиите."""

    def __init__(self, database_url: str, **engine_kwargs: Any) -> None:
        engine_kwargs.setdefault("connect_args", {"connect_timeout": 2})
        self._engine: Engine = create_engine(database_url, **engine_kwargs)
        self._sessionmaker: sessionmaker[Session] = sessionmaker(
            bind=self._engine,
            autoflush=False,
            expire_on_commit=False,
        )

    @property
    def engine(self) -> Engine:
        """Директен достъп до SQLAlchemy Engine."""
        return self._engine

    @property
    def sessionmaker(self) -> sessionmaker[Session]:
        """Фабрика за SQLAlchemy сесии."""
        return self._sessionmaker

    @contextmanager
    def session(self) -> Generator[Session]:
        """Контекстен мениджър за безопасно отваряне и затваряне на сесия."""
        session: Session = self._sessionmaker()
        try:
            yield session
        finally:
            session.close()

    def close(self) -> None:
        """Освобождава всички връзки в connection pool-а при спиране на сървъра."""
        self._engine.dispose()


# Глобална инстанция за приложението
db = Database(get_db_settings().database_url, pool_pre_ping=True)

# За съвместимост с модулни импорти
engine = db.engine
SessionLocal = db.sessionmaker


class Base(DeclarativeBase):
    """Базов клас за всички SQLAlchemy ORM модели."""
