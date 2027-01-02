"""Изолированная E2E-проверка API Gateway (Этап 2)."""

import http.client
import json
import os
import re
import ssl
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from e2e_common import (
    GATEWAY_URL,
    STRIPE_WEBHOOK_SECRET,
    sign_stripe_payload,
)
from e2e_common import (
    compose_cmd as _compose_cmd,
)
from e2e_common import (
    wait_until as _wait_until,
)

COMPOSE_PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "commerce-gateway-e2e")
GATEWAY_STOREFRONT_URL = os.environ.get(
    "GATEWAY_STOREFRONT_URL", "http://127.0.0.1:28300"
)
GATEWAY_PROD_URL = os.environ.get("GATEWAY_PROD_URL", "http://127.0.0.1:28090")
GATEWAY_PROD_STOREFRONT_URL = os.environ.get(
    "GATEWAY_PROD_STOREFRONT_URL", "http://127.0.0.1:28091"
)
GATEWAY_TLS_URL = os.environ.get("GATEWAY_TLS_URL", "https://127.0.0.1:28443")
TLS_CERT_PATH = os.environ.get("GATEWAY_TLS_CERT_PATH", "")
ALLOWED_ORIGIN = os.environ.get("GATEWAY_ALLOWED_ORIGIN", "http://allowed.example.test")
DISALLOWED_ORIGIN = "https://evil.example.test"
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def compose_cmd(
    *args: str, capture_output: bool = False
) -> subprocess.CompletedProcess[str]:
    return _compose_cmd(COMPOSE_PROJECT, *args, capture_output=capture_output)


def assert_security_headers(resp: httpx.Response, context: str) -> None:
    headers = {k.lower(): v for k, v in resp.headers.items()}
    assert headers.get("x-content-type-options") == "nosniff", (
        f"[{context}] missing/bad X-Content-Type-Options: {headers}"
    )
    assert headers.get("x-frame-options") == "DENY", (
        f"[{context}] missing/bad X-Frame-Options: {headers}"
    )
    assert headers.get("referrer-policy") == "strict-origin-when-cross-origin", (
        f"[{context}] missing/bad Referrer-Policy: {headers}"
    )
    rid = headers.get("x-request-id", "")
    assert REQUEST_ID_RE.match(rid), f"[{context}] invalid X-Request-ID: {rid!r}"
    server = headers.get("server", "")
    assert "/" not in server, (
        f"[{context}] nginx version leaked in Server header: {server!r}"
    )


def wait_until(desc: str, fn, timeout: float = 30.0) -> None:
    _wait_until(desc, fn, timeout_seconds=timeout, poll_interval=0.5)


def verify_request_id() -> None:
    print(
        "-> [GW-1] X-Request-ID generation, preservation, invalid replacement & access log"
    )
    # 1. Генерируется при отсутствии
    r_gen = httpx.get(f"{GATEWAY_URL}/products", timeout=5.0)
    assert r_gen.status_code == 200
    assert_security_headers(r_gen, "products-generated-rid")

    # 2. Корректный ID сохраняется (query string не должен попадать в access log)
    valid_id = "req_Valid-12345678"
    r_keep = httpx.get(
        f"{GATEWAY_URL}/products?secret_param=do_not_log",
        headers={"X-Request-ID": valid_id},
        timeout=5.0,
    )
    assert r_keep.status_code == 200
    assert r_keep.headers.get("X-Request-ID") == valid_id
    assert_security_headers(r_keep, "products-kept-rid")

    # 3. Некорректные ID заменяются новым валидным ID
    for bad in ("short", "bad!@#chars123", "a" * 70):
        r_bad = httpx.get(
            f"{GATEWAY_URL}/products", headers={"X-Request-ID": bad}, timeout=5.0
        )
        assert r_bad.status_code == 200
        returned = r_bad.headers.get("X-Request-ID", "")
        assert returned != bad and REQUEST_ID_RE.match(returned), (
            f"Bad X-Request-ID {bad!r} was not replaced properly: {returned!r}"
        )
        assert_security_headers(r_bad, "products-bad-rid")

    # 4. Присутствует в JSON access log gateway без query string
    logs = compose_cmd("logs", "--no-color", "gateway", capture_output=True).stdout
    assert "do_not_log" not in logs, "Query string leaked into gateway access logs!"
    assert "secret_param" not in logs, (
        "Query string key leaked into gateway access logs!"
    )
    matched_entry = None
    for raw_line in logs.splitlines():
        json_part = raw_line.split("|", 1)[-1].strip()
        if not json_part.startswith("{"):
            continue
        try:
            entry = json.loads(json_part)
        except json.JSONDecodeError:
            continue
        if entry.get("request_id") == valid_id:
            matched_entry = entry
            break
    assert matched_entry is not None, (
        f"Expected JSON log entry with request_id={valid_id!r} in gateway access logs"
    )
    assert matched_entry["service"] == "gateway"
    assert matched_entry["path"] == "/products"
    assert matched_entry["status"] == 200
    assert "request_time" in matched_entry
    assert "upstream" in matched_entry
    print(
        "   OK: X-Request-ID verified (generated, kept, replaced, logged as JSON without query string)."
    )


def verify_internal_blocked() -> None:
    print(
        "-> [GW-2] /internal/*, /metrics*, /api/internal*, /api/metrics* (nested & encoded) return 404 JSON"
    )
    parsed = urlparse(GATEWAY_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80

    paths = (
        "/internal",
        "/internal/users/1",
        "/internal/payments/checkout-sessions",
        "/metrics",
        "/metrics/sub",
        "/api",
        "/api/",
        "/api/internal",
        "/api/internal/users/1",
        "/api/internal/a/b",
        "/api/%69nternal/users/1",
        "/api/internal%2Fusers%2F1",
        "/api/internal%252Fusers%252F1",
        "/api/users/../internal/users/1",
        "/api/api/internal/users/1",
        "/api/metrics",
        "/api/metrics/a/b",
        "/api/%6detrics",
        "/api/metrics%252Fsub",
    )
    for raw_path in paths:
        conn = http.client.HTTPConnection(host, port, timeout=5.0)
        try:
            conn.request("GET", raw_path)
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", errors="replace")
            headers = {k.lower(): v for k, v in resp.getheaders()}
        finally:
            conn.close()
        assert resp.status == 404, f"{raw_path} returned {resp.status}: {body}"
        assert "application/json" in headers.get("content-type", ""), (
            f"{raw_path} non-JSON content-type: {headers}"
        )
        assert json.loads(body)["detail"]["code"] == "NOT_FOUND", (
            f"{raw_path} unexpected body: {body}"
        )
        assert headers.get("x-content-type-options") == "nosniff"
        assert headers.get("x-frame-options") == "DENY"
        assert REQUEST_ID_RE.match(headers.get("x-request-id", ""))

    # /api/products works with the same behavior and X-Request-ID
    r_api = httpx.get(
        f"{GATEWAY_URL}/api/products",
        headers={"X-Request-ID": "req_api_prefix_check"},
        timeout=5.0,
    )
    assert r_api.status_code == 200, f"/api/products failed: {r_api.status_code}"
    assert r_api.headers.get("X-Request-ID") == "req_api_prefix_check"
    assert_security_headers(r_api, "api-products")

    # Admin routes are reachable through Gateway (and /api) and require auth (401, not 404)
    for admin_path in (
        "/admin/users",
        "/api/admin/users",
        "/admin/refunds",
        "/api/admin/refunds",
    ):
        r_adm = httpx.get(f"{GATEWAY_URL}{admin_path}", timeout=5.0)
        assert r_adm.status_code == 401, (
            f"Expected 401 on {admin_path}, got {r_adm.status_code}: {r_adm.text}"
        )
        assert_security_headers(r_adm, f"admin-unauth-{admin_path}")

    print(
        "   OK: /internal*, /metrics*, and /api/* variants blocked with 404 JSON; /api/products and /admin/* routes work."
    )


def verify_cors() -> None:
    print("-> [GW-3] Explicit CORS allowlist (no wildcard)")
    # Неразрешённый origin: ни одного Access-Control-Allow-* заголовка
    r_bad_get = httpx.get(
        f"{GATEWAY_URL}/products",
        headers={"Origin": DISALLOWED_ORIGIN},
        timeout=5.0,
    )
    assert r_bad_get.status_code == 200
    assert_security_headers(r_bad_get, "cors-disallowed-get")
    for h in r_bad_get.headers:
        assert not h.lower().startswith("access-control-"), (
            f"Disallowed origin leaked CORS header {h}: {r_bad_get.headers[h]}"
        )

    r_bad_opt = httpx.options(
        f"{GATEWAY_URL}/products",
        headers={
            "Origin": DISALLOWED_ORIGIN,
            "Access-Control-Request-Method": "GET",
        },
        timeout=5.0,
    )
    assert r_bad_opt.status_code == 403
    assert_security_headers(r_bad_opt, "cors-disallowed-options")
    for h in r_bad_opt.headers:
        assert not h.lower().startswith("access-control-"), (
            f"Disallowed preflight leaked CORS header {h}: {r_bad_opt.headers[h]}"
        )

    # Разрешённый origin: точное значение (не "*")
    r_ok_get = httpx.get(
        f"{GATEWAY_URL}/products",
        headers={"Origin": ALLOWED_ORIGIN},
        timeout=5.0,
    )
    assert r_ok_get.status_code == 200
    assert r_ok_get.headers.get("Access-Control-Allow-Origin") == ALLOWED_ORIGIN
    assert_security_headers(r_ok_get, "cors-allowed-get")

    r_ok_opt = httpx.options(
        f"{GATEWAY_URL}/api/orders",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
        },
        timeout=5.0,
    )
    assert r_ok_opt.status_code == 204
    assert r_ok_opt.headers.get("Access-Control-Allow-Origin") == ALLOWED_ORIGIN
    allow_headers = r_ok_opt.headers.get("Access-Control-Allow-Headers", "")
    assert "x-auth-mode" not in allow_headers.lower(), (
        f"X-Auth-Mode must NOT be in CORS Allow-Headers: {allow_headers!r}"
    )
    assert "POST" in r_ok_opt.headers.get("Access-Control-Allow-Methods", "")
    assert_security_headers(r_ok_opt, "cors-allowed-options")
    print("   OK: CORS allowlist verified.")


def verify_body_limit_413() -> None:
    print("-> [GW-4] Oversized request body (>1m) returns JSON 413")
    big_body = b"x" * (1200 * 1024)
    r = httpx.post(
        f"{GATEWAY_URL}/products",
        content=big_body,
        headers={"Content-Type": "application/octet-stream"},
        timeout=10.0,
    )
    assert r.status_code == 413, f"Expected 413, got {r.status_code}: {r.text}"
    assert "application/json" in r.headers.get("content-type", "")
    assert r.json()["detail"]["code"] == "PAYLOAD_TOO_LARGE"
    assert_security_headers(r, "body-limit-413")
    print("   OK: Oversized body returned JSON 413.")


def verify_stripe_webhook() -> None:
    print("-> [GW-5] Stripe webhook valid signature -> 200, invalid -> 400 untouched")
    payload = json.dumps(
        {
            "id": "evt_gw_e2e_ok_1",
            "type": "payment_intent.created",
            "livemode": False,
            "created": int(time.time()),
            "data": {"object": {"id": "pi_gw_1", "metadata": {}}},
        }
    ).encode("utf-8")

    sig_ok = sign_stripe_payload(payload, STRIPE_WEBHOOK_SECRET)
    r_ok = httpx.post(
        f"{GATEWAY_URL}/webhooks/stripe",
        content=payload,
        headers={"Content-Type": "application/json", "Stripe-Signature": sig_ok},
        timeout=5.0,
    )
    assert r_ok.status_code == 200, f"Expected 200, got {r_ok.status_code}: {r_ok.text}"
    assert_security_headers(r_ok, "webhook-valid")

    r_bad = httpx.post(
        f"{GATEWAY_URL}/webhooks/stripe",
        content=payload,
        headers={
            "Content-Type": "application/json",
            "Stripe-Signature": "t=1700000000,v1=deadbeef",
        },
        timeout=5.0,
    )
    assert r_bad.status_code == 400, (
        f"Expected 400, got {r_bad.status_code}: {r_bad.text}"
    )
    assert r_bad.json()["detail"]["code"] == "INVALID_STRIPE_SIGNATURE"
    assert_security_headers(r_bad, "webhook-invalid")
    print("   OK: Stripe webhook signature checks passed via gateway.")


def verify_upstream_down_and_gateway_health() -> None:
    print("-> [GW-6] Stopped catalog -> JSON 502/504, /gateway/health remains 200")
    compose_cmd("stop", "catalog")
    try:
        # Ждём обновления DNS-кэша (valid=2s)
        time.sleep(2.5)
        r_down = httpx.get(f"{GATEWAY_URL}/products", timeout=10.0)
        assert r_down.status_code in (502, 503, 504), (
            f"Expected 502/503/504 when catalog stopped, got {r_down.status_code}: {r_down.text}"
        )
        assert "application/json" in r_down.headers.get("content-type", "")
        assert "detail" in r_down.json()
        assert_security_headers(r_down, "upstream-down")

        r_health = httpx.get(f"{GATEWAY_URL}/gateway/health", timeout=5.0)
        assert r_health.status_code == 200
        assert r_health.json() == {"status": "ok", "service": "gateway"}
        assert_security_headers(r_health, "gateway-health-while-upstream-down")
    finally:
        compose_cmd("start", "catalog")

    wait_until(
        "catalog recovered via gateway",
        lambda: httpx.get(f"{GATEWAY_URL}/products", timeout=3.0).status_code == 200,
    )
    print("   OK: Upstream down returned JSON error, /gateway/health stayed 200.")


def verify_rate_limit_and_xff_spoof() -> None:
    print(
        "-> [GW-7] Prod auth_limit (10r/m burst=5, Retry-After: 6) and auth_refresh_limit (30r/m burst=10, Retry-After: 2), shared across /api"
    )
    wait_until(
        "prod-config gateway ready",
        lambda: (
            httpx.get(f"{GATEWAY_PROD_URL}/gateway/health", timeout=2.0).status_code
            == 200
        ),
    )

    with httpx.Client(timeout=5.0) as client:
        # 1 + burst=5 = 6 быстрых запросов пополам между /auth/login и /api/auth/login (общий счётчик)
        for i in range(6):
            path = "/auth/login" if i % 2 == 0 else "/api/auth/login"
            r = client.post(
                f"{GATEWAY_PROD_URL}{path}",
                json={
                    "email": "ratelimit@example.com",
                    "password": "wrong-password-123",
                },
                headers={"X-Forwarded-For": f"10.10.0.{i + 1}"},
            )
            assert r.status_code == 401, (
                f"Expected 401 for burst request {i + 1}/6 on {path}, got {r.status_code}: {r.text}"
            )

        # 7-й запрос через /api/auth/login обязан получить 429 с Retry-After: 6 (обход через /api невозможен)
        r_blocked = client.post(
            f"{GATEWAY_PROD_URL}/api/auth/login",
            json={
                "email": "ratelimit@example.com",
                "password": "wrong-password-123",
            },
            headers={"X-Forwarded-For": "10.10.0.7"},
        )
        assert r_blocked.status_code == 429, (
            f"Expected 429 on 7th login request via /api, got {r_blocked.status_code}: {r_blocked.text}"
        )
        assert "application/json" in r_blocked.headers.get("content-type", "")
        assert r_blocked.json()["detail"]["code"] == "RATE_LIMIT_EXCEEDED"
        assert r_blocked.headers.get("Retry-After") == "6", (
            f"Expected Retry-After: 6, got {r_blocked.headers.get('Retry-After')!r}"
        )
        assert_security_headers(r_blocked, "rate-limit-429-auth-login-api")

        # Все остальные маршруты auth_limit (старые и /api) разделяют ту же зону (10r/m, Retry-After: 6)
        other_auth_requests = [
            (
                "/users",
                {
                    "email": "ratelimit@example.com",
                    "password": "VeryStrongPassword123!",
                },
            ),
            (
                "/api/users",
                {
                    "email": "ratelimit@example.com",
                    "password": "VeryStrongPassword123!",
                },
            ),
            (
                "/auth/password-reset/request",
                {"email": "ratelimit@example.com"},
            ),
            (
                "/api/auth/password-reset/request",
                {"email": "ratelimit@example.com"},
            ),
            (
                "/auth/password-reset/confirm",
                {
                    "token": "invalid-reset-token",
                    "new_password": "VeryStrongPassword123!",
                },
            ),
            (
                "/users/me/change-password",
                {
                    "current_password": "old-password-12345",
                    "new_password": "new-password-12345",
                },
            ),
        ]
        for idx, (path, payload) in enumerate(other_auth_requests, start=8):
            r_other = client.post(
                f"{GATEWAY_PROD_URL}{path}",
                json=payload,
                headers={"X-Forwarded-For": f"10.10.0.{idx}"},
            )
            assert r_other.status_code == 429, (
                f"Expected 429 on {path}, got {r_other.status_code}: {r_other.text}"
            )
            assert "application/json" in r_other.headers.get("content-type", "")
            assert r_other.json()["detail"]["code"] == "RATE_LIMIT_EXCEEDED"
            assert r_other.headers.get("Retry-After") == "6", (
                f"Expected Retry-After: 6 on {path}, got {r_other.headers.get('Retry-After')!r}"
            )
            assert_security_headers(r_other, f"rate-limit-429-{path}")

        # Отдельная зона auth_refresh_limit (30r/m, burst=10 nodelay, Retry-After: 2)
        # не затронута исчерпанием auth_limit; счётчик общий между /auth/* и /api/auth/*
        for i in range(11):
            path = "/auth/refresh" if i % 2 == 0 else "/api/auth/refresh"
            r_ref = client.post(
                f"{GATEWAY_PROD_URL}{path}",
                json={"refresh_token": "rt_rate_limit_check_1234567890"},
                headers={"X-Forwarded-For": f"10.20.0.{i + 1}"},
            )
            assert r_ref.status_code == 401, (
                f"Expected 401 for refresh burst {i + 1}/11 on {path}, got {r_ref.status_code}: {r_ref.text}"
            )

        for idx, (path, payload) in enumerate(
            [
                (
                    "/api/auth/refresh",
                    {"refresh_token": "rt_rate_limit_check_1234567890"},
                ),
                (
                    "/auth/refresh",
                    {"refresh_token": "rt_rate_limit_check_1234567890"},
                ),
                (
                    "/auth/logout",
                    {"refresh_token": "rt_rate_limit_check_1234567890"},
                ),
                (
                    "/api/auth/logout",
                    {"refresh_token": "rt_rate_limit_check_1234567890"},
                ),
                ("/auth/logout-all", {}),
                ("/api/auth/logout-all", {}),
            ],
            start=12,
        ):
            r_rl = client.post(
                f"{GATEWAY_PROD_URL}{path}",
                json=payload,
                headers={"X-Forwarded-For": f"10.20.0.{idx}"},
            )
            assert r_rl.status_code == 429, (
                f"Expected 429 on {path} (auth_refresh_limit), got {r_rl.status_code}: {r_rl.text}"
            )
            assert "application/json" in r_rl.headers.get("content-type", "")
            assert r_rl.json()["detail"]["code"] == "RATE_LIMIT_EXCEEDED"
            assert r_rl.headers.get("Retry-After") == "2", (
                f"Expected Retry-After: 2 on {path}, got {r_rl.headers.get('Retry-After')!r}"
            )
            assert_security_headers(r_rl, f"rate-limit-refresh-429-{path}")

        # Общий API-лимит (api_limit) не затронут исчерпанием auth_limit / auth_refresh_limit
        wait_until(
            "catalog reachable over prod gateway",
            lambda: client.get(f"{GATEWAY_PROD_URL}/products").status_code == 200,
            timeout=15.0,
        )
        assert client.get(f"{GATEWAY_PROD_URL}/products").status_code == 200
        assert client.get(f"{GATEWAY_PROD_URL}/api/products").status_code == 200

        # Отдельный лимит на отправку отзывов (review_write_limit: 10r/m burst=5, Retry-After: 6)
        # не блокирует GET /products/{id}/reviews и разделяет счётчик между /products и /api/products
        for i in range(6):
            r_path = (
                "/products/1/reviews" if i % 2 == 0 else "/api/products/1/reviews"
            )
            r_rev = client.post(
                f"{GATEWAY_PROD_URL}{r_path}",
                json={"rating": 5, "comment": "rate limit check"},
                headers={"X-Forwarded-For": f"10.30.0.{i + 1}"},
            )
            assert r_rev.status_code == 401, (
                f"Expected 401 for review burst {i + 1}/6 on {r_path}, got {r_rev.status_code}: {r_rev.text}"
            )
        r_rev_blocked = client.post(
            f"{GATEWAY_PROD_URL}/api/products/1/reviews",
            json={"rating": 5, "comment": "rate limit check"},
            headers={"X-Forwarded-For": "10.30.0.7"},
        )
        assert r_rev_blocked.status_code == 429, (
            f"Expected 429 on 7th review POST via /api, got {r_rev_blocked.status_code}: {r_rev_blocked.text}"
        )
        assert r_rev_blocked.json()["detail"]["code"] == "RATE_LIMIT_EXCEEDED"
        assert r_rev_blocked.headers.get("Retry-After") == "6", (
            f"Expected Retry-After: 6 on review write limit, got {r_rev_blocked.headers.get('Retry-After')!r}"
        )
        assert_security_headers(r_rev_blocked, "rate-limit-429-review-write")
        # GET /reviews не попадает в review_write_limit (проходит до catalog и возвращает 404 или 200)
        r_rev_get = client.get(f"{GATEWAY_PROD_URL}/api/products/1/reviews")
        assert r_rev_get.status_code in (200, 404), (
            f"Expected GET reviews to bypass review_write_limit, got {r_rev_get.status_code}"
        )

    print(
        "   OK: Shared auth_limit, auth_refresh_limit, and review_write_limit verified across old and /api routes despite spoofed XFF."
    )


def verify_tls_https() -> None:
    print("-> [GW-8] HTTPS via nginx.tls.conf (TLS 1.2 & TLS 1.3, no HSTS)")
    assert TLS_CERT_PATH and Path(TLS_CERT_PATH).is_file(), (
        f"TLS cert missing: {TLS_CERT_PATH!r}"
    )
    for tls_label, tls_ver in (
        ("TLSv1.2", ssl.TLSVersion.TLSv1_2),
        ("TLSv1.3", ssl.TLSVersion.TLSv1_3),
    ):
        ctx = ssl.create_default_context(cafile=TLS_CERT_PATH)
        ctx.minimum_version = tls_ver
        ctx.maximum_version = tls_ver
        r = httpx.get(
            f"{GATEWAY_TLS_URL}/gateway/health",
            verify=ctx,
            timeout=5.0,
        )
        assert r.status_code == 200, f"HTTPS {tls_label} failed: {r.status_code}"
        assert "strict-transport-security" not in {k.lower() for k in r.headers}, (
            f"HSTS must not be enabled for localhost! Headers: {dict(r.headers)}"
        )
        assert_security_headers(r, f"https-health-{tls_label}")

    # Также проверяем проксирование к API по HTTPS (ждём обновления DNS после рестарта catalog в GW-6)
    ctx_default = ssl.create_default_context(cafile=TLS_CERT_PATH)
    wait_until(
        "catalog reachable over TLS gateway",
        lambda: (
            httpx.get(
                f"{GATEWAY_TLS_URL}/products", verify=ctx_default, timeout=3.0
            ).status_code
            == 200
        ),
        timeout=15.0,
    )
    r_prod = httpx.get(
        f"{GATEWAY_TLS_URL}/products",
        verify=ctx_default,
        timeout=5.0,
    )
    assert r_prod.status_code == 200, (
        f"HTTPS /products failed: {r_prod.status_code} {r_prod.text}"
    )
    assert "strict-transport-security" not in {k.lower() for k in r_prod.headers}
    assert_security_headers(r_prod, "https-products")
    print("   OK: HTTPS TLS 1.2 & 1.3 verified without HSTS.")


def verify_storefront_port_3000() -> None:
    print(
        "-> [GW-9] Storefront port 3000: CSP, Referrer-Policy on /reset-password, internal 404, shared auth_limit"
    )
    with httpx.Client(timeout=5.0) as client:
        r_home = client.get(f"{GATEWAY_STOREFRONT_URL}/")
        assert r_home.status_code == 200, (
            f"Expected 200 on storefront /, got {r_home.status_code}"
        )
        csp = r_home.headers.get("content-security-policy", "")
        assert "script-src 'self'" in csp and "unsafe-inline" not in csp, (
            f"Unexpected CSP on storefront /: {csp!r}"
        )
        assert "img-src 'self' https:" in csp, (
            f"Missing img-src 'self' https: in CSP: {csp!r}"
        )
        assert r_home.headers.get("x-content-type-options") == "nosniff"
        assert r_home.headers.get("x-frame-options") == "DENY"

        r_reset = client.get(f"{GATEWAY_STOREFRONT_URL}/reset-password?token=test")
        assert r_reset.status_code == 200
        assert r_reset.headers.get("referrer-policy") == "no-referrer", (
            f"Expected no-referrer on /reset-password, got {r_reset.headers.get('referrer-policy')!r}"
        )

        # SPA fallback returns index.html for client routes after F5
        r_spa = client.get(f"{GATEWAY_STOREFRONT_URL}/catalog")
        assert r_spa.status_code == 200 and "text/html" in r_spa.headers.get(
            "content-type", ""
        )

        # Internal and metrics routes are blocked on port 3000 too
        for blocked_path in (
            "/internal",
            "/internal/users/1",
            "/api/internal",
            "/api/internal/users/1",
            "/api/internal%2fusers/1",
            "/metrics",
            "/api/metrics",
        ):
            r_blk = client.get(f"{GATEWAY_STOREFRONT_URL}{blocked_path}")
            assert r_blk.status_code == 404, (
                f"Expected 404 on port 3000 {blocked_path}, got {r_blk.status_code}"
            )

        # Shared auth_limit between prod port 80 and port 3000 despite spoofed XFF and X-Real-IP
        # Note: verify_rate_limit_and_xff_spoof already ran before this and exhausted auth_limit!
        r_shared_3000 = client.post(
            f"{GATEWAY_PROD_STOREFRONT_URL}/api/auth/login",
            json={"email": "ratelimit@example.com", "password": "wrong-password-123"},
            headers={
                "X-Forwarded-For": "198.51.100.77",
                "X-Real-IP": "203.0.113.88",
            },
        )
        assert r_shared_3000.status_code == 429, (
            f"Expected shared 429 on prod port 3000 /api/auth/login, got {r_shared_3000.status_code}"
        )
        assert r_shared_3000.headers.get("Retry-After") == "6", (
            f"Expected Retry-After: 6 on port 3000, got {r_shared_3000.headers.get('Retry-After')!r}"
        )
    print(
        "   OK: Port 3000 CSP, no-referrer, internal 404, SPA fallback, and shared auth_limit verified."
    )


def main() -> None:
    wait_until(
        "gateway ready",
        lambda: (
            httpx.get(f"{GATEWAY_URL}/gateway/health", timeout=2.0).status_code == 200
        ),
    )
    verify_request_id()
    verify_internal_blocked()
    verify_cors()
    verify_body_limit_413()
    verify_stripe_webhook()
    verify_upstream_down_and_gateway_health()
    verify_tls_https()
    verify_rate_limit_and_xff_spoof()
    verify_storefront_port_3000()
    print("\nSUCCESS: All Stage 2 Gateway E2E checks PASSED!")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
