"""Интеграционни тестове за административна модерация: block, unblock, close."""

import concurrent.futures
import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models import AccountModerationLog, User
from app.repository import UserRepository
from app.service import LastAdminProtected, UserService
from tests.conftest import create_admin, create_user_and_token


def test_admin_block_and_unblock_cycle_and_token_invalidation(
    client: TestClient, db_session: Session
) -> None:
    """Блокирането незабавно прекратява достъпа със стария токен и забранява вход.

    След отблокиране новият вход работи, но старите токени не оживяват.
    """
    admin, admin_token = create_admin(db_session)
    user_email = "target_block_user@example.com"
    user_pass = "UserSecurePassword123!"

    target_user, user_old_token = create_user_and_token(
        db_session, email=user_email, password=user_pass
    )

    # 1. Преди блокиране потребителят има нормален достъп
    pre_res = client.get(
        "/users/me", headers={"Authorization": f"Bearer {user_old_token}"}
    )
    assert pre_res.status_code == 200

    # 2. Администраторът блокира потребителя
    block_res = client.post(
        f"/users/{target_user.id}/block",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"reason": "Spam activity detected"},
    )
    assert block_res.status_code == 200
    assert block_res.json()["status"] == "blocked"

    # 3. Старият JWT веднага връща 401
    post_block_res = client.get(
        "/users/me", headers={"Authorization": f"Bearer {user_old_token}"}
    )
    assert post_block_res.status_code == 401

    # 4. Нов вход е забранен с 403 ACCOUNT_BLOCKED
    login_blocked_res = client.post(
        "/auth/login", json={"email": user_email, "password": user_pass}
    )
    assert login_blocked_res.status_code == 403
    assert login_blocked_res.json()["detail"]["code"] == "ACCOUNT_BLOCKED"

    # 5. Проверка на записа в одит лога
    log_stmt = select(AccountModerationLog).where(
        AccountModerationLog.user_id == target_user.id,
        AccountModerationLog.action == "blocked",
    )
    log_entry = db_session.scalars(log_stmt).first()
    assert log_entry is not None
    assert log_entry.admin_id == admin.id
    assert log_entry.reason == "Spam activity detected"

    # 6. Администраторът отблокира потребителя
    unblock_res = client.post(
        f"/users/{target_user.id}/unblock",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"reason": "Resolved by support"},
    )
    assert unblock_res.status_code == 200
    assert unblock_res.json()["status"] == "active"

    # 7. Старият JWT, издаден преди блока, НЕ оживява (401)
    old_jwt_revival = client.get(
        "/users/me", headers={"Authorization": f"Bearer {user_old_token}"}
    )
    assert old_jwt_revival.status_code == 401

    # 8. Потребителят може да влезе наново и да получи нов валиден JWT
    re_login_res = client.post(
        "/auth/login", json={"email": user_email, "password": user_pass}
    )
    assert re_login_res.status_code == 200
    new_token = re_login_res.json()["access_token"]

    new_jwt_res = client.get(
        "/users/me", headers={"Authorization": f"Bearer {new_token}"}
    )
    assert new_jwt_res.status_code == 200
    assert new_jwt_res.json()["email"] == user_email


def test_admin_close_account_is_irreversible_and_preserves_row(
    client: TestClient, db_session: Session
) -> None:
    """Закриването на акаунт е окончателно: редът се запазва физически, отблокирането е невъзможно."""
    _admin, admin_token = create_admin(db_session)
    user, user_token = create_user_and_token(
        db_session, email="close_target@example.com"
    )

    # 1. Закриване на акаунта
    close_res = client.post(
        f"/users/{user.id}/close",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"reason": "GDPR deletion request"},
    )
    assert close_res.status_code == 200
    assert close_res.json()["status"] == "closed"

    # 2. Потребителският ред остава физически в базата данни
    db_session.expire_all()
    db_user = db_session.get(User, user.id)
    assert db_user is not None
    assert db_user.status == "closed"

    # 3. Старият токен се отхвърля
    assert (
        client.get(
            "/users/me", headers={"Authorization": f"Bearer {user_token}"}
        ).status_code
        == 401
    )

    # 4. Опит за отблокиране се отхвърля с 400 INVALID_ACCOUNT_STATE
    unblock_attempt = client.post(
        f"/users/{user.id}/unblock",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert unblock_attempt.status_code == 400
    assert unblock_attempt.json()["detail"]["code"] == "INVALID_ACCOUNT_STATE"

    # 5. Повторно закриване се отхвърля с 400
    reclose_attempt = client.post(
        f"/users/{user.id}/close",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert reclose_attempt.status_code == 400
    assert reclose_attempt.json()["detail"]["code"] == "INVALID_ACCOUNT_STATE"


def test_non_admin_cannot_access_moderation(
    client: TestClient, db_session: Session
) -> None:
    """Обикновен потребител (customer) няма достъп до административните маршрути (403 FORBIDDEN)."""
    user, user_token = create_user_and_token(
        db_session, email="regular_mod@example.com"
    )
    headers = {"Authorization": f"Bearer {user_token}"}

    for action in ["block", "unblock", "close"]:
        res = client.post(f"/users/{user.id}/{action}", headers=headers)
        assert res.status_code == 403
        assert res.json()["detail"]["code"] == "FORBIDDEN"


def test_self_moderation_forbidden(client: TestClient, db_session: Session) -> None:
    """Администраторът не може да блокира или закрива собствения си акаунт (400 SELF_MODERATION_FORBIDDEN)."""
    admin, admin_token = create_admin(db_session, email="self_mod_adm@example.com")
    headers = {"Authorization": f"Bearer {admin_token}"}

    # Самоблокиране
    r1 = client.post(f"/users/{admin.id}/block", headers=headers)
    assert r1.status_code == 400
    assert r1.json()["detail"]["code"] == "SELF_MODERATION_FORBIDDEN"

    # Самозакриване
    r2 = client.post(f"/users/{admin.id}/close", headers=headers)
    assert r2.status_code == 400
    assert r2.json()["detail"]["code"] == "SELF_MODERATION_FORBIDDEN"


def test_technical_account_protected(client: TestClient, db_session: Session) -> None:
    """Служебният технически акаунт е защитен от модерация (400 TECHNICAL_ACCOUNT_PROTECTED)."""
    _admin, admin_token = create_admin(db_session)
    tech_user, _token = create_user_and_token(
        db_session, email="legacy-catalog@internal.ecommerce.com"
    )
    headers = {"Authorization": f"Bearer {admin_token}"}

    r_block = client.post(f"/users/{tech_user.id}/block", headers=headers)
    assert r_block.status_code == 400
    assert r_block.json()["detail"]["code"] == "TECHNICAL_ACCOUNT_PROTECTED"

    r_close = client.post(f"/users/{tech_user.id}/close", headers=headers)
    assert r_close.status_code == 400
    assert r_close.json()["detail"]["code"] == "TECHNICAL_ACCOUNT_PROTECTED"


def _delete_other_admins(db_session: Session, keep_ids: set[int]) -> None:
    """Премахва други активни админи, за да е детерминистичен тестът за последния админ."""
    admins = db_session.scalars(select(User).where(User.role == "admin")).all()
    for adm in admins:
        if adm.id not in keep_ids:
            adm.status = "closed"
    db_session.commit()


def test_last_active_admin_cannot_be_blocked_or_closed(
    db_session: Session,
) -> None:
    """Единственият активен администратор не може да бъде блокиран или закрит."""
    admin, _ = create_admin(db_session, email="only_admin_guard@example.com")
    _delete_other_admins(db_session, {admin.id})

    service = UserService(UserRepository(db_session), db_session)
    with pytest.raises(LastAdminProtected):
        service.block_user(admin_id=999999, target_user_id=admin.id, reason="Test")
    db_session.rollback()

    with pytest.raises(LastAdminProtected):
        service.close_user(admin_id=999999, target_user_id=admin.id, reason="Test")
    db_session.rollback()

    db_session.expire_all()
    refreshed = db_session.get(User, admin.id)
    assert refreshed is not None
    assert refreshed.status == "active"


@pytest.mark.parametrize("action", ["block", "close"])
def test_concurrent_moderation_preserves_last_active_admin(
    db_session: Session,
    session_factory: sessionmaker[Session],
    action: str,
) -> None:
    """Две едновременни операции block/close между единствените двама админи:
    точно една успява, другата получава LastAdminProtected, остава 1 активен админ.
    """
    admin_a, _ = create_admin(db_session, email=f"race_a_{action}@example.com")
    admin_b, _ = create_admin(db_session, email=f"race_b_{action}@example.com")
    _delete_other_admins(db_session, {admin_a.id, admin_b.id})

    id_a, id_b = admin_a.id, admin_b.id
    barrier = threading.Barrier(2)

    def _run(actor_id: int, target_id: int) -> str:
        with session_factory() as s:
            svc = UserService(UserRepository(s), s)
            barrier.wait()
            try:
                if action == "block":
                    svc.block_user(
                        admin_id=actor_id, target_user_id=target_id, reason="Race"
                    )
                else:
                    svc.close_user(
                        admin_id=actor_id, target_user_id=target_id, reason="Race"
                    )
                return "ok"
            except LastAdminProtected:
                s.rollback()
                return "last_admin_protected"

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_run, id_a, id_b)
        f2 = pool.submit(_run, id_b, id_a)
        outcomes = sorted([f1.result(), f2.result()])

    assert outcomes == ["last_admin_protected", "ok"]

    db_session.expire_all()
    active_admins = int(
        db_session.scalar(
            select(func.count(User.id)).where(
                User.role == "admin",
                User.status == "active",
            )
        )
        or 0
    )
    assert active_admins == 1


def test_http_concurrent_block_preserves_last_active_admin(
    db_session: Session,
    session_factory: sessionmaker[Session],
) -> None:
    """Две едновременни HTTP заявки POST /users/{other}/block между единствените двама админи."""
    from collections.abc import Generator

    from app.dependencies import get_db_session
    from app.main import app

    admin_a, token_a = create_admin(db_session, email="http_race_a@example.com")
    admin_b, token_b = create_admin(db_session, email="http_race_b@example.com")
    _delete_other_admins(db_session, {admin_a.id, admin_b.id})

    # Изключваме евентуална намеса от паралелни транзакции
    db_session.execute(text("SELECT 1"))
    db_session.commit()

    def override_get_db() -> Generator[Session]:
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = override_get_db
    barrier = threading.Barrier(2)

    def _call(token: str, target_id: int) -> tuple[int, str | None]:
        c = TestClient(app)
        barrier.wait()
        r = c.post(
            f"/users/{target_id}/block",
            headers={"Authorization": f"Bearer {token}"},
            json={"reason": "Concurrent HTTP block"},
        )
        code = None
        if r.status_code != 200:
            code = (r.json().get("detail") or {}).get("code")
        return r.status_code, code

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_call, token_a, admin_b.id)
            f2 = pool.submit(_call, token_b, admin_a.id)
            res1 = f1.result()
            res2 = f2.result()
    finally:
        app.dependency_overrides.clear()

    statuses = sorted([res1[0], res2[0]])
    assert statuses[0] == 200
    assert statuses[1] in (401, 409)
    if statuses[1] == 409:
        other_code = res2[1] if res1[0] == 200 else res1[1]
        assert other_code == "LAST_ADMIN_PROTECTED"

    db_session.expire_all()
    active_admins = int(
        db_session.scalar(
            select(func.count(User.id)).where(
                User.role == "admin",
                User.status == "active",
            )
        )
        or 0
    )
    assert active_admins == 1
