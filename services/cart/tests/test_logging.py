"""Тесты JSON-логирования, маскирования секретов/ПДн и проброса request_id для Cart."""

import json
import logging

import httpx
from fastapi.testclient import TestClient

from app.catalog_client import CatalogClient
from app.logging_config import (
    JsonLogFormatter,
    clear_request_id,
    configure_logging,
    get_request_id,
    request_id_context,
)
from app.main import app
from app.users_client import UsersClient


def test_json_formatter_and_redaction() -> None:
    fmt = JsonLogFormatter(service="cart", component="api")
    rec = logging.LogRecord(
        name="cart.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Bearer jwt-secret-token email=buyer@example.com phone=+359888111222",
        args=(),
        exc_info=None,
    )
    with request_id_context("req-cart-001"):
        line = fmt.format(rec)
    assert "\n" not in line
    data = json.loads(line)
    assert data["timestamp"].endswith("Z")
    assert data["service"] == "cart"
    assert data["component"] == "api"
    assert data["request_id"] == "req-cart-001"
    assert "jwt-secret-token" not in data["message"]
    assert "buyer@example.com" not in data["message"]
    assert "b***@example.com" in data["message"]
    assert "+359888111222" not in data["message"]


def test_middleware_health_suppression_and_query_exclusion(caplog: object) -> None:
    configure_logging("cart", "api", level="INFO")
    clear_request_id()
    client = TestClient(app)
    with caplog.at_level(logging.INFO):  # type: ignore[attr-defined]
        assert client.get("/health/live").status_code == 200
        assert not [
            r
            for r in caplog.records  # type: ignore[attr-defined]
            if r.name == "cart.http"
        ]
        r = client.get(
            "/not-found?token=do-not-log",
            headers={"X-Request-ID": "req-cart-http-9"},
        )
        assert r.status_code == 404
        assert r.headers["X-Request-ID"] == "req-cart-http-9"
    assert get_request_id() is None
    rec = next(
        r
        for r in caplog.records  # type: ignore[attr-defined]
        if r.name == "cart.http"
    )
    assert rec.path == "/not-found"
    assert rec.request_id == "req-cart-http-9"


def test_cart_internal_clients_propagate_request_id() -> None:
    seen_users: list[str | None] = []
    seen_catalog: list[str | None] = []

    def users_handler(request: httpx.Request) -> httpx.Response:
        seen_users.append(request.headers.get("X-Request-ID"))
        return httpx.Response(404)

    def catalog_handler(request: httpx.Request) -> httpx.Response:
        seen_catalog.append(request.headers.get("X-Request-ID"))
        return httpx.Response(200, json=[])

    uc = UsersClient(
        base_url="http://users.local",
        internal_token="tok-users",
        transport=httpx.MockTransport(users_handler),
    )
    cc = CatalogClient(
        base_url="http://catalog.local",
        internal_token="tok-catalog",
        transport=httpx.MockTransport(catalog_handler),
    )
    try:
        with request_id_context("req-cart-outbound"):
            uc.get_user_status(1)
            cc.get_products_batch([1, 2])
    finally:
        cc.close()

    assert seen_users == ["req-cart-outbound"]
    assert seen_catalog == ["req-cart-outbound"]
    assert get_request_id() is None
