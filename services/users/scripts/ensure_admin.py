"""Скрипт за идемпотентно създаване на администраторски акаунт (паролата се чете само от stdin)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pwdlib import PasswordHash

from app.config import get_db_settings
from app.db import db
from app.logging_config import configure_logging
from app.models import User
from app.repository import UserRepository

configure_logging("users", "ensure-admin")


def ensure_admin(
    *,
    session_factory,
    email: str,
    password: str,
    display_name: str | None = None,
) -> tuple[str, int, str]:
    """Създава admin акаунт, ако липсва. Не променя съществуващи акаунти."""
    normalized_email = email.strip().lower()
    if not normalized_email or "@" not in normalized_email:
        raise ValueError("Invalid email address")
    if not (15 <= len(password) <= 128):
        raise ValueError("Password length must be between 15 and 128 characters")

    cleaned_name = (
        display_name.strip() if display_name and display_name.strip() else None
    )

    with session_factory() as session:
        repo = UserRepository(session)
        existing = repo.get_by_email(normalized_email)
        if existing is not None:
            if existing.role != "admin" or existing.status != "active":
                raise RuntimeError(
                    f"Existing account '{normalized_email}' is not an active admin "
                    f"(role={existing.role}, status={existing.status})"
                )
            return "exists", existing.id, existing.email

        hasher = PasswordHash.recommended()
        user = User(
            email=normalized_email,
            password_hash=hasher.hash(password),
            role="admin",
            status="active",
            display_name=cleaned_name,
        )
        try:
            repo.create(user)
            session.commit()
        except Exception:
            session.rollback()
            raise
        return "created", user.id, user.email


def main() -> None:
    get_db_settings()
    parser = argparse.ArgumentParser(
        description="Създава администраторски акаунт; паролата се подава само през stdin."
    )
    parser.add_argument("--email", required=True)
    parser.add_argument("--display-name", default=None)
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        required=True,
        help="Задължителен флаг: чете паролата от стандартен вход.",
    )
    args = parser.parse_args()

    password = sys.stdin.readline().rstrip("\r\n")
    try:
        outcome, user_id, email = ensure_admin(
            session_factory=db.session,
            email=args.email,
            password=password,
            display_name=args.display_name,
        )
    except (ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
    print(f"status={outcome} id={user_id} email={email}")


if __name__ == "__main__":
    main()
