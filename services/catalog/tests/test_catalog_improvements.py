"""Тесты описания, поиска (pg_trgm), фильтрации, сортировки и архивирования товаров в Catalog."""

import datetime

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import Product
from tests.conftest import INTERNAL_HEADERS, make_auth_headers


def _create_product(
    client: TestClient,
    headers: dict[str, str],
    *,
    title: str,
    price_minor: int = 1000,
    stock: int = 5,
    active: bool = True,
    description: str | None = None,
) -> dict:
    payload: dict = {
        "title": title,
        "price_minor": price_minor,
        "currency": "EUR",
        "stock": stock,
        "active": active,
    }
    if description is not None:
        payload["description"] = description
    resp = client.post("/products", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_product_description_validation_and_updates(client: TestClient) -> None:
    headers = make_auth_headers(user_id=10, role="customer")

    # Без описания -> None
    p1 = _create_product(client, headers, title="No desc")
    assert p1["description"] is None
    assert p1["is_archived"] is False
    assert p1["archived_at"] is None
    assert p1["created_at"]

    # Только пробелы нормализуются в None
    p2 = _create_product(client, headers, title="Spaces desc", description="   \t  ")
    assert p2["description"] is None

    # Максимальная длина 2000 принимается
    max_desc = "a" * 2000
    p3 = _create_product(
        client, headers, title="Max desc", description=f"  {max_desc}  "
    )
    assert p3["description"] == max_desc

    # Превышение 2000 -> 422
    too_long = client.post(
        "/products",
        json={
            "title": "Too long",
            "description": "a" * 2001,
            "price_minor": 100,
            "currency": "EUR",
            "stock": 1,
        },
        headers=headers,
    )
    assert too_long.status_code == 422

    # Null byte -> 422
    null_byte = client.post(
        "/products",
        json={
            "title": "Null byte",
            "description": "abc\x00def",
            "price_minor": 100,
            "currency": "EUR",
            "stock": 1,
        },
        headers=headers,
    )
    assert null_byte.status_code == 422

    # PATCH обновляет описание, а null и пустая строка очищают
    patched = client.patch(
        f"/products/{p1['id']}",
        json={"description": "  Новое описание товара  "},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()["description"] == "Новое описание товара"

    cleared_null = client.patch(
        f"/products/{p1['id']}",
        json={"description": None},
        headers=headers,
    )
    assert cleared_null.status_code == 200
    assert cleared_null.json()["description"] is None

    client.patch(
        f"/products/{p1['id']}",
        json={"description": "Temp"},
        headers=headers,
    )
    cleared_empty = client.patch(
        f"/products/{p1['id']}",
        json={"description": "   "},
        headers=headers,
    )
    assert cleared_empty.status_code == 200
    assert cleared_empty.json()["description"] is None


def test_pg_trgm_extension_and_indexes_exist(db_session: Session) -> None:
    ext = db_session.execute(
        text("SELECT extname FROM pg_extension WHERE extname = 'pg_trgm'")
    ).scalar_one_or_none()
    assert ext == "pg_trgm"

    indexes = set(
        db_session.execute(
            text("SELECT indexname FROM pg_indexes WHERE tablename = 'products'")
        ).scalars()
    )
    assert "ix_products_title_trgm" in indexes
    assert "ix_products_description_trgm" in indexes
    assert "ix_products_archived_at" in indexes
    assert "ix_products_price_minor" in indexes
    assert "ix_products_created_at" in indexes


def test_search_case_insensitive_and_wildcard_escaping(client: TestClient) -> None:
    headers = make_auth_headers(user_id=10, role="customer")

    p_title = _create_product(
        client, headers, title="Кофеварка Espresso Pro", description="Для дома"
    )
    p_desc = _create_product(
        client, headers, title="Обычный товар", description="Мощный блендер SteelX"
    )
    p_percent = _create_product(
        client, headers, title="Скидка 50% сегодня", description="Акция"
    )
    p_plain_50 = _create_product(
        client, headers, title="Скидка 500 сегодня", description="Без процента"
    )
    p_under = _create_product(
        client, headers, title="item_v2", description="With underscore"
    )
    p_no_under = _create_product(
        client, headers, title="itemXv2", description="Without underscore"
    )
    p_slash = _create_product(
        client, headers, title=r"path\to\file", description="With backslash"
    )

    # Поиск без учёта регистра по названию (кириллица + латиница)
    r1 = client.get("/products", params={"q": "эспрессо"}).json()["items"]
    assert r1 == []
    r2 = client.get("/products", params={"q": "ESPRESSO"}).json()["items"]
    assert [x["id"] for x in r2] == [p_title["id"]]

    r_cyr = client.get("/products", params={"q": "КОФЕВАРКА"}).json()["items"]
    assert [x["id"] for x in r_cyr] == [p_title["id"]]

    # Поиск без учёта регистра по описанию
    r_desc = client.get("/products", params={"q": "блендер steelx"}).json()["items"]
    assert [x["id"] for x in r_desc] == [p_desc["id"]]

    # Экранирование '%'
    r_pct = client.get("/products", params={"q": "50%"}).json()["items"]
    assert [x["id"] for x in r_pct] == [p_percent["id"]]
    assert p_plain_50["id"] not in [x["id"] for x in r_pct]

    # Экранирование '_'
    r_und = client.get("/products", params={"q": "item_v2"}).json()["items"]
    assert [x["id"] for x in r_und] == [p_under["id"]]
    assert p_no_under["id"] not in [x["id"] for x in r_und]

    # Экранирование '\'
    r_bs = client.get("/products", params={"q": r"path\to"}).json()["items"]
    assert [x["id"] for x in r_bs] == [p_slash["id"]]

    # Пробельный q не фильтрует
    r_ws = client.get("/products", params={"q": "   "}).json()["items"]
    assert len(r_ws) == 7


def test_price_filters_sort_and_stable_pagination(
    client: TestClient,
    db_session: Session,
) -> None:
    headers = make_auth_headers(user_id=10, role="customer")

    p1 = _create_product(client, headers, title="A", price_minor=1000)
    p2 = _create_product(client, headers, title="B", price_minor=1000)
    p3 = _create_product(client, headers, title="C", price_minor=2000)
    p4 = _create_product(client, headers, title="D", price_minor=2000)
    p5 = _create_product(client, headers, title="E", price_minor=3000)
    p6 = _create_product(client, headers, title="F", price_minor=3000)

    # Присваиваем одинаковый created_at нескольким записям для проверки tie-breaker по id
    same_ts = datetime.datetime(2027, 1, 1, 12, 0, 0, tzinfo=datetime.UTC)
    older_ts = datetime.datetime(2026, 12, 31, 12, 0, 0, tzinfo=datetime.UTC)
    for pid, ts in [
        (p1["id"], older_ts),
        (p2["id"], older_ts),
        (p3["id"], same_ts),
        (p4["id"], same_ts),
        (p5["id"], same_ts),
        (p6["id"], same_ts),
    ]:
        row = db_session.get(Product, pid)
        assert row is not None
        row.created_at = ts
    db_session.commit()

    # price_min / price_max включительно
    r_range = client.get(
        "/products", params={"price_min": 1000, "price_max": 2000}
    ).json()["items"]
    assert [x["id"] for x in r_range] == [p1["id"], p2["id"], p3["id"], p4["id"]]

    r_min = client.get("/products", params={"price_min": 3000}).json()["items"]
    assert [x["id"] for x in r_min] == [p5["id"], p6["id"]]

    r_max = client.get("/products", params={"price_max": 1000}).json()["items"]
    assert [x["id"] for x in r_max] == [p1["id"], p2["id"]]

    # price_min > price_max -> 422
    bad_range = client.get("/products", params={"price_min": 5000, "price_max": 1000})
    assert bad_range.status_code == 422

    # Недопустимый sort -> 422
    bad_sort = client.get("/products", params={"sort": "drop_table"})
    assert bad_sort.status_code == 422

    # price_asc + стабильная пагинация
    pages_asc = []
    for offset in (0, 2, 4):
        page = client.get(
            "/products", params={"sort": "price_asc", "limit": 2, "offset": offset}
        ).json()["items"]
        pages_asc.extend(x["id"] for x in page)
    assert pages_asc == [p1["id"], p2["id"], p3["id"], p4["id"], p5["id"], p6["id"]]

    # price_desc + стабильная пагинация (равные цены -> id по возрастанию)
    pages_desc = []
    for offset in (0, 2, 4):
        page = client.get(
            "/products", params={"sort": "price_desc", "limit": 2, "offset": offset}
        ).json()["items"]
        pages_desc.extend(x["id"] for x in page)
    assert pages_desc == [p5["id"], p6["id"], p3["id"], p4["id"], p1["id"], p2["id"]]

    # newest + стабильная пагинация (равный created_at -> id по убыванию)
    pages_newest = []
    for offset in (0, 2, 4):
        page = client.get(
            "/products", params={"sort": "newest", "limit": 2, "offset": offset}
        ).json()["items"]
        pages_newest.extend(x["id"] for x in page)
    assert pages_newest == [p6["id"], p5["id"], p4["id"], p3["id"], p2["id"], p1["id"]]


def test_archive_product_lifecycle_and_reservations(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = make_auth_headers(user_id=10, role="customer")
    other = make_auth_headers(user_id=20, role="customer")

    p_active = _create_product(
        client, owner, title="Active Camera", stock=5, description="Keep visible"
    )
    p_arch = _create_product(
        client, owner, title="Vintage Lens", stock=5, description="To archive"
    )
    pid = p_arch["id"]

    # Старый резерв создаётся ДО архивирования
    res_old = client.post(
        "/internal/stock/reserve",
        json={"order_id": 9001, "items": [{"product_id": pid, "quantity": 2}]},
        headers=INTERNAL_HEADERS,
    )
    assert res_old.status_code == 200

    # Чужой пользователь и неавторизованный не могут архивировать
    assert client.delete(f"/products/{pid}").status_code == 401
    assert client.delete(f"/products/{pid}", headers=other).status_code == 404
    assert client.delete("/products/999999", headers=owner).status_code == 404

    # Владелец архивирует
    del1 = client.delete(f"/products/{pid}", headers=owner)
    assert del1.status_code == 204

    row1 = db_session.get(Product, pid)
    assert row1 is not None
    assert row1.archived_at is not None
    assert row1.active is False
    first_archived_at = row1.archived_at

    # Повторный DELETE идемпотентен и не перезаписывает archived_at
    del2 = client.delete(f"/products/{pid}", headers=owner)
    assert del2.status_code == 204
    db_session.expire_all()
    row2 = db_session.get(Product, pid)
    assert row2 is not None
    assert row2.archived_at == first_archived_at

    # Товар исчез из публичного каталога и поиска
    assert client.get(f"/products/{pid}").status_code == 404
    listed = client.get("/products", params={"q": "Vintage"}).json()["items"]
    assert listed == []

    # PATCH архивного товара -> 409 PRODUCT_ARCHIVED
    patch_arch = client.patch(
        f"/products/{pid}", json={"price_minor": 999}, headers=owner
    )
    assert patch_arch.status_code == 409
    assert patch_arch.json()["detail"]["code"] == "PRODUCT_ARCHIVED"

    # Фильтр продавца /users/me/products?archived=...
    mine_default = client.get("/users/me/products", headers=owner).json()["items"]
    assert [x["id"] for x in mine_default] == [p_active["id"]]

    mine_false = client.get(
        "/users/me/products", params={"archived": "false"}, headers=owner
    ).json()["items"]
    assert [x["id"] for x in mine_false] == [p_active["id"]]

    mine_true = client.get(
        "/users/me/products", params={"archived": "true"}, headers=owner
    ).json()["items"]
    assert [x["id"] for x in mine_true] == [pid]
    assert mine_true[0]["is_archived"] is True

    mine_all = client.get(
        "/users/me/products", params={"archived": "all"}, headers=owner
    ).json()["items"]
    assert [x["id"] for x in mine_all] == [p_active["id"], pid]

    assert (
        client.get(
            "/users/me/products", params={"archived": "invalid"}, headers=owner
        ).status_code
        == 422
    )

    # Внутренний API возвращает архивный товар с is_archived=True
    internal_one = client.get(f"/internal/products/{pid}", headers=INTERNAL_HEADERS)
    assert internal_one.status_code == 200
    assert internal_one.json()["is_archived"] is True
    assert internal_one.json()["active"] is False

    internal_batch = client.post(
        "/internal/products/batch",
        json={"product_ids": [pid]},
        headers=INTERNAL_HEADERS,
    )
    assert internal_batch.status_code == 200
    assert internal_batch.json()[0]["is_archived"] is True

    # Новый резерв для архивного товара запрещён (409 PRODUCT_UNAVAILABLE)
    res_new = client.post(
        "/internal/stock/reserve",
        json={"order_id": 9002, "items": [{"product_id": pid, "quantity": 1}]},
        headers=INTERNAL_HEADERS,
    )
    assert res_new.status_code == 409
    assert res_new.json()["detail"]["code"] == "PRODUCT_UNAVAILABLE"

    # Повтор старого резерва (идемпотентность) по-прежнему успешен
    res_old_replay = client.post(
        "/internal/stock/reserve",
        json={"order_id": 9001, "items": [{"product_id": pid, "quantity": 2}]},
        headers=INTERNAL_HEADERS,
    )
    assert res_old_replay.status_code == 200

    # Освобождение старого резерва восстанавливает остаток архивного товара (3 -> 5)
    rel = client.post(
        "/internal/stock/release",
        json={"order_id": 9001},
        headers=INTERNAL_HEADERS,
    )
    assert rel.status_code == 200
    internal_after = client.get(
        f"/internal/products/{pid}", headers=INTERNAL_HEADERS
    ).json()
    assert internal_after["stock"] == 5
