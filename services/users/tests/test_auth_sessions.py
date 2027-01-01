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
from app.service import _default_rate_limiter, cleanup_expired_sessions_batches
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


def test_refresh_reuse_revokes_entire_session_only(
    client: TestClient,
    db_session: Session,
) -> None:
    """Повторно използване на стар refresh токен отменя цялата сесия, но не и други сесии."""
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

    # Кражба / повторно използване на r1 -> 401 и отмяна на цялата сесия s1
    replay = client.post("/auth/refresh", json={"refresh_token": r1})
    assert replay.status_code == 401
    assert replay.json()["detail"]["code"] == "INVALID_REFRESH_TOKEN"

    # Новият r2 от същата сесия вече не работи
    after_replay = client.post("/auth/refresh", json={"refresh_token": r2})
    assert after_replay.status_code == 401

    db_session.expire_all()
    r1_row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(r1))
    )
    assert r1_row is not None
    sess1 = db_session.get(AuthSession, r1_row.session_id)
    assert sess1 is not None
    assert sess1.revoked_at is not None
    assert sess1.revoked_reason == "refresh_token_reuse"

    # Независимата втора сесия s2 остава валидна
    s2_ref = client.post("/auth/refresh", json={"refresh_token": s2["refresh_token"]})
    assert s2_ref.status_code == 200


def test_concurrent_refresh_race_never_creates_two_working_pairs(
    session_factory: sessionmaker[Session],
) -> None:
    """Две едновременни заявки с един и същ refresh токен не създават две работни двойки."""
    email = "rt_race@example.com"
    password = "SuperStrongPassword123!"

    def override_get_db_session() -> Generator[Session]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_get_db_session
    try:
        with TestClient(app) as setup_client:
            _, pair = _register_and_login(setup_client, email, password)
        r1 = str(pair["refresh_token"])

        barrier = threading.Barrier(2)

        def worker() -> tuple[int, dict[str, object]]:
            with TestClient(app) as c:
                barrier.wait(timeout=10.0)
                resp = c.post("/auth/refresh", json={"refresh_token": r1})
                return resp.status_code, resp.json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(worker)
            f2 = pool.submit(worker)
            res1 = f1.result(timeout=15.0)
            res2 = f2.result(timeout=15.0)

        statuses = sorted([res1[0], res2[0]])
        assert statuses == [200, 401], f"Unexpected race statuses: {[res1, res2]}"

        winner_body = res1[1] if res1[0] == 200 else res2[1]
        r2 = str(winner_body["refresh_token"])

        # При строгата политика без grace период сесията е отменена заради повторен опит
        with TestClient(app) as check_client:
            check = check_client.post("/auth/refresh", json={"refresh_token": r2})
            assert check.status_code == 401
    finally:
        app.dependency_overrides.clear()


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
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Токените не попадат в логове, метрики и тела на грешки (401/422)."""
    _uid, pair = _register_and_login(client, "rt_leakcheck@example.com")
    raw_access = str(pair["access_token"])
    raw_refresh = str(pair["refresh_token"])
    fake_rt = "rt_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefghijkl"

    # Проверка на директното маскиране
    redacted = redact_sensitive_text(
        f"Authorization: Bearer {raw_access} token={raw_refresh} bare={fake_rt}"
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

        # 2. Reuse -> 401 + warning лог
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
