# Уведомления, DLQ и проверка провайдеров (Этап 5)

## SMTP (`notifications` и `users`)

Оба сервиса (`services/notifications` для писем о заказах/отправках и `services/users` для писем сброса пароля) поддерживают работу как с локальным Mailpit, так и с реальным SMTP-провайдером.

| Переменная | По умолчанию | Описание |
|---|---|---|
| `SMTP_HOST` | `mailpit` | Хост SMTP-сервера |
| `SMTP_PORT` | `1025` | Порт (`1025` для Mailpit, обычно `587` для `starttls`, `465` для `tls`) |
| `SMTP_FROM` | `noreply@example.com` | Адрес отправителя |
| `SMTP_SECURITY` | `none` | Режим шифрования: `none`, `starttls` или `tls` |
| `SMTP_USERNAME` | *(пусто)* | Логин SMTP AUTH |
| `SMTP_PASSWORD` | *(пусто)* | Пароль SMTP AUTH |
| `SMTP_CA_FILE` | *(пусто)* | Необязательный путь к пользовательскому CA-файлу (для приватных/тестовых сертификатов) |

Правила безопасности и валидации при старте:
- **Проверка TLS-сертификата включена всегда** (`ssl.CERT_REQUIRED`, `check_hostname = True`, минимум TLS 1.2). Отключить проверку флагом конфигурации нельзя.
- **Логин и пароль без шифрования запрещены**: при `SMTP_SECURITY=none` и непустых `SMTP_USERNAME`/`SMTP_PASSWORD` сервис завершается с понятной ошибкой при старте (fail-fast).
- `SMTP_USERNAME` и `SMTP_PASSWORD` должны быть заданы либо оба, либо оба пустыми.
- Mailpit локально продолжает работать с `SMTP_SECURITY=none` и пустыми учётными данными.

Классификация ошибок SMTP:
- **Временные (повторяются):** ответы `4xx` (например, `451`), таймауты, обрывы соединения и сетевые ошибки.
  - В `notifications` доставка возвращается в `pending` с `retry_delay` до исчерпания `max_attempts`.
  - В `users` (письмо о сбросе пароля) выполняется ограниченное число повторных попыток для временных ошибок.
- **Постоянные (не повторяются):** ответы `5xx` (например, `550`), ошибки авторизации (`auth_error`, например `535`), ошибки TLS/сертификата (`tls_error`), невалидная конфигурация.
  - Ошибки `auth_error` и `tls_error` логируются с уровнем `ERROR` без утечки пароля в логах и сообщениях.
  - В `notifications` доставка сразу переводится в `failed` и учитывается в `notification_deliveries_failed_total{channel="email", reason=...}` (а `auth_error` — также в `notification_provider_auth_errors_total{channel="email", provider="smtp"}`).

## Twilio SMS (`notifications`)

Адаптер `TwilioSmsProvider` разделяет HTTP-ответы провайдера на временные и постоянные:

| Ответ Twilio / сбой | Поведение | `error_kind` / `reason` |
|---|---|---|
| `429` (rate limit) | Повторяется | `rate_limited` |
| `5xx`, `408`, таймаут, обрыв сети | Повторяется | `provider_5xx` / `network_error` |
| `401`, `403` (авторизация) | **Не повторяется**, лог `ERROR`, метрика auth-ошибок | `auth_error` |
| Прочие `4xx` (например, `400` / неверный номер) | **Не повторяется** | `invalid_recipient` |

Ошибки авторизации дополнительно увеличивают счётчик `notification_provider_auth_errors_total{channel="sms", provider="twilio"}`. Пароли, токены и ключи провайдера в логи не попадают.

В режиме `SMS_MODE=live` обязательны `https://` в `SMS_API_BASE_URL`, реальные `SMS_ACCOUNT_SID`, `SMS_AUTH_TOKEN` и `SMS_FROM_NUMBER`.

## DLQ для `catalog.user_events`

Воркер `catalog-user-consumer` маршрутизирует некорректные сообщения в `catalog.user_events.dlq` через обменник `catalog.dlx` (routing key `catalog.user_events.dead`).

Так как у уже существующей durable-очереди `catalog.user_events` в RabbitMQ нельзя изменить аргументы `x-dead-letter-*` без её удаления, подключение DLX/DLQ выполняется безопасно через **RabbitMQ policy** (`catalog-user-events-dlx`) через Management HTTP API (`RABBITMQ_MANAGEMENT_PORT`, по умолчанию `15672`):
- очередь `catalog.user_events` декларируется без `arguments` (`x-dead-letter-*`);
- policy автоматически применяется к существующей очереди на живом volume без потери устойчивых сообщений (`delivery_mode=2`) и без удаления volume;
- проверено E2E-сценарием в `make test-users-e2e` с остановкой консьюмера, удалением policy, публикацией durable-сообщений и перезапуском RabbitMQ.

## Инструмент разбора и переотправки DLQ (`scripts/dlq_tool.py`)

Одна команда для просмотра и безопасной повторной отправки сообщений из любой DLQ (`notifications`, `payments`, `catalog` либо явного имени очереди).

```bash
# 1. Просмотр (режим по умолчанию — сообщения остаются в DLQ, ничего не удаляется):
uv run --project services/notifications python scripts/dlq_tool.py --queue notifications --limit 10

# Просмотр в JSON с маскированием ПДн (работает и для произвольных/backup-очередей):
uv run --project services/notifications python scripts/dlq_tool.py --queue catalog.user_events.dlq --limit 5 --json

# 2. Явная повторная отправка с лимитом (удаляет из DLQ ТОЛЬКО после publisher confirm):
uv run --project services/notifications python scripts/dlq_tool.py --queue catalog --replay --limit 1 --set occurred_at=2026-12-30T12:00:00Z
```

Свойства безопасности:
- по умолчанию выполняется только `inspect` без `basic_ack` (закрытие канала возвращает сообщения в DLQ);
- отправка возможна только с явным флагом `--replay` и ограничена `--limit`;
- при `--replay` включены `confirm_delivery()` и `mandatory=True`; `basic_ack` в DLQ вызывается только после подтверждения публикации в целевую очередь;
- сохраняется `x-request-id`, добавляется заголовок `x-dlq-replayed: true`;
- заголовки `x-death` с `datetime`/`bytes` корректно сериализуются в JSON;
- личные данные и секреты (email, телефоны, имена/адреса, токены, JWT, ключи Stripe, номера карт по алгоритму Луна) маскируются в выводе;
- повторная обработка безопасна: консьюмеры `notifications`, `orders` и `catalog` дедуплицируют события по `event_id` (inbox pattern), поэтому повтор не создаёт дублей писем, SMS и изменений.

## Ручной smoke-тест реальных провайдеров (`scripts/smoke_notifications.py`)

Скрипт предназначен **только для ручного запуска в staging/проверке реальных провайдеров**. Он **не** запускается в `pytest` и CI и никогда не запрашивает/не ищет ключи сам — все настройки берутся из переменных окружения процесса.

```bash
# Отправка одного тестового письма на явно указанный адрес:
SMTP_HOST=smtp.example.com SMTP_PORT=587 SMTP_SECURITY=starttls \
SMTP_USERNAME=... SMTP_PASSWORD=... SMTP_FROM=noreply@example.com \
  uv run --project services/notifications python scripts/smoke_notifications.py email --to qa@example.com

# Отправка одного тестового SMS на явно указанный номер E.164 (в live-режиме):
SMS_MODE=live SMS_API_BASE_URL=https://api.twilio.com \
SMS_ACCOUNT_SID=... SMS_AUTH_TOKEN=... SMS_FROM_NUMBER=+15005550006 \
  uv run --project services/notifications python scripts/smoke_notifications.py sms --to +359888000111
```

Для проверки без отправки реального SMS в тестовом режиме доступен явный флаг `--allow-test-mode`. В выводе скрипта адрес и телефон маскируются.

## События жизненного цикла заказов и порядок выкатки

| Событие | Каналы | Описание |
|---|---|---|
| `order.created` | Email (без SMS) | Заказ создан, ожидает оплаты |
| `order.paid` | Email + SMS | Оплата подтверждена |
| `shipment.shipped` | Email + SMS | Посылка отправлена продавцом |
| `order.delivered` | Email (без SMS) | Все посылки заказа доставлены |
| `order.cancelled` | Email (без SMS) | Неоплаченный заказ отменён |
| `order.refunded` | Email (без SMS) | Полный возврат подтверждён Stripe |

При обновлении сначала выкатывается `notifications`, чтобы консьюмер понимал новые события и не отправлял их в DLQ, затем `payments`, затем `orders`.

## Проверки

- Unit-тесты SMTP TLS/STARTTLS, ошибок Twilio, миграции policy DLQ для `catalog`, `dlq_tool.py` и метрик воркеров выполняются в `pytest` соответствующих сервисов.
- Сквозные проверки в Docker: `make test-k4-e2e` (локальный TLS/STARTTLS SMTP, 451 vs 550, Twilio 429/400/401, метрики и ERROR-логи, `dlq_tool.py` на реальной DLQ и идемпотентный replay) и `make test-users-e2e` (миграция policy `catalog.user_events` через рестарт RabbitMQ, inspect/replay/idempotency и отсутствие паролей в логах).
