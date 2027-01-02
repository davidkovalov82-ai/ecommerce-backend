"""Тестове за любими продукти, отзиви, конкурентност и миграция 005 в Catalog."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.dependencies import get_db_session
from app.main import app
from app.service import CatalogService
from tests.conftest import (
    TEST_DATABASE_URL,
    MockUsersClient,
    make_auth_headers,
    test_engine,
)


def _create_product(
    client: TestClient,
    *,
    seller_id: int = 10,
    title: str = "Лампа",
    price_minor: int = 4200,
    stock: int = 5,
    active: bool = True,
) -> dict:
    resp = client.post(
        "/products",
        json={
            "title": title,
            "price_minor": price_minor,
            "currency": "EUR",
            "stock": stock,
            "active": active,
        },
        headers=make_auth_headers(seller_id, email=f"seller{seller_id}@example.com"),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_favorites_auth_blocked_and_idempotency(
    client: TestClient,
    mock_users_client: MockUsersClient,
) -> None:
    p1 = _create_product(client, seller_id=10, title="Лампа 1")
    p2 = _create_product(client, seller_id=10, title="Лампа 2", active=False)

    # Гост -> 401
    assert client.get("/users/me/favorites").status_code == 401
    assert client.get("/users/me/favorites/ids").status_code == 401
    assert client.put(f"/users/me/favorites/{p1['id']}").status_code == 401
    assert client.delete(f"/users/me/favorites/{p1['id']}").status_code == 401

    # Блокиран потребител -> 403
    mock_users_client.set_user(20, status="blocked")
    blocked_hdr = make_auth_headers(20)
    assert (
        client.put(f"/users/me/favorites/{p1['id']}", headers=blocked_hdr).status_code
        == 403
    )

    hdr = make_auth_headers(21)
    # Скрит продукт не може да се добавя
    assert client.put(f"/users/me/favorites/{p2['id']}", headers=hdr).status_code == 404

    # Двойно добавяне е идемпотентно
    r1 = client.put(f"/users/me/favorites/{p1['id']}", headers=hdr)
    r2 = client.put(f"/users/me/favorites/{p1['id']}", headers=hdr)
    assert r1.status_code == 200 and r1.json() == {
        "product_id": p1["id"],
        "is_favorite": True,
        "favorites_count": 1,
    }
    assert r2.status_code == 200 and r2.json() == {
        "product_id": p1["id"],
        "is_favorite": True,
        "favorites_count": 1,
    }

    # Продуктът в списък и детайл съдържа favorites_count == 1
    assert client.get(f"/products/{p1['id']}").json()["favorites_count"] == 1
    listed = client.get("/products").json()["items"]
    assert next(x for x in listed if x["id"] == p1["id"])["favorites_count"] == 1

    # /users/me/favorites/ids
    ids_resp = client.get("/users/me/favorites/ids", headers=hdr)
    assert ids_resp.status_code == 200
    assert ids_resp.json() == {"product_ids": [p1["id"]], "total": 1}

    # Двойно премахване е идемпотентно
    d1 = client.delete(f"/users/me/favorites/{p1['id']}", headers=hdr)
    d2 = client.delete(f"/users/me/favorites/{p1['id']}", headers=hdr)
    assert d1.status_code == 200 and d1.json()["favorites_count"] == 0
    assert d2.status_code == 200 and d2.json()["favorites_count"] == 0


def test_favorites_excludes_inactive_and_archived_products(
    client: TestClient,
) -> None:
    p_active = _create_product(client, seller_id=10, title="Активен")
    p_hide = _create_product(client, seller_id=10, title="Скрит по-късно")
    p_arch = _create_product(client, seller_id=10, title="Изтрит по-късно")
    buyer_hdr = make_auth_headers(22)
    seller_hdr = make_auth_headers(10)

    for p in (p_active, p_hide, p_arch):
        assert (
            client.put(f"/users/me/favorites/{p['id']}", headers=buyer_hdr).status_code
            == 200
        )

    assert (
        client.patch(
            f"/products/{p_hide['id']}", json={"active": False}, headers=seller_hdr
        ).status_code
        == 200
    )
    assert (
        client.delete(f"/products/{p_arch['id']}", headers=seller_hdr).status_code
        == 204
    )

    fav_ids = client.get("/users/me/favorites/ids", headers=buyer_hdr).json()
    assert fav_ids == {"product_ids": [p_active["id"]], "total": 1}

    fav_list = client.get(
        "/users/me/favorites?limit=10&offset=0", headers=buyer_hdr
    ).json()
    assert fav_list["total"] == 1
    assert [it["id"] for it in fav_list["items"]] == [p_active["id"]]


def test_favorites_concurrent_put_and_delete(
    client: TestClient,
    session_factory: sessionmaker[Session],
) -> None:
    prod = _create_product(client, seller_id=10, title="Популярен товар")
    pid = prod["id"]

    # 8 потребители едновременно добавят (всеки с 2 конкурентни PUT опита)
    tasks = [(uid, "add") for uid in range(100, 108) for _ in range(2)]

    def _run_op(item: tuple[int, str]) -> None:
        uid, op = item
        with session_factory() as s:
            svc = CatalogService(s)
            if op == "add":
                svc.add_favorite(uid, pid)
            else:
                svc.remove_favorite(uid, pid)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_run_op, tasks))

    detail = client.get(f"/products/{pid}").json()
    assert detail["favorites_count"] == 8

    # Половината премахват едновременно (с дубликати)
    rm_tasks = [(uid, "rm") for uid in range(100, 104) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_run_op, rm_tasks))

    detail_after = client.get(f"/products/{pid}").json()
    assert detail_after["favorites_count"] == 4


def test_reviews_permissions_validation_emoji_html_and_counters(
    client: TestClient,
    mock_users_client: MockUsersClient,
) -> None:
    prod = _create_product(client, seller_id=10, title="Стул")
    pid = prod["id"]
    seller_hdr = make_auth_headers(10)
    buyer1_hdr = make_auth_headers(21)
    buyer2_hdr = make_auth_headers(22)
    admin_hdr = make_auth_headers(1, role="admin")
    mock_users_client.set_user(23, status="blocked")
    blocked_hdr = make_auth_headers(23)

    # Права и ограничения
    assert (
        client.post(f"/products/{pid}/reviews", json={"rating": 5}).status_code == 401
    )
    assert (
        client.post(
            f"/products/{pid}/reviews", json={"rating": 5}, headers=blocked_hdr
        ).status_code
        == 403
    )
    own = client.post(
        f"/products/{pid}/reviews", json={"rating": 5}, headers=seller_hdr
    )
    assert own.status_code == 403
    assert own.json()["detail"]["code"] == "CANNOT_REVIEW_OWN_PRODUCT"

    # Граници на оценка и дължина
    for bad in (
        {"rating": 0},
        {"rating": 6},
        {"rating": 4.5},
        {"comment": "без оценка"},
        {"rating": 5, "comment": "x" * 1001},
    ):
        r = client.post(f"/products/{pid}/reviews", json=bad, headers=buyer1_hdr)
        assert r.status_code == 422, (
            f"Expected 422 for {bad}, got {r.status_code}: {r.text}"
        )

    # 1000 символа със смайлики и HTML текст (съхранява се дословно, без екраниране)
    emoji_html = "Отлично! ❤️👍🎉🚚 <script>alert(1)</script>\n" + (
        "а" * (1000 - len("Отлично! ❤️👍🎉🚚 <script>alert(1)</script>\n"))
    )
    assert len(emoji_html) == 1000
    c1 = client.post(
        f"/products/{pid}/reviews",
        json={"rating": 5, "comment": emoji_html},
        headers=buyer1_hdr,
    )
    assert c1.status_code == 201, c1.text
    rev1 = c1.json()
    assert rev1["comment"] == emoji_html
    assert "email" not in rev1

    # Дублиран отзив -> 409
    dup = client.post(
        f"/products/{pid}/reviews", json={"rating": 4}, headers=buyer1_hdr
    )
    assert dup.status_code == 409
    assert dup.json()["detail"]["code"] == "REVIEW_ALREADY_EXISTS"

    # Втори купувач оставя оценка 1 без текст (празен -> None)
    c2 = client.post(
        f"/products/{pid}/reviews",
        json={"rating": 1, "comment": "   "},
        headers=buyer2_hdr,
    )
    assert c2.status_code == 201, c2.text
    rev2 = c2.json()
    assert rev2["comment"] is None

    # Списък: най-новите първо, средна 3.0, разпределение по звезди
    summary = client.get(f"/products/{pid}/reviews").json()
    assert summary["total"] == 2
    assert summary["rating_average"] == 3.0
    assert summary["rating_counts"] == {"5": 1, "4": 0, "3": 0, "2": 0, "1": 1}
    assert [r["id"] for r in summary["items"]] == [rev2["id"], rev1["id"]]

    # Чужд потребител не може да редактира/изтрие
    assert (
        client.patch(
            f"/products/{pid}/reviews/{rev1['id']}",
            json={"rating": 2, "comment": "nope"},
            headers=buyer2_hdr,
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/products/{pid}/reviews/{rev1['id']}",
            headers=buyer2_hdr,
        ).status_code
        == 403
    )

    # Авторът редактира оценката: 5 -> 3 => средна (3 + 1) / 2 = 2.0
    upd = client.patch(
        f"/products/{pid}/reviews/{rev1['id']}",
        json={"rating": 3, "comment": "Обновил 👍"},
        headers=buyer1_hdr,
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["comment"] == "Обновил 👍"
    prod_after_upd = client.get(f"/products/{pid}").json()
    assert prod_after_upd["reviews_count"] == 2
    assert prod_after_upd["rating_average"] == 2.0

    # Администратор може да изтрие чужд отзив -> броячите и средната се обновяват
    assert (
        client.delete(
            f"/products/{pid}/reviews/{rev2['id']}",
            headers=admin_hdr,
        ).status_code
        == 204
    )
    prod_after_admin_del = client.get(f"/products/{pid}").json()
    assert prod_after_admin_del["reviews_count"] == 1
    assert prod_after_admin_del["rating_average"] == 3.0

    # Авторът трие своя отзив -> reviews_count = 0, rating_average = None
    assert (
        client.delete(
            f"/products/{pid}/reviews/{rev1['id']}",
            headers=buyer1_hdr,
        ).status_code
        == 204
    )
    prod_empty = client.get(f"/products/{pid}").json()
    assert prod_empty["reviews_count"] == 0
    assert prod_empty["rating_average"] is None


def test_reviews_concurrent_create_update_delete(
    client: TestClient,
    session_factory: sessionmaker[Session],
) -> None:
    prod = _create_product(client, seller_id=10, title="Чайник")
    pid = prod["id"]

    # 10 потребители пишат едновременно оценки 1..5,1..5 (сума 30, средна 3.0)
    def _create(uid: int) -> int:
        rating = ((uid - 200) % 5) + 1
        with session_factory() as s:
            r = CatalogService(s).create_review(pid, uid, rating, f"Отзыв {uid}")
            return r.id

    with ThreadPoolExecutor(max_workers=8) as pool:
        review_ids = list(pool.map(_create, range(200, 210)))

    p = client.get(f"/products/{pid}").json()
    assert p["reviews_count"] == 10
    assert p["rating_average"] == 3.0

    # Първите 5 променят на 5, другите 5 се изтриват едновременно
    def _mutate(idx: int) -> None:
        uid = 200 + idx
        rid = review_ids[idx]
        with session_factory() as s:
            svc = CatalogService(s)
            if idx < 5:
                svc.update_review(pid, rid, uid, 5, "Стало отлично")
            else:
                svc.delete_review(pid, rid, uid, "customer")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_mutate, range(10)))

    p_final = client.get(f"/products/{pid}").json()
    assert p_final["reviews_count"] == 5
    assert p_final["rating_average"] == 5.0


def test_migration_005_upgrade_downgrade_upgrade(db_session: Session) -> None:
    catalog_dir = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(catalog_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(catalog_dir / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)

    # Уверени сме, че db_session няма отворена транзакция по време на DDL
    db_session.commit()
    db_session.close()
    app.dependency_overrides.pop(get_db_session, None)

    command.downgrade(alembic_cfg, "004_catalog_product_image_url")
    with test_engine.connect() as conn:
        insp = inspect(conn)
        tables = set(insp.get_table_names())
        cols = {c["name"] for c in insp.get_columns("products")}
        assert "product_favorites" not in tables
        assert "product_reviews" not in tables
        assert "favorites_count" not in cols
        assert "reviews_count" not in cols
        assert "rating_sum" not in cols

    command.upgrade(alembic_cfg, "head")
    with test_engine.connect() as conn:
        insp = inspect(conn)
        tables = set(insp.get_table_names())
        cols = {c["name"] for c in insp.get_columns("products")}
        assert "product_favorites" in tables
        assert "product_reviews" in tables
        assert {"favorites_count", "reviews_count", "rating_sum"} <= cols
        rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        assert rev == "005_catalog_favorites_reviews"
