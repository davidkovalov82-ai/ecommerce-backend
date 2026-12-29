# Session State

- **Текуща задача**: Этап 1 — подготовка проекта к масштабированию (ветка `feat/stage-1-scaling-prep`).
- **Реализирано**:
  - Одноразовые сервисы `*-migrate` в `compose.yaml` (и недостающие в `compose.e2e.yaml`); `alembic` убран из `Dockerfile` и API/воркеров.
  - `/health/live` и `/health/ready` (`SET LOCAL statement_timeout='2000'` + `SELECT 1`, `503` при сбое БД) во всех 5 HTTP-сервисах; heartbeat-проверки для всех 6 воркеров.
  - Порты `8001–8005` убраны из `compose.yaml` в `compose.debug.yaml` (`127.0.0.1`); `nginx:1.27.5-alpine` с динамическим DNS (`valid=2s`, `zone`, `resolve`), `/webhooks/stripe` → `payments`, `/internal/*` → `404`.
  - Пустой `STRIPE_WEBHOOK_SECRET` отклоняет webhook (`503`); настройки разделены по ролям; дефолтные пароли/токены и `JWT_SECRET` удалены; `.env.example`, `SMS_FROM_NUMBER` в live-режиме `notifications`.
  - `depends_on: rabbitmq: service_healthy` у всех AMQP-воркеров; `container_name` удалён; в CI добавлены `catalog-e2e-checks` и `cart-e2e-checks`.
  - Документация: `docs/ROADMAP.md` (этапы 1–8), `docs/operations.md` (смена паролей в volume), `README.md`, `TODO.md`.
- **Проверено**: ruff + pytest (307 passed), все 6 E2E-сьютов, чистый и повторный старт (`-p commerce-test`), остановка БД (`503`/`200`), закрытые `8001–8005`, `/internal/* -> 404`, webhook (`503`/`400`), `--scale catalog=2` (обе копии `healthy` и обслужили по 6 запросов).
- **Непроверено**: push/PR (не выполнялись по правилам); этапы 2–8 вне объёма.
- **Работещи команди**: `docker compose -f compose.yaml -f compose.debug.yaml up -d`, `make test-{users,catalog,cart,orders,k4,k5}-e2e`.
- **Засегнати файлове**: `compose*.yaml`, `gateway/nginx*.conf`, `services/*`, `.github/workflows/ci.yml`, `scripts/*`, `.env.example`, `docs/*`, `README.md`, `TODO.md`.
- **Следваща стъпка**: Пользователь создаёт корневой `.env` по `.env.example` (с текущими паролями существующих volume), ревьюит ветку `feat/stage-1-scaling-prep` и при необходимости выполняет push/merge.
