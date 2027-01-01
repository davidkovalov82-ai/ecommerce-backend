"""Тесты SMTP TLS/STARTTLS, проверки сертификатов, авторизации и классификации ошибок."""

from __future__ import annotations

import base64
import datetime
import logging
import socketserver
import ssl
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any, Self

import pytest
from pydantic import ValidationError

from app import metrics
from app.config import WorkerSettings
from app.contracts import ValidatedEvent
from app.email_sender import EmailDeliveryError, EmailSender
from app.repository import NotificationRepository
from app.worker import DeliveryWorker


def _generate_smtp_cert(tmp_path: Path) -> tuple[Path, Path]:
    cert_path = tmp_path / "smtp.crt"
    key_path = tmp_path / "smtp.key"
    cfg_path = tmp_path / "openssl.cnf"
    cfg_path.write_text(
        "[req]\n"
        "distinguished_name = dn\n"
        "x509_extensions = v3_ext\n"
        "prompt = no\n"
        "[dn]\n"
        "CN = 127.0.0.1\n"
        "[v3_ext]\n"
        "basicConstraints = CA:TRUE\n"
        "subjectAltName = IP:127.0.0.1,DNS:localhost\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key_path),
            "-out",
            str(cert_path),
            "-days",
            "2",
            "-config",
            str(cfg_path),
        ],
        check=True,
        capture_output=True,
    )
    return cert_path, key_path


class _TestSmtpServer:
    def __init__(
        self,
        *,
        cert_path: Path,
        key_path: Path,
        implicit_tls: bool,
        username: str = "mailer",
        password: str = "super-smtp-secret-999",
        rcpt_code_sequence: list[int] | None = None,
    ) -> None:
        self.implicit_tls = implicit_tls
        self.username = username
        self.password = password
        self.rcpt_codes = list(rcpt_code_sequence or [])
        self.received_messages: list[str] = []
        self._lock = threading.Lock()
        self.ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ssl_ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))

        outer = self

        class _Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                sock = self.connection
                rfile = self.rfile
                wfile = self.wfile

                def _send(line: str) -> None:
                    wfile.write((line + "\r\n").encode("utf-8"))
                    wfile.flush()

                _send("220 localhost ESMTP ready")
                authenticated = False
                in_tls = outer.implicit_tls
                while True:
                    raw = rfile.readline()
                    if not raw:
                        break
                    cmd_line = raw.decode("utf-8", errors="replace").strip()
                    upper = cmd_line.upper()
                    if upper.startswith(("EHLO", "HELO")):
                        _send("250-localhost")
                        if not outer.implicit_tls and not in_tls:
                            _send("250-STARTTLS")
                        _send("250 AUTH PLAIN")
                    elif upper == "STARTTLS" and not outer.implicit_tls:
                        _send("220 Ready to start TLS")
                        sock = outer.ssl_ctx.wrap_socket(sock, server_side=True)
                        rfile = sock.makefile("rb")
                        wfile = sock.makefile("wb")
                        in_tls = True
                    elif upper.startswith("AUTH PLAIN"):
                        parts = cmd_line.split(" ", 2)
                        if len(parts) < 3:
                            _send("334 ")
                            token_b64 = rfile.readline().decode("utf-8").strip()
                        else:
                            token_b64 = parts[2].strip()
                        try:
                            decoded = base64.b64decode(token_b64).decode("utf-8")
                            _authz, user, pwd = decoded.split("\x00")
                        except Exception:  # noqa: BLE001
                            user, pwd = "", ""
                        if user == outer.username and pwd == outer.password:
                            authenticated = True
                            _send("235 2.7.0 Authentication successful")
                        else:
                            _send("535 5.7.8 Authentication credentials invalid")
                    elif upper.startswith("MAIL FROM:"):
                        if not authenticated:
                            _send("530 5.7.0 Authentication required")
                        else:
                            _send("250 2.1.0 OK")
                    elif upper.startswith("RCPT TO:"):
                        with outer._lock:
                            code = outer.rcpt_codes.pop(0) if outer.rcpt_codes else 250
                        if code == 250:
                            _send("250 2.1.5 OK")
                        else:
                            _send(f"{code} simulated recipient failure")
                    elif upper == "DATA":
                        _send("354 End data with <CR><LF>.<CR><LF>")
                        chunks: list[str] = []
                        while True:
                            data_line = rfile.readline().decode(
                                "utf-8", errors="replace"
                            )
                            if not data_line or data_line in (".\r\n", ".\n"):
                                break
                            chunks.append(data_line)
                        with outer._lock:
                            outer.received_messages.append("".join(chunks))
                        _send("250 2.0.0 Ok: queued")
                    elif upper == "QUIT":
                        _send("221 2.0.0 Bye")
                        break
                    else:
                        _send("500 Unknown command")

        class _Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self._server = _Server(("127.0.0.1", 0), _Handler)
        if self.implicit_tls:
            self._server.socket = self.ssl_ctx.wrap_socket(
                self._server.socket, server_side=True
            )
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self._server.shutdown()
        self._server.server_close()


def test_smtp_config_forbids_credentials_without_tls() -> None:
    base: dict[str, Any] = {
        "db_password": "db",
        "rabbitmq_user": "rmq",
        "rabbitmq_password": "rmq",
    }
    ok_mailpit = WorkerSettings(**base, smtp_security="none")
    assert ok_mailpit.smtp_security == "none"

    ok_tls = WorkerSettings(
        **base,
        smtp_security="tls",
        smtp_username="u",
        smtp_password="p",
    )
    assert ok_tls.smtp_security == "tls"

    with pytest.raises(ValidationError, match="forbidden when SMTP_SECURITY=none"):
        WorkerSettings(
            **base,
            smtp_security="none",
            smtp_username="u",
            smtp_password="p",
        )

    with pytest.raises(ValidationError, match="must both be set"):
        WorkerSettings(
            **base,
            smtp_security="starttls",
            smtp_username="u",
            smtp_password="",
        )

    with pytest.raises(ValueError, match="forbidden when SMTP_SECURITY=none"):
        EmailSender(
            host="127.0.0.1",
            port=1025,
            security="none",
            username="u",
            password="p",
        )


@pytest.mark.parametrize("security", ["tls", "starttls"])
def test_smtp_real_tls_and_starttls_auth_and_cert_checks(
    tmp_path: Path, security: str
) -> None:
    cert_path, key_path = _generate_smtp_cert(tmp_path)
    secret_password = "super-smtp-secret-999"
    with _TestSmtpServer(
        cert_path=cert_path,
        key_path=key_path,
        implicit_tls=(security == "tls"),
        password=secret_password,
    ) as srv:
        sender = EmailSender(
            host="127.0.0.1",
            port=srv.port,
            from_email="noreply@example.com",
            security=security,  # type: ignore[arg-type]
            username="mailer",
            password=secret_password,
            ca_file=str(cert_path),
            timeout=5.0,
        )
        sender.send_order_paid_email(
            to_email="buyer@example.com",
            order_id=42,
            total_minor=1500,
            currency="EUR",
        )
        assert len(srv.received_messages) == 1

        # Неверный пароль -> постоянная auth_error без утечки пароля
        wrong_pwd = "wrong-secret-password-777"
        bad_auth_sender = EmailSender(
            host="127.0.0.1",
            port=srv.port,
            from_email="noreply@example.com",
            security=security,  # type: ignore[arg-type]
            username="mailer",
            password=wrong_pwd,
            ca_file=str(cert_path),
            timeout=5.0,
        )
        with pytest.raises(EmailDeliveryError) as auth_exc:
            bad_auth_sender.send_test_email(to_email="buyer@example.com")
        assert auth_exc.value.retryable is False
        assert auth_exc.value.error_kind == "auth_error"
        assert wrong_pwd not in str(auth_exc.value)

        # Недоверенный сертификат (без CA) -> постоянная tls_error
        untrusted_sender = EmailSender(
            host="127.0.0.1",
            port=srv.port,
            from_email="noreply@example.com",
            security=security,  # type: ignore[arg-type]
            username="mailer",
            password=secret_password,
            ca_file=None,
            timeout=5.0,
        )
        with pytest.raises(EmailDeliveryError) as tls_exc:
            untrusted_sender.send_test_email(to_email="buyer@example.com")
        assert tls_exc.value.retryable is False
        assert tls_exc.value.error_kind == "tls_error"


def test_smtp_permanent_550_no_retry_and_temporary_451_retries(
    tmp_path: Path, session_factory: Any, caplog: pytest.LogCaptureFixture
) -> None:
    cert_path, key_path = _generate_smtp_cert(tmp_path)
    secret_password = "super-smtp-secret-999"

    # 1. Постоянная 550 -> 1 попытка, сразу failed
    with _TestSmtpServer(
        cert_path=cert_path,
        key_path=key_path,
        implicit_tls=True,
        password=secret_password,
        rcpt_code_sequence=[550],
    ) as srv_550:
        event_id_550 = str(uuid.uuid4())
        with session_factory() as session:
            NotificationRepository(session).ingest_event(
                ValidatedEvent(
                    event_id=event_id_550,
                    event_type="order.paid",
                    event_version=1,
                    occurred_at=datetime.datetime.now(datetime.UTC),
                    order_id=550,
                    shipment_id=None,
                    customer_email="perm550@example.com",
                    customer_phone=None,
                    payload={
                        "order_id": 550,
                        "total_minor": 1000,
                        "currency": "EUR",
                        "customer_email": "perm550@example.com",
                    },
                ),
                email_max_attempts=5,
                sms_max_attempts=3,
            )
            session.commit()

        before_failed = metrics.NOTIFICATION_DELIVERIES_FAILED_TOTAL.labels(
            channel="email", reason="permanent_smtp_error"
        )._value.get()
        worker_550 = DeliveryWorker(
            session_factory=session_factory,
            email_sender=EmailSender(
                host="127.0.0.1",
                port=srv_550.port,
                from_email="noreply@example.com",
                security="tls",
                username="mailer",
                password=secret_password,
                ca_file=str(cert_path),
            ),
            email_retry_delay_seconds=0,
        )
        stats = worker_550.process_once()
        assert stats["failed"] == 1
        assert stats["retried"] == 0
        after_failed = metrics.NOTIFICATION_DELIVERIES_FAILED_TOTAL.labels(
            channel="email", reason="permanent_smtp_error"
        )._value.get()
        assert after_failed == before_failed + 1

    # 2. Временная 451 -> retry и ровно 1 доставка
    with _TestSmtpServer(
        cert_path=cert_path,
        key_path=key_path,
        implicit_tls=False,
        password=secret_password,
        rcpt_code_sequence=[451, 250],
    ) as srv_451:
        event_id_451 = str(uuid.uuid4())
        t0 = datetime.datetime.now(datetime.UTC)
        with session_factory() as session:
            NotificationRepository(session).ingest_event(
                ValidatedEvent(
                    event_id=event_id_451,
                    event_type="order.paid",
                    event_version=1,
                    occurred_at=t0,
                    order_id=451,
                    shipment_id=None,
                    customer_email="temp451@example.com",
                    customer_phone=None,
                    payload={
                        "order_id": 451,
                        "total_minor": 1000,
                        "currency": "EUR",
                        "customer_email": "temp451@example.com",
                    },
                ),
                email_max_attempts=5,
                sms_max_attempts=3,
                now=t0,
            )
            session.commit()

        worker_451 = DeliveryWorker(
            session_factory=session_factory,
            email_sender=EmailSender(
                host="127.0.0.1",
                port=srv_451.port,
                from_email="noreply@example.com",
                security="starttls",
                username="mailer",
                password=secret_password,
                ca_file=str(cert_path),
            ),
            email_retry_delay_seconds=1,
        )
        first = worker_451.process_once(now=t0)
        assert first["retried"] == 1
        second = worker_451.process_once(now=t0 + datetime.timedelta(seconds=2))
        assert second["sent"] == 1
        assert len(srv_451.received_messages) == 1

    # 3. Ошибка авторизации SMTP -> ERROR в логе, метрика auth_error, пароль не утёк
    with _TestSmtpServer(
        cert_path=cert_path,
        key_path=key_path,
        implicit_tls=True,
        password=secret_password,
    ) as srv_auth:
        event_id_auth = str(uuid.uuid4())
        bad_pwd = "ultra-wrong-smtp-password-888"
        with session_factory() as session:
            NotificationRepository(session).ingest_event(
                ValidatedEvent(
                    event_id=event_id_auth,
                    event_type="order.paid",
                    event_version=1,
                    occurred_at=datetime.datetime.now(datetime.UTC),
                    order_id=535,
                    shipment_id=None,
                    customer_email="auth535@example.com",
                    customer_phone=None,
                    payload={
                        "order_id": 535,
                        "total_minor": 1000,
                        "currency": "EUR",
                        "customer_email": "auth535@example.com",
                    },
                ),
                email_max_attempts=5,
                sms_max_attempts=3,
            )
            session.commit()

        before_auth = metrics.NOTIFICATION_PROVIDER_AUTH_ERRORS_TOTAL.labels(
            channel="email", provider="smtp"
        )._value.get()
        worker_auth = DeliveryWorker(
            session_factory=session_factory,
            email_sender=EmailSender(
                host="127.0.0.1",
                port=srv_auth.port,
                from_email="noreply@example.com",
                security="tls",
                username="mailer",
                password=bad_pwd,
                ca_file=str(cert_path),
            ),
        )
        with caplog.at_level(logging.ERROR):
            res = worker_auth.process_once()
        assert res["failed"] == 1
        assert (
            metrics.NOTIFICATION_PROVIDER_AUTH_ERRORS_TOTAL.labels(
                channel="email", provider="smtp"
            )._value.get()
            == before_auth + 1
        )
        assert any(r.levelno == logging.ERROR for r in caplog.records)
        assert bad_pwd not in caplog.text
