"""SMTP клиент за изпращане на имейл известия за акаунти в Users (TLS/STARTTLS, AUTH, класификация на грешки)."""

from __future__ import annotations

import smtplib
import ssl
import time
from email.message import EmailMessage
from typing import Literal

from app.config import settings

SmtpSecurity = Literal["none", "starttls", "tls"]


class EmailDeliveryError(Exception):
    """Грешка при доставка на имейл с класификация дали подлежи на повторен опит."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = True,
        error_kind: str = "delivery_error",
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.error_kind = error_kind


def _build_tls_context(ca_file: str | None = None) -> ssl.SSLContext:
    """Създава строг TLS контекст: сертификатът на сървъра се проверява винаги."""
    context = ssl.create_default_context(cafile=ca_file or None)
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


class AccountMailer:
    """Изпращач на имейли за акаунт събития (възстановяване на парола) през SMTP / Mailpit."""

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        from_email: str | None = None,
        timeout: float | None = None,
        *,
        security: SmtpSecurity | None = None,
        username: str | None = None,
        password: str | None = None,
        ca_file: str | None = None,
        max_attempts: int = 3,
        retry_delay_seconds: float = 0.2,
    ) -> None:
        self.host = host or settings.smtp_host
        self.port = port if port is not None else settings.smtp_port
        self.from_email = from_email or settings.smtp_from
        self.timeout = timeout if timeout is not None else settings.smtp_timeout_seconds
        self.security: SmtpSecurity = (
            security if security is not None else settings.smtp_security
        )
        self.username = (
            username if username is not None else settings.smtp_username
        ).strip()
        self.password = password if password is not None else settings.smtp_password
        raw_ca = ca_file if ca_file is not None else settings.smtp_ca_file
        self.ca_file = (
            raw_ca.strip() if isinstance(raw_ca, str) and raw_ca.strip() else None
        )
        self.max_attempts = max(1, max_attempts)
        self.retry_delay_seconds = max(0.0, retry_delay_seconds)

        if self.timeout <= 0:
            raise ValueError("SMTP timeout must be positive")
        if self.security not in ("none", "starttls", "tls"):
            raise ValueError(f"Unsupported SMTP_SECURITY={self.security!r}")
        has_user = bool(self.username)
        has_pass = bool(self.password.strip())
        if has_user != has_pass:
            raise ValueError(
                "SMTP_USERNAME and SMTP_PASSWORD must both be set or both be empty"
            )
        if (has_user or has_pass) and self.security == "none":
            raise ValueError(
                "SMTP authentication (SMTP_USERNAME/SMTP_PASSWORD) is forbidden "
                "when SMTP_SECURITY=none; use 'starttls' or 'tls'"
            )

    def _send_once(self, msg: EmailMessage) -> None:
        try:
            if self.security == "tls":
                context = _build_tls_context(self.ca_file)
                with smtplib.SMTP_SSL(
                    self.host,
                    self.port,
                    timeout=self.timeout,
                    context=context,
                ) as client:
                    if self.username and self.password:
                        client.login(self.username, self.password)
                    client.send_message(msg)
            elif self.security == "starttls":
                context = _build_tls_context(self.ca_file)
                with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as client:
                    client.ehlo()
                    client.starttls(context=context)
                    client.ehlo()
                    if self.username and self.password:
                        client.login(self.username, self.password)
                    client.send_message(msg)
            else:
                with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as client:
                    client.send_message(msg)
        except smtplib.SMTPAuthenticationError as exc:
            raise EmailDeliveryError(
                "smtp_auth_failed",
                retryable=False,
                error_kind="auth_error",
            ) from exc
        except ssl.SSLError as exc:
            raise EmailDeliveryError(
                f"smtp_tls_error:{type(exc).__name__}",
                retryable=False,
                error_kind="tls_error",
            ) from exc
        except smtplib.SMTPNotSupportedError as exc:
            raise EmailDeliveryError(
                "smtp_extension_not_supported",
                retryable=False,
                error_kind="config_error",
            ) from exc
        except smtplib.SMTPRecipientsRefused as exc:
            codes = [
                int(code)
                for code, _msg in (exc.recipients or {}).values()
                if isinstance(code, int)
            ]
            permanent_codes = [c for c in codes if 500 <= c < 600]
            if permanent_codes:
                raise EmailDeliveryError(
                    f"smtp_permanent_recipient_error:{permanent_codes[0]}",
                    retryable=False,
                    error_kind="permanent_smtp_error",
                ) from exc
            first_code = codes[0] if codes else 450
            raise EmailDeliveryError(
                f"smtp_temporary_recipient_error:{first_code}",
                retryable=True,
                error_kind="temporary_smtp_error",
            ) from exc
        except smtplib.SMTPResponseException as exc:
            code = int(getattr(exc, "smtp_code", 0) or 0)
            if 500 <= code < 600:
                raise EmailDeliveryError(
                    f"smtp_permanent_error:{code}",
                    retryable=False,
                    error_kind="permanent_smtp_error",
                ) from exc
            raise EmailDeliveryError(
                f"smtp_temporary_error:{code}",
                retryable=True,
                error_kind="temporary_smtp_error",
            ) from exc
        except (
            smtplib.SMTPServerDisconnected,
            smtplib.SMTPConnectError,
            TimeoutError,
            ConnectionError,
            OSError,
        ) as exc:
            raise EmailDeliveryError(
                f"smtp_network_error:{type(exc).__name__}",
                retryable=True,
                error_kind="network_error",
            ) from exc

    def _send_with_retry(self, msg: EmailMessage) -> None:
        last_error: EmailDeliveryError | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                self._send_once(msg)
                return
            except EmailDeliveryError as exc:
                last_error = exc
                if not exc.retryable or attempt >= self.max_attempts:
                    raise
                if self.retry_delay_seconds > 0:
                    time.sleep(self.retry_delay_seconds)
        if last_error is not None:
            raise last_error

    def send_password_reset_email(
        self,
        to_email: str,
        token: str,
        reset_url: str,
    ) -> None:
        """Изпраща имейл с линк и еднократен токен за възстановяване на парола."""
        msg = EmailMessage()
        msg["Subject"] = "Възстановяване на парола"
        msg["From"] = self.from_email
        msg["To"] = to_email

        body = (
            f"Здравейте,\n\n"
            f"Получихме заявка за възстановяване на паролата за вашия акаунт.\n"
            f"За да завършите процеса, използвайте следния еднократен токен или линк:\n\n"
            f"Токен: {token}\n"
            f"Линк: {reset_url}\n\n"
            f"Токенът е валиден 15 минути и може да бъде използван само веднъж.\n"
            f"Ако не сте заявявали промяна на паролата, моля игнорирайте това съобщение.\n"
        )
        msg.set_content(body)
        self._send_with_retry(msg)
