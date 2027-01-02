"""Тестове за image_url полето и строгата му валидация в Catalog."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_auth_headers


def test_product_image_url_create_read_patch_and_clear(
    client: TestClient,
) -> None:
    user_auth_headers = make_auth_headers(user_id=10, role="customer")
    https_url = "https://cdn.example.com/products/headphones.jpg?size=lg"
    rel_url = "/images/demo/headphones.jpg"
    media_url = f"/media/{'a' * 32}.webp"

    # Създаване с https://
    create_res = client.post(
        "/products",
        headers=user_auth_headers,
        json={
            "title": "Headphones",
            "price_minor": 4900,
            "currency": "EUR",
            "stock": 5,
            "image_url": https_url,
        },
    )
    assert create_res.status_code == 201, create_res.text
    prod = create_res.json()
    pid = prod["id"]
    assert prod["image_url"] == https_url

    # Публичен списък, детайл и списък на продавача
    detail = client.get(f"/products/{pid}")
    assert detail.status_code == 200
    assert detail.json()["image_url"] == https_url

    pub_list = client.get("/products")
    assert pub_list.status_code == 200
    assert any(
        p["id"] == pid and p["image_url"] == https_url for p in pub_list.json()["items"]
    )

    seller_list = client.get("/users/me/products", headers=user_auth_headers)
    assert seller_list.status_code == 200
    assert any(
        p["id"] == pid and p["image_url"] == https_url
        for p in seller_list.json()["items"]
    )

    # PATCH към относителен /images/ път
    patch_rel = client.patch(
        f"/products/{pid}",
        headers=user_auth_headers,
        json={"image_url": rel_url},
    )
    assert patch_rel.status_code == 200, patch_rel.text
    assert patch_rel.json()["image_url"] == rel_url

    # PATCH към /media/<32hex>.webp
    patch_media = client.patch(
        f"/products/{pid}",
        headers=user_auth_headers,
        json={"image_url": media_url},
    )
    assert patch_media.status_code == 200, patch_media.text
    assert patch_media.json()["image_url"] == media_url

    # PATCH с null изтрива картинката
    patch_null = client.patch(
        f"/products/{pid}",
        headers=user_auth_headers,
        json={"image_url": None},
    )
    assert patch_null.status_code == 200, patch_null.text
    assert patch_null.json()["image_url"] is None


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://example.com/a.jpg",
        "javascript:alert(1)",
        "data:image/png;base64,AAAA",
        "//evil.example.com/a.jpg",
        "/other/a.jpg",
        "/images/",
        "/images/../secret.jpg",
        "/images/%2e%2e/secret.jpg",
        "/media/not-hex.webp",
        "/media/a.jpg",
        f"/media/{'a' * 32}.png",
        f"/media/{'a' * 32}.webp?x=1",
        f"/media/{'A' * 32}.webp",
        "/media/../secret.webp",
        "https://example.com/img/../secret.jpg",
        "https://example.com/a\\b.jpg",
        "/images/a\\b.jpg",
        "/images/a%5cb.jpg",
        "https://user:pass@example.com/a.jpg",
        "https://user@example.com/a.jpg",
        "https://example.com/a.jpg\r\nX-Injected: 1",
        "/images/a.jpg\x00.png",
        "https://example.com/a\tb.jpg",
        "",
        "   ",
        "https://example.com/" + "a" * 2040 + ".jpg",
    ],
)
def test_product_image_url_rejects_unsafe_values(
    client: TestClient,
    bad_url: str,
) -> None:
    user_auth_headers = make_auth_headers(user_id=10, role="customer")
    res = client.post(
        "/products",
        headers=user_auth_headers,
        json={
            "title": "Bad Image Product",
            "price_minor": 1000,
            "currency": "EUR",
            "stock": 1,
            "image_url": bad_url,
        },
    )
    assert res.status_code == 422, (
        f"Expected 422 for {bad_url!r}, got {res.status_code}: {res.text}"
    )


def test_get_my_product_returns_own_hidden_and_hides_foreign(
    client: TestClient,
) -> None:
    seller_a = make_auth_headers(user_id=10, role="customer")
    seller_b = make_auth_headers(user_id=20, role="customer")

    create_res = client.post(
        "/products",
        headers=seller_a,
        json={
            "title": "Hidden Seller Product",
            "price_minor": 2500,
            "currency": "EUR",
            "stock": 3,
            "active": False,
        },
    )
    assert create_res.status_code == 201
    pid = create_res.json()["id"]

    # Публичният endpoint не го връща
    assert client.get(f"/products/{pid}").status_code == 404
    # Собственикът го вижда
    own = client.get(f"/users/me/products/{pid}", headers=seller_a)
    assert own.status_code == 200
    assert own.json()["id"] == pid
    assert own.json()["active"] is False
    # Чужд продавач получава 404
    other = client.get(f"/users/me/products/{pid}", headers=seller_b)
    assert other.status_code == 404
