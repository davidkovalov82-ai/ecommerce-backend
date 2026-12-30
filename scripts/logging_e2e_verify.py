"""Изолированная E2E-проверка централизованных логов (Этап 3: JSON, request_id, маскирование, Loki/Alloy/Grafana)."""

import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

ROOT_DIR = Path(__file__).resolve().parent.parent
COMPOSE_PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "commerce-logging-e2e")
COMPOSE_ENV_FILE = str(ROOT_DIR / "e2e.env")
COMPOSE_FILES = [
    str(ROOT_DIR / "compose.yaml"),
    str(ROOT_DIR / "compose.e2e.yaml"),
    str(ROOT_DIR / "compose.observability.yaml"),
]
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://127.0.0.1:58000")
GRAFANA_URL = os.environ.get("GRAFANA_URL", "http://127.0.0.1:53000")
GRAFANA_USER = os.environ.get("GRAFANA_ADMIN_USER", "admin")
GRAFANA_PASSWORD = os.environ["GRAFANA_ADMIN_PASSWORD"]
MAILPIT_URL = os.environ.get("MAILPIT_URL", "http://127.0.0.1:58025")
STRIPE_WEBHOOK_SECRET = "whsec_k4_e2e_secret_stripe_commerce_32_bytes_ok"

EXPECTED_SERVICES = {
    "gateway",
    "users",
    "catalog",
    "cart",
    "orders",
    "payments",
    "notifications",
}
ALLOWED_LABELS = {"service", "component", "level", "service_name"}
FORBIDDEN_LABELS = {"request_id", "user_id", "email", "order_id"}

SHIPPING_ADDRESS = {
    "recipient_name": "Ivan Petrov",
    "phone": "+359888776655",
    "country_code": "BG",
    "city": "Sofia",
    "postal_code": "1000",
    "address_line1": "ul. Graf Ignatiev 10",
}


def compose_cmd(
    *args: str, capture_output: bool = False
) -> subprocess.CompletedProcess[str]:
    cmd = ["docker", "compose", "-p", COMPOSE_PROJECT, "--env-file", COMPOSE_ENV_FILE]
    for f in COMPOSE_FILES:
        cmd.extend(["-f", f])
    cmd.extend(args)
    return subprocess.run(
        cmd,
        cwd=ROOT_DIR,
        capture_output=capture_output,
        text=True,
        check=True,
    )


def wait_until(desc: str, fn: Any, timeout: float = 45.0, interval: float = 1.0) -> Any:
    deadline = time.time() + timeout
    last_err: Exception | None = None
    while time.time() < deadline:
        try:
            res = fn()
            if res:
                return res
        except Exception as exc:  # noqa: BLE001
            last_err = exc
        time.sleep(interval)
    raise AssertionError(f"Timeout waiting for {desc}: {last_err}")


def sign_stripe_event(event_payload: dict[str, Any]) -> tuple[bytes, str]:
    body = json.dumps(event_payload).encode()
    ts = int(time.time())
    signed = f"{ts}.".encode() + body
    sig = hmac.new(STRIPE_WEBHOOK_SECRET.encode(), signed, hashlib.sha256).hexdigest()
    return body, f"t={ts},v1={sig}"


def loki_query(
    client: httpx.Client,
    query: str,
    *,
    limit: int = 1000,
) -> list[tuple[dict[str, str], str]]:
    now_ns = int(time.time() * 1e9)
    start_ns = now_ns - int(3600 * 1e9)
    resp = client.get(
        f"{GRAFANA_URL}/api/datasources/proxy/uid/loki/loki/api/v1/query_range",
        params={
            "query": query,
            "start": str(start_ns),
            "end": str(now_ns),
            "limit": str(limit),
            "direction": "backward",
        },
        auth=(GRAFANA_USER, GRAFANA_PASSWORD),
        timeout=15.0,
    )
    resp.raise_for_status()
    data = resp.json()
    entries: list[tuple[dict[str, str], str]] = []
    for stream in data.get("data", {}).get("result", []):
        labels = stream.get("stream", {})
        for _ts, line in stream.get("values", []):
            entries.append((labels, line))
    return entries


def loki_labels(client: httpx.Client) -> list[str]:
    resp = client.get(
        f"{GRAFANA_URL}/api/datasources/proxy/uid/loki/loki/api/v1/labels",
        auth=(GRAFANA_USER, GRAFANA_PASSWORD),
        timeout=10.0,
    )
    resp.raise_for_status()
    return list(resp.json().get("data", []))


def verify_grafana_auth_and_provisioning(client: httpx.Client) -> None:
    print("-> [LOG-1] Grafana auth enforcement & auto-provisioned datasource/dashboard")
    assert client.get(f"{GRAFANA_URL}/api/search").status_code == 401
    assert client.get(f"{GRAFANA_URL}/api/datasources").status_code == 401

    ds_resp = client.get(
        f"{GRAFANA_URL}/api/datasources",
        auth=(GRAFANA_USER, GRAFANA_PASSWORD),
    )
    assert ds_resp.status_code == 200, ds_resp.text
    assert any(
        ds.get("uid") == "loki" and ds.get("type") == "loki" for ds in ds_resp.json()
    ), f"Loki datasource missing: {ds_resp.text}"

    dash_resp = client.get(
        f"{GRAFANA_URL}/api/dashboards/uid/ecommerce-logs",
        auth=(GRAFANA_USER, GRAFANA_PASSWORD),
    )
    assert dash_resp.status_code == 200, dash_resp.text
    assert dash_resp.json().get("dashboard", {}).get("uid") == "ecommerce-logs"
    print(
        "   OK: Grafana blocks anonymous access; Loki datasource & dashboard provisioned."
    )


def register_and_login(
    client: httpx.Client, email: str, password: str
) -> tuple[int, str]:
    r_reg = client.post(
        f"{GATEWAY_URL}/users",
        json={"email": email, "password": password},
    )
    assert r_reg.status_code == 201, (
        f"Register failed: {r_reg.status_code} {r_reg.text}"
    )
    user_id = r_reg.json()["id"]
    r_login = client.post(
        f"{GATEWAY_URL}/auth/login",
        json={"email": email, "password": password},
    )
    assert r_login.status_code == 200, (
        f"Login failed: {r_login.status_code} {r_login.text}"
    )
    return user_id, r_login.json()["access_token"]


def main() -> None:
    suffix = uuid.uuid4().hex[:8]
    test_password = f"Stage3LogSecret!{suffix}"
    seller_email = f"stage3_seller_{suffix}@example.com"
    buyer_email = f"stage3_buyer_{suffix}@example.com"
    rid_order = f"req-order-{suffix}-trace1"
    rid_after_loki = f"req-after-{suffix}-trace3"

    with httpx.Client(timeout=15.0) as client:
        wait_until(
            "gateway ready",
            lambda: client.get(f"{GATEWAY_URL}/gateway/health").status_code == 200,
        )
        wait_until(
            "grafana ready",
            lambda: client.get(f"{GRAFANA_URL}/api/health").status_code == 200,
        )
        verify_grafana_auth_and_provisioning(client)

        print("-> [LOG-2] Running full purchase flow with custom X-Request-IDs")
        _seller_id, seller_token = register_and_login(
            client, seller_email, test_password
        )
        _buyer_id, buyer_token = register_and_login(client, buyer_email, test_password)
        seller_headers = {"Authorization": f"Bearer {seller_token}"}
        buyer_headers = {"Authorization": f"Bearer {buyer_token}"}

        r_prod = client.post(
            f"{GATEWAY_URL}/products",
            headers=seller_headers,
            json={
                "title": f"LogTraceItem-{suffix}",
                "price_minor": 1900,
                "currency": "EUR",
                "stock": 5,
                "active": True,
            },
        )
        assert r_prod.status_code == 201, r_prod.text
        prod_id = r_prod.json()["id"]

        r_cart = client.put(
            f"{GATEWAY_URL}/cart/items/{prod_id}",
            headers=buyer_headers,
            json={"quantity": 1},
        )
        assert r_cart.status_code == 200, r_cart.text

        # Создание заказа с заданным X-Request-ID (gateway -> orders -> catalog + cart + orders-outbox)
        r_order = client.post(
            f"{GATEWAY_URL}/orders",
            headers={
                **buyer_headers,
                "Idempotency-Key": str(uuid.uuid4()),
                "X-Request-ID": rid_order,
            },
            json={"shipping_address": SHIPPING_ADDRESS},
        )
        assert r_order.status_code == 201, r_order.text
        order_data = r_order.json()
        order_id = order_data["id"]

        # Оплата с тем же X-Request-ID (gateway -> payments/api -> payments/outbox -> orders/payment-consumer -> orders/outbox -> notifications/worker)
        r_cs = client.post(
            f"{GATEWAY_URL}/orders/{order_id}/checkout-session",
            headers={**buyer_headers, "X-Request-ID": rid_order},
        )
        assert r_cs.status_code == 200, r_cs.text
        session_id = r_cs.json()["session_id"]

        wh_payload = {
            "id": f"evt_log_{uuid.uuid4().hex[:12]}",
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
        wh_body, wh_sig = sign_stripe_event(wh_payload)
        r_wh = client.post(
            f"{GATEWAY_URL}/webhooks/stripe",
            content=wh_body,
            headers={
                "Content-Type": "application/json",
                "Stripe-Signature": wh_sig,
                "X-Request-ID": rid_order,
            },
        )
        assert r_wh.status_code == 200, r_wh.text

        wait_until(
            "order transitioned to paid",
            lambda: (
                client.get(f"{GATEWAY_URL}/orders/{order_id}", headers=buyer_headers)
                .json()
                .get("status")
                == "paid"
            ),
        )
        wait_until(
            "notification delivered to Mailpit",
            lambda: any(
                f"#{order_id}" in (m.get("Subject") or "")
                or str(order_id) in (m.get("Subject") or "")
                for m in client.get(f"{MAILPIT_URL}/api/v1/messages")
                .json()
                .get("messages", [])
            ),
        )
        print(f"   OK: Order #{order_id} paid and notification sent.")

        print("-> [LOG-3] Verifying end-to-end request_id trace in Loki")
        last_seen_pairs: set[tuple[str, str]] = set()
        required_trace = {
            ("gateway", "nginx"),
            ("orders", "api"),
            ("catalog", "api"),
            ("payments", "api"),
            ("payments", "outbox"),
            ("orders", "payment-consumer"),
            ("orders", "outbox"),
            ("notifications", "worker"),
        }

        def _order_trace_complete() -> set[tuple[str, str]] | None:
            entries = loki_query(client, f'{{service=~".+"}} |= "{rid_order}"')
            pairs: set[tuple[str, str]] = set()
            for _lbls, line in entries:
                obj = json.loads(line)
                if obj.get("request_id") == rid_order:
                    pairs.add((obj["service"], obj["component"]))
            last_seen_pairs.clear()
            last_seen_pairs.update(pairs)
            if required_trace.issubset(pairs):
                return pairs
            return None

        try:
            order_pairs = wait_until(
                f"rid_order across {sorted(required_trace)} in Loki",
                _order_trace_complete,
                timeout=60.0,
            )
        except AssertionError as exc:
            missing = sorted(required_trace - last_seen_pairs)
            raise AssertionError(
                f"{exc}; seen={sorted(last_seen_pairs)}; missing={missing}"
            ) from exc
        print(f"   OK: rid_order found in Loki components: {sorted(order_pairs)}")

        print(
            "-> [LOG-4] Verifying all 6 services + gateway JSON format, labels & no secret leaks"
        )

        def _all_services_present() -> list[tuple[dict[str, str], str]] | None:
            entries = loki_query(client, '{service=~".+"}', limit=2000)
            seen = {lbls.get("service") for lbls, _line in entries}
            if EXPECTED_SERVICES.issubset(seen):
                return entries
            return None

        all_entries = wait_until(
            "all 6 services + gateway present in Loki",
            _all_services_present,
            timeout=60.0,
        )
        for lbls, line in all_entries:
            obj = json.loads(line)
            for key in (
                "timestamp",
                "level",
                "service",
                "component",
                "message",
                "request_id",
            ):
                assert key in obj, (
                    f"Missing field {key!r} in log line from {lbls}: {line}"
                )
            for forbidden_secret in (
                test_password,
                seller_token,
                buyer_token,
                seller_email,
                buyer_email,
            ):
                assert forbidden_secret not in line, (
                    f"Sensitive value leaked in Loki log for {lbls}: {line[:200]}"
                )

        labels = set(loki_labels(client))
        assert not (labels & FORBIDDEN_LABELS), (
            f"High-cardinality/forbidden labels found in Loki: {labels & FORBIDDEN_LABELS}"
        )
        assert labels.issubset(ALLOWED_LABELS), (
            f"Unexpected labels in Loki: {labels - ALLOWED_LABELS}"
        )
        print(
            f"   OK: All 7 services valid JSON ({len(all_entries)} lines checked); labels={sorted(labels)}; no secret/PII leaks."
        )

        print(
            "-> [LOG-5] Store works when Loki is stopped; logs resume after Loki restarts"
        )
        compose_cmd("stop", "loki")
        try:
            r_cart2 = client.put(
                f"{GATEWAY_URL}/cart/items/{prod_id}",
                headers=buyer_headers,
                json={"quantity": 1},
            )
            assert r_cart2.status_code == 200, r_cart2.text
            r_order2 = client.post(
                f"{GATEWAY_URL}/orders",
                headers={
                    **buyer_headers,
                    "Idempotency-Key": str(uuid.uuid4()),
                    "X-Request-ID": f"req-noloki-{suffix}-1",
                },
                json={"shipping_address": SHIPPING_ADDRESS},
            )
            assert r_order2.status_code == 201, (
                f"Order failed while Loki stopped: {r_order2.status_code} {r_order2.text}"
            )
        finally:
            compose_cmd("start", "loki")

        wait_until(
            "Loki ready again via Grafana proxy",
            lambda: (
                client.get(
                    f"{GRAFANA_URL}/api/datasources/proxy/uid/loki/ready",
                    auth=(GRAFANA_USER, GRAFANA_PASSWORD),
                ).status_code
                == 200
            ),
            timeout=45.0,
        )
        r_after = client.get(
            f"{GATEWAY_URL}/products",
            headers={"X-Request-ID": rid_after_loki},
        )
        assert r_after.status_code == 200
        wait_until(
            "new logs arrive in Loki after restart",
            lambda: bool(
                loki_query(client, f'{{service="gateway"}} |= "{rid_after_loki}"')
            ),
            timeout=45.0,
        )
        print(
            "   OK: Order succeeded with Loki stopped; new logs arrived after Loki restart."
        )

    print("\nSUCCESS: All Stage 3 Centralized Logging E2E checks PASSED!")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
