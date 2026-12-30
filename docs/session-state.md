# Session State

- **Текуща задача**: Этап 3 — централизованные логи (ветка `feat/stage-3-logging`, от `main` `3c127be`).
- **Реализирано**:
  - Однострочный JSON-формат логов во всех 6 сервисах (API, воркеры, миграции, `uvicorn --no-access-log`, `only_if_unconfigured=True` в `app/main.py`) и в `gateway` (`escape=json`, без query string); `LOG_LEVEL`, подавление health-проверок, `traceback` внутри строки, редактирование секретов/ПДн и маскирование email/телефонов.
  - Сквозной `request_id`: 7 внутренних HTTP-клиентов, обратимые миграции `request_id` (`user_outbox_events`, `order_outbox_events`, `payment_outbox_events`, `inbox_events`), заголовок RabbitMQ `x-request-id` (тело не изменено), восстановление и очистка контекста в консьюмерах и `DeliveryWorker`.
  - `compose.observability.yaml`: `grafana/loki:3.4.2` (TSDB v13, 7 дней, volume), `grafana/alloy:v1.8.1` (`targets` + `relabel_rules`, фильтр по проекту Compose, только labels `service`, `component`, `level`), `grafana/grafana:11.6.0` (`127.0.0.1:3000`, пароль обязателен, анонимный вход выключен, автопровижининг datasource/дашборда); ротация логов Docker (`10m × 3`).
  - `make test-logging-e2e`, `scripts/logging_e2e_verify.py`, `scripts/test_logging_e2e.sh`, job `logging-e2e-checks` в CI; unit-тесты `tests/test_logging.py` во всех 6 сервисах.
  - Документация: `docs/logging.md` (LogQL, риск Docker socket), `.env.example`, `README.md`, `docs/ROADMAP.md` (этап 3 — **Готово**), `TODO.md`.
- **Проверено**: `ruff`, `pytest` (331 passed), обратимые миграции `up/down/up` (4 сервиса), `nginx -t` (3 конфига), все 8 E2E-сьютов (вкл. `make test-logging-e2e`: 10 компонентов по `rid_order`, 0 утечек, работа без Loki), чистый старт `-p commerce-test` без и с observability, восстановление основного `commerce` (все `healthy`, volume сохранены).
- **Непроверено**: push/merge (не выполнялись по правилам); этапы 4–8 вне объёма.
- **Работещи команди**: `docker compose -f compose.yaml -f compose.observability.yaml up -d`, `make test-{logging,gateway,users,catalog,cart,orders,k4,k5}-e2e`.
- **Засегнати файлове**: `services/*`, `gateway/conf/http_common.conf`, `observability/*`, `compose*.yaml`, `scripts/*`, `Makefile`, `.github/workflows/ci.yml`, `.env.example`, `README.md`, `TODO.md`, `docs/*`.
- **Следваща стъпка**: Ревью ветки `feat/stage-3-logging`, при необходимости push/merge; затем этап 4 (метрики/алерты) по запросу пользователя.
