# Дорожная карта масштабирования и эксплуатации

| Этап | Название | Статус | Краткое описание |
|---|---|---|---|
| **1** | Подготовка проекта к масштабированию | **Готово** | Одноразовые миграции, health-пробы (`/health/live`, `/health/ready`, heartbeat воркеров), закрытие портов `8001–8005` (`compose.debug.yaml`), `/webhooks/stripe` и блок `/internal/*` в gateway, обязательные секреты и разделение настроек по ролям, удаление `JWT_SECRET` и `container_name`, динамический DNS в nginx |
| **2** | Gateway | **Готово** | Общие nginx-include, `X-Request-ID`, уровневый rate limiting (`429` JSON + `Retry-After`) и перезапись `X-Forwarded-For`, security headers, таймауты, `client_max_body_size`, явный CORS, JSON-ошибки gateway, `/gateway/health`, локальный TLS (`compose.tls.yaml`, TLS 1.2/1.3 без HSTS) и E2E-сьют `make test-gateway-e2e` |
| **3** | Логи | **Готово** | Однострочные JSON-логи (включая воркеры, миграции и gateway без query string), сквозной `request_id` (HTTP + outbox + заголовки RabbitMQ), маскирование секретов/ПДн, стек `Loki + Alloy + Grafana` (`compose.observability.yaml`, хранение 7 дней, без анонимного входа), ротация логов Docker, `make test-logging-e2e` и `docs/logging.md` |
| **4** | Мониторинг | Не начат | Метрики Prometheus (HTTP, latency, ошибки, глубина очередей RabbitMQ, outbox lag), дашборды Grafana, базовые алерты |
| **5** | Уведомления | Не начат | Расширение канала уведомлений, шаблоны, защита от спама, реальные провайдеры Email/SMS в staging/prod, контроль DLQ |
| **6** | Образы в CI | Не начат | Сборка и публикация Docker-образов в registry (GHCR), тегирование по SHA/semver, кэширование слоёв, проверка уязвимостей (Trivy) |
| **7** | Kubernetes | Не начат | Манифесты/Helm-чарты для Deployment, Service, Job миграций, Ingress, Probes, Secret/ConfigMap, HPA и сетевых политик |
| **8** | Деплой | Не начат | Воспроизводимый деплой в staging/production, автоматический запуск миграций, rollback-процедура, бэкапы БД и smoke-тесты после выката |

---

## Критерии готовности по этапам

### Этап 1. Подготовка проекта к масштабированию — **Готово**
- [x] Вынесены одноразовые сервисы миграций (`users-migrate`, `catalog-migrate`, `cart-migrate`, `orders-migrate`, `payments-migrate`, `notifications-migrate`), `alembic` убран из `Dockerfile` и `command` API/воркеров.
- [x] Во всех 5 HTTP-сервисах добавлены `/health/live` и `/health/ready` (`SELECT 1` с таймаутом, `503` при недоступной БД), старый `/health` сохранён.
- [x] Healthcheck всех API использует `/health/ready`; healthcheck всех 6 воркеров проверяет только свежесть heartbeat (обновляется после успешного цикла, включая пустую очередь).
- [x] Порты `8001–8005` убраны из `compose.yaml` и вынесены в `compose.debug.yaml` с привязкой к `127.0.0.1`.
- [x] Gateway (`nginx:1.27.5-alpine`) использует динамический DNS (`resolver 127.0.0.11`, `zone`, `resolve`), проксирует `POST /webhooks/stripe` на `payments` и возвращает `404` на `/internal/*`.
- [x] В `payments` пустой `STRIPE_WEBHOOK_SECRET` отклоняет любой webhook (`503`); в `test` сервис стартует без ключей Stripe, в `live` оба ключа обязательны.
- [x] Дефолтные пароли и токены убраны из `compose.yaml` и `app/config.py`, настройки разделены по ролям (миграции / воркеры / API), `JWT_SECRET` удалён, добавлен корневой `.env.example`, в `notifications` при `SMS_MODE=live` обязателен `SMS_FROM_NUMBER`.
- [x] Воркерам с RabbitMQ добавлен `depends_on: rabbitmq: service_healthy`; `container_name` удалён из всех сервисов; в CI добавлены `cart-e2e-checks` и `catalog-e2e-checks`.
- [x] Описана смена паролей PostgreSQL и RabbitMQ в уже созданных volume ([docs/operations.md](operations.md)).
- [x] Проверки пройдены: чистый запуск (`-p commerce-test`), повторный запуск, остановка БД (`503`/`200`), недоступность `8001–8005`, `/internal/* -> 404`, webhook (`503` без секрета и `400` с неверной подписью через gateway), `--scale catalog=2` (обе копии `healthy`, обе обслужили запросы), `ruff`, `pytest` (307 тестов) и все 6 E2E-сьютов.

### Этап 2. Gateway — **Готово**
- [x] Общая конфигурация вынесена в `gateway/conf/*.conf`; `nginx.conf`, `nginx.e2e.conf` и `nginx.tls.conf` не дублируют правила.
- [x] `X-Request-ID` принимается только по `[A-Za-z0-9_-]{8,64}`, иначе генерируется новый; пробрасывается upstream-сервисам, возвращается во всех ответах и пишется в access log.
- [x] Уровневый rate limiting по `$binary_remote_addr` (`api_limit`: `30r/s burst=60`, `auth_limit`: `10r/m burst=5` на `/auth/login`, `/users`, `/auth/password-reset/request`, `/auth/password-reset/confirm`, `/users/me/change-password`, `webhook_limit`: `60r/s burst=120`; в E2E отдельный `rate_limits_e2e.conf` с `auth_limit: 10r/s`) с `429` JSON + `Retry-After` (`6` для `auth_limit`, `1` для остальных) и перезаписью `X-Forwarded-For` на `$remote_addr`.
- [x] `server_tokens off`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `client_max_body_size 1m`, явные таймауты, CORS только по явному списку `GATEWAY_CORS_ALLOWED_ORIGINS` (пусто по умолчанию, без `*`).
- [x] `proxy_intercept_errors off`; JSON-ответы для gateway-ошибок `413`, `429`, `502`, `503`, `504`; независимый `GET /gateway/health` и healthcheck контейнера.
- [x] Локальный TLS вынесен в `compose.tls.yaml` (`127.0.0.1:8443`, TLS 1.2 и 1.3, без HSTS для localhost) со скриптом `scripts/generate_gateway_tls_cert.sh` (обычный запуск остаётся на HTTP `:8000`).
- [x] Добавлены `make test-gateway-e2e` и job `gateway-e2e-checks` в CI; пройдены `nginx -t` (все 3 конфига), `ruff`, `pytest` (307 тестов), все 7 E2E-сьютов, чистый старт `-p commerce-test`, `--scale catalog=2` (6+6 запросов) и проверка `compose.tls.yaml`.

### Этап 3. Логи — **Готово**
- [x] Единый однострочный JSON-формат логов во всех 6 сервисах (API, воркеры, миграции, `uvicorn --no-access-log`) и в `gateway` (`escape=json`, без query string) с полями `timestamp` (UTC), `level`, `service`, `component`, `message`, `request_id` (+ `method`, `path`, `status`, `duration_ms` / `request_time`, `upstream`, `traceback` в той же строке), уровень через `LOG_LEVEL`, подавление успешных health-проверок.
- [x] Сквозной `request_id` через все 7 внутренних HTTP-клиентов, обратимые миграции nullable-колонки `request_id` в `user_outbox_events`, `order_outbox_events`, `payment_outbox_events` и `inbox_events`, передача в заголовке RabbitMQ `x-request-id` без изменения тела события, восстановление/очистка контекста в консьюмерах и `DeliveryWorker`, поддержка старых событий без ID.
- [x] Редактирование паролей, токенов/JWT, ключей, `Authorization`, `Cookie`, `Stripe-Signature`, кодов сброса, номеров карт и маскирование email/телефонов (покрыто unit-тестами `tests/test_logging.py` во всех 6 сервисах).
- [x] Стек `grafana/loki:3.4.2` (TSDB v13, 7 дней, без порта наружу) + `grafana/alloy:v1.8.1` (фильтр по проекту Compose, только низкокардинальные labels `service`, `component`, `level`) + `grafana/grafana:11.6.0` (`127.0.0.1:3000`, пароль обязателен, анонимный вход выключен, автопровижининг datasource и дашборда) в `compose.observability.yaml`; ротация локальных логов Docker (`json-file`, `10m × 3`).
- [x] Полная независимость магазина от сбоев Loki/Alloy/Grafana; документация с риском Docker socket и примерами LogQL в [docs/logging.md](logging.md).
- [x] Проверки пройдены: `ruff`, `pytest` (331 тест), обратимые миграции `up/down/up` (4 сервиса), `make test-logging-e2e` (сквозной `rid_order` во всех 10 компонентах, отсутствие утечек секретов/ПДн, работа при остановленном Loki), все 7 старых E2E-сьютов, чистый старт `-p commerce-test` без и с `compose.observability.yaml`.

### Этап 4. Мониторинг
- [ ] Метрики `/metrics` (RPS, ошибки 4xx/5xx, latency p50/p95/p99) во всех HTTP-сервисах.
- [ ] Метрики глубины очередей и DLQ RabbitMQ, отставание outbox-таблиц.
- [ ] Дашборды Grafana и проверенные тестовые алерты (5xx spike, недоступность БД, рост DLQ).

### Этап 5. Уведомления
- [ ] Интеграция и smoke-тестирование реальных провайдеров Email/SMS в staging.
- [ ] Версионированные шаблоны сообщений и защита от дублей/повторного спама.
- [ ] Процедура и инструменты разбора и повторной отправки сообщений из DLQ.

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
