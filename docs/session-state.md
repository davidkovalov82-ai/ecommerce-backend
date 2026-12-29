# Session State

- **Текуща задача**: Этап 2 — API Gateway (ветка `feat/stage-2-gateway`, от `main` `55aec91`).
- **Реализирано**:
  - Общие nginx-include в `gateway/conf/*.conf` (`http_common`, `upstreams_prod`, `upstreams_e2e`, `proxy_common`, `response_headers`, `server_common`); тонкие `nginx.conf`, `nginx.e2e.conf`, `nginx.tls.conf`.
  - `X-Request-ID` (`[A-Za-z0-9_-]{8,64}`), генерация `$request_id`, возврат во всех ответах и логирование в `gateway_access`.
  - Уровневый rate limiting по `$binary_remote_addr` (`api_limit`: `30r/s burst=60`, `auth_limit`: `60r/m burst=10`, `webhook_limit`: `60r/s burst=120`) с `429` JSON + `Retry-After: 5`; перезапись `X-Forwarded-For` на `$remote_addr`.
  - `server_tokens off`, security headers, `client_max_body_size 1m`, явные таймауты, явный CORS через `25-cors-map.sh` и `GATEWAY_CORS_ALLOWED_ORIGINS` (по умолчанию пусто, без `*`).
  - `proxy_intercept_errors off`, JSON-ошибки `413/429/502/503/504`, независимый `/gateway/health` и healthcheck контейнера; JSON `404` для `/internal/*`.
  - Локальный TLS: `compose.tls.yaml` (`127.0.0.1:8443`, TLS 1.2/1.3, без HSTS) и `scripts/generate_gateway_tls_cert.sh` (`*.key`/`*.crt` в `.gitignore`).
  - `make test-gateway-e2e`, `scripts/gateway_e2e_verify.py`, `scripts/test_gateway_e2e.sh`, job `gateway-e2e-checks` в CI; исправлены проверки в `orders_e2e_verify.py` (`"nginx"`) и `k5_e2e_verify.py` (`wait_until` для асинхронного снятия резерва).
- **Проверено**: `nginx -t` (3 конфига), `compose config -q`, `ruff` (6 сервисов + скрипты), `pytest` (307 passed), все 7 E2E-сьютов, чистый старт `-p commerce-test`, `--scale catalog=2` (6+6 запросов), `compose.tls.yaml` (TLS 1.2/1.3 без HSTS), восстановление основного `commerce` стека (все `healthy`, volume сохранены).
- **Непроверено**: push/PR/merge (не выполнялись по правилам); этапы 3–8 вне объёма.
- **Работещи команди**: `docker compose up -d`, `docker compose -f compose.yaml -f compose.tls.yaml up -d`, `make test-{gateway,users,catalog,cart,orders,k4,k5}-e2e`.
- **Засегнати файлове**: `gateway/*`, `compose.yaml`, `compose.e2e.yaml`, `compose.tls.yaml`, `scripts/*`, `Makefile`, `.github/workflows/ci.yml`, `.gitignore`, `.env.example`, `README.md`, `TODO.md`, `docs/ROADMAP.md`, `docs/session-state.md`.
- **Следваща стъпка**: Ревью ветки `feat/stage-2-gateway`, при необходимости push/merge; затем этап 3 (логи) по запросу пользователя.
