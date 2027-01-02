"""Тестове за прилагане на Alembic миграции върху чиста изолирана база данни."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.config import settings

TEMP_MIG_DB_NAME = "users_mig_temp_test"
TEMP_MIG_USER = "users_mig_temp_role"
TEMP_MIG_PASSWORD = "users_mig_temp_password"


def test_migration_upgrade_and_downgrade_on_empty_db() -> None:
    """Проверява, че първоначалната миграция се прилага успешно към празна база и се връща обратно."""
    admin_engine = create_engine(
        settings.admin_database_url,
        isolation_level="AUTOCOMMIT",
    )
    with admin_engine.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{TEMP_MIG_DB_NAME}" WITH (FORCE)'))
        conn.execute(text(f'DROP ROLE IF EXISTS "{TEMP_MIG_USER}"'))
        conn.execute(
            text(
                f'CREATE ROLE "{TEMP_MIG_USER}" '
                f"WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '{TEMP_MIG_PASSWORD}'"
            )
        )
        conn.execute(
            text(f'CREATE DATABASE "{TEMP_MIG_DB_NAME}" OWNER "{TEMP_MIG_USER}"')
        )
        conn.execute(text(f'REVOKE ALL ON DATABASE "{TEMP_MIG_DB_NAME}" FROM PUBLIC'))
        conn.execute(
            text(
                f'GRANT CONNECT, TEMP ON DATABASE "{TEMP_MIG_DB_NAME}" TO "{TEMP_MIG_USER}"'
            )
        )

    temp_db_url = (
        f"postgresql+psycopg://{TEMP_MIG_USER}:{TEMP_MIG_PASSWORD}"
        f"@{settings.db_host}:{settings.db_port}/{TEMP_MIG_DB_NAME}"
    )

    users_dir = Path(__file__).resolve().parent.parent
    alembic_ini_path = str(users_dir / "alembic.ini")
    alembic_cfg = Config(alembic_ini_path)
    alembic_cfg.set_main_option("script_location", str(users_dir / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", temp_db_url)

    engine = create_engine(temp_db_url)
    try:
        # Прилагане на миграциите
        command.upgrade(alembic_cfg, "head")

        inspector = inspect(engine)
        table_names = inspector.get_table_names()
        assert "users" in table_names
        assert "password_reset_tokens" in table_names
        assert "account_moderation_logs" in table_names
        assert "user_outbox_events" in table_names
        assert "auth_sessions" in table_names
        assert "refresh_tokens" in table_names

        columns = {c["name"]: c for c in inspector.get_columns("users")}
        assert "id" in columns
        assert "email" in columns
        assert "password_hash" in columns
        assert "role" in columns
        assert "status" in columns
        assert "display_name" in columns
        assert "about" in columns
        assert "avatar" in columns
        assert "avatar_url" in columns
        assert "created_at" in columns
        assert columns["created_at"]["nullable"] is True
        assert "token_version" in columns

        user_checks = {ck["name"] for ck in inspector.get_check_constraints("users")}
        assert "ck_users_avatar" in user_checks
        assert "ck_users_avatar_url" in user_checks

        session_cols = {c["name"]: c for c in inspector.get_columns("auth_sessions")}
        assert {
            "id",
            "user_id",
            "created_at",
            "expires_at",
            "last_used_at",
            "revoked_at",
            "revoked_reason",
        }.issubset(session_cols.keys())
        session_indexes = {
            idx["name"] for idx in inspector.get_indexes("auth_sessions")
        }
        assert "ix_auth_sessions_expires_at" in session_indexes
        assert "ix_auth_sessions_user_id" in session_indexes

        rt_cols = {c["name"]: c for c in inspector.get_columns("refresh_tokens")}
        assert {
            "id",
            "session_id",
            "user_id",
            "token_hash",
            "created_at",
            "expires_at",
            "used_at",
            "revoked_at",
            "replaced_by_id",
        }.issubset(rt_cols.keys())
        rt_uniques = {
            uq["name"] for uq in inspector.get_unique_constraints("refresh_tokens")
        }
        assert "uq_refresh_tokens_token_hash" in rt_uniques
        rt_indexes = {idx["name"] for idx in inspector.get_indexes("refresh_tokens")}
        assert "ix_refresh_tokens_expires_at" in rt_indexes
        assert "ix_refresh_tokens_session_id" in rt_indexes
        assert "ix_refresh_tokens_user_id" in rt_indexes
        assert "ix_refresh_tokens_replaced_by_id" in rt_indexes

        # Стъпково връщане към 0006 премахва само новите колони и запазва users
        command.downgrade(alembic_cfg, "0006")
        inspector_0006 = inspect(engine)
        cols_0006 = {c["name"] for c in inspector_0006.get_columns("users")}
        assert "about" not in cols_0006
        assert "avatar" not in cols_0006
        assert "created_at" not in cols_0006

        # Старият потребител, създаден преди 0007, остава с NULL created_at/about/avatar
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (email, password_hash, role, status, token_version) "
                    "VALUES ('legacy@example.com', 'hash', 'customer', 'active', 0)"
                )
            )

        command.upgrade(alembic_cfg, "head")
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT about, avatar, created_at FROM users WHERE email = 'legacy@example.com'"
                )
            ).one()
            assert row.about is None
            assert row.avatar is None
            assert row.created_at is None

        # Стъпково връщане към 0005 премахва само индекса на replaced_by_id
        command.downgrade(alembic_cfg, "0005")
        inspector_0005 = inspect(engine)
        indexes_0005 = {
            idx["name"] for idx in inspector_0005.get_indexes("refresh_tokens")
        }
        assert "ix_refresh_tokens_replaced_by_id" not in indexes_0005
        assert "ix_refresh_tokens_expires_at" in indexes_0005

        # Повторно upgrade към head възстановява индекса
        command.upgrade(alembic_cfg, "head")
        inspector_reup_0006 = inspect(engine)
        assert "ix_refresh_tokens_replaced_by_id" in {
            idx["name"] for idx in inspector_reup_0006.get_indexes("refresh_tokens")
        }

        # Стъпково връщане към 0004 премахва само новите таблици и пази users
        command.downgrade(alembic_cfg, "0004")
        inspector_0004 = inspect(engine)
        tables_0004 = inspector_0004.get_table_names()
        assert "users" in tables_0004
        assert "auth_sessions" not in tables_0004
        assert "refresh_tokens" not in tables_0004

        # Повторно upgrade към head ги възстановява
        command.upgrade(alembic_cfg, "head")
        inspector_reup = inspect(engine)
        assert "auth_sessions" in inspector_reup.get_table_names()
        assert "refresh_tokens" in inspector_reup.get_table_names()

        # Връщане на миграцията (downgrade) до base
        command.downgrade(alembic_cfg, "base")
        inspector_after = inspect(engine)
        assert "users" not in inspector_after.get_table_names()
        assert "password_reset_tokens" not in inspector_after.get_table_names()
        assert "account_moderation_logs" not in inspector_after.get_table_names()
        assert "auth_sessions" not in inspector_after.get_table_names()
        assert "refresh_tokens" not in inspector_after.get_table_names()
    finally:
        engine.dispose()
        with admin_engine.connect() as conn:
            conn.execute(
                text(f'DROP DATABASE IF EXISTS "{TEMP_MIG_DB_NAME}" WITH (FORCE)')
            )
            conn.execute(text(f'DROP ROLE IF EXISTS "{TEMP_MIG_USER}"'))
        admin_engine.dispose()
