"""SMTP адаптер за имейл известия (Mailpit и реален SMTP с TLS/STARTTLS и проверка на сертификат)."""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from typing import Any, Literal, Protocol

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


class EmailSenderProtocol(Protocol):
    """Протокол за изпращач на имейл известия."""

    def send_order_paid_email(
        self,
        *,
        to_email: str,
        order_id: int,
        total_minor: int,
        currency: str,
    ) -> None: ...

    def send_shipment_shipped_email(
        self,
        *,
        to_email: str,
        order_id: int,
        shipment_id: int,
        items: list[dict[str, Any]],
    ) -> None: ...

    def send_order_created_email(
        self,
        *,
        to_email: str,
        order_id: int,
        total_minor: int,
        currency: str,
    ) -> None: ...

    def send_order_cancelled_email(
        self,
        *,
        to_email: str,
        order_id: int,
        total_minor: int,
        currency: str,
    ) -> None: ...

    def send_order_delivered_email(
        self,
        *,
        to_email: str,
        order_id: int,
    ) -> None: ...

    def send_order_refunded_email(
        self,
        *,
        to_email: str,
        order_id: int,
        amount_minor: int,
        currency: str,
    ) -> None: ...


def _build_tls_context(ca_file: str | None = None) -> ssl.SSLContext:
    """Създава строг TLS контекст: сертификатът на сървъра се проверява винаги."""
    context = ssl.create_default_context(cafile=ca_file or None)
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


class EmailSender:
    """Изпращач на имейли през SMTP (поддържа none/starttls/tls и SMTP AUTH)."""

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

    def _send_message(self, msg: EmailMessage) -> None:
        """Изпраща EmailMessage и класифицира SMTP/TLS/мрежовите грешки без изтичане на тайни."""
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

    def send_order_paid_email(
        self,
        *,
        to_email: str,
        order_id: int,
        total_minor: int,
        currency: str,
    ) -> None:
        """Изпраща потвърждение за платена поръчка с номер, сума и валута."""
        formatted_amount = f"{total_minor / 100:.2f}"

        msg = EmailMessage()
        msg["Subject"] = f"Потвърждение за платена поръчка #{order_id}"
        msg["From"] = self.from_email
        msg["To"] = to_email

        body = (
            f"Здравейте,\n\n"
            f"Вашата поръчка беше успешно платена!\n\n"
            f"Детайли за поръчката:\n"
            f"- Номер на поръчка: #{order_id}\n"
            f"- Обща сума: {formatted_amount} {currency} ({total_minor} цента)\n"
            f"- Валута: {currency}\n\n"
            f"Благодарим ви, че пазарувахте при нас!\n"
        )
        msg.set_content(body)
        self._send_message(msg)

    def send_shipment_shipped_email(
        self,
        *,
        to_email: str,
        order_id: int,
        shipment_id: int,
        items: list[dict[str, Any]],
    ) -> None:
        """Изпраща потвърждение за изпратена пратка със списък на включените позиции."""
        items_lines = []
        for it in items:
            title = it.get("product_title", "")
            qty = it.get("quantity", 1)
            items_lines.append(f"- {title} ({qty} бр.)")
        items_text = "\n".join(items_lines)

        msg = EmailMessage()
        msg["Subject"] = (
            f"Вашата пратка #{shipment_id} от поръчка #{order_id} е изпратена"
        )
        msg["From"] = self.from_email
        msg["To"] = to_email

        body = (
            f"Здравейте,\n\n"
            f"Част от вашата поръчка беше успешно изпратена!\n\n"
            f"Детайли за пратката:\n"
            f"- Номер на поръчка: #{order_id}\n"
            f"- Номер на пратка: #{shipment_id}\n\n"
            f"Изпратени стоки:\n"
            f"{items_text}\n\n"
            f"Благодарим ви, че пазарувахте при нас!\n"
        )
        msg.set_content(body)
        self._send_message(msg)

    def send_order_created_email(
        self,
        *,
        to_email: str,
        order_id: int,
        total_minor: int,
        currency: str,
    ) -> None:
        """Изпраща имейл при създаване на поръчка."""
        formatted_amount = f"{total_minor / 100:.2f}"
        msg = EmailMessage()
        msg["Subject"] = f"Поръчка #{order_id} е създадена"
        msg["From"] = self.from_email
        msg["To"] = to_email
        msg.set_content(
            f"Здравейте,\n\n"
            f"Вашата поръчка #{order_id} беше успешно създадена и очаква плащане.\n\n"
            f"- Номер на поръчка: #{order_id}\n"
            f"- Обща сума: {formatted_amount} {currency} ({total_minor} цента)\n"
            f"- Валута: {currency}\n\n"
            f"Благодарим ви, че пазарувахте при нас!\n"
        )
        self._send_message(msg)

    def send_order_cancelled_email(
        self,
        *,
        to_email: str,
        order_id: int,
        total_minor: int,
        currency: str,
    ) -> None:
        """Изпраща имейл при отмяна на поръчка."""
        formatted_amount = f"{total_minor / 100:.2f}"
        msg = EmailMessage()
        msg["Subject"] = f"Поръчка #{order_id} е отменена"
        msg["From"] = self.from_email
        msg["To"] = to_email
        msg.set_content(
            f"Здравейте,\n\n"
            f"Вашата поръчка #{order_id} беше отменена.\n\n"
            f"- Номер на поръчка: #{order_id}\n"
            f"- Сума на поръчката: {formatted_amount} {currency} ({total_minor} цента)\n\n"
            f"Ако имате въпроси, свържете се с нашата поддръжка.\n"
        )
        self._send_message(msg)

    def send_order_delivered_email(
        self,
        *,
        to_email: str,
        order_id: int,
    ) -> None:
        """Изпраща имейл при потвърдена доставка на цялата поръчка."""
        msg = EmailMessage()
        msg["Subject"] = f"Поръчка #{order_id} е доставена"
        msg["From"] = self.from_email
        msg["To"] = to_email
        msg.set_content(
            f"Здравейте,\n\n"
            f"Всички пратки по вашата поръчка #{order_id} са отбелязани като доставени.\n\n"
            f"Благодарим ви, че пазарувахте при нас!\n"
        )
        self._send_message(msg)

    def send_order_refunded_email(
        self,
        *,
        to_email: str,
        order_id: int,
        amount_minor: int,
        currency: str,
    ) -> None:
        """Изпраща имейл при потвърдено възстановяване на сумата."""
        formatted_amount = f"{amount_minor / 100:.2f}"
        msg = EmailMessage()
        msg["Subject"] = f"Възстановена сума за поръчка #{order_id}"
        msg["From"] = self.from_email
        msg["To"] = to_email
        msg.set_content(
            f"Здравейте,\n\n"
            f"Сумата за вашата поръчка #{order_id} беше успешно възстановена!\n\n"
            f"- Номер на поръчка: #{order_id}\n"
            f"- Възстановена сума: {formatted_amount} {currency} ({amount_minor} цента)\n"
            f"- Валута: {currency}\n\n"
            f"Благодарим ви!\n"
        )
        self._send_message(msg)

    def send_test_email(
        self,
        *,
        to_email: str,
        subject: str = "Ecommerce Notifications Smoke Test",
        body: str = "This is a manual smoke-test email from ecommerce-backend.",
    ) -> None:
        """Изпраща единично тестово писмо (използва се само от ръчен smoke-скрипт)."""
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self.from_email
        msg["To"] = to_email
        msg.set_content(body)
        self._send_message(msg)
