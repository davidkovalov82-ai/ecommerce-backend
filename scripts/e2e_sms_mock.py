"""Лек HTTP сървър, симулиращ Twilio Messages API за изолирани E2E тестове без плащания."""

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

_LOCK = threading.Lock()
_SENT_MESSAGES: list[dict[str, str]] = []
_FAIL_ONCE_STATUS: int | None = None
_FAIL_ONCE_CODE: int | None = None
_FORCE_STATUS: int | None = None
_FORCE_CODE: int | None = None


class _TwilioMockHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def _write_json(self, status_code: int, payload: dict[str, object]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._write_json(200, {"status": "ok"})
            return
        if self.path == "/_sent":
            with _LOCK:
                snapshot = list(_SENT_MESSAGES)
            self._write_json(200, {"messages": snapshot})
            return
        self._write_json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        global _FAIL_ONCE_STATUS, _FAIL_ONCE_CODE, _FORCE_STATUS, _FORCE_CODE

        content_length = int(self.headers.get("Content-Length", "0"))
        body_raw = self.rfile.read(content_length).decode("utf-8")

        if self.path == "/_control":
            data = json.loads(body_raw or "{}")
            with _LOCK:
                if data.get("reset"):
                    _FAIL_ONCE_STATUS = None
                    _FAIL_ONCE_CODE = None
                    _FORCE_STATUS = None
                    _FORCE_CODE = None
                if "fail_once_status" in data:
                    _FAIL_ONCE_STATUS = data["fail_once_status"]
                    _FAIL_ONCE_CODE = data.get("error_code")
                if "status_code" in data:
                    _FORCE_STATUS = data["status_code"]
                    _FORCE_CODE = data.get("error_code")
            self._write_json(200, {"status": "ok"})
            return

        if not self.path.startswith("/2010-04-01/Accounts/") or not self.path.endswith(
            "/Messages.json"
        ):
            self._write_json(404, {"error": "not_found"})
            return

        with _LOCK:
            if _FAIL_ONCE_STATUS is not None:
                sc = _FAIL_ONCE_STATUS
                ec = _FAIL_ONCE_CODE
                _FAIL_ONCE_STATUS = None
                _FAIL_ONCE_CODE = None
                payload: dict[str, object] = {"message": "simulated transient failure"}
                if ec is not None:
                    payload["code"] = ec
                self._write_json(sc, payload)
                return
            if _FORCE_STATUS is not None:
                sc = _FORCE_STATUS
                ec = _FORCE_CODE
                payload = {"message": "simulated permanent failure"}
                if ec is not None:
                    payload["code"] = ec
                self._write_json(sc, payload)
                return

        form = parse_qs(body_raw)

        sid = f"SM_MOCK_{uuid.uuid4().hex[:20]}"
        record = {
            "sid": sid,
            "to": (form.get("To") or [""])[0],
            "from": (form.get("From") or [""])[0],
            "body": (form.get("Body") or [""])[0],
            "idempotency_key": self.headers.get("Idempotency-Key", ""),
            "status": "queued",
        }
        with _LOCK:
            _SENT_MESSAGES.append(record)

        self._write_json(201, {"sid": sid, "status": "queued"})


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", 8080), _TwilioMockHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
