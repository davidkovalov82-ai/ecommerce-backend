"""Интеграционни тестове за личен и публичен потребителски профил."""

import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.conftest import create_user_and_token


def test_get_me_unauthenticated_and_authenticated(
    client: TestClient, db_session: Session
) -> None:
    """GET /users/me изисква валидна автентикация и връща данните на текущия потребител."""
    unauth_res = client.get("/users/me")
    assert unauth_res.status_code == 401
    assert unauth_res.json()["detail"]["code"] == "AUTHENTICATION_REQUIRED"

    user, token = create_user_and_token(
        db_session,
        email="profile_me@example.com",
        display_name="Профил Тест",
        about="Обичам стари лампи",
        avatar="camera",
    )
    auth_res = client.get(
        "/users/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert auth_res.status_code == 200
    body = auth_res.json()
    assert body["id"] == user.id
    assert body["email"] == "profile_me@example.com"
    assert body["role"] == "customer"
    assert body["display_name"] == "Профил Тест"
    assert body["about"] == "Обичам стари лампи"
    assert body["avatar"] == "camera"
    assert body["created_at"] is not None


def test_patch_me_updates_display_name_and_clears_with_null(
    client: TestClient, db_session: Session
) -> None:
    """PATCH /users/me нормализира интервалите на display_name и позволява изчистване с null."""
    _user, token = create_user_and_token(
        db_session, email="anna_patch@example.com", display_name=None
    )
    headers = {"Authorization": f"Bearer {token}"}

    r_name = client.patch(
        "/users/me",
        json={"display_name": "  Анна Иванова  "},
        headers=headers,
    )
    assert r_name.status_code == 200
    assert r_name.json()["display_name"] == "Анна Иванова"

    r_clear = client.patch(
        "/users/me",
        json={"display_name": None},
        headers=headers,
    )
    assert r_clear.status_code == 200
    assert r_clear.json()["display_name"] is None


def test_patch_me_partial_updates_preserve_omitted_fields(
    client: TestClient, db_session: Session
) -> None:
    """PATCH /users/me обновява само предадените полета и пази останалите."""
    _user, token = create_user_and_token(
        db_session,
        email="partial_patch@example.com",
        display_name="Анна",
        about="Първоначален текст",
        avatar="mug",
    )
    headers = {"Authorization": f"Bearer {token}"}

    # Празно тяло не променя нищо
    r_empty = client.patch("/users/me", json={}, headers=headers)
    assert r_empty.status_code == 200
    assert r_empty.json()["display_name"] == "Анна"
    assert r_empty.json()["about"] == "Първоначален текст"
    assert r_empty.json()["avatar"] == "mug"

    # Само about
    r_about = client.patch(
        "/users/me",
        json={"about": "  Първи ред\r\nВтори ред  "},
        headers=headers,
    )
    assert r_about.status_code == 200
    assert r_about.json()["display_name"] == "Анна"
    assert r_about.json()["about"] == "Първи ред\nВтори ред"
    assert r_about.json()["avatar"] == "mug"

    # Само avatar
    r_avatar = client.patch("/users/me", json={"avatar": "sneaker"}, headers=headers)
    assert r_avatar.status_code == 200
    assert r_avatar.json()["display_name"] == "Анна"
    assert r_avatar.json()["about"] == "Първи ред\nВтори ред"
    assert r_avatar.json()["avatar"] == "sneaker"

    # Стара заявка само с display_name пази about и avatar
    r_legacy = client.patch(
        "/users/me", json={"display_name": "Анна Нова"}, headers=headers
    )
    assert r_legacy.status_code == 200
    assert r_legacy.json()["display_name"] == "Анна Нова"
    assert r_legacy.json()["about"] == "Първи ред\nВтори ред"
    assert r_legacy.json()["avatar"] == "sneaker"

    # Изчистване на about с празен низ / само интервали / null и avatar с null
    assert (
        client.patch("/users/me", json={"about": "   "}, headers=headers).json()[
            "about"
        ]
        is None
    )
    assert (
        client.patch("/users/me", json={"about": "текст"}, headers=headers).json()[
            "about"
        ]
        == "текст"
    )
    assert (
        client.patch("/users/me", json={"about": ""}, headers=headers).json()["about"]
        is None
    )
    assert (
        client.patch("/users/me", json={"avatar": None}, headers=headers).json()[
            "avatar"
        ]
        is None
    )


@pytest.mark.parametrize("preset", ["plant", "camera", "mug", "headphones", "sneaker"])
def test_patch_me_accepts_all_valid_avatars(
    client: TestClient, db_session: Session, preset: str
) -> None:
    _user, token = create_user_and_token(db_session, email=f"ava_{preset}@example.com")
    res = client.patch(
        "/users/me",
        json={"avatar": preset},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    assert res.json()["avatar"] == preset


def test_patch_me_validation_and_tamper_protection(
    client: TestClient, db_session: Session
) -> None:
    """PATCH /users/me отхвърля невалидни имена, about > 300, непознат avatar и системни полета."""
    _user, token = create_user_and_token(
        db_session, email="tamper_test@example.com", display_name="Оригинално"
    )
    headers = {"Authorization": f"Bearer {token}"}

    # Опит за смяна на роля / статус / системни полета -> 422
    for forbidden in [
        "role",
        "status",
        "id",
        "email",
        "password_hash",
        "token_version",
        "created_at",
    ]:
        r_forbidden = client.patch(
            "/users/me",
            json={"display_name": "Име", forbidden: "any"},
            headers=headers,
        )
        assert r_forbidden.status_code == 422

    # display_name граници
    assert (
        client.patch(
            "/users/me", json={"display_name": ""}, headers=headers
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/users/me", json={"display_name": "   "}, headers=headers
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/users/me", json={"display_name": "a" * 81}, headers=headers
        ).status_code
        == 422
    )
    exact_80 = client.patch(
        "/users/me", json={"display_name": "a" * 80}, headers=headers
    )
    assert exact_80.status_code == 200
    assert exact_80.json()["display_name"] == "a" * 80
    assert (
        client.patch(
            "/users/me", json={"display_name": "Тест\0"}, headers=headers
        ).status_code
        == 422
    )

    # about граници (300 ок, 301 -> 422, \0 -> 422)
    exact_300 = client.patch("/users/me", json={"about": "я" * 300}, headers=headers)
    assert exact_300.status_code == 200
    assert exact_300.json()["about"] == "я" * 300
    assert (
        client.patch(
            "/users/me", json={"about": "я" * 301}, headers=headers
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/users/me", json={"about": "Описание\0"}, headers=headers
        ).status_code
        == 422
    )

    # Неизвестен avatar -> 422
    for bad_avatar in ["rocket", "", "../plant", "PLANT"]:
        assert (
            client.patch(
                "/users/me", json={"avatar": bad_avatar}, headers=headers
            ).status_code
            == 422
        )


def test_public_profile_without_auth_and_no_private_fields(
    client: TestClient, db_session: Session
) -> None:
    """GET /users/{id}/profile е публичен, без email/role/status, с месец и година."""
    user, _token = create_user_and_token(
        db_session,
        email="secret-seller@example.com",
        display_name="Мастерская",
        about="<b>Текст</b> без HTML",
        avatar="headphones",
        created_at=datetime.datetime(2026, 4, 19, 14, 35, tzinfo=datetime.UTC),
    )

    res = client.get(f"/users/{user.id}/profile")
    assert res.status_code == 200
    body = res.json()
    assert body == {
        "id": user.id,
        "display_name": "Мастерская",
        "about": "<b>Текст</b> без HTML",
        "avatar": "headphones",
        "avatar_url": None,
        "registered_year": 2026,
        "registered_month": 4,
    }
    assert "email" not in body
    assert "role" not in body
    assert "status" not in body
    assert "created_at" not in body

    # Потребител без дата на регистрация (стари данни)
    legacy_user, _ = create_user_and_token(
        db_session,
        email="legacy-user@example.com",
        display_name=None,
        created_at=None,
    )
    legacy_res = client.get(f"/users/{legacy_user.id}/profile")
    assert legacy_res.status_code == 200
    assert legacy_res.json() == {
        "id": legacy_user.id,
        "display_name": None,
        "about": None,
        "avatar": None,
        "avatar_url": None,
        "registered_year": None,
        "registered_month": None,
    }


def test_public_profile_uniform_404_for_blocked_closed_and_missing(
    client: TestClient, db_session: Session
) -> None:
    """Блокиран, закрит и несъществуващ профил връщат напълно еднакъв 404."""
    blocked_user, _ = create_user_and_token(
        db_session, email="blocked@example.com", status="blocked"
    )
    closed_user, _ = create_user_and_token(
        db_session, email="closed@example.com", status="closed"
    )

    r_blocked = client.get(f"/users/{blocked_user.id}/profile")
    r_closed = client.get(f"/users/{closed_user.id}/profile")
    r_missing = client.get("/users/999999/profile")

    assert r_blocked.status_code == 404
    assert r_closed.status_code == 404
    assert r_missing.status_code == 404
    assert r_blocked.json() == r_closed.json() == r_missing.json()


def test_patch_me_avatar_url_set_validate_and_clear(
    client: TestClient, db_session: Session
) -> None:
    """avatar_url приема само /media/<32hex>.webp, връща се в /users/me и публичния профил, null го чисти."""
    user, token = create_user_and_token(
        db_session,
        email="photo-user@example.com",
        display_name="Оля",
        avatar="plant",
    )
    headers = {"Authorization": f"Bearer {token}"}
    valid_url = f"/media/{'f' * 32}.webp"

    res = client.patch("/users/me", json={"avatar_url": valid_url}, headers=headers)
    assert res.status_code == 200, res.text
    assert res.json()["avatar_url"] == valid_url
    assert res.json()["avatar"] == "plant"

    me = client.get("/users/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["avatar_url"] == valid_url

    pub = client.get(f"/users/{user.id}/profile")
    assert pub.status_code == 200
    assert pub.json()["avatar_url"] == valid_url

    for bad in [
        "https://evil.example/a.webp",
        "/images/shelf/plant.svg",
        "/media/short.webp",
        f"/media/{'f' * 32}.png",
        f"/media/{'F' * 32}.webp",
        f"/media/{'f' * 32}.webp?x=1",
        "/media/../secret.webp",
    ]:
        bad_res = client.patch("/users/me", json={"avatar_url": bad}, headers=headers)
        assert bad_res.status_code == 422, f"Expected 422 for {bad!r}"

    cleared = client.patch("/users/me", json={"avatar_url": None}, headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["avatar_url"] is None
