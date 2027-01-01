"""Unit-тесты CLI инструмента scripts/dlq_tool.py (просмотр, маскирование ПДн, confirm перед ack)."""

from __future__ import annotations

import datetime
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pika
import pika.exceptions
import pytest

_TOOL_PATH = Path(__file__).resolve().parents[3] / "scripts" / "dlq_tool.py"
_SPEC = importlib.util.spec_from_file_location("dlq_tool", _TOOL_PATH)
assert _SPEC and _SPEC.loader
dlq_tool = importlib.util.module_from_spec(_SPEC)
sys.modules["dlq_tool"] = dlq_tool
_SPEC.loader.exec_module(dlq_tool)


def test_resolve_queues_and_pii_masking() -> None:
    assert dlq_tool.resolve_queues("notifications", None) == (
        "notifications.events.dlq",
        "notifications.events",
    )
    assert dlq_tool.resolve_queues("catalog", None) == (
        "catalog.user_events.dlq",
        "catalog.user_events",
    )
    assert dlq_tool.resolve_queues("custom.dlq", None) == ("custom.dlq", "custom")
    assert dlq_tool.resolve_queues("custom.dlq.backup", None, require_target=False) == (
        "custom.dlq.backup",
        "",
    )
    with pytest.raises(ValueError, match="Cannot infer target queue"):
        dlq_tool.resolve_queues("custom.dlq.backup", None, require_target=True)

    masked = dlq_tool.mask_payload(
        {
            "event_id": "evt-1",
            "customer_email": "alice.smith@example.com",
            "customer_phone": "+359888123456",
            "recipient_name": "Alice Smith",
            "address_line1": "ul. Vitosha 1",
            "note": "Authorization: Bearer my.secret.token mail=bob@example.com",
        }
    )
    dumped = json.dumps(masked)
    for raw in (
        "alice.smith@example.com",
        "bob@example.com",
        "+359888123456",
        "Alice Smith",
        "ul. Vitosha 1",
        "my.secret.token",
    ):
        assert raw not in dumped
    assert "a***@example.com" in dumped


def test_inspect_mode_never_acks_messages() -> None:
    body = json.dumps(
        {
            "event_id": "evt-42",
            "customer_email": "secret@example.com",
            "customer_phone": "+359888111222",
        }
    ).encode("utf-8")
    consume_ch = MagicMock()
    consume_ch.basic_get.side_effect = [
        (
            SimpleNamespace(delivery_tag=1),
            SimpleNamespace(
                message_id="evt-42",
                type="order.paid",
                headers={
                    "x-request-id": "req-12345678",
                    "x-death": [
                        {
                            "reason": "rejected",
                            "queue": "notifications.events",
                            "time": datetime.datetime(2026, 12, 30, 12, 0, 0),
                            "raw_note": b"bob@example.com",
                        }
                    ],
                },
            ),
            body,
        ),
        (None, None, None),
    ]

    items = dlq_tool.inspect_dlq(consume_ch, "notifications.events.dlq", limit=5)
    assert len(items) == 1
    assert consume_ch.basic_ack.call_count == 0
    dumped = json.dumps(items)
    assert "secret@example.com" not in dumped
    assert "bob@example.com" not in dumped
    assert "+359888111222" not in dumped
    assert "2026-12-30T12:00:00" in dumped


def test_replay_acks_only_after_publisher_confirm_and_applies_overrides() -> None:
    raw_body = json.dumps(
        {"event_id": "evt-9", "event_type": "user.blocked", "user_id": 7}
    ).encode("utf-8")
    consume_ch = MagicMock()
    publish_ch = MagicMock()
    consume_ch.basic_get.side_effect = [
        (
            SimpleNamespace(delivery_tag=11),
            SimpleNamespace(
                message_id="evt-9",
                type="user.blocked",
                content_type="application/json",
                headers={"x-request-id": "req-abc12345"},
            ),
            raw_body,
        ),
    ]

    order: list[str] = []
    publish_ch.basic_publish.side_effect = lambda **_kw: order.append("publish")
    consume_ch.basic_ack.side_effect = lambda **_kw: order.append("ack")

    res = dlq_tool.replay_dlq(
        consume_ch,
        publish_ch,
        "catalog.user_events.dlq",
        "catalog.user_events",
        limit=1,
        overrides={"occurred_at": "2026-12-30T12:00:00Z"},
    )
    assert res["replayed"] == 1
    publish_ch.confirm_delivery.assert_called_once()
    assert order == ["publish", "ack"]
    pub_kwargs = publish_ch.basic_publish.call_args.kwargs
    assert pub_kwargs["mandatory"] is True
    assert pub_kwargs["routing_key"] == "catalog.user_events"
    assert pub_kwargs["properties"].headers["x-dlq-replayed"] is True
    assert pub_kwargs["properties"].headers["x-request-id"] == "req-abc12345"
    assert json.loads(pub_kwargs["body"].decode("utf-8"))["occurred_at"] == (
        "2026-12-30T12:00:00Z"
    )


def test_replay_does_not_ack_when_publish_fails() -> None:
    raw_body = json.dumps({"event_id": "evt-fail"}).encode("utf-8")
    consume_ch = MagicMock()
    publish_ch = MagicMock()
    consume_ch.basic_get.return_value = (
        SimpleNamespace(delivery_tag=99),
        SimpleNamespace(
            message_id="evt-fail",
            type="order.paid",
            content_type="application/json",
            headers={},
        ),
        raw_body,
    )
    publish_ch.basic_publish.side_effect = pika.exceptions.UnroutableError([])

    with pytest.raises(pika.exceptions.UnroutableError):
        dlq_tool.replay_dlq(
            consume_ch,
            publish_ch,
            "notifications.events.dlq",
            "notifications.events",
            limit=1,
        )
    assert consume_ch.basic_ack.call_count == 0
