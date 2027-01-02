# Централизованные логи (Этап 3)

## Архитектура

```text
Gateway (nginx JSON) + 6 сервисов (API, воркеры, миграции — JSON в stdout)
   │
   ▼ (Docker json-file с ротацией: max-size=10m, max-file=3)
Grafana Alloy (grafana/alloy:v1.8.1)
   │  читает только контейнеры текущего Compose-проекта с меткой com.ecommerce.service
   ▼
Loki (grafana/loki:3.4.2, TSDB v13, хранение 7 дней / 168h, без публикации порта)
   ▲
   │  authenticated proxy (/api/datasources/proxy/uid/loki)
Grafana (grafana/grafana:11.6.0, 127.0.0.1:3001, анонимный вход выключен)
```

Сбой `loki`, `alloy` или `grafana` **не влияет на работу магазина**: сервисы не зависят от стека наблюдаемости и пишут только в `stdout`. Основной `compose.yaml` запускается и без `compose.observability.yaml`.

## Формат JSON-логов

Одна строка — одно JSON-событие в `stdout` (настройка уровня через переменную окружения `LOG_LEVEL`, по умолчанию `INFO`):

```json
{
  "timestamp": "2026-12-30T13:40:00.123456Z",
  "level": "INFO",
  "service": "orders",
  "component": "api",
  "logger": "orders.http",
  "message": "HTTP request completed",
  "request_id": "req-order-12345678",
  "method": "POST",
  "path": "/orders",
  "status": 201,
  "duration_ms": 42.18
}
```

- Для всех сервисов и воркеров присутствуют поля `timestamp` (UTC ISO 8601), `level`, `service`, `component`, `logger`, `message`, `request_id` (`null`, если ID отсутствует).
- Для HTTP-запросов добавляются `method`, `path` (без query string), `status`, `duration_ms` (в `gateway` — `request_time` в секундах и `upstream`).
- При исключении `traceback` помещается внутрь той же JSON-строки в поле `traceback`.
- Успешные health-проверки (`/health`, `/health/live`, `/health/ready`, `/gateway/health`) не пишутся в `INFO`-логи.
- `uvicorn.access` отключён (`--no-access-log`), дублирования access-логов нет.
- При ленивом импорте `app.main` из воркеров `only_if_unconfigured=True` сохраняет исходный `component` воркера (например, `orders/outbox`).

## Сквозной `request_id`

1. **Gateway** принимает `X-Request-ID` от клиента только в формате `[A-Za-z0-9_-]{8,64}`, иначе генерирует новый, передаёт upstream-сервисам, возвращает клиенту и пишет в JSON access log.
2. **HTTP API** (`users`, `catalog`, `cart`, `orders`, `payments`) проверяет/генерирует `X-Request-ID` в `RequestLoggingMiddleware`, кладёт его в `ContextVar`, передаёт во все 7 внутренних HTTP-клиентов и гарантированно очищает контекст в `finally`.
3. **Outbox и RabbitMQ**: `request_id` сохраняется в nullable-колонки (`user_outbox_events`, `order_outbox_events`, `payment_outbox_events`, `inbox_events`) обратимыми миграциями и передаётся в AMQP-заголовке `x-request-id` **без изменения тела события**.
4. **Консьюмеры и `DeliveryWorker`** восстанавливают `request_id` из заголовков (старые события без заголовка обрабатываются с `request_id=null`) и очищают контекст после каждого сообщения/задачи.

## Маскирование секретов и ПДн

Модуль `app/logging_config.py` в каждом сервисе редактирует перед записью:
- пароли (`password`, `current_password`, `new_password`, `passwd`, `pwd`),
- токены и ключи (`Bearer ...`, JWT `eyJ...`, `X-Internal-Token`, `Authorization`, `Cookie`, `Set-Cookie`, `Stripe-Signature`, `sk_live_/sk_test_/pk_/rk_`, `whsec_`, PEM private keys, `reset_token`, `reset_code`, `auth_token`),
- номера банковских карт (валидные по Луну 13–19 цифр), `pan`, `cvv`, `cvc`,
- query string в HTTP-логах (ни в `gateway`, ни в API не логируется).

Email и телефоны маскируются: `alice.smith@example.com` → `a***@example.com`, `+359888100200` → `+35***00`.

## Labels в Loki (низкая кардинальность)

В Loki в качестве labels попадают только:
- `service` (`gateway`, `users`, `catalog`, `cart`, `orders`, `payments`, `notifications`),
- `component` (`nginx`, `api`, `outbox`, `payment-consumer`, `user-consumer`, `worker`, `migrations`),
- `level` (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`).

`request_id`, `user_id`, `order_id` и `email` **никогда не добавляются в labels** — поиск по ним выполняется по полям JSON-строки.

*(Примечание: Loki 3.4 автоматически добавляет служебный label `service_name`, совпадающий с `service`.)*

## Запуск стека наблюдаемости

Добавьте в корневой `.env` (см. [.env.example](../.env.example)):

```dotenv
LOG_LEVEL=INFO
GRAFANA_ADMIN_USER=admin
GRAFANA_ADMIN_PASSWORD=replace_with_strong_password
GRAFANA_PORT=3001
OBSERVABILITY_COMPOSE_PROJECT=commerce
```

Запуск магазина вместе с Loki, Alloy и Grafana:

```bash
docker compose -f compose.yaml -f compose.observability.yaml up -d
```

Grafana доступна только локально на `http://127.0.0.1:3001` (анонимный вход выключен, регистрация отключена). Datasource `Loki` и дашборд `Ecommerce Centralized Logs` создаются автоматически. Хранение логов — 7 дней (`168h`) в volume `loki_data`.

## Риск доступа к Docker socket

`alloy` монтирует `/var/run/docker.sock:/var/run/docker.sock:ro` для чтения логов контейнеров.

> **Важно:** доступ к Docker socket (даже с флагом `:ro`) фактически **эквивалентен правам `root` на хосте**, поскольку через Docker API можно создавать привилегированные контейнеры и монтировать файловую систему хоста.

Смягчения:
- Для локального стенда / Compose: `alloy` не публикует порты наружу, фильтрует контейнеры строго по `com.docker.compose.project` и `com.ecommerce.service`, не принимает внешний трафик.
- Для production / Kubernetes (этап 7): не использовать Docker socket в прикладном стеке; собирать логи через агент DaemonSet (чтение `/var/log/pods` или journald) либо ограниченный read-only `docker-socket-proxy` с разрешением только `/containers/*/json` и `/containers/*/logs`.

## Примеры запросов LogQL

**1. Трассировка одного запроса / заказа через все сервисы и воркеры:**

```logql
{service=~".+"} | json | request_id="req-order-12345678"
```

**2. Только ошибки и предупреждения по всем сервисам:**

```logql
{service=~".+", level=~"ERROR|CRITICAL|WARNING"} | json
```

**3. Количество ошибок по сервисам за минуту:**

```logql
sum by (service) (count_over_time({service=~".+", level=~"ERROR|CRITICAL"} [1m]))
```

**4. Логи конкретного воркера (например, `orders/outbox`):**

```logql
{service="orders", component="outbox"} | json
```

**5. Медленные HTTP-запросы в API (дольше 200 мс):**

```logql
{component="api"} | json | duration_ms > 200
```

**6. Ошибки 5xx на API Gateway:**

```logql
{service="gateway", level="ERROR"} | json | status >= 500
```

**7. Поиск всех логов, связанных с конкретным `order_id` в сообщении:**

```logql
{service=~"orders|payments|notifications"} |= "order_id=42" | json
```
