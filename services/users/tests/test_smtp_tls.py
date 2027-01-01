"""Тесты SMTP TLS/STARTTLS, проверки сертификатов и запрета пароля без шифрования в Users."""

from __future__ import annotations

import base64
import socketserver
import ssl
import subprocess
import threading
from pathlib import Path
from typing import Self

import pytest
from pydantic import ValidationError

from app.config import ApiSettings
from app.mailer import AccountMailer, EmailDeliveryError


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
        password: str = "users-smtp-secret-999",
        rcpt_code_sequence: list[int] | None = None,
    ) -> None:
        self.implicit_tls = implicit_tls
        self.username = username
        self.password = password
        self.rcpt_codes = list(rcpt_code_sequence or [])
        self.rcpt_attempts = 0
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
                        token_b64 = (
                            parts[2].strip()
                            if len(parts) >= 3
                            else rfile.readline().decode("utf-8").strip()
                        )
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
                        _send(
                            "250 2.1.0 OK"
                            if authenticated
                            else "530 5.7.0 Authentication required"
                        )
                    elif upper.startswith("RCPT TO:"):
                        with outer._lock:
                            outer.rcpt_attempts += 1
                            code = outer.rcpt_codes.pop(0) if outer.rcpt_codes else 250
                        _send(
                            "250 2.1.5 OK"
                            if code == 250
                            else f"{code} simulated failure"
                        )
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


def test_users_smtp_config_forbids_credentials_without_tls() -> None:
    ok_none = ApiSettings(
        db_password="db",
        internal_auth_token="tok",
        smtp_security="none",
    )
    assert ok_none.smtp_security == "none"

    with pytest.raises(ValidationError, match="forbidden when SMTP_SECURITY=none"):
        ApiSettings(
            db_password="db",
            internal_auth_token="tok",
            smtp_security="none",
            smtp_username="u",
            smtp_password="p",
        )

    with pytest.raises(ValueError, match="forbidden when SMTP_SECURITY=none"):
        AccountMailer(
            host="127.0.0.1",
            port=1025,
            security="none",
            username="u",
            password="p",
        )


@pytest.mark.parametrize("security", ["tls", "starttls"])
def test_users_mailer_tls_starttls_auth_and_error_classification(
    tmp_path: Path, security: str
) -> None:
    cert_path, key_path = _generate_smtp_cert(tmp_path)
    secret = "users-smtp-secret-999"

    with _TestSmtpServer(
        cert_path=cert_path,
        key_path=key_path,
        implicit_tls=(security == "tls"),
        password=secret,
        rcpt_code_sequence=[451, 250],
    ) as srv:
        mailer = AccountMailer(
            host="127.0.0.1",
            port=srv.port,
            from_email="noreply@example.com",
            security=security,  # type: ignore[arg-type]
            username="mailer",
            password=secret,
            ca_file=str(cert_path),
            retry_delay_seconds=0.0,
        )
        mailer.send_password_reset_email(
            to_email="user@example.com",
            token="tok-123",
            reset_url="http://localhost:8000/reset?token=tok-123",
        )
        assert srv.rcpt_attempts == 2
        assert len(srv.received_messages) == 1

        # Постоянная 550 не повторяется
        with srv._lock:
            srv.rcpt_attempts = 0
            srv.rcpt_codes = [550]
        with pytest.raises(EmailDeliveryError) as perm_exc:
            mailer.send_password_reset_email(
                to_email="bad@example.com",
                token="tok-456",
                reset_url="http://localhost:8000/reset?token=tok-456",
            )
        assert perm_exc.value.retryable is False
        assert perm_exc.value.error_kind == "permanent_smtp_error"
        assert srv.rcpt_attempts == 1

        # Неверный пароль не повторяется и не утекает
        bad_pwd = "wrong-users-smtp-pass-999"
        bad_auth = AccountMailer(
            host="127.0.0.1",
            port=srv.port,
            from_email="noreply@example.com",
            security=security,  # type: ignore[arg-type]
            username="mailer",
            password=bad_pwd,
            ca_file=str(cert_path),
            retry_delay_seconds=0.0,
        )
        with pytest.raises(EmailDeliveryError) as auth_exc:
            bad_auth.send_password_reset_email(
                to_email="user@example.com",
                token="tok-789",
                reset_url="http://localhost:8000/reset?token=tok-789",
            )
        assert auth_exc.value.retryable is False
        assert auth_exc.value.error_kind == "auth_error"
        assert bad_pwd not in str(auth_exc.value)

        # Недоверенный сертификат не повторяется
        untrusted = AccountMailer(
            host="127.0.0.1",
            port=srv.port,
            from_email="noreply@example.com",
            security=security,  # type: ignore[arg-type]
            username="mailer",
            password=secret,
            ca_file=None,
            retry_delay_seconds=0.0,
        )
        with pytest.raises(EmailDeliveryError) as tls_exc:
            untrusted.send_password_reset_email(
                to_email="user@example.com",
                token="tok-000",
                reset_url="http://localhost:8000/reset?token=tok-000",
            )
        assert tls_exc.value.retryable is False
        assert tls_exc.value.error_kind == "tls_error"
