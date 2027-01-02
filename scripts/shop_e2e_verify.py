"""Объединённый E2E-набор `shop`: Catalog (K6.2) + Cart (K6.3) + Orders (K6.4).

Сохраняет все проверки из прежних catalog_e2e_verify.py, cart_e2e_verify.py и
orders_e2e_verify.py. Ошибки подключения к PostgreSQL НЕ проглатываются.
"""

from __future__ import annotations

import sys
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import psycopg
from e2e_common import (
    CART_API_URL,
    CART_DSN,
    CATALOG_API_URL,
    CATALOG_DSN,
    GATEWAY_URL,
    MAILPIT_API_URL,
    ORDERS_API_URL,
    ORDERS_DSN,
    PAYMENTS_API_URL,
    USERS_API_URL,
    USERS_DSN,
    register_and_login,
    sign_stripe_event,
    wait_for_http_ok,
)

SHIPPING_ADDRESS_PLOVDIV = {
    "recipient_name": "Георги Димитров",
    "phone": "+359888999888",
    "country_code": "BG",
    "city": "Пловдив",
    "postal_code": "4000",
    "address_line1": "ул. Главна 10",
    "address_line2": "",
}

SHIPPING_ADDRESS_VARNA = {
    "recipient_name": "Александър Иванов",
    "phone": "+359888123456",
    "country_code": "BG",
    "city": "Варна",
    "postal_code": "9000",
    "address_line1": "бул. Княз Борис I 45",
    "address_line2": "",
}

SHIPPING_ADDRESS_K64 = {
    "recipient_name": "Борислав Стоянов",
    "phone": "+359888999111",
    "country_code": "BG",
    "city": "Пловдив",
    "postal_code": "4000",
    "address_line1": "ул. Главна 12",
    "address_line2": "ет. 3, ап. 8",
}


def wait_for_shop_services() -> None:
    print("==> Waiting for all 6 microservices, Mailpit, and Gateway...")
    wait_for_http_ok(
        [
            ("gateway", f"{GATEWAY_URL}/health"),
            ("users", f"{USERS_API_URL}/health"),
            ("catalog", f"{CATALOG_API_URL}/health"),
            ("cart", f"{CART_API_URL}/health"),
            ("orders", f"{ORDERS_API_URL}/health"),
            ("payments", f"{PAYMENTS_API_URL}/health"),
            ("mailpit", f"{MAILPIT_API_URL}/api/v1/messages"),
        ],
        timeout_seconds=45.0,
        poll_interval=1.0,
    )
    print("==> All 6 services, Mailpit, and Gateway are online and healthy!")


def verify_catalog_concurrency(client: httpx.Client) -> None:
    """K6.2: конкурентная покупка последней единицы, идемпотентность и прямая проверка БД."""
    print("\n==> [SHOP-1] K6.2 Catalog last-unit concurrency & DB reservation check")
    seller_id, seller_token = register_and_login(
        f"seller_k62_{uuid.uuid4().hex[:8]}@example.com",
        password="StrongPassword12345!",
        client=client,
    )
    seller_headers = {"Authorization": f"Bearer {seller_token}"}

    prod_resp = client.post(
        f"{GATEWAY_URL}/products",
        json={
            "title": "Rare Limited Vinyl Edition",
            "price_minor": 4500,
            "currency": "EUR",
            "stock": 1,
            "active": True,
        },
        headers=seller_headers,
    )
    assert prod_resp.status_code == 201, f"Failed to publish product: {prod_resp.text}"
    prod_data = prod_resp.json()
    product_id = prod_data["id"]
    assert prod_data["stock"] == 1
    assert prod_data["seller_id"] == seller_id

    _b1_id, b1_token = register_and_login(
        f"buyer1_k62_{uuid.uuid4().hex[:8]}@example.com",
        password="StrongPassword12345!",
        client=client,
    )
    _b2_id, b2_token = register_and_login(
        f"buyer2_k62_{uuid.uuid4().hex[:8]}@example.com",
        password="StrongPassword12345!",
        client=client,
    )
    b1_headers = {"Authorization": f"Bearer {b1_token}"}
    b2_headers = {"Authorization": f"Bearer {b2_token}"}

    assert (
        client.put(
            f"{GATEWAY_URL}/cart/items/{product_id}",
            json={"quantity": 1},
            headers=b1_headers,
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"{GATEWAY_URL}/cart/items/{product_id}",
            json={"quantity": 1},
            headers=b2_headers,
        ).status_code
        == 200
    )

    b1_idem_key = str(uuid.uuid4())
    b2_idem_key = str(uuid.uuid4())

    def try_order(headers: dict[str, str], idem_key: str) -> httpx.Response:
        return client.post(
            f"{GATEWAY_URL}/orders",
            json={"shipping_address": SHIPPING_ADDRESS_PLOVDIV},
            headers={**headers, "Idempotency-Key": idem_key},
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        fut1 = executor.submit(try_order, b1_headers, b1_idem_key)
        fut2 = executor.submit(try_order, b2_headers, b2_idem_key)
        resp1 = fut1.result()
        resp2 = fut2.result()

    statuses = [resp1.status_code, resp2.status_code]
    assert 201 in statuses and 409 in statuses, f"Expected [201, 409], got {statuses}"

    successful_resp = resp1 if resp1.status_code == 201 else resp2
    failed_resp = resp2 if resp1.status_code == 201 else resp1
    successful_headers = b1_headers if resp1.status_code == 201 else b2_headers
    successful_idem_key = b1_idem_key if resp1.status_code == 201 else b2_idem_key

    order_id = successful_resp.json()["id"]
    failed_detail = failed_resp.json().get("detail", {})
    assert failed_detail.get("code") == "INSUFFICIENT_STOCK", (
        f"Expected INSUFFICIENT_STOCK, got {failed_detail}"
    )

    cat_prod = client.get(f"{GATEWAY_URL}/products/{product_id}")
    assert cat_prod.status_code == 200
    assert cat_prod.json()["stock"] == 0

    retry_resp = client.post(
        f"{GATEWAY_URL}/orders",
        json={"shipping_address": SHIPPING_ADDRESS_PLOVDIV},
        headers={**successful_headers, "Idempotency-Key": successful_idem_key},
    )
    assert retry_resp.status_code in (200, 201)
    assert retry_resp.json()["id"] == order_id
    assert client.get(f"{GATEWAY_URL}/products/{product_id}").json()["stock"] == 0

    # Ошибки подключения к БД не проглатываются — любая ошибка валит тест.
    with psycopg.connect(CATALOG_DSN) as cat_conn, cat_conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
        row = cur.fetchone()
        assert row and row[0] == 0, f"Catalog DB stock mismatch: {row}"

        cur.execute(
            "SELECT status, quantity FROM stock_reservations "
            "WHERE order_id = %s AND product_id = %s",
            (order_id, product_id),
        )
        res_row = cur.fetchone()
        assert res_row and res_row[0] == "reserved" and res_row[1] == 1, (
            f"Expected reserved record in stock_reservations, got {res_row}"
        )

    with psycopg.connect(ORDERS_DSN) as ord_conn, ord_conn.cursor() as cur:
        cur.execute(
            "SELECT product_title, unit_price_minor FROM order_items WHERE order_id = %s",
            (order_id,),
        )
        item_row = cur.fetchone()
        assert (
            item_row
            and item_row[0] == "Rare Limited Vinyl Edition"
            and item_row[1] == 4500
        ), f"Historical order item snapshot mismatch: {item_row}"

    print("    OK: K6.2 concurrency, idempotency, and strict DB checks passed.")


def verify_cart_lifecycle(client: httpx.Client) -> None:
    """K6.3: отказ поддельных X-User-Id, корзина без резерва, checkout, идемпотентность и БД."""
    print("\n==> [SHOP-2] K6.3 Cart lifecycle, auth regression & DB checks")
    fake_catalog = client.post(
        f"{CATALOG_API_URL}/products",
        json={
            "title": "Hacked",
            "price_minor": 100,
            "currency": "EUR",
            "stock": 1,
            "active": True,
        },
        headers={"X-User-Id": "1", "X-User-Role": "seller"},
    )
    assert fake_catalog.status_code == 401
    assert fake_catalog.json()["detail"]["code"] == "AUTHENTICATION_REQUIRED"

    fake_cart = client.get(f"{CART_API_URL}/cart", headers={"X-User-Id": "1"})
    assert fake_cart.status_code == 401
    assert fake_cart.json()["detail"]["code"] == "AUTHENTICATION_REQUIRED"

    _seller_id, seller_token = register_and_login(
        f"seller_cart_k63_{uuid.uuid4().hex[:8]}@example.com",
        password="StrongPassword12345!",
        client=client,
    )
    seller_headers = {"Authorization": f"Bearer {seller_token}"}

    cat_resp = client.post(
        f"{GATEWAY_URL}/categories",
        json={"name": f"Electronics_{uuid.uuid4().hex[:6]}"},
        headers=seller_headers,
    )
    category_id = cat_resp.json()["id"] if cat_resp.status_code == 201 else None

    prod1_resp = client.post(
        f"{GATEWAY_URL}/products",
        json={
            "title": "Wireless Mechanical Keyboard",
            "price_minor": 5000,
            "currency": "EUR",
            "stock": 5,
            "category_id": category_id,
            "active": True,
        },
        headers=seller_headers,
    )
    assert prod1_resp.status_code == 201, prod1_resp.text
    prod1_id = prod1_resp.json()["id"]

    prod2_resp = client.post(
        f"{GATEWAY_URL}/products",
        json={
            "title": "Braided USB-C Cable",
            "price_minor": 1500,
            "currency": "EUR",
            "stock": 10,
            "category_id": category_id,
            "active": True,
        },
        headers=seller_headers,
    )
    assert prod2_resp.status_code == 201, prod2_resp.text
    prod2_id = prod2_resp.json()["id"]

    buyer_id, buyer_token = register_and_login(
        f"buyer_cart_k63_{uuid.uuid4().hex[:8]}@example.com",
        password="StrongPassword12345!",
        client=client,
    )
    buyer_headers = {"Authorization": f"Bearer {buyer_token}"}

    add1 = client.put(
        f"{GATEWAY_URL}/cart/items/{prod1_id}",
        json={"quantity": 2},
        headers=buyer_headers,
    )
    assert add1.status_code == 200, add1.text
    cart_data = add1.json()
    assert len(cart_data["items"]) == 1
    assert cart_data["items"][0]["product_id"] == prod1_id
    assert cart_data["items"][0]["quantity"] == 2
    assert cart_data["items"][0]["unit_price_minor"] == 5000
    assert cart_data["items"][0]["subtotal_minor"] == 10000
    assert cart_data["total_minor"] == 10000

    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (prod1_id,))
        assert cur.fetchone()[0] == 5

    view = client.get(f"{GATEWAY_URL}/cart", headers=buyer_headers)
    assert view.status_code == 200
    view_data = view.json()
    assert len(view_data["items"]) == 1
    assert view_data["items"][0]["title"] == "Wireless Mechanical Keyboard"
    assert view_data["items"][0]["available"] is True

    add2 = client.put(
        f"{GATEWAY_URL}/cart/items/{prod2_id}",
        json={"quantity": 1},
        headers=buyer_headers,
    )
    assert add2.status_code == 200
    assert len(add2.json()["items"]) == 2
    assert add2.json()["total_minor"] == 11500

    order_key = str(uuid.uuid4())
    order_resp = client.post(
        f"{GATEWAY_URL}/orders",
        json={"shipping_address": SHIPPING_ADDRESS_VARNA},
        headers={**buyer_headers, "Idempotency-Key": order_key},
    )
    assert order_resp.status_code == 201, order_resp.text
    order_data = order_resp.json()
    order_id = order_data["id"]
    assert order_data["total_minor"] == 11500

    cart_after = client.get(f"{GATEWAY_URL}/cart", headers=buyer_headers).json()
    assert cart_after["items"] == []
    assert cart_after["total_minor"] == 0

    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (prod1_id,))
        assert cur.fetchone()[0] == 3
        cur.execute("SELECT stock FROM products WHERE id = %s", (prod2_id,))
        assert cur.fetchone()[0] == 9

    repeat_resp = client.post(
        f"{GATEWAY_URL}/orders",
        json={"shipping_address": SHIPPING_ADDRESS_VARNA},
        headers={**buyer_headers, "Idempotency-Key": order_key},
    )
    assert repeat_resp.status_code in (200, 201)
    assert repeat_resp.json()["id"] == order_id
    assert repeat_resp.json()["total_minor"] == 11500

    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE id = %s", (prod1_id,))
        assert cur.fetchone()[0] == 3
        cur.execute("SELECT stock FROM products WHERE id = %s", (prod2_id,))
        assert cur.fetchone()[0] == 9

    with psycopg.connect(CART_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM cart_items WHERE user_id = %s", (buyer_id,))
        assert cur.fetchone()[0] == 0

    with psycopg.connect(ORDERS_DSN) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM orders WHERE user_id = %s", (buyer_id,))
        assert cur.fetchone()[0] == 1
        cur.execute(
            "SELECT product_id, product_title, quantity, unit_price_minor "
            "FROM order_items WHERE order_id = %s",
            (order_id,),
        )
        rows = cur.fetchall()
        assert len(rows) == 2
        assert {r[0] for r in rows} == {prod1_id, prod2_id}
        for r in rows:
            if r[0] == prod1_id:
                assert r[1] == "Wireless Mechanical Keyboard"
                assert r[2] == 2
                assert r[3] == 5000
            elif r[0] == prod2_id:
                assert r[1] == "Braided USB-C Cable"
                assert r[2] == 1
                assert r[3] == 1500

    print("    OK: K6.3 cart lifecycle, fake-auth 401, and DB snapshots passed.")


def verify_full_order_checkout_and_isolation(client: httpx.Client) -> None:
    """K6.4: приоритет Gateway, версионированная очистка корзины, Stripe webhook, Mailpit, изоляция БД."""
    print(
        "\n==> [SHOP-3] K6.4 Full order flow, versioned cart clear, Stripe, Mailpit & DB isolation"
    )
    gw_health = client.get(f"{GATEWAY_URL}/health")
    assert gw_health.status_code == 200
    assert gw_health.json()["gateway"] == "nginx"

    _seller_id, seller_token = register_and_login(
        f"seller_k64_{uuid.uuid4().hex[:8]}@example.com",
        password="SecurePassword12345!",
        client=client,
    )
    buyer_id, buyer_token = register_and_login(
        f"buyer_k64_{uuid.uuid4().hex[:8]}@example.com",
        password="SecurePassword12345!",
        client=client,
    )
    seller_headers = {"Authorization": f"Bearer {seller_token}"}
    buyer_headers = {"Authorization": f"Bearer {buyer_token}"}

    prod1_resp = client.post(
        f"{GATEWAY_URL}/products",
        headers=seller_headers,
        json={
            "title": "Слушалки Sony WH-1000XM5",
            "price_minor": 25000,
            "currency": "EUR",
            "stock": 5,
            "active": True,
        },
    )
    assert prod1_resp.status_code == 201, prod1_resp.text
    prod1_id = prod1_resp.json()["id"]

    prod2_resp = client.post(
        f"{GATEWAY_URL}/products",
        headers=seller_headers,
        json={
            "title": "Калъф за слушалки",
            "price_minor": 1500,
            "currency": "EUR",
            "stock": 10,
            "active": True,
        },
    )
    assert prod2_resp.status_code == 201, prod2_resp.text
    prod2_id = prod2_resp.json()["id"]

    # Приоритетный маршрут Gateway ^~ /users/me/products -> Catalog
    seller_prods = client.get(
        f"{GATEWAY_URL}/users/me/products", headers=seller_headers
    )
    assert seller_prods.status_code == 200, seller_prods.text
    seller_prods_data = seller_prods.json()
    items = seller_prods_data.get("items", seller_prods_data)
    prod_ids = [p["id"] for p in items]
    assert prod1_id in prod_ids and prod2_id in prod_ids

    assert (
        client.put(
            f"{GATEWAY_URL}/cart/items/{prod1_id}",
            headers=buyer_headers,
            json={"quantity": 2},
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"{GATEWAY_URL}/cart/items/{prod2_id}",
            headers=buyer_headers,
            json={"quantity": 1},
        ).status_code
        == 200
    )

    assert client.get(f"{GATEWAY_URL}/products/{prod1_id}").json()["stock"] == 5

    cart_view = client.get(f"{GATEWAY_URL}/cart", headers=buyer_headers)
    assert cart_view.status_code == 200
    cart_data = cart_view.json()
    assert len(cart_data["items"]) == 2
    assert cart_data["total_minor"] == (25000 * 2) + (1500 * 1)

    # Оптимистичное версионирование очистки корзины при конкурентном изменении
    prod1_version = next(
        i["version"] for i in cart_data["items"] if i["product_id"] == prod1_id
    )
    prod2_version = next(
        i["version"] for i in cart_data["items"] if i["product_id"] == prod2_id
    )
    assert (
        client.put(
            f"{GATEWAY_URL}/cart/items/{prod2_id}",
            headers=buyer_headers,
            json={"quantity": 3},
        ).status_code
        == 200
    )

    internal_clear = client.post(
        f"{CART_API_URL}/internal/cart/{buyer_id}/clear-purchased",
        headers={"X-Internal-Token": "ecommerce-cart-internal-secret"},
        json={
            "order_id": 999901,
            "items": [
                {"product_id": prod1_id, "version": prod1_version},
                {"product_id": prod2_id, "version": prod2_version},
            ],
        },
    )
    assert internal_clear.status_code == 200
    clear_res = internal_clear.json()
    assert prod1_id in clear_res["cleared_product_ids"]
    assert prod2_id not in clear_res["cleared_product_ids"]

    cart_after_concurrent = client.get(
        f"{GATEWAY_URL}/cart", headers=buyer_headers
    ).json()
    remaining_ids = [item["product_id"] for item in cart_after_concurrent["items"]]
    assert prod1_id not in remaining_ids
    assert prod2_id in remaining_ids
    p2_in_cart = next(
        item
        for item in cart_after_concurrent["items"]
        if item["product_id"] == prod2_id
    )
    assert p2_in_cart["quantity"] == 3

    # Оформление реального заказа и проверка идемпотентности
    idempotency_key = str(uuid.uuid4())
    order_headers = {**buyer_headers, "Idempotency-Key": idempotency_key}
    order_resp = client.post(
        f"{GATEWAY_URL}/orders",
        headers=order_headers,
        json={"shipping_address": SHIPPING_ADDRESS_K64},
    )
    assert order_resp.status_code == 201, order_resp.text
    order_data = order_resp.json()
    order_id = order_data["id"]
    assert order_data["status"] == "pending_payment"

    repeat_order = client.post(
        f"{GATEWAY_URL}/orders",
        headers=order_headers,
        json={"shipping_address": SHIPPING_ADDRESS_K64},
    )
    assert repeat_order.status_code == 201, repeat_order.text
    assert repeat_order.json()["id"] == order_id

    assert (
        len(client.get(f"{GATEWAY_URL}/cart", headers=buyer_headers).json()["items"])
        == 0
    )

    # Оплата через Stripe checkout-session + подписанный webhook -> paid -> Mailpit
    session_resp = client.post(
        f"{GATEWAY_URL}/orders/{order_id}/checkout-session",
        headers=buyer_headers,
    )
    assert session_resp.status_code == 200, session_resp.text
    session_id = session_resp.json()["session_id"]

    webhook_event = {
        "id": f"evt_test_{uuid.uuid4().hex[:12]}",
        "type": "checkout.session.completed",
        "livemode": False,
        "data": {
            "object": {
                "id": session_id,
                "livemode": False,
                "payment_status": "paid",
                "amount_total": order_data["total_minor"],
                "currency": "eur",
                "client_reference_id": str(order_id),
                "metadata": {"order_id": str(order_id)},
            }
        },
    }
    wh_body, wh_sig = sign_stripe_event(webhook_event)
    wh_resp = client.post(
        f"{PAYMENTS_API_URL}/webhooks/stripe",
        content=wh_body,
        headers={"Content-Type": "application/json", "Stripe-Signature": wh_sig},
    )
    assert wh_resp.status_code == 200, wh_resp.text

    ord_check = {}
    paid = False
    for _ in range(25):
        ord_check = client.get(
            f"{GATEWAY_URL}/orders/{order_id}", headers=buyer_headers
        ).json()
        if ord_check["status"] == "paid":
            paid = True
            break
        time.sleep(0.5)
    assert paid, f"Order did not transition to paid: {ord_check.get('status')}"

    buyer_email = client.get(f"{GATEWAY_URL}/users/me", headers=buyer_headers).json()[
        "email"
    ]
    notif_received = False
    messages: list[dict] = []
    for _ in range(25):
        mail_resp = client.get(f"{MAILPIT_API_URL}/api/v1/messages")
        if mail_resp.status_code == 200:
            messages = mail_resp.json().get("messages", [])
            for msg in messages:
                to_addrs = [r["Address"] for r in msg.get("To", [])]
                if buyer_email in to_addrs and str(order_id) in msg.get("Subject", ""):
                    notif_received = True
                    break
        if notif_received:
            break
        time.sleep(0.5)

    if not notif_received:
        for msg in messages:
            to_addrs = [r["Address"] for r in msg.get("To", [])]
            if buyer_email in to_addrs:
                notif_received = True
                break

    assert notif_received, f"Notification email for {buyer_email} not found in Mailpit!"

    # Изоляция таблиц БД между сервисами
    with psycopg.connect(ORDERS_DSN) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' "
            "AND table_name IN ('users', 'products', 'categories', 'cart_items');"
        )
        leaked = cur.fetchall()
        assert not leaked, f"Orders DB has foreign tables: {leaked}"

    with psycopg.connect(CART_DSN) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' "
            "AND table_name IN ('orders', 'order_items', 'products');"
        )
        leaked = cur.fetchall()
        assert not leaked, f"Cart DB has foreign tables: {leaked}"

    with psycopg.connect(CATALOG_DSN) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' "
            "AND table_name IN ('orders', 'cart_items', 'users');"
        )
        leaked = cur.fetchall()
        assert not leaked, f"Catalog DB has foreign tables: {leaked}"

    print("    OK: K6.4 full flow, webhook, Mailpit, and DB isolation passed.")


def verify_catalog_improvements(client: httpx.Client) -> None:
    """Проверка описания, поиска (с экранированием % и _), фильтров, сортировки и архивирования."""
    print("\n==> [SHOP-4] Catalog description, search, sorting, and archiving")
    _seller_id, seller_token = register_and_login(
        f"seller_cat_{uuid.uuid4().hex[:8]}@example.com",
        password="StrongPassword12345!",
        client=client,
    )
    seller_headers = {"Authorization": f"Bearer {seller_token}"}

    _buyer_id, buyer_token = register_and_login(
        f"buyer_cat_{uuid.uuid4().hex[:8]}@example.com",
        password="StrongPassword12345!",
        client=client,
    )
    buyer_headers = {"Authorization": f"Bearer {buyer_token}"}

    token_tag = uuid.uuid4().hex[:6]
    p_low = client.post(
        f"{GATEWAY_URL}/products",
        json={
            "title": f"Promo 50% {token_tag}",
            "description": f"Budget gadget {token_tag}",
            "price_minor": 1200,
            "currency": "EUR",
            "stock": 5,
            "active": True,
        },
        headers=seller_headers,
    )
    assert p_low.status_code == 201, p_low.text
    p_low_data = p_low.json()
    assert p_low_data["description"] == f"Budget gadget {token_tag}"

    p_mid = client.post(
        f"{GATEWAY_URL}/products",
        json={
            "title": f"Promo 500 {token_tag}",
            "description": f"Special_item_{token_tag}",
            "price_minor": 2400,
            "currency": "EUR",
            "stock": 5,
            "active": True,
        },
        headers=seller_headers,
    )
    assert p_mid.status_code == 201, p_mid.text
    p_mid_data = p_mid.json()

    p_arch = client.post(
        f"{GATEWAY_URL}/products",
        json={
            "title": f"ArchiveMe {token_tag}",
            "description": f"Archivable item {token_tag}",
            "price_minor": 2400,
            "currency": "EUR",
            "stock": 5,
            "active": True,
        },
        headers=seller_headers,
    )
    assert p_arch.status_code == 201, p_arch.text
    arch_id = p_arch.json()["id"]

    # Обновление и очистка описания
    upd = client.patch(
        f"{GATEWAY_URL}/products/{p_low_data['id']}",
        json={"description": f"Updated desc {token_tag}"},
        headers=seller_headers,
    )
    assert (
        upd.status_code == 200
        and upd.json()["description"] == f"Updated desc {token_tag}"
    )

    # Поиск по описанию без учёта регистра
    q_desc = client.get(
        f"{GATEWAY_URL}/products",
        params={"q": f"UPDATED DESC {token_tag.upper()}"},
    )
    assert q_desc.status_code == 200
    assert [x["id"] for x in q_desc.json()["items"]] == [p_low_data["id"]]

    # Экранирование % и _
    q_pct = client.get(f"{GATEWAY_URL}/products", params={"q": f"50% {token_tag}"})
    assert q_pct.status_code == 200
    assert [x["id"] for x in q_pct.json()["items"]] == [p_low_data["id"]]

    q_und = client.get(
        f"{GATEWAY_URL}/products", params={"q": f"special_item_{token_tag}"}
    )
    assert q_und.status_code == 200
    assert [x["id"] for x in q_und.json()["items"]] == [p_mid_data["id"]]

    # Фильтр по цене и сортировка
    q_range = client.get(
        f"{GATEWAY_URL}/products",
        params={
            "q": token_tag,
            "price_min": 1000,
            "price_max": 2400,
            "sort": "price_desc",
        },
    )
    assert q_range.status_code == 200
    assert [x["id"] for x in q_range.json()["items"]] == [
        p_mid_data["id"],
        arch_id,
        p_low_data["id"],
    ]

    # Покупатель 1 создаёт заказ ДО архивирования
    assert (
        client.put(
            f"{GATEWAY_URL}/cart/items/{arch_id}",
            json={"quantity": 2},
            headers=buyer_headers,
        ).status_code
        == 200
    )
    old_order_resp = client.post(
        f"{GATEWAY_URL}/orders",
        json={"shipping_address": SHIPPING_ADDRESS_PLOVDIV},
        headers={**buyer_headers, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert old_order_resp.status_code == 201, old_order_resp.text
    old_order_id = old_order_resp.json()["id"]

    # Покупатель 2 кладёт тот же товар в корзину ДО архивирования
    _buyer2_id, buyer2_token = register_and_login(
        f"buyer2_cat_{uuid.uuid4().hex[:8]}@example.com",
        password="StrongPassword12345!",
        client=client,
    )
    buyer2_headers = {"Authorization": f"Bearer {buyer2_token}"}
    assert (
        client.put(
            f"{GATEWAY_URL}/cart/items/{arch_id}",
            json={"quantity": 1},
            headers=buyer2_headers,
        ).status_code
        == 200
    )

    # Владелец архивирует товар (и повторный DELETE идемпотентен)
    assert (
        client.delete(
            f"{GATEWAY_URL}/products/{arch_id}", headers=seller_headers
        ).status_code
        == 204
    )
    assert (
        client.delete(
            f"{GATEWAY_URL}/products/{arch_id}", headers=seller_headers
        ).status_code
        == 204
    )

    # Исчез из публичного каталога
    assert client.get(f"{GATEWAY_URL}/products/{arch_id}").status_code == 404
    listed_after = client.get(
        f"{GATEWAY_URL}/products", params={"q": token_tag}
    ).json()["items"]
    assert arch_id not in [x["id"] for x in listed_after]

    # Продавец видит архивный товар через ?archived=true / ?archived=all
    mine_default = [
        x["id"]
        for x in client.get(
            f"{GATEWAY_URL}/users/me/products", headers=seller_headers
        ).json()["items"]
    ]
    assert arch_id not in mine_default
    mine_arch = [
        x["id"]
        for x in client.get(
            f"{GATEWAY_URL}/users/me/products",
            params={"archived": "true"},
            headers=seller_headers,
        ).json()["items"]
    ]
    assert mine_arch == [arch_id]
    mine_all = [
        x["id"]
        for x in client.get(
            f"{GATEWAY_URL}/users/me/products",
            params={"archived": "all"},
            headers=seller_headers,
        ).json()["items"]
    ]
    assert set(mine_all) == {p_low_data["id"], p_mid_data["id"], arch_id}

    # В корзине покупателя 2 товар показан недоступным, checkout -> 409
    b2_cart = client.get(f"{GATEWAY_URL}/cart", headers=buyer2_headers).json()["items"]
    assert (
        len(b2_cart) == 1
        and b2_cart[0]["product_id"] == arch_id
        and b2_cart[0]["available"] is False
    )
    b2_checkout = client.post(
        f"{GATEWAY_URL}/orders",
        json={"shipping_address": SHIPPING_ADDRESS_VARNA},
        headers={**buyer2_headers, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert b2_checkout.status_code == 409, b2_checkout.text

    # Старый заказ покупателя 1 читается и отменяется с возвратом остатка
    old_detail = client.get(
        f"{GATEWAY_URL}/orders/{old_order_id}", headers=buyer_headers
    )
    assert old_detail.status_code == 200
    assert old_detail.json()["items"][0]["product_id"] == arch_id
    cancel_resp = client.post(
        f"{GATEWAY_URL}/orders/{old_order_id}/cancel", headers=buyer_headers
    )
    assert (
        cancel_resp.status_code == 200 and cancel_resp.json()["status"] == "cancelled"
    )

    deadline = time.monotonic() + 20.0
    restored_stock = None
    while time.monotonic() < deadline:
        arch_items = client.get(
            f"{GATEWAY_URL}/users/me/products",
            params={"archived": "true"},
            headers=seller_headers,
        ).json()["items"]
        match = [x for x in arch_items if x["id"] == arch_id]
        if match and match[0]["stock"] == 5:
            restored_stock = match[0]["stock"]
            break
        time.sleep(0.5)
    assert restored_stock == 5, (
        f"Expected stock=5 after cancelling order with archived product, got {restored_stock}"
    )

    print("    OK: Catalog description, search, sorting, and archiving passed.")


def verify_image_url_and_admin_users(client: httpx.Client) -> None:
    """F1b: image_url CRUD/validation и GET /api/admin/users (401/403/200 без секретов)."""
    print("\n==> [SHOP-5] F1b Product image_url and GET /api/admin/users")
    seller_id, seller_token = register_and_login(
        f"seller_f1b_{uuid.uuid4().hex[:8]}@example.com",
        password="StrongPassword12345!",
        client=client,
    )
    seller_headers = {"Authorization": f"Bearer {seller_token}"}
    valid_url = "https://cdn.example.com/demo/lamp.jpg"

    bad = client.post(
        f"{GATEWAY_URL}/api/products",
        headers=seller_headers,
        json={
            "title": "Bad Img",
            "price_minor": 1000,
            "currency": "EUR",
            "stock": 1,
            "image_url": "javascript:alert(1)",
        },
    )
    assert bad.status_code == 422, bad.text

    created = client.post(
        f"{GATEWAY_URL}/api/products",
        headers=seller_headers,
        json={
            "title": "Lamp F1b",
            "price_minor": 3500,
            "currency": "EUR",
            "stock": 4,
            "image_url": valid_url,
        },
    )
    assert created.status_code == 201, created.text
    pid = created.json()["id"]
    assert created.json()["image_url"] == valid_url

    cleared = client.patch(
        f"{GATEWAY_URL}/api/products/{pid}",
        headers=seller_headers,
        json={"image_url": None},
    )
    assert cleared.status_code == 200 and cleared.json()["image_url"] is None

    # GET /api/admin/users: 401 без токена, 403 customer, 200 admin без секретов
    assert client.get(f"{GATEWAY_URL}/api/admin/users").status_code == 401
    assert (
        client.get(f"{GATEWAY_URL}/api/admin/users", headers=seller_headers).status_code
        == 403
    )

    adm_email = f"adm_f1b_{uuid.uuid4().hex[:8]}@example.com"
    adm_pwd = "StrongAdminPassword123!"
    adm_id, _ = register_and_login(adm_email, password=adm_pwd, client=client)
    with psycopg.connect(USERS_DSN) as conn, conn.cursor() as cur:
        cur.execute("UPDATE users SET role = 'admin' WHERE id = %s", (adm_id,))
        conn.commit()
    adm_token = client.post(
        f"{GATEWAY_URL}/api/auth/login",
        json={"email": adm_email, "password": adm_pwd},
    ).json()["access_token"]
    adm_res = client.get(
        f"{GATEWAY_URL}/api/admin/users",
        params={"email": adm_email, "role": "admin"},
        headers={"Authorization": f"Bearer {adm_token}"},
    )
    assert adm_res.status_code == 200, adm_res.text
    body = adm_res.json()
    assert body["total"] == 1 and body["items"][0]["id"] == adm_id
    assert "password_hash" not in body["items"][0]
    assert "token_version" not in body["items"][0]
    assert seller_id > 0
    print("    OK: image_url CRUD/validation and GET /api/admin/users verified.")


def run_e2e() -> None:
    wait_for_shop_services()
    with httpx.Client(timeout=15.0) as client:
        verify_catalog_concurrency(client)
        verify_cart_lifecycle(client)
        verify_full_order_checkout_and_isolation(client)
        verify_catalog_improvements(client)
        verify_image_url_and_admin_users(client)
    print("\n=====================================================================")
    print("==> [SUCCESS] All shop E2E checks (K6.2 + K6.3 + K6.4 + Catalog) passed!")
    print("=====================================================================")


if __name__ == "__main__":
    try:
        run_e2e()
    except Exception as exc:  # noqa: BLE001
        print(f"\n[ERROR] Shop E2E verification failed: {exc}", file=sys.stderr)
        traceback.print_exc()
        sys.exit(1)
