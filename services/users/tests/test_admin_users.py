"""Тестове за GET /admin/users и scripts/ensure_admin.py."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.models import User
from scripts.ensure_admin import ensure_admin
from tests.conftest import create_admin, create_user_and_token


def test_admin_users_access_control_and_revocation(
    client: TestClient,
    db_session: Session,
) -> None:
    admin, admin_token = create_admin(db_session, email="adm_list@example.com")
    _cust, cust_token = create_user_and_token(db_session, email="cust_list@example.com")

    # Без токен -> 401
    assert client.get("/admin/users").status_code == 401

    # Обикновен потребител -> 403
    assert (
        client.get(
            "/admin/users", headers={"Authorization": f"Bearer {cust_token}"}
        ).status_code
        == 403
    )

    # Отозван token_version -> 401
    admin.token_version += 1
    db_session.commit()
    assert (
        client.get(
            "/admin/users", headers={"Authorization": f"Bearer {admin_token}"}
        ).status_code
        == 401
    )


def test_admin_users_pagination_search_filters_and_no_secrets(
    client: TestClient,
    db_session: Session,
) -> None:
    _admin, admin_token = create_admin(db_session, email="root.admin@example.com")
    create_user_and_token(db_session, email="alice_shop@example.com", status="active")
    create_user_and_token(db_session, email="bob%shop@example.com", status="blocked")
    create_user_and_token(db_session, email="carol@example.com", status="closed")

    headers = {"Authorization": f"Bearer {admin_token}"}
    res = client.get("/admin/users?limit=2&offset=0", headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] == 4
    assert body["limit"] == 2
    assert body["offset"] == 0
    assert len(body["items"]) == 2
    for item in body["items"]:
        assert set(item.keys()) == {"id", "email", "role", "status", "display_name"}
        assert "password_hash" not in item
        assert "token_version" not in item

    # Търсене по литерален '%' (екранирано)
    pct_res = client.get("/admin/users?email=bob%25shop", headers=headers)
    assert pct_res.status_code == 200
    assert [u["email"] for u in pct_res.json()["items"]] == ["bob%shop@example.com"]

    # Филтри по роля и статус
    blk_res = client.get("/admin/users?role=customer&status=blocked", headers=headers)
    assert blk_res.status_code == 200
    assert blk_res.json()["total"] == 1
    assert blk_res.json()["items"][0]["email"] == "bob%shop@example.com"

    adm_res = client.get("/admin/users?role=admin", headers=headers)
    assert adm_res.status_code == 200
    assert adm_res.json()["total"] == 1
    assert adm_res.json()["items"][0]["email"] == "root.admin@example.com"


def test_ensure_admin_idempotent_and_protects_non_admin(
    session_factory: sessionmaker[Session],
    db_session: Session,
) -> None:
    outcome1, uid1, email1 = ensure_admin(
        session_factory=session_factory,
        email="  BootAdmin@Demo.Local ",
        password="VeryStrongAdminPassword123!",
        display_name="Demo Admin",
    )
    assert outcome1 == "created"
    assert email1 == "bootadmin@demo.local"

    # Повторното извикване не променя съществуващия admin
    outcome2, uid2, _ = ensure_admin(
        session_factory=session_factory,
        email="bootadmin@demo.local",
        password="AnotherStrongPassword456!",
        display_name="Changed Name",
    )
    assert outcome2 == "exists"
    assert uid2 == uid1
    db_session.expire_all()
    u = db_session.get(User, uid1)
    assert u is not None and u.display_name == "Demo Admin"

    # Не-admin акаунт с този имейл води до грешка
    create_user_and_token(db_session, email="regular@demo.local", role="customer")
    try:
        ensure_admin(
            session_factory=session_factory,
            email="regular@demo.local",
            password="VeryStrongAdminPassword123!",
        )
        raise AssertionError("Expected RuntimeError for non-admin account")
    except RuntimeError as exc:
        assert "not an active admin" in str(exc)
