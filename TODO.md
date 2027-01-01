# TODO — открытые задачи

Список идей и улучшений вне уже завершённых этапов 1–3.

## Общие и технические улучшения

- [ ] Продумать общий переиспользуемый Python-модуль для `heartbeat.py`, health-роутов и `app/logging_config.py`, когда появится политика общих зависимостей.
- [ ] Заменить deprecated `TestClient`/`httpx` warning (`httpx2`) в тестовых зависимостях.
- [ ] Добавить автоматическую проверку `compose.yaml` + `compose.debug.yaml` + `compose.e2e.yaml` + `nginx -t` отдельным шагом в CI.
- [ ] Заменить `test`-дефолт `SMS_FROM_NUMBER` в `services/notifications/app/config.py` на явный флаг только в тестовых фикстурах.
- [ ] Убрать историческую папку `.tmp_keys_commerce-k4-e2e_m1In0R` из старых коммитов (только если понадобится переписывать историю; ключи проверены и не совпадают с `services/users/jwt_private.pem`).
- [ ] При добавлении новых значений `reason` в `services/notifications/app/worker.py` обновлять `NOTIFICATION_NON_RETRYABLE_REASONS` в `services/notifications/app/metrics.py` и тест `observability/prometheus/tests/alerts_test.yml`.

## Gateway (будущие этапы)

- [ ] Включить HTTP → HTTPS редирект и заголовок HSTS на реальном production-домене с доверенным CA-сертификатом (для `localhost` в `compose.tls.yaml` намеренно не включено).
- [ ] Распределённый rate limiting (например, на Redis) при горизонтальном масштабировании самого API Gateway на несколько инстансов.
- [ ] Определить политику доступа к Swagger UI (`/docs`, `/openapi.json`), если потребуется открывать его через Gateway (например, за VPN/basic auth или только в dev-профиле).

## Логирование и наблюдаемость

- [ ] Заменить монтирование `/var/run/docker.sock` в Kubernetes (этап 7) на DaemonSet (чтение `/var/log/pods` / journald) или ограниченный `docker-socket-proxy`.
- [ ] Отключить `discover_service_name` в Loki (если потребуется убрать автоматически добавляемый label `service_name`, дублирующий `service`).
- [ ] Добавить OpenTelemetry distributed tracing (W3C `traceparent` / spans) поверх существующего `X-Request-ID`.
- [ ] Перевести `error_log` nginx в структурированный формат или разбирать его отдельным stage в Alloy.
- [ ] Добавить метрики API Gateway (`nginx-prometheus-exporter` или `stub_status` / VTS) в Prometheus и на дашборд Grafana.
- [ ] Настроить внешние каналы доставки Alertmanager (Slack / Telegram / PagerDuty / production SMTP) для staging и production.
- [ ] Вынести `app/metrics.py` в общий переиспользуемый модуль вместе с `heartbeat.py` и `logging_config.py`, когда появится политика общих зависимостей.

## Уведомления (будущие этапы)

- [ ] Версионированные HTML/текстовые шаблоны email и SMS (включая локализацию) и защита от повторного спама при массовых переотправках.
- [ ] Фильтрация в `scripts/dlq_tool.py` по `event_type` и диапазону времени `x-death` для выборочного разбора больших DLQ.
- [ ] Автоматизированный запуск `scripts/smoke_notifications.py` в отдельном ручном workflow/staging-окружении с реальными провайдерами после настройки staging-секретов.
- [ ] Добавить административный инструмент/эндпоинт для ручного пересмотра зависших `refund_pending` заказов после разбора в Stripe Dashboard (сейчас возврат безопасно финализируется webhook `refund.updated`/`charge.refunded` или `scripts/reconcile_payments.py`).

## Этап 7 (Kubernetes)

- [ ] За Ingress gateway будет видеть IP самого Ingress вместо IP клиента, поэтому настроить `real_ip` (`set_real_ip_from` только для доверенных адресов/CIDR Ingress, `real_ip_header X-Forwarded-For`, `real_ip_recursive on`), не доверяя произвольному `X-Forwarded-For` от клиентов.
