# Дорожная карта масштабирования и эксплуатации

| Этап | Название | Статус |
|---|---|---|
| **1** | Подготовка проекта к масштабированию | **Готово** |
| **2** | Gateway | **Готово** |
| **3** | Логи | **Готово** |
| **4** | Мониторинг | **Готово** |
| **5** | Уведомления | **Готово** |
| **6** | Образы в CI | Не начат |
| **7** | Kubernetes | Не начат |
| **8** | Деплой | Не начат |

## Критерии готовности по этапам

### Этап 1. Подготовка проекта к масштабированию — **Готово**
- [x] Одноразовые сервисы миграций (`*-migrate`); `alembic` убран из `Dockerfile` и `command` API/воркеров.
- [x] `/health/live` и `/health/ready` (`SELECT 1` с таймаутом, `503` при сбое БД) во всех 5 HTTP-сервисах; старый `/health` сохранён.
- [x] Healthcheck API использует `/health/ready`; воркеры проверяют свежесть heartbeat.
- [x] Порты `8001–8005` вынесены из `compose.yaml` в `compose.debug.yaml` (`127.0.0.1`).
- [x] В gateway добавлен динамический DNS (`resolve`), `POST /webhooks/stripe` и блок `/internal/*` (`404`).
- [x] Обязательные секреты через `${VAR:?...}`, разделение настроек по ролям, удаление `JWT_SECRET` и `container_name`, `.env.example` и инструкция смены паролей ([docs/operations.md](operations.md)).
- [x] Пустой `STRIPE_WEBHOOK_SECRET` отклоняет webhook (`503`); в `SMS_MODE=live` обязателен `SMS_FROM_NUMBER`.

### Этап 2. Gateway — **Готово**
- [x] Общие nginx-include в `gateway/conf/*.conf` без дублирования правил в `nginx.conf`, `nginx.e2e.conf`, `nginx.tls.conf`.
- [x] Валидация/генерация `X-Request-ID` (`[A-Za-z0-9_-]{8,64}`), возврат во всех ответах и запись в access log.
- [x] Rate limiting (`api_limit`, `auth_limit`: `10r/m burst=5 nodelay`, `webhook_limit`) с `429` JSON + `Retry-After` и перезаписью `X-Forwarded-For`.
- [x] Security headers, `server_tokens off`, `client_max_body_size 1m`, явные таймауты, явный CORS без `*`.
- [x] JSON-ошибки gateway (`413`, `429`, `502`, `503`, `504`) без подмены ответов сервисов; независимый `/gateway/health`.
- [x] Локальный TLS в `compose.tls.yaml` (`127.0.0.1:8443`, TLS 1.2/1.3, без HSTS) и E2E `make test-gateway-e2e`.

### Этап 3. Логи — **Готово**
- [x] Однострочные JSON-логи во всех 6 сервисах (API, воркеры, миграции, uvicorn) и gateway без query string; уровень через `LOG_LEVEL`, подавление успешных health-проверок.
- [x] Сквозной `request_id` через внутренние HTTP-вызовы, outbox-таблицы и заголовки RabbitMQ с очисткой контекста.
- [x] Редактирование секретов/токенов/заголовков и маскирование email/телефонов с unit-тестами.
- [x] Стек `Loki + Alloy + Grafana` в `compose.observability.yaml` (хранение 7 дней, низкокардинальные labels, без анонимного входа, автопровижининг datasource и дашборда) и ротация логов Docker.
- [x] Независимость магазина от сбоев Loki/Alloy/Grafana, [docs/logging.md](logging.md) и E2E `make test-logging-e2e`.

### Этап 4. Мониторинг — **Готово**
- [x] Метрики `/metrics` (`prometheus-client`: RPS, ошибки 4xx/5xx, гистограмма длительности) во всех 5 HTTP-сервисах с шаблонами маршрутов (`unmatched` для неизвестных путей), без ID/email в labels и с исключением `/metrics` и `/health*` из метрик и access-логов.
- [x] Внутренние порты метрик во всех 6 воркерах (`9101–9106`, тихий HTTP-сервер без текстовых логов в `stderr`, сбой метрик не останавливает воркер) и метрики outbox (`pending` и возраст старейшего события, обновляемые при недоступном RabbitMQ).
- [x] Встроенный плагин `rabbitmq_prometheus` (глубина очередей и DLQ) и `postgres-exporter` с отдельной read-only ролью `pg_monitor` (без доступа к таблицам приложений).
- [x] Prometheus (хранение 7 дней в volume, Docker DNS SD для `--scale catalog=2`) и Alertmanager (письма в Mailpit) в `compose.observability.yaml` с YAML-якорями и зафиксированными версиями, без публикации портов наружу; `/metrics` заблокирован на gateway (`404 JSON`).
- [x] Автопровижининг datasource `Prometheus` и дашборда `Ecommerce Monitoring Overview` в Grafana.
- [x] Проверенные `promtool` правила алертов (`ServiceDown` с учётом `absent` для Docker DNS, `PostgresDown`, `HighHttp5xxRate`, `HighHttpLatencyP95`, `RabbitMQDLQMessages`, `OutboxStaleEvents`, `WorkerStuck`), runbook [docs/monitoring.md](monitoring.md) и E2E `make test-monitoring-e2e`.

### Этап 5. Уведомления — **Готово**
- [x] Реальный SMTP в `services/notifications` и `services/users` (`SMTP_SECURITY=none|starttls|tls`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_CA_FILE`), постоянная проверка TLS-сертификата, запрет логина/пароля при `none`, совместимость с Mailpit и разделение временных (`4xx`, таймаут, обрыв) и постоянных (`5xx`, `auth_error`, `tls_error`) ошибок.
- [x] Twilio SMS: повторение `429`/`5xx`/`408`/сетевых сбоев; отсутствие повторов для неверного номера (`400`) и ошибок авторизации (`401`/`403`) с логом `ERROR` и метриками `notification_provider_auth_errors_total` / `notification_deliveries_failed_total`.
- [x] DLX/DLQ для `catalog.user_events` (`catalog.dlx` → `catalog.user_events.dlq`) через RabbitMQ policy без пересоздания durable-очереди и потери сообщений на существующем volume.
- [x] Единый инструмент `scripts/dlq_tool.py` (по умолчанию только просмотр, `--replay --limit N`, `confirm_delivery()` перед `ack`, маскирование ПДн/секретов, обработка `x-death` с `datetime`/`bytes`, идемпотентность).
- [x] Долги этапа 4: `WorkerStuck` для холодных воркеров (`worker_start_timestamp_seconds`), `promtool test rules` для всех 8 алертов в CI, метрики/алерт `NotificationDeliveryPermanentFailure` и панели 17/18 в Grafana.
- [x] Ручной smoke-скрипт `scripts/smoke_notifications.py` (не запускается в pytest и CI), документация [docs/notifications.md](notifications.md), runbook в [docs/monitoring.md](monitoring.md) и E2E-проверки в `make test-k4-e2e` / `make test-users-e2e`.

### Этап 6. Образы в CI
- [ ] Воспроизводимая сборка Docker-образов всех 6 сервисов в CI и публикация в container registry.
- [ ] Неизменяемые теги по commit SHA и релизам, кэширование слоёв.
- [ ] Сканирование образов на критические уязвимости.

### Этап 7. Kubernetes
- [ ] Helm-чарт или Kustomize-манифесты для всех сервисов, миграций (Jobs) и инфраструктуры.
- [ ] `livenessProbe` → `/health/live`, `readinessProbe` → `/health/ready`, лимиты CPU/RAM.
- [ ] HPA для масштабируемых API-сервисов, `NetworkPolicy` для изоляции `/internal/*` и БД.
- [ ] Успешный запуск и прогон E2E-сценария в локальном/тестовом кластере (kind/k3s).

### Этап 8. Деплой
- [ ] Автоматизированный деплой в staging и production с предварительным запуском миграций.
- [ ] Проверенная процедура rollback и регулярные бэкапы PostgreSQL с тестовым восстановлением.
- [ ] Автоматические post-deploy smoke-тесты критического пути покупки.
