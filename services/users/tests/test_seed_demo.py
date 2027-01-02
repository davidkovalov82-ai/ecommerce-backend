"""Тестове за scripts/seed_demo.py (безопасност, Retry-After, права 0600, идемпотентност)."""

from __future__ import annotations

import importlib.util
import io
import stat
import sys
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any, Self

import pytest

_SEED_SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts" / "seed_demo.py"
_SPEC = importlib.util.spec_from_file_location("seed_demo_module", _SEED_SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
seed_demo = importlib.util.module_from_spec(_SPEC)
sys.modules["seed_demo_module"] = seed_demo
_SPEC.loader.exec_module(seed_demo)


def test_seed_refuses_without_explicit_opt_in(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="ALLOW_DEMO_SEED=true"):
        seed_demo.run_seed(
            env={
                "DEMO_BASE_URL": "http://localhost:8000",
                "DEMO_CREDENTIALS_FILE": str(tmp_path / ".demo-credentials"),
            }
        )


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://shop.example.com",
        "http://192.168.1.10:8000",
        "http://user:pass@localhost:8000",
        "ftp://localhost:8000",
        "http://localhost.evil.com:8000",
    ],
)
def test_seed_refuses_non_localhost_or_unsafe_url(tmp_path: Path, bad_url: str) -> None:
    with pytest.raises(SystemExit):
        seed_demo.run_seed(
            env={
                "ALLOW_DEMO_SEED": "true",
                "DEMO_BASE_URL": bad_url,
                "DEMO_CREDENTIALS_FILE": str(tmp_path / ".demo-credentials"),
            }
        )


def test_credentials_file_mode_0600_and_never_logged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    creds_file = tmp_path / ".demo-credentials"
    creds = seed_demo.load_or_create_credentials(creds_file)
    mode = stat.S_IMODE(creds_file.stat().st_mode)
    assert mode == 0o600
    assert len(creds) == 5
    for pw in creds.values():
        assert 15 <= len(pw) <= 128

    captured = capsys.readouterr()
    for pw in creds.values():
        assert pw not in captured.out
        assert pw not in captured.err


def test_request_json_retries_429_respecting_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    attempts = {"count": 0}

    class _FakeResp:
        status = 200

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"ok": true}'

    def fake_urlopen(req: object, timeout: float = 15.0) -> _FakeResp:
        attempts["count"] += 1
        if attempts["count"] == 1:
            headers = Message()
            headers["Retry-After"] = "3"
            raise urllib.error.HTTPError(
                url="http://localhost:8000/api/categories",
                code=429,
                msg="Too Many Requests",
                hdrs=headers,
                fp=io.BytesIO(b'{"detail":"rate limited"}'),
            )
        return _FakeResp()

    monkeypatch.setattr(seed_demo.urllib.request, "urlopen", fake_urlopen)
    status, data = seed_demo.request_json(
        "GET",
        "http://localhost:8000/api/categories",
        sleep_fn=sleeps.append,
    )
    assert status == 200
    assert data == {"ok": True}
    assert attempts["count"] == 2
    assert sleeps == [3.25]


def test_seed_is_idempotent_and_preserves_foreign_data(tmp_path: Path) -> None:
    creds_file = tmp_path / ".demo-credentials"
    users: dict[str, dict[str, Any]] = {}
    categories: dict[int, dict[str, Any]] = {
        99: {"id": 99, "name": "Foreign Category"},
    }
    products: list[dict[str, Any]] = [
        {
            "id": 500,
            "seller_id": 777,
            "title": "Foreign Product",
            "category_id": 99,
            "price_minor": 1234,
            "stock": 5,
        }
    ]
    next_user_id = 1
    next_cat_id = 100
    next_prod_id = 501
    admin_calls: list[dict[str, Any]] = []
    profile_patch_calls: list[tuple[str, dict[str, Any]]] = []

    def fake_bootstrap(
        *, email: str, password: str, display_name: str, env: Any
    ) -> None:
        nonlocal next_user_id
        admin_calls.append({"email": email, "display_name": display_name})
        if email not in users:
            users[email] = {
                "id": next_user_id,
                "email": email,
                "password": password,
                "role": "admin",
                "display_name": display_name,
            }
            next_user_id += 1

    patch_calls: list[tuple[int, dict[str, Any]]] = []
    favorites: dict[str, set[int]] = {}
    reviews: dict[tuple[str, int], dict[str, Any]] = {}

    def fake_http(
        method: str,
        url: str,
        *,
        payload: dict[str, Any] | None = None,
        token: str | None = None,
    ) -> tuple[int, Any]:
        nonlocal next_user_id, next_cat_id, next_prod_id
        path = url.split("http://127.0.0.1:8000", 1)[1]

        if method == "POST" and path == "/api/auth/login":
            assert payload is not None
            u = users.get(payload["email"])
            if not u or u["password"] != payload["password"]:
                return 401, {"code": "INVALID_CREDENTIALS"}
            return 200, {"access_token": f"tok:{u['email']}"}

        if method == "POST" and path == "/api/users":
            assert payload is not None
            if payload["email"] in users:
                return 409, {"code": "EMAIL_ALREADY_EXISTS"}
            users[payload["email"]] = {
                "id": next_user_id,
                "email": payload["email"],
                "password": payload["password"],
                "role": "customer",
                "display_name": None,
                "about": None,
                "avatar": None,
            }
            next_user_id += 1
            return 201, {"email": payload["email"]}

        if method == "GET" and path == "/api/users/me":
            assert token is not None
            email = token.split("tok:", 1)[1]
            u = users[email]
            return 200, {
                "id": u["id"],
                "email": email,
                "display_name": u["display_name"],
                "about": u.get("about"),
                "avatar": u.get("avatar"),
            }

        if method == "PATCH" and path == "/api/users/me":
            assert token is not None and payload is not None
            email = token.split("tok:", 1)[1]
            profile_patch_calls.append((email, dict(payload)))
            for field in ("display_name", "about", "avatar"):
                if field in payload:
                    users[email][field] = payload[field]
            return 200, {
                "id": users[email]["id"],
                "display_name": users[email]["display_name"],
                "about": users[email].get("about"),
                "avatar": users[email].get("avatar"),
            }

        if method == "GET" and path == "/api/categories":
            return 200, list(categories.values())

        if method == "POST" and path == "/api/categories":
            assert payload is not None and token == "tok:admin@demo.example.com"
            cat = {"id": next_cat_id, "name": payload["name"]}
            categories[next_cat_id] = cat
            next_cat_id += 1
            return 201, cat

        if method == "GET" and path.startswith("/api/users/me/products"):
            assert token is not None
            email = token.split("tok:", 1)[1]
            seller_id = users[email]["id"]
            own = [p for p in products if p["seller_id"] == seller_id]
            return 200, {"items": own, "limit": 100, "offset": 0}

        if method == "POST" and path == "/api/products":
            assert token is not None and payload is not None
            email = token.split("tok:", 1)[1]
            prod = {
                "id": next_prod_id,
                "seller_id": users[email]["id"],
                "is_archived": False,
                **payload,
            }
            products.append(prod)
            next_prod_id += 1
            return 201, prod

        if method == "PATCH" and path.startswith("/api/products/"):
            assert token is not None and payload is not None
            prod_id = int(path.rsplit("/", 1)[1])
            email = token.split("tok:", 1)[1]
            seller_id = users[email]["id"]
            for prod in products:
                if prod["id"] == prod_id and prod["seller_id"] == seller_id:
                    prod.update(payload)
                    patch_calls.append((prod_id, dict(payload)))
                    return 200, prod
            return 404, {"code": "PRODUCT_NOT_FOUND"}

        if method == "GET" and path == "/api/users/me/favorites/ids":
            assert token is not None
            email = token.split("tok:", 1)[1]
            ids = sorted(favorites.get(email, set()))
            return 200, {"product_ids": ids, "total": len(ids)}

        if method == "PUT" and path.startswith("/api/users/me/favorites/"):
            assert token is not None
            email = token.split("tok:", 1)[1]
            prod_id = int(path.rsplit("/", 1)[1])
            favorites.setdefault(email, set()).add(prod_id)
            return 200, {
                "product_id": prod_id,
                "is_favorite": True,
                "favorites_count": 1,
            }

        if (
            method == "GET"
            and path.startswith("/api/products/")
            and path.endswith("/reviews/me")
        ):
            assert token is not None
            email = token.split("tok:", 1)[1]
            prod_id = int(path.split("/")[3])
            return 200, {"review": reviews.get((email, prod_id))}

        if (
            method == "POST"
            and path.startswith("/api/products/")
            and path.endswith("/reviews")
        ):
            assert token is not None and payload is not None
            email = token.split("tok:", 1)[1]
            prod_id = int(path.split("/")[3])
            if (email, prod_id) in reviews:
                return 409, {"detail": {"code": "REVIEW_ALREADY_EXISTS"}}
            rec = {"id": len(reviews) + 1, "product_id": prod_id, **payload}
            reviews[(email, prod_id)] = rec
            return 201, rec

        raise AssertionError(f"Unexpected call: {method} {path}")

    env = {
        "ALLOW_DEMO_SEED": "true",
        "DEMO_BASE_URL": "http://127.0.0.1:8000",
        "DEMO_CREDENTIALS_FILE": str(creds_file),
    }

    first = seed_demo.run_seed(
        env=env, http_fn=fake_http, admin_bootstrap_fn=fake_bootstrap
    )
    assert first["users_created"] == 4
    assert first["categories_created"] == 6
    assert first["products_created"] == 24
    assert first["favorites_created"] == len(seed_demo.DEMO_FAVORITES)
    assert first["reviews_created"] == len(seed_demo.DEMO_REVIEWS)
    assert users["buyer1@demo.example.com"]["avatar"] == "camera"
    assert users["buyer2@demo.example.com"]["avatar"] == "mug"
    assert len(favorites["buyer1@demo.example.com"]) == 3
    assert len(favorites["buyer2@demo.example.com"]) == 3
    # Част от демо-товарите нямат отзиви
    reviewed_pids = {pid for (_, pid) in reviews}
    assert 0 < len(reviewed_pids) < len(seed_demo.DEMO_PRODUCTS)
    assert users["seller1@demo.example.com"]["avatar"] == "plant"
    assert users["seller1@demo.example.com"]["about"]
    assert users["seller2@demo.example.com"]["avatar"] == "camera"
    assert users["seller2@demo.example.com"]["about"]
    assert sum(1 for p in products if p["stock"] == 0) == 1
    assert categories[99]["name"] == "Foreign Category"
    assert products[0]["title"] == "Foreign Product"
    assert products[0]["seller_id"] == 777
    assert stat.S_IMODE(creds_file.stat().st_mode) == 0o600

    # Проверяем русские категории (минимум 2 товара в каждой) и 12 товаров с полок
    expected_categories = {
        "Электроника",
        "Дом",
        "Кухня",
        "Одежда и обувь",
        "Спорт",
        "Книги",
    }
    assert set(seed_demo.DEMO_CATEGORIES) == expected_categories
    for cat_name in expected_categories:
        count_in_cat = sum(1 for p in seed_demo.DEMO_PRODUCTS if p.category == cat_name)
        assert count_in_cat >= 2, f"Category {cat_name} has only {count_in_cat} items"

    seeded_titles = {p["title"] for p in products[1:]}
    shelf_titles = {
        "Настольная лампа с абажуром",
        "Стул с деревянными ножками",
        "Фикус в горшке",
        "Набор из четырёх книг",
        "Беспроводные наушники",
        "Проигрыватель пластинок",
        "Полочная колонка",
        "Радиоприёмник с антенной",
        "Чемодан для ручной клади",
        "Городской рюкзак, 22 литра",
        "Кроссовки для бега",
        "Бутылка для воды, 700 мл",
    }
    assert shelf_titles.issubset(seeded_titles)

    profile_patch_calls.clear()
    second = seed_demo.run_seed(
        env=env, http_fn=fake_http, admin_bootstrap_fn=fake_bootstrap
    )
    assert second["users_created"] == 0
    assert second["categories_created"] == 0
    assert second["products_created"] == 0
    assert second["products_updated"] == 0
    assert second["favorites_created"] == 0
    assert second["reviews_created"] == 0
    assert patch_calls == []
    assert profile_patch_calls == []
    assert len(categories) == 7  # 1 foreign + 6 demo
    assert len(products) == 25  # 1 foreign + 24 demo
    assert len(users) == 5
    assert products[0]["price_minor"] == 1234

    # Пользовательские правки отзыва не затираются повторным seed-demo
    first_rev_key = next(iter(reviews))
    reviews[first_rev_key]["rating"] = 2
    reviews[first_rev_key]["comment"] = "Отредактированный вручную отзыв"
    edited_check = seed_demo.run_seed(
        env=env, http_fn=fake_http, admin_bootstrap_fn=fake_bootstrap
    )
    assert edited_check["reviews_created"] == 0
    assert reviews[first_rev_key]["rating"] == 2
    assert reviews[first_rev_key]["comment"] == "Отредактированный вручную отзыв"

    # Пользовательские правки профиля продавца не затираются повторным seed-demo
    users["seller1@demo.example.com"]["display_name"] = "Моё имя продавца"
    users["seller1@demo.example.com"]["about"] = "Мой собственный текст о магазине"
    users["seller1@demo.example.com"]["avatar"] = "mug"
    seed_demo.run_seed(env=env, http_fn=fake_http, admin_bootstrap_fn=fake_bootstrap)
    assert users["seller1@demo.example.com"]["display_name"] == "Моё имя продавца"
    assert (
        users["seller1@demo.example.com"]["about"] == "Мой собственный текст о магазине"
    )
    assert users["seller1@demo.example.com"]["avatar"] == "mug"
    assert profile_patch_calls == []

    # Имитируем устаревший image_url у одного существующего демо-товара
    target_prod = next(p for p in products if p["title"] == "Компактный аудиомикшер")
    old_url = target_prod["image_url"]
    target_prod["image_url"] = "https://example.invalid/old-mixer.jpg"
    third = seed_demo.run_seed(
        env=env, http_fn=fake_http, admin_bootstrap_fn=fake_bootstrap
    )
    assert third["products_created"] == 0
    assert third["products_updated"] == 1
    assert target_prod["image_url"] == old_url
    assert patch_calls == [(target_prod["id"], {"image_url": old_url})]

    # Повторный запуск после обновления ничего не меняет
    patch_calls.clear()
    fourth = seed_demo.run_seed(
        env=env, http_fn=fake_http, admin_bootstrap_fn=fake_bootstrap
    )
    assert fourth["products_created"] == 0
    assert fourth["products_updated"] == 0
    assert patch_calls == []
