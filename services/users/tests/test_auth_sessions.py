"""Интеграционни тестове за refresh токени, сесии, изход и защита от изтичане."""

from __future__ import annotations

import datetime
import logging
import sys
import threading
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.dependencies import get_account_mailer, get_db_session
from app.logging_config import JsonLogFormatter, redact_sensitive_text
from app.mailer import AccountMailer
from app.main import app
from app.models import AuthSession, RefreshToken
from app.service import (
    _default_rate_limiter,
    cleanup_expired_refresh_tokens_batches,
    cleanup_expired_sessions_batches,
)
from app.tokens import hash_refresh_token
from tests.conftest import create_admin, create_user_and_token


def _register_and_login(
    client: TestClient,
    email: str,
    password: str = "SuperStrongPassword123!",
) -> tuple[int, dict[str, object]]:
    reg = client.post("/users", json={"email": email, "password": password})
    assert reg.status_code == 201, reg.text
    user_id = reg.json()["id"]
    login = client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return user_id, login.json()


def test_login_issues_hashed_refresh_token_and_configurable_ttl(
    client: TestClient,
    db_session: Session,
    test_rsa_keys: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Login запазва старите полета, добавя refresh полета, пази само хеш и спазва TTL."""
    _, public_pem = test_rsa_keys
    monkeypatch.setattr(settings, "refresh_token_expire_days", 14)

    email = "rt_login@example.com"
    password = "SuperStrongPassword123!"
    reg = client.post("/users", json={"email": email, "password": password})
    assert reg.status_code == 201

    login = client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    assert login.headers.get("Cache-Control") == "no-store"
    assert login.headers.get("Pragma") == "no-cache"

    data = login.json()
    assert data["token_type"] == "bearer"
    assert data["expires_in"] == 15 * 60
    assert data["refresh_expires_in"] == 14 * 86400
    raw_refresh = data["refresh_token"]
    assert raw_refresh.startswith("rt_")

    decoded = jwt.decode(
        data["access_token"],
        public_pem,
        algorithms=["RS256"],
        audience="ecommerce",
        issuer="ecommerce-users",
    )
    assert decoded["exp"] - decoded["iat"] == 15 * 60

    stored = db_session.scalars(select(RefreshToken)).all()
    assert len(stored) == 1
    assert stored[0].token_hash == hash_refresh_token(raw_refresh)
    assert raw_refresh not in stored[0].token_hash

    sess = db_session.get(AuthSession, stored[0].session_id)
    assert sess is not None
    ttl_seconds = (sess.expires_at - sess.created_at).total_seconds()
    assert abs(ttl_seconds - 14 * 86400) < 5


def test_refresh_rotation_and_invalid_token(
    client: TestClient,
    db_session: Session,
) -> None:
    """POST /auth/refresh ротира токена, а неизвестният токен връща 401."""
    _user_id, pair1 = _register_and_login(client, "rt_rotate@example.com")
    r1 = str(pair1["refresh_token"])

    ref_res = client.post("/auth/refresh", json={"refresh_token": r1})
    assert ref_res.status_code == 200
    assert ref_res.headers.get("Cache-Control") == "no-store"
    pair2 = ref_res.json()
    r2 = pair2["refresh_token"]
    assert r2 != r1
    assert pair2["token_type"] == "bearer"
    assert pair2["expires_in"] == 15 * 60
    assert pair2["refresh_expires_in"] == 30 * 86400

    me = client.get(
        "/users/me", headers={"Authorization": f"Bearer {pair2['access_token']}"}
    )
    assert me.status_code == 200

    db_session.expire_all()
    old_row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(r1))
    )
    new_row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(r2))
    )
    assert old_row is not None and new_row is not None
    assert old_row.used_at is not None
    assert old_row.replaced_by_id == new_row.id

    bad_res = client.post(
        "/auth/refresh", json={"refresh_token": "rt_nonexistent_token_12345"}
    )
    assert bad_res.status_code == 401
    assert bad_res.headers.get("WWW-Authenticate") == "Bearer"
    assert bad_res.json()["detail"]["code"] == "INVALID_REFRESH_TOKEN"


def test_refresh_reuse_grace_window_and_post_window_revocation(
    client: TestClient,
    db_session: Session,
) -> None:
    """Повтор в прозореца 10s връща нова двойка без да мести used_at; след 10s отменя цялата сесия."""
    email = "rt_reuse@example.com"
    password = "SuperStrongPassword123!"
    _user_id, s1 = _register_and_login(client, email, password)
    s2_login = client.post("/auth/login", json={"email": email, "password": password})
    assert s2_login.status_code == 200
    s2 = s2_login.json()

    r1 = str(s1["refresh_token"])
    rot = client.post("/auth/refresh", json={"refresh_token": r1})
    assert rot.status_code == 200
    r2 = rot.json()["refresh_token"]

    db_session.expire_all()
    r1_row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(r1))
    )
    assert r1_row is not None and r1_row.used_at is not None
    original_used_at = r1_row.used_at
    sess1_id = r1_row.session_id

    # Повтор в рамките на 10-секундния прозорец -> 200 в същата сесия, used_at не се мести
    grace_rot = client.post("/auth/refresh", json={"refresh_token": r1})
    assert grace_rot.status_code == 200
    r3 = grace_rot.json()["refresh_token"]
    assert r3 not in (r1, r2)

    db_session.expire_all()
    r1_after_grace = db_session.get(RefreshToken, r1_row.id)
    r3_row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(r3))
    )
    assert r1_after_grace is not None and r1_after_grace.used_at == original_used_at
    assert r3_row is not None and r3_row.session_id == sess1_id

    # Извън прозореца (used_at преди 11s) -> 401 и отмяна на цялата сесия s1
    r1_after_grace.used_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
        seconds=11
    )
    db_session.commit()

    replay = client.post("/auth/refresh", json={"refresh_token": r1})
    assert replay.status_code == 401
    assert replay.json()["detail"]["code"] == "INVALID_REFRESH_TOKEN"

    # Всички токени от сесия s1 са отменени
    assert client.post("/auth/refresh", json={"refresh_token": r2}).status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": r3}).status_code == 401

    db_session.expire_all()
    sess1 = db_session.get(AuthSession, sess1_id)
    assert sess1 is not None
    assert sess1.revoked_at is not None
    assert sess1.revoked_reason == "refresh_token_reuse"

    # Независимата втора сесия s2 остава валидна
    s2_ref = client.post("/auth/refresh", json={"refresh_token": s2["refresh_token"]})
    assert s2_ref.status_code == 200


def test_refresh_reuse_grace_disabled_when_zero(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """При REFRESH_REUSE_GRACE_SECONDS=0 повторната употреба веднага отменя сесията."""
    monkeypatch.setattr(settings, "refresh_reuse_grace_seconds", 0)
    _uid, s1 = _register_and_login(client, "rt_grace0@example.com")
    r1 = str(s1["refresh_token"])
    rot = client.post("/auth/refresh", json={"refresh_token": r1})
    assert rot.status_code == 200
    r2 = rot.json()["refresh_token"]

    assert client.post("/auth/refresh", json={"refresh_token": r1}).status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": r2}).status_code == 401

    db_session.expire_all()
    row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(r1))
    )
    assert row is not None
    sess = db_session.get(AuthSession, row.session_id)
    assert sess is not None and sess.revoked_reason == "refresh_token_reuse"


def test_grace_window_does_not_apply_after_logout_password_change_or_block(
    client: TestClient,
    db_session: Session,
) -> None:
    """След logout, смяна на парола или блокиране 10-секундният прозорец НЕ действа."""
    _admin, admin_token = create_admin(db_session)
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    pwd = "SuperStrongPassword123!"

    # 1. След logout
    _uid1, s1 = _register_and_login(client, "rt_grace_lo@example.com", pwd)
    r1 = str(s1["refresh_token"])
    rot1 = client.post("/auth/refresh", json={"refresh_token": r1}).json()
    assert (
        client.post(
            "/auth/logout", json={"refresh_token": rot1["refresh_token"]}
        ).status_code
        == 204
    )
    assert client.post("/auth/refresh", json={"refresh_token": r1}).status_code == 401

    # 2. След смяна на парола
    _uid2, s2 = _register_and_login(client, "rt_grace_pwd@example.com", pwd)
    r2 = str(s2["refresh_token"])
    assert client.post("/auth/refresh", json={"refresh_token": r2}).status_code == 200
    assert (
        client.post(
            "/users/me/change-password",
            headers={"Authorization": f"Bearer {s2['access_token']}"},
            json={"current_password": pwd, "new_password": "BrandNewPassword456!"},
        ).status_code
        == 204
    )
    assert client.post("/auth/refresh", json={"refresh_token": r2}).status_code == 401

    # 3. След блокиране
    uid3, s3 = _register_and_login(client, "rt_grace_blk@example.com", pwd)
    r3 = str(s3["refresh_token"])
    assert client.post("/auth/refresh", json={"refresh_token": r3}).status_code == 200
    assert client.post(f"/users/{uid3}/block", headers=admin_headers).status_code == 200
    assert client.post("/auth/refresh", json={"refresh_token": r3}).status_code == 401


def test_concurrent_refresh_grace_enabled_and_disabled(
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Едновременни refresh заявки: с grace=10 обете минават в една сесия; с grace=0 -> [200, 401]."""

    def override_get_db_session() -> Generator[Session]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_get_db_session
    try:
        # 1. По подразбиране (grace=10): и двата параллелни refresh успяват в същата сесия
        monkeypatch.setattr(settings, "refresh_reuse_grace_seconds", 10)
        with TestClient(app) as setup_client:
            _, pair = _register_and_login(setup_client, "rt_race_g10@example.com")
        r1 = str(pair["refresh_token"])
        barrier = threading.Barrier(2)

        def worker(tok: str) -> tuple[int, dict[str, object]]:
            with TestClient(app) as c:
                barrier.wait(timeout=10.0)
                resp = c.post("/auth/refresh", json={"refresh_token": tok})
                return resp.status_code, resp.json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(worker, r1)
            f2 = pool.submit(worker, r1)
            res1 = f1.result(timeout=15.0)
            res2 = f2.result(timeout=15.0)
        assert sorted([res1[0], res2[0]]) == [200, 200], [res1, res2]

        with session_factory() as s:
            row1 = s.scalar(
                select(RefreshToken).where(
                    RefreshToken.token_hash
                    == hash_refresh_token(str(res1[1]["refresh_token"]))
                )
            )
            row2 = s.scalar(
                select(RefreshToken).where(
                    RefreshToken.token_hash
                    == hash_refresh_token(str(res2[1]["refresh_token"]))
                )
            )
            assert row1 is not None and row2 is not None
            assert row1.session_id == row2.session_id

        # 2. С grace=0: точно [200, 401] и сесията е отменена
        monkeypatch.setattr(settings, "refresh_reuse_grace_seconds", 0)
        with TestClient(app) as setup_client:
            _, pair0 = _register_and_login(setup_client, "rt_race_g0@example.com")
        r0 = str(pair0["refresh_token"])
        barrier = threading.Barrier(2)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(worker, r0)
            f2 = pool.submit(worker, r0)
            res1 = f1.result(timeout=15.0)
            res2 = f2.result(timeout=15.0)
        assert sorted([res1[0], res2[0]]) == [200, 401], [res1, res2]
        winner_tok = str((res1[1] if res1[0] == 200 else res2[1])["refresh_token"])
        with TestClient(app) as check_client:
            assert (
                check_client.post(
                    "/auth/refresh", json={"refresh_token": winner_tok}
                ).status_code
                == 401
            )
    finally:
        app.dependency_overrides.clear()


def test_cookie_auth_mode_lifecycle_and_json_mode_isolation(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """X-Auth-Mode: cookie пази refresh само в HttpOnly SameSite=Strict cookie; без заголовка cookie се игнорира."""
    monkeypatch.setattr(settings, "refresh_cookie_secure", True)
    email = "rt_cookie@example.com"
    pwd = "SuperStrongPassword123!"
    assert (
        client.post("/users", json={"email": email, "password": pwd}).status_code == 201
    )

    # 1. Невалиден X-Auth-Mode -> 400
    bad_mode = client.post(
        "/auth/login",
        json={"email": email, "password": pwd},
        headers={"X-Auth-Mode": "magic"},
    )
    assert bad_mode.status_code == 400
    assert bad_mode.json()["detail"]["code"] == "INVALID_AUTH_MODE"

    # 2. JSON режим (без X-Auth-Mode) -> refresh_token в JSON, без Set-Cookie
    json_login = client.post("/auth/login", json={"email": email, "password": pwd})
    assert json_login.status_code == 200
    assert "refresh_token" in json_login.json()
    assert "set-cookie" not in {k.lower() for k in json_login.headers}

    # 3. Cookie режим -> refresh_token само в Set-Cookie, НЕ в JSON
    ck_login = client.post(
        "/auth/login",
        json={"email": email, "password": pwd},
        headers={"X-Auth-Mode": "cookie"},
    )
    assert ck_login.status_code == 200
    ck_body = ck_login.json()
    assert "refresh_token" not in ck_body
    assert ck_body["token_type"] == "bearer"
    assert ck_body["expires_in"] == 900
    assert ck_body["refresh_expires_in"] == 30 * 86400
    set_cookie = ck_login.headers.get("set-cookie", "")
    assert "refresh_token=rt_" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=strict" in set_cookie or "SameSite=Strict" in set_cookie
    assert "Path=/api/auth" in set_cookie
    assert f"Max-Age={30 * 86400}" in set_cookie
    assert "Secure" in set_cookie
    assert "Domain=" not in set_cookie
    cookie_val = set_cookie.split(";", 1)[0].split("=", 1)[1]

    # 4. Без X-Auth-Mode: cookie, refresh и logout НЕ четат cookie и не отменят сесията
    no_hdr_ref = client.post(
        "/auth/refresh",
        headers={"Cookie": f"refresh_token={cookie_val}"},
    )
    assert no_hdr_ref.status_code == 422
    assert "set-cookie" not in {k.lower() for k in no_hdr_ref.headers}

    no_hdr_lo = client.post(
        "/auth/logout",
        headers={"Cookie": f"refresh_token={cookie_val}"},
    )
    assert no_hdr_lo.status_code == 422
    assert "set-cookie" not in {k.lower() for k in no_hdr_lo.headers}

    # 5. Refresh в cookie режим успява и ротира cookie
    ck_ref = client.post(
        "/auth/refresh",
        headers={
            "X-Auth-Mode": "cookie",
            "Cookie": f"refresh_token={cookie_val}",
        },
    )
    assert ck_ref.status_code == 200
    assert "refresh_token" not in ck_ref.json()
    new_set_cookie = ck_ref.headers.get("set-cookie", "")
    assert "HttpOnly" in new_set_cookie and "Path=/api/auth" in new_set_cookie
    cookie_val_2 = new_set_cookie.split(";", 1)[0].split("=", 1)[1]
    assert cookie_val_2 != cookie_val

    # 6. Неуспешен refresh в cookie режим изтрива cookie (Max-Age=0)
    bad_ck_ref = client.post(
        "/auth/refresh",
        headers={
            "X-Auth-Mode": "cookie",
            "Cookie": "refresh_token=rt_invalid_cookie_12345",
        },
    )
    assert bad_ck_ref.status_code == 401
    clr_ref = bad_ck_ref.headers.get("set-cookie", "")
    assert "Max-Age=0" in clr_ref
    assert "Path=/api/auth" in clr_ref
    assert "HttpOnly" in clr_ref
    assert "Secure" in clr_ref
    assert "Domain=" not in clr_ref

    missing_ck_ref = client.post("/auth/refresh", headers={"X-Auth-Mode": "cookie"})
    assert missing_ck_ref.status_code == 401
    assert "Max-Age=0" in missing_ck_ref.headers.get("set-cookie", "")

    # 7. Logout в cookie режим изтрива cookie и отменя сесията
    ck_lo = client.post(
        "/auth/logout",
        headers={
            "X-Auth-Mode": "cookie",
            "Cookie": f"refresh_token={cookie_val_2}",
        },
    )
    assert ck_lo.status_code == 204
    assert "Max-Age=0" in ck_lo.headers.get("set-cookie", "")
    assert (
        client.post(
            "/auth/refresh",
            headers={
                "X-Auth-Mode": "cookie",
                "Cookie": f"refresh_token={cookie_val_2}",
            },
        ).status_code
        == 401
    )

    # 8. logout-all изтрива cookie; при REFRESH_COOKIE_SECURE=false атрибутът Secure отсъства
    monkeypatch.setattr(settings, "refresh_cookie_secure", False)
    http_login = client.post(
        "/auth/login",
        json={"email": email, "password": pwd},
        headers={"X-Auth-Mode": "cookie"},
    )
    assert http_login.status_code == 200
    http_sc = http_login.headers.get("set-cookie", "")
    assert "Secure" not in http_sc
    assert "HttpOnly" in http_sc and "Path=/api/auth" in http_sc

    lo_all = client.post(
        "/auth/logout-all",
        headers={"Authorization": f"Bearer {http_login.json()['access_token']}"},
    )
    assert lo_all.status_code == 204
    lo_all_sc = lo_all.headers.get("set-cookie", "")
    assert "Max-Age=0" in lo_all_sc
    assert "Path=/api/auth" in lo_all_sc
    assert "Secure" not in lo_all_sc
    assert db_session.scalars(select(AuthSession)).all()


def test_login_race_with_password_change_rejected(
    client: TestClient,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ако password_hash се промени между verify и lock_by_id, login връща 401 без сесия."""
    from app.repository import UserRepository

    email = "rt_login_race@example.com"
    pwd = "SuperStrongPassword123!"
    reg = client.post("/users", json={"email": email, "password": pwd})
    assert reg.status_code == 201
    user_id = reg.json()["id"]

    orig_lock = UserRepository.lock_by_id

    def racing_lock(self: UserRepository, uid: int):
        if uid == user_id:
            with session_factory() as other_session:
                from app.models import User

                u = other_session.get(User, uid)
                assert u is not None
                u.password_hash = "$argon2id$changed_concurrently_hash"
                u.token_version += 1
                other_session.commit()
        return orig_lock(self, uid)

    monkeypatch.setattr(UserRepository, "lock_by_id", racing_lock)
    res = client.post("/auth/login", json={"email": email, "password": pwd})
    assert res.status_code == 401
    assert res.json()["detail"]["code"] == "INVALID_CREDENTIALS"

    with session_factory() as check_s:
        assert check_s.scalars(select(AuthSession)).all() == []
        assert check_s.scalars(select(RefreshToken)).all() == []


def test_batched_cleanup_expired_refresh_tokens_in_active_session(
    client: TestClient,
    db_session: Session,
    session_factory: sessionmaker[Session],
) -> None:
    """Порционното изчистване трие изтекли refresh_tokens дори в активна сесия."""
    _uid, pair = _register_and_login(client, "rt_active_cleanup@example.com")
    current = str(pair["refresh_token"])
    old_tokens: list[str] = []
    for _ in range(5):
        old_tokens.append(current)
        rot = client.post("/auth/refresh", json={"refresh_token": current})
        assert rot.status_code == 200
        current = rot.json()["refresh_token"]

    past = datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=10)
    for tok in old_tokens:
        row = db_session.scalar(
            select(RefreshToken).where(
                RefreshToken.token_hash == hash_refresh_token(tok)
            )
        )
        assert row is not None
        row.expires_at = past
    db_session.commit()

    assert (
        cleanup_expired_refresh_tokens_batches(
            session_factory, batch_size=2, max_batches=1
        )
        == 2
    )
    assert (
        cleanup_expired_refresh_tokens_batches(
            session_factory, batch_size=2, max_batches=1
        )
        == 2
    )
    assert (
        cleanup_expired_refresh_tokens_batches(
            session_factory, batch_size=2, max_batches=1
        )
        == 1
    )
    assert (
        cleanup_expired_refresh_tokens_batches(
            session_factory, batch_size=2, max_batches=1
        )
        == 0
    )

    # Активната сесия и валидният ѝ токен продължават да работят
    assert (
        client.post("/auth/refresh", json={"refresh_token": current}).status_code == 200
    )


def test_logout_single_session_idempotent_and_access_lives_until_exp(
    client: TestClient,
) -> None:
    """POST /auth/logout отменя само текущата сесия; повторът е безопасен; access живее до exp."""
    email = "rt_logout@example.com"
    password = "SuperStrongPassword123!"
    _user_id, s1 = _register_and_login(client, email, password)
    s2 = client.post("/auth/login", json={"email": email, "password": password}).json()

    # Без Authorization header (имитация на вече изтекъл access токен)
    out1 = client.post("/auth/logout", json={"refresh_token": s1["refresh_token"]})
    assert out1.status_code == 204

    # Повторен logout и неизвестен токен също връщат 204
    out2 = client.post("/auth/logout", json={"refresh_token": s1["refresh_token"]})
    assert out2.status_code == 204
    out_unknown = client.post(
        "/auth/logout", json={"refresh_token": "rt_unknown_token_98765"}
    )
    assert out_unknown.status_code == 204

    # Refresh токенът на s1 вече не работи
    assert (
        client.post(
            "/auth/refresh", json={"refresh_token": s1["refresh_token"]}
        ).status_code
        == 401
    )

    # Access токенът на s1 може да живее до изтичане на 15-минутния срок
    me_s1 = client.get(
        "/users/me", headers={"Authorization": f"Bearer {s1['access_token']}"}
    )
    assert me_s1.status_code == 200

    # Втората сесия s2 остава напълно активна
    assert (
        client.post(
            "/auth/refresh", json={"refresh_token": s2["refresh_token"]}
        ).status_code
        == 200
    )


def test_logout_all_immediately_invalidates_access_and_refresh_tokens(
    client: TestClient,
) -> None:
    """POST /auth/logout-all отменя всички сесии и вдига token_version незабавно."""
    assert client.post("/auth/logout-all").status_code == 401

    email = "rt_logout_all@example.com"
    password = "SuperStrongPassword123!"
    _user_id, s1 = _register_and_login(client, email, password)
    s2 = client.post("/auth/login", json={"email": email, "password": password}).json()

    res = client.post(
        "/auth/logout-all",
        headers={"Authorization": f"Bearer {s1['access_token']}"},
    )
    assert res.status_code == 204

    for s in (s1, s2):
        assert (
            client.get(
                "/users/me", headers={"Authorization": f"Bearer {s['access_token']}"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/auth/refresh", json={"refresh_token": s["refresh_token"]}
            ).status_code
            == 401
        )

    # Нов вход след logout-all работи нормално
    s3 = client.post("/auth/login", json={"email": email, "password": password})
    assert s3.status_code == 200
    assert (
        client.get(
            "/users/me",
            headers={"Authorization": f"Bearer {s3.json()['access_token']}"},
        ).status_code
        == 200
    )


def test_password_change_revokes_all_sessions(client: TestClient) -> None:
    """Смяна на парола отменя всички refresh сесии."""
    email = "rt_chgpwd@example.com"
    old_pass = "OldStrongPassword123!"
    new_pass = "NewStrongPassword456!"
    _uid, s1 = _register_and_login(client, email, old_pass)
    s2 = client.post("/auth/login", json={"email": email, "password": old_pass}).json()

    chg = client.post(
        "/users/me/change-password",
        headers={"Authorization": f"Bearer {s1['access_token']}"},
        json={"current_password": old_pass, "new_password": new_pass},
    )
    assert chg.status_code == 204

    for s in (s1, s2):
        assert (
            client.post(
                "/auth/refresh", json={"refresh_token": s["refresh_token"]}
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/users/me", headers={"Authorization": f"Bearer {s['access_token']}"}
            ).status_code
            == 401
        )


def test_password_reset_revokes_all_sessions(client: TestClient) -> None:
    """Нулиране на парола отменя всички refresh сесии и access токени."""
    _default_rate_limiter.clear()
    email = "rt_reset@example.com"
    old_pass = "OldStrongPassword123!"
    new_pass = "NewStrongPassword456!"
    _uid, s1 = _register_and_login(client, email, old_pass)

    captured_tokens: list[str] = []
    mock_mailer = MagicMock(spec=AccountMailer)
    mock_mailer.send_password_reset_email.side_effect = (
        lambda to_email, token, reset_url: captured_tokens.append(token)
    )
    app.dependency_overrides[get_account_mailer] = lambda: mock_mailer
    try:
        req = client.post("/auth/password-reset/request", json={"email": email})
        assert req.status_code == 202
        conf = client.post(
            "/auth/password-reset/confirm",
            json={"token": captured_tokens[0], "new_password": new_pass},
        )
        assert conf.status_code == 204
    finally:
        app.dependency_overrides.pop(get_account_mailer, None)

    assert (
        client.post(
            "/auth/refresh", json={"refresh_token": s1["refresh_token"]}
        ).status_code
        == 401
    )
    assert (
        client.get(
            "/users/me", headers={"Authorization": f"Bearer {s1['access_token']}"}
        ).status_code
        == 401
    )


def test_block_and_close_revoke_all_sessions(
    client: TestClient,
    db_session: Session,
) -> None:
    """Блокиране и закрытие аккаунта отменяют все refresh сесии; unblock не оживляет старые."""
    _admin, admin_token = create_admin(db_session)
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    email1 = "rt_block@example.com"
    pwd = "UserStrongPassword123!"
    uid1, s1 = _register_and_login(client, email1, pwd)
    block = client.post(f"/users/{uid1}/block", headers=admin_headers)
    assert block.status_code == 200
    assert (
        client.post(
            "/auth/refresh", json={"refresh_token": s1["refresh_token"]}
        ).status_code
        == 401
    )

    unblock = client.post(f"/users/{uid1}/unblock", headers=admin_headers)
    assert unblock.status_code == 200
    assert (
        client.post(
            "/auth/refresh", json={"refresh_token": s1["refresh_token"]}
        ).status_code
        == 401
    )

    uid2, s2 = _register_and_login(client, "rt_close@example.com", pwd)
    close = client.post(f"/users/{uid2}/close", headers=admin_headers)
    assert close.status_code == 200
    assert (
        client.post(
            "/auth/refresh", json={"refresh_token": s2["refresh_token"]}
        ).status_code
        == 401
    )


def test_expired_refresh_token_rejected_and_batched_cleanup(
    client: TestClient,
    db_session: Session,
    session_factory: sessionmaker[Session],
) -> None:
    """Изтекъл refresh токен връща 401, а cleanup трие само изтекли на ограничени порции."""
    user, _ = create_user_and_token(db_session, email="rt_cleanup@example.com")
    password = "DefaultPassword12345!"
    now = datetime.datetime.now(datetime.UTC)

    # 2 активни сесии
    active_1 = client.post(
        "/auth/login", json={"email": user.email, "password": password}
    ).json()
    active_2 = client.post(
        "/auth/login", json={"email": user.email, "password": password}
    ).json()

    # 5 изтекли сесии (една от тях с верига replaced_by_id)
    expired_refresh_token: str | None = None
    for i in range(5):
        pair = client.post(
            "/auth/login", json={"email": user.email, "password": password}
        ).json()
        raw = pair["refresh_token"]
        if i == 0:
            rot = client.post("/auth/refresh", json={"refresh_token": raw}).json()
            raw = rot["refresh_token"]
            expired_refresh_token = raw
        row = db_session.scalar(
            select(RefreshToken).where(
                RefreshToken.token_hash == hash_refresh_token(raw)
            )
        )
        assert row is not None
        sess = db_session.get(AuthSession, row.session_id)
        assert sess is not None
        past = now - datetime.timedelta(minutes=5 + i)
        sess.expires_at = past
        for tok in db_session.scalars(
            select(RefreshToken).where(RefreshToken.session_id == sess.id)
        ).all():
            tok.expires_at = past
    db_session.commit()

    assert expired_refresh_token is not None
    assert (
        client.post(
            "/auth/refresh", json={"refresh_token": expired_refresh_token}
        ).status_code
        == 401
    )

    assert (
        cleanup_expired_sessions_batches(session_factory, batch_size=2, max_batches=1)
        == 2
    )
    assert (
        cleanup_expired_sessions_batches(session_factory, batch_size=2, max_batches=1)
        == 2
    )
    assert (
        cleanup_expired_sessions_batches(session_factory, batch_size=2, max_batches=1)
        == 1
    )
    assert (
        cleanup_expired_sessions_batches(session_factory, batch_size=2, max_batches=1)
        == 0
    )

    db_session.expire_all()
    remaining_sessions = db_session.scalars(select(AuthSession)).all()
    assert len(remaining_sessions) == 2

    # Активните сесии работят непокътнати
    assert (
        client.post(
            "/auth/refresh", json={"refresh_token": active_1["refresh_token"]}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/auth/refresh", json={"refresh_token": active_2["refresh_token"]}
        ).status_code
        == 200
    )


def test_tokens_never_leak_in_logs_metrics_or_errors(
    client: TestClient,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Токените и cookie не попадат в логове, метрики и тела на грешки (401/422)."""
    _uid, pair = _register_and_login(client, "rt_leakcheck@example.com")
    raw_access = str(pair["access_token"])
    raw_refresh = str(pair["refresh_token"])
    fake_rt = "rt_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefghijkl"

    # Проверка на директното маскиране
    redacted = redact_sensitive_text(
        f"Authorization: Bearer {raw_access} token={raw_refresh} bare={fake_rt} "
        f"Cookie: refresh_token={raw_refresh} Set-Cookie: refresh_token={fake_rt}; HttpOnly"
    )
    assert raw_access not in redacted
    assert raw_refresh not in redacted
    assert fake_rt not in redacted

    fmt = JsonLogFormatter(service="users", component="api")
    with caplog.at_level(logging.DEBUG):
        # 1. Нормално обновление
        ref = client.post("/auth/refresh", json={"refresh_token": raw_refresh})
        assert ref.status_code == 200
        new_refresh = ref.json()["refresh_token"]
        new_access = ref.json()["access_token"]

        # 2. Reuse след прозореца 10s -> 401 + warning лог
        db_session.expire_all()
        old_row = db_session.scalar(
            select(RefreshToken).where(
                RefreshToken.token_hash == hash_refresh_token(raw_refresh)
            )
        )
        assert old_row is not None
        old_row.used_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
            seconds=11
        )
        db_session.commit()
        replay = client.post("/auth/refresh", json={"refresh_token": raw_refresh})
        assert replay.status_code == 401

        # 3. 422 валидационна грешка с extra поле (проверка, че 'input' не се връща)
        bad_422 = client.post(
            "/auth/refresh",
            json={"refresh_token": new_refresh, "unexpected_field": fake_rt},
        )
        assert bad_422.status_code == 422

        # 4. Невалиден път и query string с токени
        bad_path = client.get(
            f"/auth/refresh/{fake_rt}?refresh_token={raw_refresh}&access_token={raw_access}"
        )
        assert bad_path.status_code == 404

        # 5. Logout и logout-all с невалиден JWT
        assert (
            client.post("/auth/logout", json={"refresh_token": new_refresh}).status_code
            == 204
        )
        bad_logout_all = client.post(
            "/auth/logout-all", headers={"Authorization": f"Bearer {new_access}.bad"}
        )
        assert bad_logout_all.status_code == 401

        # 6. Traceback с токен през JsonLogFormatter
        try:
            raise RuntimeError(f"leak test {raw_refresh} {raw_access}")
        except RuntimeError:
            rec = logging.LogRecord(
                name="users.test",
                level=logging.ERROR,
                pathname=__file__,
                lineno=1,
                msg="boom %s",
                args=(fake_rt,),
                exc_info=sys.exc_info(),
            )
            tb_formatted = fmt.format(rec)

    secrets_to_check = [raw_access, raw_refresh, new_access, new_refresh, fake_rt]

    # Проверка в отговорите на грешките
    for err_body in (replay.text, bad_422.text, bad_path.text, bad_logout_all.text):
        for secret in secrets_to_check:
            assert secret not in err_body, f"Token leaked in error body: {err_body}"
    assert all("input" not in item for item in bad_422.json()["detail"])

    # Проверка във форматираните JSON логове
    rendered_logs = (
        "\n".join(fmt.format(r) for r in caplog.records) + "\n" + tb_formatted
    )
    for secret in secrets_to_check:
        assert secret not in rendered_logs, "Token leaked in JSON logs!"

    # Проверка в /metrics
    metrics_text = client.get("/metrics").text
    for secret in secrets_to_check:
        assert secret not in metrics_text, "Token leaked in /metrics!"
