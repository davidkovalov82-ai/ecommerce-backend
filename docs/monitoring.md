# Мониторинг и алерты (Этап 4)

## Архитектура

```text
5 HTTP API (/metrics на внутренних портах 8000–8004)
6 воркеров (внутренние порты 9101–9106, без access-логов в stderr)
RabbitMQ (встроенный плагин rabbitmq_prometheus, порт 15692, per-object метрики)
PostgreSQL (postgres-exporter:v0.17.1, порт 9187, read-only роль pg_monitor)
   │
   ▼ (Docker DNS SD: dns_sd_configs type A — находит все реплики, например --scale catalog=2)
Prometheus (prom/prometheus:v3.2.1, хранение 7 дней в prometheus_data, порт наружу не публикуется)
   ├──▶ Alertmanager (prom/alertmanager:v0.28.1, порт наружу не публикуется) ──▶ Mailpit (SMTP :1025)
   └──▶ Grafana (grafana/grafana:11.6.0, 127.0.0.1:3001, анонимный вход выключен)
```

Сбой `prometheus`, `alertmanager`, `postgres-exporter` или `grafana` **не влияет на работу магазина**: сервисы не зависят от стека наблюдаемости. Основной `compose.yaml` запускается и без `compose.observability.yaml` (и без `POSTGRES_EXPORTER_PASSWORD` в `.env`).

Порты Prometheus (`9090`), Alertmanager (`9093`), `postgres-exporter` (`9187`), RabbitMQ metrics (`15692`) и воркеров (`9101–9106`) наружу не публикуются. Через API Gateway маршруты `/metrics` и `/metrics/*` явно закрыты ответом `404 JSON` (`NOT_FOUND`).

## Метрики и низкая кардинальность

### HTTP API (`users`, `catalog`, `cart`, `orders`, `payments`)
В каждом HTTP-сервисе модуль `app/metrics.py` (по аналогии с `app/logging_config.py`, без общей библиотеки) регистрирует:
- `http_requests_total{service, method, route, status_code}` — счётчик запросов;
- `http_request_errors_total{service, method, route, status_class}` — счётчик ошибок (`4xx`, `5xx`);
- `http_request_duration_seconds{service, method, route}` — гистограмма длительности (`0.005` … `10.0` с).

Правила кардинальности:
- в `route` записывается только шаблон маршрута FastAPI (например, `/orders/{order_id}`, `/products/{product_id}`);
- все неизвестные/несовпавшие пути сводятся к одному значению `route="unmatched"`;
- `user_id`, `order_id`, `request_id` и `email` **никогда** не добавляются в labels;
- `/metrics`, `/health`, `/health/live`, `/health/ready` не учитываются в HTTP-метриках и не пишутся в access-логи;
- `/metrics` скрыт из OpenAPI-схемы (`include_in_schema=False`).

### Воркеры (все 6 процессов)

| Воркер | `service` | `worker` | Внутренний `METRICS_PORT` |
|---|---|---|---|
| `orders-outbox` | `orders` | `outbox` | `9101` |
| `orders-payment-consumer` | `orders` | `payment-consumer` | `9102` |
| `payments-outbox` | `payments` | `outbox` | `9103` |
| `users-outbox` | `users` | `outbox` | `9104` |
| `catalog-user-consumer` | `catalog` | `user-consumer` | `9105` |
| `notifications` | `notifications` | `consumer`, `delivery-worker` | `9106` |

Экспортируемые метрики:
- `worker_cycles_total{service, worker, status}` (`success` / `error`);
- `worker_events_processed_total{service, worker, event_type, result}`;
- `worker_last_success_timestamp_seconds{service, worker}`;
- `worker_start_timestamp_seconds{service, worker}` (момент старта процесса — позволяет `WorkerStuck` ловить зависшие воркеры, не завершившие ни одного цикла);
- для `notifications` дополнительно:
  - `notification_deliveries_failed_total{channel, reason}` — счётчик окончательно неудачных доставок (`auth_error`, `tls_error`, `permanent_smtp_error`, `invalid_recipient`, `config_error`, `invalid_input`, `permanent_error`, `max_attempts_exhausted`);
  - `notification_provider_auth_errors_total{channel, provider}` — счётчик ошибок авторизации у провайдеров (`smtp`, `twilio`);
- для outbox (`orders`, `payments`, `users`):
  - `outbox_pending_events{service}` — число ожидающих событий;
  - `outbox_oldest_pending_age_seconds{service}` — возраст самого старого ожидающего события.

Особенности надёжности:
- HTTP-сервер метрик использует тихий обработчик без текстовых логов в `stderr`, чтобы не нарушать JSON-формат логов;
- ошибки запуска HTTP-сервера метрик, записи счётчиков или чтения outbox-статистики перехватываются и логируются, **не останавливая воркер**;
- outbox-метрики обновляются на каждой итерации цикла, в том числе когда RabbitMQ недоступен.

### Инфраструктура
- **RabbitMQ**: встроенный плагин `rabbitmq_prometheus` с `prometheus.return_per_object_metrics = true` (`observability/rabbitmq/20-prometheus.conf`) отдаёт метрики глубины каждой очереди и DLQ (`rabbitmq_queue_messages`, `rabbitmq_queue_messages_ready`, `rabbitmq_queue_messages_unacked`).
- **PostgreSQL**: `scripts/postgres_db_init.sh` (только когда задан `PG_EXPORTER_PASSWORD`) идемпотентно создаёт/обновляет роль `postgres_exporter` с флагами `NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION`, привилегией `pg_monitor` и `CONNECT` **только к служебной БД `postgres`**. Доступ к пользовательским БД и таблицам приложений (`commerce`, `users`, `catalog`, `cart`, `payments`, `notifications`) этой роли не выдаётся.

## Запуск локально

Добавьте в корневой `.env` (см. [.env.example](../.env.example)):

```dotenv
LOG_LEVEL=INFO
GRAFANA_ADMIN_USER=admin
GRAFANA_ADMIN_PASSWORD=replace_with_grafana_admin_password
GRAFANA_PORT=3001
OBSERVABILITY_COMPOSE_PROJECT=commerce
POSTGRES_EXPORTER_USER=postgres_exporter
POSTGRES_EXPORTER_PASSWORD=replace_with_postgres_exporter_password
```

Запуск магазина со стеком наблюдаемости (логи + метрики + алерты):

```bash
docker compose -f compose.yaml -f compose.observability.yaml up -d
```

Grafana доступна только локально на `http://127.0.0.1:3001` (анонимный вход выключен). Datasource `Prometheus` (`uid: prometheus`) и дашборд `Ecommerce Monitoring Overview` (`uid: ecommerce-monitoring`) создаются автоматически.

Запуск с несколькими репликами `catalog`:

```bash
docker compose -f compose.yaml -f compose.observability.yaml up -d --scale catalog=2
```

Prometheus обнаруживает обе реплики автоматически через Docker DNS (`dns_sd_configs`, `type: A`).

Входящие уведомления Alertmanager локально отправляются в Mailpit (`http://127.0.0.1:8025`).

## Алерты и порядок проверки (runbook)

Правила хранятся в [observability/prometheus/rules/alerts.yml](../observability/prometheus/rules/alerts.yml).

### `ServiceDown`
- **Условие:** `up == 0` или отсутствие цели сервиса в Docker DNS (`absent(up{job=..., service=...})`) в течение `1m` (`severity: critical`). Это необходимо, так как при остановке контейнера Docker удаляет его A-запись из встроенного DNS и метрика `up` исчезает вместо перехода в `0`.
- **Что проверить:**
  1. Статус контейнера и healthcheck: `docker compose -f compose.yaml -f compose.observability.yaml ps <service>`.
  2. Последние логи сервиса: `docker compose logs --tail=100 <service>` (или в Grafana → `Ecommerce Centralized Logs`).
  3. Не падает ли процесс по OOM/ошибке конфигурации и доступен ли внутренний порт метрик.
  4. Для `catalog` при нескольких репликах — проверить, не остановилась ли одна из реплик (`instance` в тексте алерта).

### `PostgresDown`
- **Условие:** `pg_up == 0` в течение `1m` (`severity: critical`).
- **Что проверить:**
  1. Состояние `db` и `postgres-exporter`: `docker compose ps db postgres-exporter`.
  2. Логи `db` и `postgres-exporter`: `docker compose logs --tail=100 db postgres-exporter`.
  3. Прошёл ли `db-init` и совпадает ли `POSTGRES_EXPORTER_PASSWORD` с ролью `postgres_exporter` в PostgreSQL.
  4. Доступность диска и лимит подключений (`pg_stat_activity`).

### `HighHttp5xxRate`
- **Условие:** доля ответов `5xx` > `5%` за `5m` при ненулевом числе `5xx`, в течение `2m` (`severity: critical`).
- **Что проверить:**
  1. В Grafana открыть дашборд `Ecommerce Monitoring Overview` → `API Errors (4xx & 5xx)` и найти сервис/момент начала роста.
  2. В дашборде `Ecommerce Centralized Logs` отфильтровать `{service="<svc>", level="ERROR"}` и посмотреть `traceback` и `request_id`.
  3. Проверить зависимости сервиса: PostgreSQL (`pg_up`), межсервисные HTTP-клиенты (`users`, `catalog`, `cart`, `payments`), и внешние интеграции (Stripe/SMTP/SMS).
  4. При недавнем релизе — проверить миграции и совместимость конфигурации.

### `HighHttpLatencyP95`
- **Условие:** `p95` длительности HTTP-запросов > `1.0` с за `5m` (при наличии запросов), в течение `3m` (`severity: warning`).
- **Что проверить:**
  1. Проверить в Prometheus/Grafana конкретный `route` (запрос `histogram_quantile(0.95, sum by (service, route, le) (rate(http_request_duration_seconds_bucket[5m])))`).
  2. Проверить нагрузку и блокировки в PostgreSQL (`pg_stat_database_numbackends`, `pg_stat_activity`, долгие транзакции).
  3. Проверить медленные межсервисные вызовы в логах (`duration_ms` в JSON-логах и `upstream_response_time` у `gateway`).
  4. Оценить, требуется ли горизонтальное масштабирование (`--scale <service>=N`) или оптимизация SQL-запроса.

### `RabbitMQDLQMessages`
- **Условие:** в любой очереди с `dlq` в имени > `0` сообщений в течение `1m` (`severity: warning`).
- **Что проверить:**
  1. Открыть RabbitMQ Management (`http://127.0.0.1:15672`) → `Queues` и посмотреть содержимое очереди `<queue>` (не удаляйте сообщения до разбора).
  2. Найти в логах соответствующие записи с `Dead-lettering` или `request_id` (`{level="WARNING"} |= "Dead-lettering"`).
  3. Определить причину: нарушение контракта/версии события, `DataError` в БД или некорректные входные данные.
  4. После исправления причины переотправить сообщения из DLQ с помощью `scripts/dlq_tool.py` (см. [docs/notifications.md](notifications.md#инструмент-разбора-и-переотправки-dlq-scriptsdlq_toolpy)). Сначала запустите команду в режиме просмотра без `--replay`, затем переотправьте с явным `--replay --limit N`.

### `OutboxStaleEvents`
- **Условие:** `outbox_oldest_pending_age_seconds > 60` в течение `2m` (`severity: warning`).
- **Что проверить:**
  1. Состояние RabbitMQ (`docker compose ps rabbitmq`, логи брокера, очереди и место на диске).
  2. Состояние соответствующего outbox-воркера (`orders-outbox`, `payments-outbox`, `users-outbox`) и его метрики `worker_cycles_total{status="error"}`.
  3. Таблицу outbox в БД (например, `last_error`, `retry_count` для `status='pending'` в `order_outbox_events` / `payment_outbox_events`, либо `published_at IS NULL` в `user_outbox_events`).
  4. Для `orders-outbox` также проверить доступность внутренних HTTP-эндпоинтов `cart` и `catalog` (события `order.cart_clear`, `order.stock_release`).

### `WorkerStuck`
- **Условие:** `(worker_last_success_timestamp_seconds > 0 and (time() - worker_last_success_timestamp_seconds) > 120) or (worker_last_success_timestamp_seconds == 0 and (time() - worker_start_timestamp_seconds) > 120)` в течение `2m` (`severity: critical`). Ветка `worker_last_success_timestamp_seconds == 0` гарантирует срабатывание и у воркера, который ни разу не завершил успешный цикл после старта.
- **Что проверить:**
  1. Статус и healthcheck контейнера воркера: `docker compose ps <worker>`.
  2. Логи воркера: `docker compose logs --tail=100 <worker>` — повторяющиеся ошибки подключения к БД или RabbitMQ.
  3. Проверить свежесть heartbeat-файла внутри контейнера и рост `worker_cycles_total{status="error"}`.
  4. Если воркер завис без ошибок в логах, проверить зависшие I/O-вызовы (SMTP/SMS/HTTP) и перезапустить контейнер.

### `NotificationDeliveryPermanentFailure`
- **Условие:** `sum by (channel) (increase(notification_deliveries_failed_total[15m])) > 0` в течение `1m` (`severity: warning`).
- **Что проверить:**
  1. В Grafana открыть дашборд `Ecommerce Monitoring Overview` → панели `Notification Permanent Failures (15m)` и `Provider Auth Errors (SMTP / Twilio, 15m)`, чтобы увидеть канал (`email`/`sms`), причину (`auth_error`, `tls_error`, `permanent_smtp_error`, `invalid_recipient`, `max_attempts_exhausted`) и наличие ошибок авторизации провайдера.
  2. В логах `notifications` (`{service="notifications"} |= "Delivery failed"` или `level="ERROR"`) проверить `error_kind`, `order_id`, `event_id` и код ответа провайдера (секреты и контакты редактируются).
  3. При `auth_error` или `tls_error` проверить `SMTP_SECURITY`, `SMTP_USERNAME`/`SMTP_PASSWORD`, срок действия CA/сертификата либо `SMS_ACCOUNT_SID`/`SMS_AUTH_TOKEN` (см. [docs/notifications.md](notifications.md)).
  4. При `invalid_recipient` / `permanent_smtp_error` убедиться, что адрес/номер клиента валиден, и не повторять отправку вслепую.
  5. При `max_attempts_exhausted` проверить доступность SMTP/Twilio и логи предыдущих попыток.

### `PaymentRefundFailure`
- **Условие:** `sum by (reason) (increase(payment_refund_failures_total[15m])) > 0` в течение `1m` (`severity: critical`).
- **Причины (`reason`):** `timeout`, `stripe_transient_error`, `stripe_permanent_error`, `stripe_refund_failed`, `config_error`, `amount_mismatch`, `refund_failed_after_succeeded`.
- **Что проверить:**
  1. Запустить команду администратора в режиме просмотра (ничего не меняет в Stripe, пишет запись `inspect` в `payment_refund_audit_logs`):
     `docker compose exec payments python scripts/refund_admin.py` (или `--order-id <ORDER_ID> --json`).
  2. Проверить записи в таблице `payment_refunds` БД `payments` (`status`, `retry_count`, `last_error`, `idempotency_key`, `stripe_refund_id`, `stripe_payment_intent_id`).
  3. Проверить `payment_discrepancies` (`source = 'refund'`) в БД `payments` и `order_payment_discrepancies` (`reason IN ('refund_failed', 'refund_amount_mismatch', 'unexpected_refund_on_order')`) в БД `orders`.
  4. Проверить логи `payments` и `payments-outbox` (`{service="payments"} |= "refund"`) и состояние Stripe (по `stripe_refund_id` или `idempotency_key`). **Не запускайте повторный возврат с новым `idempotency_key` вручную!**
  5. При `timeout` / `stripe_transient_error` / `config_error`: воркер `payments-outbox` автоматически повторяет запрос с экспоненциальной задержкой до 1 часа и случайным разбросом (`jitter`) минимум **3 суток**; счётчик попыток сам никогда не переводит возврат в `failed`. После истечения окна хранения idempotency key в Stripe (`23h`) перед повтором автоматически вызывается `list_refunds` по `payment_intent`.
  6. При `config_error` проверить `STRIPE_SECRET_KEY` / `STRIPE_MODE` в окружении `payments` и `payments-outbox`; после исправления ключа возврат продолжится автоматически.
  7. При `amount_mismatch` (частичный ручной возврат или несовпадение валюты): заказ **не** переводится в `refunded`, пока сумма успешных возвратов в Stripe не совпадёт с полной суммой заказа и валютой.
  8. При `refund_failed_after_succeeded`: товар повторно **не** списывается, повторное письмо об успехе **не** отправляется. Случай виден в `scripts/refund_admin.py` — требуется разбор в Stripe Dashboard.
  9. При необходимости безопасного ручного повтора после сверки со Stripe:
     `docker compose exec payments python scripts/refund_admin.py --retry --order-id <ORDER_ID> --actor <NAME> --reason "<PRICHINA>"`. Команда сначала сверяет возвраты в Stripe и **не создаёт** второй возврат при наличии успешного или ожидающего; каждое действие журналируется в `payment_refund_audit_logs`.

### `PaymentRefundStuck`
- **Условие:** `payment_refund_oldest_incomplete_age_seconds > 3600` в течение `1m` (`severity: critical`).
- **Что проверить:**
  1. Выполнить `docker compose exec payments python scripts/refund_admin.py` и определить `order_id`, `status`, `retry_count`, `age_seconds`, `last_error` и наличие расхождений.
  2. Проверить состояние `payments-outbox` (`docker compose ps payments-outbox`, логи), доступность Stripe API и корректность `STRIPE_SECRET_KEY`.
  3. Убедиться, что в Stripe Webhook Endpoint включены все обязательные события:
     `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `refund.created`, `refund.updated`, `refund.failed`, `charge.refunded`.
  4. Учесть, что `charge.refunded` используется только как сигнал для запроса актуального состояния возврата из Stripe, а не как прямое подтверждение.
  5. При необходимости после устранения причины запустить безопасную сверку/повтор: `docker compose exec payments python scripts/refund_admin.py --retry --order-id <ORDER_ID> --actor <NAME> --reason "<PRICHINA>"`.

### `PaymentRefundUnresolvedFailed`
- **Условие:** `max by (service) (payment_refunds_unresolved_failed) > 0` в течение `1m` (`severity: critical`).
- **Смысл:** число возвратов со статусом `failed` либо с расхождением `refund_failed_after_succeeded` без последующего успешного возврата (`completed_at > discrepancy.created_at`). В отличие от `PaymentRefundFailure` (окно `15m`), алерт **остаётся активным**, пока случай не будет явно разрешён.
- **Что проверить:**
  1. Выполнить `docker compose exec payments python scripts/refund_admin.py` для просмотра всех неразрешённых случаев и `superseded_stripe_refund_ids` в аудит-логе `payment_refund_audit_logs`.
  2. После сверки в Stripe запустить `docker compose exec payments python scripts/refund_admin.py --retry --order-id <ORDER_ID> --actor <NAME> --reason "<PRICHINA>"`.
  3. Убедиться, что после успешного завершения нового возврата метрика `payment_refunds_unresolved_failed` опустилась до `0` и алерт погас.

## Проверки

Проверка конфигурации Prometheus, правил алертов, unit-тестов правил (`promtool test rules`) и Alertmanager:

```bash
docker run --rm \
  -v "$(pwd)/observability/prometheus/prometheus.yml:/etc/prometheus/prometheus.yml:ro" \
  -v "$(pwd)/observability/prometheus/rules:/etc/prometheus/rules:ro" \
  --entrypoint /bin/promtool prom/prometheus:v3.2.1 check config /etc/prometheus/prometheus.yml

docker run --rm \
  -v "$(pwd)/observability/prometheus/rules:/etc/prometheus/rules:ro" \
  --entrypoint /bin/promtool prom/prometheus:v3.2.1 check rules /etc/prometheus/rules/alerts.yml

docker run --rm \
  -v "$(pwd)/observability/prometheus/rules:/etc/prometheus/rules:ro" \
  -v "$(pwd)/observability/prometheus/tests:/etc/prometheus/tests:ro" \
  --entrypoint /bin/promtool prom/prometheus:v3.2.1 test rules /etc/prometheus/tests/alerts_test.yml

docker run --rm \
  -v "$(pwd)/observability/alertmanager/alertmanager.yml:/etc/alertmanager/alertmanager.yml:ro" \
  --entrypoint /bin/amtool prom/alertmanager:v0.28.1 check-config /etc/alertmanager/alertmanager.yml
```

Изолированная E2E-проверка мониторинга и алертов (с короткими интервалами без изменения рабочих порогов):

```bash
make test-monitoring-e2e
```
