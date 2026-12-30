"""Изолированная E2E-проверка мониторинга (Этап 4: Prometheus, Alertmanager, Grafana, RabbitMQ, PostgreSQL, outbox, scaling)."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from typing import Any

import httpx
from e2e_common import (
    DEFAULT_SHIPPING_ADDRESS as SHIPPING_ADDRESS,
)
from e2e_common import (
    GATEWAY_URL,
    ROOT_DIR,
    sign_stripe_event,
)
from e2e_common import (
    MAILPIT_API_URL as MAILPIT_URL,
)
from e2e_common import (
    compose_cmd as _compose_cmd,
)
from e2e_common import (
    register_and_login as _register_and_login,
)
from e2e_common import (
    wait_until as _wait_until,
)

COMPOSE_PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "commerce-monitoring-e2e")
OBS_COMPOSE_FILE = str(ROOT_DIR / "compose.observability.yaml")
SCALE_COMPOSE_FILE = os.environ.get("MONITORING_SCALE_COMPOSE_FILE", "")
GRAFANA_URL = os.environ.get("GRAFANA_URL", "http://127.0.0.1:53000")
GRAFANA_USER = os.environ.get("GRAFANA_ADMIN_USER", "admin")
GRAFANA_PASSWORD = os.environ["GRAFANA_ADMIN_PASSWORD"]

EXPECTED_JOBS = {
    "prometheus",
    "users",
    "catalog",
    "cart",
    "orders",
    "payments",
    "orders-outbox",
    "orders-payment-consumer",
    "payments-outbox",
    "users-outbox",
    "catalog-user-consumer",
    "notifications",
    "rabbitmq",
    "postgres-exporter",
}
FORBIDDEN_LABELS = {"user_id", "order_id", "request_id", "email"}
EXCLUDED_ROUTES = {"/metrics", "/health", "/health/live", "/health/ready"}


def compose_cmd(
    *args: str, capture_output: bool = False
) -> subprocess.CompletedProcess[str]:
    extras = [OBS_COMPOSE_FILE]
    if SCALE_COMPOSE_FILE:
        extras.append(SCALE_COMPOSE_FILE)
    return _compose_cmd(
        COMPOSE_PROJECT,
        *args,
        extra_files=tuple(extras),
        capture_output=capture_output,
    )


def wait_until(desc: str, fn: Any, timeout: float = 60.0, interval: float = 1.0) -> Any:
    return _wait_until(desc, fn, timeout_seconds=timeout, poll_interval=interval)


def prom_get(client: httpx.Client, path: str, **params: str) -> dict[str, Any]:
    resp = client.get(
        f"{GRAFANA_URL}/api/datasources/proxy/uid/prometheus/api/v1/{path}",
        params=params,
        auth=(GRAFANA_USER, GRAFANA_PASSWORD),
        timeout=15.0,
    )
    resp.raise_for_status()
    payload = resp.json()
    assert payload.get("status") == "success", f"Prometheus API error: {payload}"
    return dict(payload.get("data", {}))


def prom_query(client: httpx.Client, expr: str) -> list[dict[str, Any]]:
    data = prom_get(client, "query", query=expr)
    return list(data.get("result", []))


def prom_value(client: httpx.Client, expr: str) -> float | None:
    results = prom_query(client, expr)
    if not results:
        return None
    return float(results[0]["value"][1])


def prom_targets(client: httpx.Client) -> list[dict[str, Any]]:
    data = prom_get(client, "targets")
    return list(data.get("activeTargets", []))


def prom_alerts(client: httpx.Client) -> list[dict[str, Any]]:
    data = prom_get(client, "alerts")
    return list(data.get("alerts", []))


def mailpit_messages(client: httpx.Client) -> list[dict[str, Any]]:
    resp = client.get(f"{MAILPIT_URL}/api/v1/messages", timeout=10.0)
    resp.raise_for_status()
    return list(resp.json().get("messages", []))


def register_and_login(
    client: httpx.Client, email: str, password: str
) -> tuple[int, str]:
    return _register_and_login(email, password, gateway_url=GATEWAY_URL, client=client)


def verify_grafana_and_gateway_metrics_block(client: httpx.Client) -> None:
    print(
        "-> [MON-1] Grafana provisioning & gateway /metrics block (404 JSON)"
    )
    assert client.get(f"{GRAFANA_URL}/api/search").status_code == 401
    assert client.get(f"{GRAFANA_URL}/api/datasources").status_code == 401

    ds_resp = client.get(
        f"{GRAFANA_URL}/api/datasources",
        auth=(GRAFANA_USER, GRAFANA_PASSWORD),
    )
    assert ds_resp.status_code == 200, ds_resp.text
    assert any(
        ds.get("uid") == "prometheus" and ds.get("type") == "prometheus"
        for ds in ds_resp.json()
    ), f"Prometheus datasource missing: {ds_resp.text}"

    dash_resp = client.get(
        f"{GRAFANA_URL}/api/dashboards/uid/ecommerce-monitoring",
        auth=(GRAFANA_USER, GRAFANA_PASSWORD),
    )
    assert dash_resp.status_code == 200, dash_resp.text
    assert dash_resp.json().get("dashboard", {}).get("uid") == "ecommerce-monitoring"

    for blocked_path in ("/metrics", "/metrics/test"):
        r = client.get(f"{GATEWAY_URL}{blocked_path}")
        assert r.status_code == 404, f"{blocked_path} returned {r.status_code}: {r.text}"
        assert r.json().get("detail", {}).get("code") == "NOT_FOUND", r.text

    print("   OK: Grafana provisioned Prometheus datasource/dashboard; /metrics blocked by gateway.")


def verify_all_targets_and_scaling(client: httpx.Client) -> None:
    print(
        "-> [MON-2] All Prometheus targets UP (including 2 catalog replicas), pg_up==1, RabbitMQ queues"
    )

    def _all_targets_up() -> list[dict[str, Any]] | None:
        targets = prom_targets(client)
        if not targets:
            return None
        down = [t for t in targets if t.get("health") != "up"]
        jobs = {t.get("labels", {}).get("job") for t in targets}
        catalog_instances = {
            t.get("labels", {}).get("instance")
            for t in targets
            if t.get("labels", {}).get("job") == "catalog" and t.get("health") == "up"
        }
        if not down and EXPECTED_JOBS.issubset(jobs) and len(catalog_instances) == 2:
            return targets
        return None

    targets = wait_until("all Prometheus targets up + 2 catalog replicas", _all_targets_up, timeout=60.0)
    catalog_instances = sorted(
        {
            t.get("labels", {}).get("instance")
            for t in targets
            if t.get("labels", {}).get("job") == "catalog"
        }
    )

    wait_until(
        "pg_up == 1",
        lambda: prom_value(client, "pg_up") == 1.0,
        timeout=30.0,
    )
    wait_until(
        "rabbitmq queue metrics present",
        lambda: bool(prom_query(client, "rabbitmq_queue_messages")),
        timeout=30.0,
    )
    print(
        f"   OK: {len(targets)} targets UP; catalog replicas={catalog_instances}; pg_up=1; RabbitMQ queue metrics present."
    )


def main() -> None:
    suffix = uuid.uuid4().hex[:8]
    test_password = f"Stage4MonSecret!{suffix}"
    seller_email = f"stage4_seller_{suffix}@example.com"
    buyer_email = f"stage4_buyer_{suffix}@example.com"

    with httpx.Client(timeout=15.0) as client:
        wait_until(
            "gateway ready",
            lambda: client.get(f"{GATEWAY_URL}/gateway/health").status_code == 200,
        )
        wait_until(
            "grafana ready",
            lambda: client.get(f"{GRAFANA_URL}/api/health").status_code == 200,
        )

        verify_grafana_and_gateway_metrics_block(client)
        verify_all_targets_and_scaling(client)

        print("-> [MON-3] Purchase flow increments orders API & worker metrics")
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
                "title": f"MonItem-{suffix}",
                "price_minor": 2100,
                "currency": "EUR",
                "stock": 10,
                "active": True,
            },
        )
        assert r_prod.status_code == 201, r_prod.text
        prod_id = r_prod.json()["id"]

        assert (
            client.put(
                f"{GATEWAY_URL}/cart/items/{prod_id}",
                headers=buyer_headers,
                json={"quantity": 1},
            ).status_code
            == 200
        )
        r_order = client.post(
            f"{GATEWAY_URL}/orders",
            headers={**buyer_headers, "Idempotency-Key": str(uuid.uuid4())},
            json={"shipping_address": SHIPPING_ADDRESS},
        )
        assert r_order.status_code == 201, r_order.text
        order_data = r_order.json()
        order_id = order_data["id"]

        r_cs = client.post(
            f"{GATEWAY_URL}/orders/{order_id}/checkout-session",
            headers=buyer_headers,
        )
        assert r_cs.status_code == 200, r_cs.text
        session_id = r_cs.json()["session_id"]

        wh_payload = {
            "id": f"evt_mon1_{uuid.uuid4().hex[:12]}",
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
        assert (
            client.post(
                f"{GATEWAY_URL}/webhooks/stripe",
                content=wh_body,
                headers={"Content-Type": "application/json", "Stripe-Signature": wh_sig},
            ).status_code
            == 200
        )

        wait_until(
            "order #1 transitioned to paid",
            lambda: (
                client.get(f"{GATEWAY_URL}/orders/{order_id}", headers=buyer_headers)
                .json()
                .get("status")
                == "paid"
            ),
        )
        wait_until(
            "order #1 notification delivered",
            lambda: any(
                str(order_id) in (m.get("Subject") or "")
                for m in mailpit_messages(client)
            ),
        )

        wait_until(
            "orders API metrics recorded",
            lambda: (
                (prom_value(client, 'sum(http_requests_total{service="orders",method="POST",route="/orders"})') or 0) >= 1
                and (prom_value(client, 'sum(http_request_duration_seconds_count{service="orders",method="POST",route="/orders"})') or 0) >= 1
            ),
            timeout=30.0,
        )
        for svc, worker in (
            ("orders", "outbox"),
            ("payments", "outbox"),
            ("orders", "payment-consumer"),
            ("notifications", "consumer"),
            ("notifications", "delivery-worker"),
        ):
            wait_until(
                f"worker_events_processed_total for {svc}/{worker}",
                lambda s=svc, w=worker: (
                    prom_value(
                        client,
                        f'sum(worker_events_processed_total{{service="{s}",worker="{w}"}})',
                    )
                    or 0
                )
                >= 1,
                timeout=30.0,
            )
        wait_until(
            "worker_last_success_timestamp_seconds for all 6 workers",
            lambda: len(prom_query(client, "worker_last_success_timestamp_seconds")) >= 7,
            timeout=30.0,
        )
        print("   OK: orders API and worker metrics increased after purchase flow.")

        print("-> [MON-4] Checking route template cardinality & forbidden labels")
        client.get(f"{GATEWAY_URL}/products/{prod_id}")
        client.get(f"{GATEWAY_URL}/products/999991")
        client.get(f"{GATEWAY_URL}/products/999992")
        client.get(f"{GATEWAY_URL}/orders/{order_id}", headers=buyer_headers)
        client.get(f"{GATEWAY_URL}/orders/888881", headers=buyer_headers)
        client.get(f"{GATEWAY_URL}/orders/888882", headers=buyer_headers)
        client.get(f"{GATEWAY_URL}/orders/888881/nope-a", headers=buyer_headers)
        client.get(f"{GATEWAY_URL}/orders/888882/nope-b", headers=buyer_headers)

        def _routes_checked() -> bool:
            series = prom_query(client, "http_requests_total")
            routes_by_service = {
                (s["metric"].get("service"), s["metric"].get("route")) for s in series
            }
            return (
                ("catalog", "/products/{product_id}") in routes_by_service
                and ("orders", "/orders/{order_id}") in routes_by_service
                and ("orders", "unmatched") in routes_by_service
            )

        wait_until("route templates scraped in Prometheus", _routes_checked, timeout=30.0)
        for metric_name in (
            "http_requests_total",
            "http_request_errors_total",
            "http_request_duration_seconds_count",
        ):
            series = prom_query(client, metric_name)
            for sample in series:
                labels = sample.get("metric", {})
                assert not (set(labels.keys()) & FORBIDDEN_LABELS), (
                    f"Forbidden label in {metric_name}: {labels}"
                )
                route = labels.get("route", "")
                assert route not in EXCLUDED_ROUTES, (
                    f"Excluded path leaked into {metric_name}: {labels}"
                )
                for raw_id in (
                    str(prod_id),
                    str(order_id),
                    "999991",
                    "999992",
                    "888881",
                    "888882",
                    "nope-a",
                    "nope-b",
                ):
                    assert raw_id not in route, (
                        f"Raw ID {raw_id!r} leaked into route label: {labels}"
                    )
        print("   OK: route labels use templates/unmatched; no raw IDs, forbidden labels, or /health|/metrics.")

        print("-> [MON-5] Stopping RabbitMQ grows outbox metrics; starting drains them")
        assert (
            client.put(
                f"{GATEWAY_URL}/cart/items/{prod_id}",
                headers=buyer_headers,
                json={"quantity": 1},
            ).status_code
            == 200
        )
        r_order2 = client.post(
            f"{GATEWAY_URL}/orders",
            headers={**buyer_headers, "Idempotency-Key": str(uuid.uuid4())},
            json={"shipping_address": SHIPPING_ADDRESS},
        )
        assert r_order2.status_code == 201, r_order2.text
        order2_data = r_order2.json()
        order2_id = order2_data["id"]

        r_cs2 = client.post(
            f"{GATEWAY_URL}/orders/{order2_id}/checkout-session",
            headers=buyer_headers,
        )
        assert r_cs2.status_code == 200, r_cs2.text
        session2_id = r_cs2.json()["session_id"]

        compose_cmd("stop", "rabbitmq")
        try:
            wh2_payload = {
                "id": f"evt_mon2_{uuid.uuid4().hex[:12]}",
                "type": "checkout.session.completed",
                "livemode": False,
                "data": {
                    "object": {
                        "id": session2_id,
                        "livemode": False,
                        "payment_status": "paid",
                        "amount_total": order2_data["total_minor"],
                        "currency": "eur",
                        "client_reference_id": str(order2_id),
                        "metadata": {"order_id": str(order2_id)},
                    }
                },
            }
            wh2_body, wh2_sig = sign_stripe_event(wh2_payload)
            assert (
                client.post(
                    f"{GATEWAY_URL}/webhooks/stripe",
                    content=wh2_body,
                    headers={
                        "Content-Type": "application/json",
                        "Stripe-Signature": wh2_sig,
                    },
                ).status_code
                == 200
            )
            wait_until(
                "payments outbox pending count and age grow while RabbitMQ stopped",
                lambda: (
                    (prom_value(client, 'outbox_pending_events{service="payments"}') or 0) >= 1
                    and (prom_value(client, 'outbox_oldest_pending_age_seconds{service="payments"}') or 0) > 0
                ),
                timeout=30.0,
            )
        finally:
            compose_cmd("start", "rabbitmq")

        wait_until(
            "order #2 transitioned to paid after RabbitMQ restart",
            lambda: (
                client.get(f"{GATEWAY_URL}/orders/{order2_id}", headers=buyer_headers)
                .json()
                .get("status")
                == "paid"
            ),
            timeout=60.0,
        )
        wait_until(
            "payments outbox drained to 0 after RabbitMQ restart",
            lambda: (
                prom_value(client, 'outbox_pending_events{service="payments"}') == 0.0
                and prom_value(client, 'outbox_oldest_pending_age_seconds{service="payments"}') == 0.0
            ),
            timeout=30.0,
        )
        print("   OK: outbox grew while RabbitMQ stopped and drained cleanly after start.")

        print("-> [MON-6] Stopping cart triggers ServiceDown alert & Mailpit email; starting resolves both")
        seen_msg_ids = {m["ID"] for m in mailpit_messages(client)}
        compose_cmd("stop", "cart")
        try:
            wait_until(
                "ServiceDown alert firing for cart in Prometheus",
                lambda: any(
                    a.get("labels", {}).get("alertname") == "ServiceDown"
                    and a.get("labels", {}).get("job") == "cart"
                    and a.get("state") == "firing"
                    for a in prom_alerts(client)
                ),
                timeout=45.0,
            )

            def _find_firing_email() -> str | None:
                for m in mailpit_messages(client):
                    if m["ID"] in seen_msg_ids:
                        continue
                    subj = (m.get("Subject") or "").lower()
                    if "servicedown" in subj and "cart" in subj and "firing" in subj:
                        return str(m["ID"])
                return None

            try:
                firing_msg_id = wait_until(
                    "ServiceDown firing email delivered to Mailpit",
                    _find_firing_email,
                    timeout=45.0,
                )
            except AssertionError as exc:
                subjects = [m.get("Subject") for m in mailpit_messages(client)]
                alerts_now = [
                    (a.get("state"), a.get("labels")) for a in prom_alerts(client)
                ]
                raise AssertionError(
                    f"{exc}; mailpit_subjects={subjects}; alerts={alerts_now}; up_cart={prom_query(client, 'up{job=\"cart\"}')}"
                ) from exc
            seen_msg_ids.add(firing_msg_id)
        finally:
            compose_cmd("start", "cart")

        wait_until(
            "cart target up again",
            lambda: prom_value(client, 'up{job="cart"}') == 1.0,
            timeout=45.0,
        )
        wait_until(
            "ServiceDown alert for cart no longer firing",
            lambda: not any(
                a.get("labels", {}).get("alertname") == "ServiceDown"
                and a.get("labels", {}).get("job") == "cart"
                and a.get("state") == "firing"
                for a in prom_alerts(client)
            ),
            timeout=45.0,
        )

        def _find_resolved_email() -> str | None:
            for m in mailpit_messages(client):
                if m["ID"] in seen_msg_ids:
                    continue
                subj = (m.get("Subject") or "").lower()
                if "servicedown" in subj and "cart" in subj and "resolved" in subj:
                    return str(m["ID"])
            return None

        wait_until(
            "ServiceDown resolved email delivered to Mailpit",
            _find_resolved_email,
            timeout=60.0,
        )
        print("   OK: ServiceDown fired & resolved in Prometheus and Mailpit.")

        print("-> [MON-7] Store continues working when Prometheus and Grafana are stopped")
        compose_cmd("stop", "prometheus", "grafana")
        try:
            assert (
                client.put(
                    f"{GATEWAY_URL}/cart/items/{prod_id}",
                    headers=buyer_headers,
                    json={"quantity": 1},
                ).status_code
                == 200
            )
            r_order3 = client.post(
                f"{GATEWAY_URL}/orders",
                headers={**buyer_headers, "Idempotency-Key": str(uuid.uuid4())},
                json={"shipping_address": SHIPPING_ADDRESS},
            )
            assert r_order3.status_code == 201, (
                f"Order failed while Prometheus & Grafana stopped: {r_order3.status_code} {r_order3.text}"
            )
        finally:
            compose_cmd("start", "prometheus", "grafana")
        print("   OK: Order succeeded with Prometheus and Grafana stopped.")

    print("\nSUCCESS: All Stage 4 Monitoring E2E checks PASSED!")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
