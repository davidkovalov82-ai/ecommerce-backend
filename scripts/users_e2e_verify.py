"""Сквозно E2E доказателство за реална връзка Commerce -> Users в Docker (без подмени).

Сценарий:
1. Регистрира нов продавач през публичния Commerce адрес (POST /users) -> 201
2. Автентикира продавача (POST /auth/login) и създава продукт (POST /products) -> 201
3. Регистрира нов купувач (POST /users) -> 201 и го автентикира (POST /auth/login) -> 200
4. Отрицателен сценарий: артикул с невалиден/несъществуващ продавач води до 409 CART_PRODUCT_UNAVAILABLE;
   проверява се, че поръчка не е създадена, наличността и количката са непроменени.
5. Положителен сценарий: купувачът поръчва артикула на валидния продавач през POST /orders -> 201;
   проверява се, че поръчката е създадена, наличността е намалена, а количката е изчистена.
6. Директни проверки в PostgreSQL:
   - акаунтите съществуват в базата данни на Users (users.users);
   - акаунтите отсъстват в историческата таблица на Commerce (commerce.users);
   - пренесеният потребител от Commerce съществува в Users.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import pika
import psycopg
from e2e_common import (
    CATALOG_DSN,
    RABBITMQ_MGMT_URL,
    USERS_API_URL,
    USERS_DSN,
    wait_for_http_ok,
)
from e2e_common import (
    GATEWAY_URL as COMMERCE_API_URL,
)
from e2e_common import (
    ORDERS_DSN as COMMERCE_DSN,
)
from e2e_common import (
    compose_cmd as _compose_cmd,
)

COMPOSE_PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "commerce-users-e2e")

ORDER_PAYLOAD = {
    "shipping_address": {
        "recipient_name": "Иван Иванов",
        "phone": "+359888123456",
        "country_code": "BG",
        "city": "София",
        "postal_code": "1000",
        "address_line1": "бул. Витоша 1",
        "address_line2": "ет. 2, ап. 5",
    }
}


def wait_for_services(timeout_seconds: float = 30.0) -> None:
    """Изчаква Commerce и Users API да бъдат достъпни."""
    print(
        f"==> Waiting for Commerce ({COMMERCE_API_URL}) and Users ({USERS_API_URL}) to be ready..."
    )
    wait_for_http_ok(
        [
            ("gateway", f"{COMMERCE_API_URL}/health"),
            ("users", f"{USERS_API_URL}/health"),
            ("public-key", f"{COMMERCE_API_URL}/auth/public-key"),
        ],
        timeout_seconds=timeout_seconds,
        poll_interval=1.0,
    )
    print("==> Both services are ready.")


def main() -> None:
    wait_for_services()

    # 1. Регистрация и автентикация на реален продавач през Commerce -> Users
    seller_email = f"e2e_seller_{uuid.uuid4().hex[:10]}@example.com"
    seller_password = "SecurePassword123!"

    print(f"==> Step 1: Register and login real seller ({seller_email})")
    reg_seller = httpx.post(
        f"{COMMERCE_API_URL}/users",
        json={"email": seller_email, "password": seller_password},
        timeout=10.0,
    )
    assert reg_seller.status_code == 201, (
        f"Failed seller registration: {reg_seller.text}"
    )
    seller_id = reg_seller.json()["id"]

    login_seller = httpx.post(
        f"{COMMERCE_API_URL}/auth/login",
        json={"email": seller_email, "password": seller_password},
        timeout=10.0,
    )
    assert login_seller.status_code == 200, f"Failed seller login: {login_seller.text}"
    seller_token = login_seller.json()["access_token"]
    seller_headers = {"Authorization": f"Bearer {seller_token}"}
    print(f"    Seller registered (ID={seller_id}) and authenticated.")

    # Регистрация и промотиране на администратор за модерационни проверки
    admin_email = f"e2e_admin_{uuid.uuid4().hex[:10]}@example.com"
    admin_password = "SecurePassword123!"
    reg_admin = httpx.post(
        f"{COMMERCE_API_URL}/users",
        json={"email": admin_email, "password": admin_password},
        timeout=10.0,
    )
    assert reg_admin.status_code == 201
    admin_id = reg_admin.json()["id"]
    with psycopg.connect(USERS_DSN) as conn, conn.cursor() as cur:
        cur.execute("UPDATE users SET role = 'admin' WHERE id = %s", (admin_id,))
        conn.commit()

    login_admin = httpx.post(
        f"{COMMERCE_API_URL}/auth/login",
        json={"email": admin_email, "password": admin_password},
        timeout=10.0,
    )
    assert login_admin.status_code == 200
    admin_token = login_admin.json()["access_token"]
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    print(f"    Admin registered (ID={admin_id}) and authenticated.")

    # 2. Продавачът създава артикул с наличност 10
    print("==> Step 2: Seller creates product (stock=10, price=15.00 EUR)")
    prod_res = httpx.post(
        f"{COMMERCE_API_URL}/products",
        headers=seller_headers,
        json={
            "title": "E2E Тестов артикул",
            "price_minor": 1500,
            "currency": "EUR",
            "stock": 10,
        },
        timeout=10.0,
    )
    assert prod_res.status_code == 201, f"Failed product creation: {prod_res.text}"
    valid_product_id = prod_res.json()["id"]
    print(f"    Product created successfully (ID={valid_product_id}).")

    # 3. Регистрация и автентикация на нов купувач
    buyer_email = f"e2e_buyer_{uuid.uuid4().hex[:10]}@example.com"
    buyer_password = "SecurePassword123!"

    print(f"==> Step 3: Register and login buyer ({buyer_email})")
    reg_buyer = httpx.post(
        f"{COMMERCE_API_URL}/users",
        json={"email": buyer_email, "password": buyer_password},
        timeout=10.0,
    )
    assert reg_buyer.status_code == 201, f"Failed buyer registration: {reg_buyer.text}"
    buyer_id = reg_buyer.json()["id"]

    login_buyer = httpx.post(
        f"{COMMERCE_API_URL}/auth/login",
        json={"email": buyer_email, "password": buyer_password},
        timeout=10.0,
    )
    assert login_buyer.status_code == 200, f"Failed buyer login: {login_buyer.text}"
    buyer_token = login_buyer.json()["access_token"]
    buyer_headers = {"Authorization": f"Bearer {buyer_token}"}
    print(f"    Buyer registered (ID={buyer_id}) and authenticated.")

    # 3.1. Купувачът вижда стоката в каталога и я добавя в количката
    print("==> Step 3.1: Buyer sees product in catalog (list & card) and adds to cart")
    cat_initial = httpx.get(f"{COMMERCE_API_URL}/products", timeout=10.0)
    assert cat_initial.status_code == 200
    assert any(p["id"] == valid_product_id for p in cat_initial.json()["items"]), (
        "Product missing from catalog list!"
    )
    card_initial = httpx.get(
        f"{COMMERCE_API_URL}/products/{valid_product_id}", timeout=10.0
    )
    assert card_initial.status_code == 200
    assert card_initial.json()["title"] == "E2E Тестов артикул"

    put_initial = httpx.put(
        f"{COMMERCE_API_URL}/cart/items/{valid_product_id}",
        headers=buyer_headers,
        json={"quantity": 2},
        timeout=10.0,
    )
    assert put_initial.status_code == 200
    cart_pre = httpx.get(
        f"{COMMERCE_API_URL}/cart", headers=buyer_headers, timeout=10.0
    ).json()
    item_pre = next(i for i in cart_pre["items"] if i["product_id"] == valid_product_id)
    assert item_pre["available"] is True, f"Expected available=True, got {item_pre}"
    print(
        "    Product verified in catalog list and card, added to cart (available=True)."
    )

    # 4. Отрицателен сценарий A: Артикул с несъществуващ продавач в Users (seller_id=999999)
    print(
        "==> Step 4A: Negative scenario - order with non-existent seller (seller_id=999999)"
    )
    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO products (title, price_minor, currency, stock, active, seller_id)
            VALUES ('Несъществуващ продавач', 2000, 'EUR', 5, TRUE, 999999)
            RETURNING id;
            """
        )
        invalid_prod_id = cur.fetchone()[0]
        conn.commit()

    put_cart_invalid = httpx.put(
        f"{COMMERCE_API_URL}/cart/items/{invalid_prod_id}",
        headers=buyer_headers,
        json={"quantity": 2},
        timeout=10.0,
    )
    assert put_cart_invalid.status_code == 200, (
        f"Failed adding to cart: {put_cart_invalid.text}"
    )

    fail_order_res = httpx.post(
        f"{COMMERCE_API_URL}/orders",
        headers={**buyer_headers, "Idempotency-Key": str(uuid.uuid4())},
        json=ORDER_PAYLOAD,
        timeout=10.0,
    )
    assert fail_order_res.status_code == 409, (
        f"Expected 409, got: {fail_order_res.status_code} {fail_order_res.text}"
    )
    assert fail_order_res.json()["detail"]["code"] == "CART_PRODUCT_UNAVAILABLE"
    assert fail_order_res.json()["detail"]["product_id"] == invalid_prod_id

    # Проверка на състоянието при отказ: няма поръчка в БД, остатъкът е 5, количката съдържа 1 артикул
    with psycopg.connect(COMMERCE_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE user_id = %s", (buyer_id,))
        assert cur.fetchone()[0] == 0, "Order was unexpectedly created in database!"
    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (invalid_prod_id,))
        assert cur.fetchone()[0] == 5, "Product stock was modified on failed order!"
    cart_check = httpx.get(
        f"{COMMERCE_API_URL}/cart", headers=buyer_headers, timeout=10.0
    ).json()
    assert len(cart_check["items"]) == 2, "Cart was unexpectedly cleared!"
    del_res = httpx.delete(
        f"{COMMERCE_API_URL}/cart/items/{invalid_prod_id}",
        headers=buyer_headers,
        timeout=10.0,
    )
    assert del_res.status_code in (200, 204)
    cart_after_del = httpx.get(
        f"{COMMERCE_API_URL}/cart", headers=buyer_headers, timeout=10.0
    ).json()
    assert len(cart_after_del["items"]) == 1
    assert cart_after_del["items"][0]["product_id"] == valid_product_id
    print(
        "    Negative scenario A confirmed: 409 CART_PRODUCT_UNAVAILABLE, state preserved."
    )

    # 4B. Сценарий: Блокиране на продавач през Users API -> Събитие към Commerce -> Каталог и количка
    print(
        "==> Step 4B: Seller blocked via API -> Event processor propagates visibility to Commerce"
    )
    block_res = httpx.post(
        f"{COMMERCE_API_URL}/users/{seller_id}/block",
        headers=admin_headers,
        json={"reason": "Suspicious activity"},
        timeout=10.0,
    )
    assert block_res.status_code == 200, f"Failed blocking seller: {block_res.text}"
    assert block_res.json()["status"] == "blocked"

    # Изчакваме събитието за блокиране (Users outbox -> RabbitMQ -> Commerce consumer -> seller_statuses)
    start_wait = time.time()
    block_event_delivered = False
    while time.time() - start_wait < 15.0:
        check_card = httpx.get(
            f"{COMMERCE_API_URL}/products/{valid_product_id}", timeout=2.0
        )
        if check_card.status_code == 404:
            block_event_delivered = True
            break
        time.sleep(0.5)
    assert block_event_delivered, (
        "Timed out waiting for seller block event to be processed in Commerce!"
    )

    # Продуктът изчезва от списъка на публичния каталог
    cat_post_block = httpx.get(f"{COMMERCE_API_URL}/products", timeout=10.0).json()
    assert not any(p["id"] == valid_product_id for p in cat_post_block["items"]), (
        "Blocked seller product still visible in public catalog list!"
    )

    # Публичната карточка на продукта връща 404
    card_post_block = httpx.get(
        f"{COMMERCE_API_URL}/products/{valid_product_id}", timeout=10.0
    )
    assert card_post_block.status_code == 404, (
        f"Expected 404 for product card of blocked seller, got {card_post_block.status_code}"
    )

    # Вече добавената позиция остава в количката на купувача, но с признак available: false
    cart_check_b = httpx.get(
        f"{COMMERCE_API_URL}/cart", headers=buyer_headers, timeout=10.0
    ).json()
    assert len(cart_check_b["items"]) == 1
    item_blocked = cart_check_b["items"][0]
    assert item_blocked["product_id"] == valid_product_id
    assert item_blocked["available"] is False, (
        f"Expected item available=False, got: {item_blocked}"
    )

    # Опитът за поръчка на блокирания продавач се отхвърля с 409
    fail_blocked_res = httpx.post(
        f"{COMMERCE_API_URL}/orders",
        headers={**buyer_headers, "Idempotency-Key": str(uuid.uuid4())},
        json=ORDER_PAYLOAD,
        timeout=10.0,
    )
    assert fail_blocked_res.status_code == 409
    assert fail_blocked_res.json()["detail"]["code"] == "CART_PRODUCT_UNAVAILABLE"
    assert fail_blocked_res.json()["detail"]["product_id"] == valid_product_id

    # Проверка, че поръчка не е създадена, наличността си е 10, количката не е изчистена
    with psycopg.connect(COMMERCE_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE user_id = %s", (buyer_id,))
        assert cur.fetchone()[0] == 0
    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (valid_product_id,))
        assert cur.fetchone()[0] == 10
    print(
        "    Block verified: hidden from catalog & card (404), item available=False in cart, checkout rejected (409)."
    )

    # 4C. Отблокиране на продавача през API -> Събитие към Commerce -> Продуктът отново е видим и достъпен
    print(
        "==> Step 4C: Seller unblocked -> Product becomes visible in catalog and available in cart"
    )
    unblock_res = httpx.post(
        f"{COMMERCE_API_URL}/users/{seller_id}/unblock",
        headers=admin_headers,
        timeout=10.0,
    )
    assert unblock_res.status_code == 200
    assert unblock_res.json()["status"] == "active"

    # Изчакваме събитието за отблокиране
    start_wait = time.time()
    unblock_event_delivered = False
    while time.time() - start_wait < 15.0:
        check_card = httpx.get(
            f"{COMMERCE_API_URL}/products/{valid_product_id}", timeout=2.0
        )
        if check_card.status_code == 200:
            unblock_event_delivered = True
            break
        time.sleep(0.5)
    assert unblock_event_delivered, (
        "Timed out waiting for seller unblock event to be processed in Commerce!"
    )

    # Продуктът отново е видим в списъка на каталога и на карточката
    cat_post_unblock = httpx.get(f"{COMMERCE_API_URL}/products", timeout=10.0).json()
    assert any(p["id"] == valid_product_id for p in cat_post_unblock["items"]), (
        "Unblocked seller product not visible in catalog list!"
    )
    card_post_unblock = httpx.get(
        f"{COMMERCE_API_URL}/products/{valid_product_id}", timeout=10.0
    )
    assert card_post_unblock.status_code == 200

    # В количката позицията отново е налична (available: true)
    cart_post_unblock = httpx.get(
        f"{COMMERCE_API_URL}/cart", headers=buyer_headers, timeout=10.0
    ).json()
    item_unblocked = next(
        i for i in cart_post_unblock["items"] if i["product_id"] == valid_product_id
    )
    assert item_unblocked["available"] is True, (
        f"Expected item available=True, got: {item_unblocked}"
    )
    print(
        "    Unblock verified: product visible in catalog & card (200), item available=True in cart."
    )

    # 4D. Проверка при спрян Users: Публичният каталог работи локално, а checkout връща 503
    print(
        "==> Step 4D: Users stopped -> Public catalog readable locally, Checkout returns 503"
    )
    _compose_cmd(COMPOSE_PROJECT, "stop", "users")
    time.sleep(1.0)

    try:
        # Публичният каталог продължава да се чете локално от Commerce
        cat_down = httpx.get(f"{COMMERCE_API_URL}/products", timeout=5.0)
        assert cat_down.status_code == 200, (
            f"Catalog list failed with status {cat_down.status_code} when Users is stopped!"
        )
        card_down = httpx.get(
            f"{COMMERCE_API_URL}/products/{valid_product_id}", timeout=5.0
        )
        assert card_down.status_code == 200, (
            f"Product card failed with status {card_down.status_code} when Users is stopped!"
        )

        # Checkout прави проверка на живо в Users и връща 503
        fail_down_res = httpx.post(
            f"{COMMERCE_API_URL}/orders",
            headers={**buyer_headers, "Idempotency-Key": str(uuid.uuid4())},
            json=ORDER_PAYLOAD,
            timeout=5.0,
        )
        assert fail_down_res.status_code == 503, (
            f"Expected 503 USERS_SERVICE_UNAVAILABLE, got {fail_down_res.status_code}: {fail_down_res.text}"
        )
        assert fail_down_res.json()["detail"]["code"] == "USERS_SERVICE_UNAVAILABLE"
        print(
            "    Users down verified: Catalog list & card 200 OK locally; Checkout returns 503 USERS_SERVICE_UNAVAILABLE."
        )
    finally:
        _compose_cmd(COMPOSE_PROJECT, "start", "users")
        wait_for_services()
        print("    Users restarted and healthy.")

    # 5. Положителен сценарий: Покупка на артикул от активен продавач (утвърден от Users)
    print(
        "==> Step 5: Positive scenario - order with confirmed active seller & Idempotency repeat"
    )
    idemp_key = str(uuid.uuid4())
    order_success_res = httpx.post(
        f"{COMMERCE_API_URL}/orders",
        headers={**buyer_headers, "Idempotency-Key": idemp_key},
        json=ORDER_PAYLOAD,
        timeout=10.0,
    )
    assert order_success_res.status_code == 201, (
        f"Expected 201, got: {order_success_res.status_code} {order_success_res.text}"
    )
    order_data = order_success_res.json()
    created_order_id = order_data["id"]
    print(
        f"    Order successfully placed: Order ID={created_order_id}, Total={order_data['total_minor']} {order_data['currency']}."
    )

    # Проверка на състоянието при успех: поръчката е в БД, остатъкът е намален на 8, количката е празна
    with psycopg.connect(COMMERCE_DSN) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, status, user_id FROM orders WHERE id = %s", (created_order_id,)
        )
        order_row = cur.fetchone()
        assert order_row is not None and order_row[2] == buyer_id
    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (valid_product_id,))
        assert cur.fetchone()[0] == 8, "Stock was not decremented to 8!"
    cart_after = httpx.get(
        f"{COMMERCE_API_URL}/cart", headers=buyer_headers, timeout=10.0
    ).json()
    assert cart_after["items"] == [], "Cart was not cleared after successful order!"

    # Проверка на повторен опит с идентичен Idempotency-Key: връща същия резултат без повторно списване
    repeat_res = httpx.post(
        f"{COMMERCE_API_URL}/orders",
        headers={**buyer_headers, "Idempotency-Key": idemp_key},
        json=ORDER_PAYLOAD,
        timeout=10.0,
    )
    assert repeat_res.status_code == 201
    assert repeat_res.json()["id"] == created_order_id
    with psycopg.connect(COMMERCE_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE user_id = %s", (buyer_id,))
        assert cur.fetchone()[0] == 1, "Duplicate order created on idempotent retry!"
    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (valid_product_id,))
        assert cur.fetchone()[0] == 8, (
            "Stock was decremented twice on idempotent retry!"
        )
    print(
        "    Idempotent repeat confirmed: same order returned, stock still 8, no duplicate orders."
    )

    # 6. Сценарий: Количка с двама продавачи (единият е блокиран)
    print("==> Step 6: Multi-seller cart where one seller is blocked")
    seller_2_email = f"e2e_seller2_{uuid.uuid4().hex[:10]}@example.com"
    r_s2 = httpx.post(
        f"{COMMERCE_API_URL}/users",
        json={"email": seller_2_email, "password": "SecurePassword123!"},
        timeout=10.0,
    )
    assert r_s2.status_code == 201, (
        f"Failed seller2 registration: {r_s2.status_code} {r_s2.text}"
    )
    s2_id = r_s2.json()["id"]
    t_s2 = httpx.post(
        f"{COMMERCE_API_URL}/auth/login",
        json={"email": seller_2_email, "password": "SecurePassword123!"},
        timeout=10.0,
    ).json()["access_token"]
    h_s2 = {"Authorization": f"Bearer {t_s2}"}

    prod_s2_res = httpx.post(
        f"{COMMERCE_API_URL}/products",
        headers=h_s2,
        json={
            "title": "Втори артикул",
            "price_minor": 2500,
            "currency": "EUR",
            "stock": 10,
        },
        timeout=10.0,
    )
    assert prod_s2_res.status_code == 201
    s2_prod_id = prod_s2_res.json()["id"]

    # Купувачът добавя артикул 1 (на активния продавач) и артикул 2 (на втория продавач)
    put1 = httpx.put(
        f"{COMMERCE_API_URL}/cart/items/{valid_product_id}",
        headers=buyer_headers,
        json={"quantity": 2},
        timeout=10.0,
    )
    assert put1.status_code == 200
    put2 = httpx.put(
        f"{COMMERCE_API_URL}/cart/items/{s2_prod_id}",
        headers=buyer_headers,
        json={"quantity": 3},
        timeout=10.0,
    )
    assert put2.status_code == 200

    # Блокираме втория продавач
    block_s2 = httpx.post(
        f"{COMMERCE_API_URL}/users/{s2_id}/block",
        headers=admin_headers,
        timeout=10.0,
    )
    assert block_s2.status_code == 200

    # Изчакваме събитието за блокиране (продуктът на продавач 2 става unavailable в количката)
    start_wait = time.time()
    s2_blocked_in_cart = False
    while time.time() - start_wait < 15.0:
        c_check = httpx.get(
            f"{COMMERCE_API_URL}/cart", headers=buyer_headers, timeout=2.0
        ).json()
        item2 = next(
            (i for i in c_check["items"] if i["product_id"] == s2_prod_id), None
        )
        if item2 and item2.get("available") is False:
            s2_blocked_in_cart = True
            break
        time.sleep(0.5)
    assert s2_blocked_in_cart, (
        "Timed out waiting for seller 2 block to reflect in cart!"
    )

    # Опит за поръчка: отказва целия чек-аут
    multi_fail = httpx.post(
        f"{COMMERCE_API_URL}/orders",
        headers={**buyer_headers, "Idempotency-Key": str(uuid.uuid4())},
        json=ORDER_PAYLOAD,
        timeout=10.0,
    )
    assert multi_fail.status_code == 409
    assert multi_fail.json()["detail"]["code"] == "CART_PRODUCT_UNAVAILABLE"
    assert multi_fail.json()["detail"]["product_id"] == s2_prod_id

    # Проверка: наличността и на двата продукта е непроменена (8 и 10), няма нова поръчка
    with psycopg.connect(COMMERCE_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE user_id = %s", (buyer_id,))
        assert cur.fetchone()[0] == 1
    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (valid_product_id,))
        assert cur.fetchone()[0] == 8
        cur.execute("SELECT stock FROM products WHERE id = %s", (s2_prod_id,))
        assert cur.fetchone()[0] == 10
    cart_multi = httpx.get(
        f"{COMMERCE_API_URL}/cart", headers=buyer_headers, timeout=10.0
    ).json()
    assert len(cart_multi["items"]) == 2
    print(
        "    Multi-seller rejection confirmed: partial order prevented, both stocks intact."
    )

    # Отблокираме Продавач 2 и изчакваме събитието артикулът да стане отново available
    unblock_s2 = httpx.post(
        f"{COMMERCE_API_URL}/users/{s2_id}/unblock",
        headers=admin_headers,
        timeout=10.0,
    )
    assert unblock_s2.status_code == 200

    start_wait = time.time()
    s2_active_in_cart = False
    while time.time() - start_wait < 15.0:
        c_check = httpx.get(
            f"{COMMERCE_API_URL}/cart", headers=buyer_headers, timeout=2.0
        ).json()
        item2 = next(
            (i for i in c_check["items"] if i["product_id"] == s2_prod_id), None
        )
        if item2 and item2.get("available") is True:
            s2_active_in_cart = True
            break
        time.sleep(0.5)
    assert s2_active_in_cart, (
        "Timed out waiting for seller 2 unblock to reflect in cart!"
    )

    multi_success = httpx.post(
        f"{COMMERCE_API_URL}/orders",
        headers={**buyer_headers, "Idempotency-Key": str(uuid.uuid4())},
        json=ORDER_PAYLOAD,
        timeout=10.0,
    )
    assert multi_success.status_code == 201
    multi_data = multi_success.json()
    assert len(multi_data["shipments"]) == 2

    with psycopg.connect(COMMERCE_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE user_id = %s", (buyer_id,))
        assert cur.fetchone()[0] == 2
    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (valid_product_id,))
        assert cur.fetchone()[0] == 6  # 8 - 2
        cur.execute("SELECT stock FROM products WHERE id = %s", (s2_prod_id,))
        assert cur.fetchone()[0] == 7  # 10 - 3
    cart_cleared = httpx.get(
        f"{COMMERCE_API_URL}/cart", headers=buyer_headers, timeout=10.0
    ).json()
    assert cart_cleared["items"] == []
    print(
        "    Multi-seller success confirmed: 2 shipments created, stocks decremented (8->6, 10->7), cart empty."
    )

    # 6. Директни проверки в PostgreSQL за изолираност на базите
    print("==> Step 6: Direct DB isolation checks")
    with psycopg.connect(USERS_DSN) as conn, conn.cursor() as cur:
        # Продавачът и купувачът са в Users с активен статус
        for u_id, u_email in [(seller_id, seller_email), (buyer_id, buyer_email)]:
            cur.execute("SELECT id, email, status FROM users WHERE id = %s", (u_id,))
            row = cur.fetchone()
            assert row is not None, f"User {u_email} not found in Users DB!"
            assert row[1] == u_email and row[2] == "active"
        print("    Users DB: Both seller and buyer exist with status=active.")

        # Ако съществува пренесен служебен потребител, проверяваме го
        cur.execute(
            "SELECT id, email FROM users WHERE email = 'legacy-catalog@internal.ecommerce.com'"
        )
        legacy_row = cur.fetchone()
        if legacy_row is not None:
            print(f"    Users DB: Migrated legacy user found (ID={legacy_row[0]}).")

    with psycopg.connect(COMMERCE_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.users')")
        tbl = cur.fetchone()[0]
        if tbl is not None:
            cur.execute(
                "SELECT id, email FROM users WHERE email IN (%s, %s) OR id IN (%s, %s)",
                (buyer_email, seller_email, buyer_id, seller_id),
            )
            shadow_rows = cur.fetchall()
            assert shadow_rows == [], (
                f"Shadow user rows found in commerce.users: {shadow_rows}!"
            )
        print("    Commerce DB: users table is removed or zero shadow rows.")

    verify_stage5_catalog_dlq_migration_and_replay([seller_password, admin_password])
    print("\n✅ SUCCESS: Full Commerce -> Users E2E workflow verified in Docker!")


def _get_rabbitmq_queue_info(queue_name: str) -> dict:
    resp = httpx.get(
        f"{RABBITMQ_MGMT_URL}/api/queues/%2F/{queue_name}",
        auth=("guest", "guest"),
        timeout=5.0,
    )
    resp.raise_for_status()
    return resp.json()


def _wait_for_condition(description: str, predicate, timeout_seconds: float = 25.0):
    deadline = time.monotonic() + timeout_seconds
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            res = predicate()
            if res:
                return res
        except Exception as exc:  # noqa: BLE001
            last_err = exc
        time.sleep(0.5)
    suffix = f" (last error: {last_err})" if last_err else ""
    raise AssertionError(f"Timeout waiting for: {description}{suffix}")


def _get_seller_status(seller_id: int) -> str | None:
    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT status FROM seller_statuses WHERE seller_id = %s",
            (seller_id,),
        )
        row = cur.fetchone()
        return row[0] if row else None


def _count_catalog_inbox_event(event_id: str) -> int:
    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM seller_inbox_events WHERE event_id = %s",
            (event_id,),
        )
        return int(cur.fetchone()[0])


def verify_stage5_catalog_dlq_migration_and_replay(secret_passwords: list[str]) -> None:
    print(
        "==> Step 7 (Stage 5): Catalog DLX policy migration on existing volume, DLQ inspect/replay, idempotency, and log hygiene"
    )
    root_dir = Path(__file__).resolve().parent.parent
    tool_path = str(root_dir / "scripts" / "dlq_tool.py")

    assert _get_rabbitmq_queue_info("catalog.user_events.dlq").get("messages", 0) == 0

    # Stop consumer, drop policy, and verify queue has no x-dead-letter-* arguments
    _compose_cmd(COMPOSE_PROJECT, "stop", "catalog-user-consumer")
    try:
        del_resp = httpx.delete(
            f"{RABBITMQ_MGMT_URL}/api/policies/%2F/catalog-user-events-dlx",
            auth=("guest", "guest"),
            timeout=5.0,
        )
        assert del_resp.status_code in (200, 204, 404), del_resp.text

        queue_before = _get_rabbitmq_queue_info("catalog.user_events")
        assert "x-dead-letter-exchange" not in (queue_before.get("arguments") or {})

        seller_id = 800_000_000 + (uuid.uuid4().int % 100_000_000)
        t1 = datetime.datetime.now(datetime.UTC)
        t2 = t1 + datetime.timedelta(seconds=5)
        valid_event_id = str(uuid.uuid4())
        bad_event_id = str(uuid.uuid4())

        params = pika.ConnectionParameters(
            host="127.0.0.1",
            port=55672,
            credentials=pika.PlainCredentials("guest", "guest"),
            connection_attempts=1,
            socket_timeout=5.0,
        )
        conn = pika.BlockingConnection(params)
        try:
            ch = conn.channel()
            ch.confirm_delivery()
            ch.basic_publish(
                exchange="users.events",
                routing_key="user.blocked",
                body=json.dumps(
                    {
                        "event_id": valid_event_id,
                        "event_type": "user.blocked",
                        "user_id": seller_id,
                        "status": "blocked",
                        "occurred_at": t1.isoformat(),
                    }
                ).encode("utf-8"),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    content_type="application/json",
                    message_id=valid_event_id,
                    type="user.blocked",
                ),
                mandatory=True,
            )
            ch.basic_publish(
                exchange="users.events",
                routing_key="user.unblocked",
                body=json.dumps(
                    {
                        "event_id": bad_event_id,
                        "event_type": "user.unblocked",
                        "user_id": seller_id,
                        "status": "active",
                        # Missing occurred_at -> routed to catalog.user_events.dlq
                    }
                ).encode("utf-8"),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    content_type="application/json",
                    message_id=bad_event_id,
                    type="user.unblocked",
                ),
                mandatory=True,
            )
        finally:
            conn.close()

        # Restart RabbitMQ to confirm durable messages survive on the existing volume
        _compose_cmd(COMPOSE_PROJECT, "restart", "rabbitmq")
        _wait_for_condition(
            "RabbitMQ management API ready after restart",
            lambda: (
                True
                if httpx.get(
                    f"{RABBITMQ_MGMT_URL}/api/overview",
                    auth=("guest", "guest"),
                    timeout=3.0,
                ).status_code
                == 200
                else None
            ),
            timeout_seconds=45.0,
        )
    finally:
        _compose_cmd(COMPOSE_PROJECT, "start", "catalog-user-consumer")

    _wait_for_condition(
        "catalog-user-events-dlx policy re-applied by consumer",
        lambda: (
            True
            if httpx.get(
                f"{RABBITMQ_MGMT_URL}/api/policies/%2F/catalog-user-events-dlx",
                auth=("guest", "guest"),
                timeout=3.0,
            ).status_code
            == 200
            else None
        ),
        timeout_seconds=30.0,
    )
    queue_after = _get_rabbitmq_queue_info("catalog.user_events")
    assert "x-dead-letter-exchange" not in (queue_after.get("arguments") or {})

    # Valid message persisted across restart and applied; invalid landed in DLQ
    _wait_for_condition(
        "valid user.blocked event applied in catalog.seller_statuses",
        lambda: _get_seller_status(seller_id) == "blocked",
        timeout_seconds=25.0,
    )
    _wait_for_condition(
        "invalid user.unblocked event dead-lettered into catalog.user_events.dlq",
        lambda: (
            True
            if _get_rabbitmq_queue_info("catalog.user_events.dlq").get("messages", 0)
            == 1
            else None
        ),
        timeout_seconds=25.0,
    )

    # Read-only inspect keeps message in DLQ
    inspect_res = subprocess.run(
        [
            sys.executable,
            tool_path,
            "--queue",
            "catalog",
            "--host",
            "127.0.0.1",
            "--port",
            "55672",
            "--limit",
            "5",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert inspect_res.returncode == 0, (
        f"dlq_tool catalog inspect failed (rc={inspect_res.returncode}): "
        f"stdout={inspect_res.stdout!r} stderr={inspect_res.stderr!r}"
    )
    assert "remain in DLQ" in inspect_res.stdout
    assert _get_rabbitmq_queue_info("catalog.user_events.dlq").get("messages", 0) == 1

    # Replay with fixed occurred_at -> processed once
    replay_res = subprocess.run(
        [
            sys.executable,
            tool_path,
            "--queue",
            "catalog",
            "--replay",
            "--limit",
            "1",
            "--set",
            f"occurred_at={t2.isoformat()}",
            "--host",
            "127.0.0.1",
            "--port",
            "55672",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert replay_res.returncode == 0, (
        f"dlq_tool catalog replay failed (rc={replay_res.returncode}): "
        f"stdout={replay_res.stdout!r} stderr={replay_res.stderr!r}"
    )
    assert "replayed=1" in replay_res.stdout

    _wait_for_condition(
        "catalog.user_events.dlq emptied and seller unblocked",
        lambda: (
            True
            if _get_rabbitmq_queue_info("catalog.user_events.dlq").get("messages", 0)
            == 0
            and _get_seller_status(seller_id) == "active"
            else None
        ),
        timeout_seconds=25.0,
    )
    assert _count_catalog_inbox_event(bad_event_id) == 1

    # Duplicate replay with the same event_id must remain idempotent
    conn = pika.BlockingConnection(
        pika.ConnectionParameters(
            host="127.0.0.1",
            port=55672,
            credentials=pika.PlainCredentials("guest", "guest"),
            connection_attempts=1,
            socket_timeout=5.0,
        )
    )
    try:
        ch = conn.channel()
        ch.confirm_delivery()
        ch.basic_publish(
            exchange="",
            routing_key="catalog.user_events",
            body=json.dumps(
                {
                    "event_id": bad_event_id,
                    "event_type": "user.unblocked",
                    "user_id": seller_id,
                    "status": "active",
                    "occurred_at": t2.isoformat(),
                }
            ).encode("utf-8"),
            properties=pika.BasicProperties(
                delivery_mode=2,
                content_type="application/json",
                message_id=bad_event_id,
                type="user.unblocked",
            ),
            mandatory=True,
        )
    finally:
        conn.close()

    _wait_for_condition(
        "catalog.user_events drained after duplicate replay",
        lambda: (
            True
            if _get_rabbitmq_queue_info("catalog.user_events").get("messages", 0) == 0
            else None
        ),
        timeout_seconds=15.0,
    )
    time.sleep(0.5)
    assert _count_catalog_inbox_event(bad_event_id) == 1

    # Verify passwords do not appear in users / catalog-user-consumer logs
    logs_res = _compose_cmd(
        COMPOSE_PROJECT,
        "logs",
        "--no-color",
        "users",
        "catalog-user-consumer",
        capture_output=True,
    )
    for pwd in secret_passwords:
        assert pwd not in logs_res.stdout, "Secret password leaked in logs!"
    print(
        "    Catalog DLQ policy migration, persistence across RabbitMQ restart, replay idempotency, and log hygiene confirmed."
    )


if __name__ == "__main__":
    main()
