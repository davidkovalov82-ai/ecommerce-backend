# E-Commerce Backend

Модульный бэкенд маркетплейса на микросервисной архитектуре: **6 независимых сервисов** (FastAPI, PostgreSQL 17, SQLAlchemy 2.0, Alembic, RabbitMQ) за **Nginx reverse proxy gateway**. Управление зависимостями выполняется через `uv`.

> [!NOTE]
> В `README.md` описана актуальная архитектура после выделения сервисов (`Users`, `Catalog`, `Cart`, `Orders`, `Payments`, `Notifications`).

---

## Архитектура проекта

```text
Клиент (HTTP)
   │
   ▼
Nginx Gateway (:8000)
   ├── /auth, /users                 ──► Users API (:8002)
   ├── /users/me/products (^~)       ──► Catalog API (:8003)
   ├── /products, /categories        ──► Catalog API (:8003)
   ├── /cart                         ──► Cart API (:8004)
   ├── /orders, /seller/shipments    ──► Orders API (:8000)
   ├── /webhooks/stripe (=)          ──► Payments API (:8001)
   └── /internal/*                   ──► 404 (заблокировано снаружи)

RabbitMQ (:5672 / UI :15672)     ◄──► Outbox / Consumer воркеры
Mailpit (SMTP :1025 / UI :8025)  ◄──  Users (reset password), Notifications (email)
PostgreSQL (:5432)               ──► 6 изолированных БД и ролей без прав superuser
```

> Дорожная карта этапов: [docs/ROADMAP.md](docs/ROADMAP.md).
> Смена паролей PostgreSQL и RabbitMQ в уже созданных volume: [docs/operations.md](docs/operations.md).
> Централизованные логи, Loki/Alloy/Grafana, риск Docker socket и LogQL: [docs/logging.md](docs/logging.md).
> Мониторинг, метрики Prometheus, дашборды Grafana, алерты Alertmanager и runbook: [docs/monitoring.md](docs/monitoring.md).
> Уведомления (SMTP TLS/STARTTLS, Twilio, DLQ Catalog, `scripts/dlq_tool.py` и ручной smoke-тест): [docs/notifications.md](docs/notifications.md).
> Аутентификация, refresh-токены, ротация, выход и очистка сессий: [docs/auth.md](docs/auth.md).

### Шесть независимых сервисов (`services/`)

| Сервис | Порт (host → container) | БД / роль по умолчанию | Назначение и фоновые процессы |
|---|---|---|---|
| **`services/users`** | `8002 → 8002` | `users` | Регистрация, вход, профиль, смена/сброс пароля, модерация (`block`/`unblock`/`close`), выпуск **RS256 JWT** (`jwt_private.pem`), публикация `GET /auth/public-key`, внутренний API `/internal/users/{id}`. Фоновый процесс: `users-outbox` (`scripts/process_outbox.py`). |
| **`services/catalog`** | `8003 → 8003` | `catalog` | Товары, категории (admin-only), товары продавца (`/users/me/products`), складские остатки и идемпотентные резервы/освобождения (`/internal/...`). Фоновый процесс: `catalog-user-consumer` (`scripts/consume_user_events.py`). |
| **`services/cart`** | `8004 → 8004` | `cart` | Корзина покупателя (`GET /cart`, `PUT`/`DELETE /cart/items/{product_id}`), снимки корзины с версией каждой позиции и идемпотентная версионная очистка по `order_id` (`/internal/...`). |
| **`services/orders`** | `8005 → 8000` | `commerce` / `commerce_app` | Оформление заказов (снимки товаров, цен и адреса доставки), идемпотентный checkout (`Idempotency-Key`), координация резервов/очистки корзины/оплаты/отмены, отправления продавцов (`/seller/shipments`), таблица расхождений `order_payment_discrepancies`. Фоновые процессы: `orders-outbox` (`scripts/process_outbox.py`), `orders-payment-consumer` (`scripts/consume_payment_events.py`), сверка `scripts/reconcile_orders.py`. |
| **`services/payments`** | `8001 → 8001` | `payments` | Интеграция со Stripe SDK, создание Checkout Session (`/internal/payments/checkout-sessions`), отмена/истечение сессий, **единственный** приёмник `POST /webhooks/stripe`. Только этот сервис хранит `STRIPE_SECRET_KEY` и `STRIPE_WEBHOOK_SECRET`. Фоновые процессы: `payments-outbox` (`scripts/process_outbox.py`), сверка `scripts/reconcile_payments.py`. |
| **`services/notifications`** | *(без HTTP API)* | `notifications` | Консьюмер событий из RabbitMQ (`order.paid`, `shipment.shipped`), дедупликация, доставка по независимым каналам **Email** (SMTP/Mailpit с поддержкой TLS/STARTTLS и SMTP AUTH) и **SMS** (Twilio с разделением временных и постоянных ошибок), ретраи, DLQ и инструмент `scripts/dlq_tool.py`. |

### Ключевые механизмы безопасности и надёжности

- **Асимметричный JWT (`RS256`)**: `Users` подписывает access-токены приватным ключом (`jwt_private.pem`, срок действия по умолчанию 15 минут). `Catalog`, `Cart` и `Orders` проверяют подпись публичным ключом (`jwt_public.pem`), а актуальный статус, роль и `token_version` проверяют через внутренний контракт `Users`. При недоступности `Users` защищённые операции не разрешаются автоматически.
- **Межсервисная авторизация (`X-Internal-Token`)**: внутренние эндпоинты `/internal/...` защищены отдельными токенами (`USERS_INTERNAL_AUTH_TOKEN`, `CATALOG_INTERNAL_AUTH_TOKEN`, `CART_INTERNAL_AUTH_TOKEN`, `PAYMENTS_INTERNAL_AUTH_TOKEN`). Пустой токен не отключает проверку.
- **Приоритетный маршрут на Gateway**: путь `/users/me/products` исторически начинается с `/users`, поэтому в [gateway/nginx.conf](gateway/nginx.conf) он явно выделен через `location ^~ /users/me/products` и направляется в `Catalog`, а не в `Users`.
- **Transactional Outbox / Inbox**: публикация событий в RabbitMQ и обработка входящих платежей/уведомлений выполняются без удержания DB-блокировок во время сетевого I/O (Stripe, SMTP, внутренние HTTP-вызовы выполняются вне открытых транзакций с `FOR UPDATE`); события дедуплицируются, а некорректные сообщения направляются в DLQ.
- **Исторические снимки и целостность данных**: `order_items` хранит неизменяемые снимки названия и цены товара на момент оформления заказа, а денежные суммы везде представлены целыми числами в минимальных единицах валюты (без `float`).
- **Изоляция БД и контейнеров**: скрипт [scripts/postgres_db_init.sh](scripts/postgres_db_init.sh) создаёт отдельные базы и роли без прав superuser для каждого из 6 сервисов. Все 6 Dockerfile используют multi-stage сборку и запускаются от непривилегированного пользователя `app` (`10001:10001`). Mailpit зафиксирован на теге `axllent/mailpit:v1.35.1`.

---

## Требования

- **Docker** и **Docker Compose** (рекомендуется для запуска всего стека)
- Для локальной разработки и запуска тестов без Docker для API:
  - **Python 3.13+**
  - **uv** (https://docs.astral.sh/uv/)
  - **PostgreSQL 17**

---

## Быстрый старт с Docker Compose

> [!IMPORTANT]
> Все команды `docker compose` необходимо выполнять из **корня репозитория**.

### 1. RSA-ключи для JWT (если отсутствуют)

В `compose.yaml` по умолчанию монтируются `./services/users/jwt_private.pem` и `./services/users/jwt_public.pem`. Если их ещё нет локально, сгенерируйте пару ключей:

```bash
cd services/users && uv run python scripts/generate_keys.py
cd ../..
```

*(Локальные файлы `*.pem` и `.env` не должны попадать в Git. Приватный ключ создаётся с правами `0600`, публичный — `0644`. На Linux-хостах и в CI передайте `USERS_CONTAINER_UID=$(id -u)` и `USERS_CONTAINER_GID=$(id -g)`, чтобы контейнер `users` мог читать приватный ключ без открытия прав для всех; по умолчанию используется `10001:10001`.)*

### 2. Настройка `.env` и запуск всего стека

В `compose.yaml` нет дефолтных паролей и внутренних токенов — все обязательные секреты проверяются через `${VAR:?...}`. Скопируйте [.env.example](.env.example) в `.env` и заполните значения:

```bash
cp .env.example .env
# отредактируйте .env, затем запустите:
docker compose up -d --build
```

*(По умолчанию с хоста открыт только Gateway `:8000` и инфраструктурные порты на `127.0.0.1`. Для локальной отладки с доступом к `127.0.0.1:8001–8005` подключайте [compose.debug.yaml](compose.debug.yaml) явно: `docker compose -f compose.yaml -f compose.debug.yaml up -d`. Файл намеренно назван не `compose.override.yaml`, чтобы он не подключался автоматически.)*

*(Для запуска со стеком наблюдаемости — Loki + Alloy + Prometheus + Alertmanager + PostgreSQL exporter + Grafana — добавьте `GRAFANA_ADMIN_PASSWORD` и `POSTGRES_EXPORTER_PASSWORD` в `.env` и выполните: `docker compose -f compose.yaml -f compose.observability.yaml up -d`. Grafana будет доступна только на `http://127.0.0.1:3001` без анонимного входа; порты Prometheus/Alertmanager/exporters наружу не публикуются, `/metrics` через gateway закрыт. Основной `compose.yaml` работает и без него. Подробнее — [docs/logging.md](docs/logging.md) и [docs/monitoring.md](docs/monitoring.md).)*

*(Для Stripe Sandbox/Live передайте `STRIPE_MODE`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` в `.env`. В режиме `test` сервис стартует с пустыми ключами, но `POST /webhooks/stripe` с пустым секретом всегда отклоняется с `503`. Для смены паролей в уже созданных volume см. [docs/operations.md](docs/operations.md).)*

### 3. Проверка состояния и остановка

```bash
# Статус всех контейнеров
docker compose ps

# Логи нужных сервисов
docker compose logs -f gateway orders payments

# Остановка БЕЗ удаления данных и Docker volumes
docker compose down
```

### 4. Где что открывать

| Компонент | Адрес |
|---|---|
| **Nginx Gateway** (единый публичный вход) | [http://localhost:8000](http://localhost:8000) (health: `/gateway/health`, legacy: `/health`; с `compose.tls.yaml`: `https://127.0.0.1:8443`) |
| **Users Swagger UI** | [http://localhost:8002/docs](http://localhost:8002/docs) |
| **Catalog Swagger UI** | [http://localhost:8003/docs](http://localhost:8003/docs) |
| **Cart Swagger UI** | [http://localhost:8004/docs](http://localhost:8004/docs) |
| **Orders Swagger UI** | [http://localhost:8005/docs](http://localhost:8005/docs) |
| **Payments Swagger UI** | [http://localhost:8001/docs](http://localhost:8001/docs) |
| **Mailpit Web UI** (почта) | [http://localhost:8025](http://localhost:8025) |
| **RabbitMQ Management UI** (`guest` / `guest`) | [http://localhost:15672](http://localhost:15672) |
| **PostgreSQL** | `localhost:5432` |

> [!TIP]
> Nginx (`:8000`, образ `nginx:1.27.5-alpine` с динамическим DNS `resolve`) реализует политики API Gateway:
> - **`X-Request-ID`**: принимает клиентский ID только по формату `[A-Za-z0-9_-]{8,64}`, иначе генерирует новый `$request_id`; пробрасывает сервисам, возвращает во всех ответах (включая ошибки) и пишет в access log.
> - **Rate limiting** (ключ — реальный адрес соединения `$binary_remote_addr`, `X-Forwarded-For` перезаписывается через `$remote_addr`):
>   - `api_limit` (общий API): `30r/s`, `burst=60 nodelay`;
>   - `auth_limit` (`= /auth/login`, `= /users`, `= /auth/password-reset/request`, `= /auth/password-reset/confirm`, `= /users/me/change-password`): `10r/m`, `burst=5 nodelay` (для E2E в [gateway/conf/rate_limits_e2e.conf](gateway/conf/rate_limits_e2e.conf) задаётся отдельный `10r/s`, рабочее значение проверяется на `gateway/nginx.conf` в `make test-gateway-e2e`);
>   - `auth_refresh_limit` (`= /auth/refresh`, `= /auth/logout`, `= /auth/logout-all`): `30r/m`, `burst=10 nodelay`, `Retry-After: 2` (в E2E `30r/s`);
>   - `webhook_limit` (`= /webhooks/stripe`): `60r/s`, `burst=120 nodelay`.
>   При превышении возвращает `429` JSON (`RATE_LIMIT_EXCEEDED`) с заголовком `Retry-After` (`6` для `auth_limit`, `2` для `auth_refresh_limit`, `1` для `api_limit` и `webhook_limit`).
> - **Префикс `/api/...`**: все публичные маршруты доступны также через `/api/...` (например, `/api/products`, `/api/auth/login`) через однократный `rewrite ^/api/(.+)$ /$1 last;`, поэтому лимиты (общие счётчики), CORS, `X-Request-ID` и JSON-ошибки идентичны, а `/api`, `/api/`, `/api/internal*` и `/api/metrics*` (включая вложенные и URL-encoded) возвращают JSON `404`. Заголовок `X-Auth-Mode` намеренно не добавлен в CORS `Access-Control-Allow-Headers` (фронтенд на том же домене).
> - **Защита, таймауты и CORS**: `server_tokens off`, заголовки `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Vary: Origin`; `client_max_body_size 1m`, `client_body_timeout 10s`, `client_header_timeout 10s`, `send_timeout 15s`, `proxy_connect_timeout 5s`, `proxy_send_timeout 15s`, `proxy_read_timeout 30s`. CORS задаётся явным списком `GATEWAY_CORS_ALLOWED_ORIGINS` (по умолчанию пусто, `*` запрещён).
> - **Ошибки и health**: `proxy_intercept_errors off` (ответы сервисов не подменяются); для ошибок самого gateway (`413`, `429`, `502`, `503`, `504`) возвращается JSON. `GET /gateway/health` не зависит от upstream-сервисов и используется в healthcheck контейнера (старый `/health` сохранён).
> - **Маршрутизация**: `POST /webhooks/stripe` проксируется на `payments` с сохранением тела и `Stripe-Signature`; `/internal/*` возвращает JSON `404`; `/docs` и `/openapi.json` через Gateway не проксируются (для Swagger и отладки подключайте `compose.debug.yaml` на `127.0.0.1:8001–8005`).
> - **Локальный TLS (необязательно)**: обычный запуск остаётся на HTTP `:8000`. Для HTTPS на `127.0.0.1:8443` (TLS 1.2 и 1.3, без HSTS для localhost) сгенерируйте самоподписанный сертификат и подключите [compose.tls.yaml](compose.tls.yaml):
>   ```bash
>   bash scripts/generate_gateway_tls_cert.sh
>   docker compose -f compose.yaml -f compose.tls.yaml up -d
>   ```
>   Сгенерированные ключи и сертификаты (`*.key`, `*.crt`) добавлены в `.gitignore`.
> - Stripe CLI можно направлять на `http://localhost:8000/webhooks/stripe` (или `https://127.0.0.1:8443/webhooks/stripe`).

---

## Локальная разработка (без Docker для API)

Можно поднять в Docker только инфраструктуру (`db`, `rabbitmq`, `mailpit`), а нужные сервисы запускать локально через `uv`:

```bash
# 1. Инфраструктура (из корня репозитория)
docker compose up -d db db-init rabbitmq mailpit

# 2. Users (8002) + outbox
cd services/users && uv sync --locked && uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8002
uv run python scripts/process_outbox.py --daemon

# 3. Catalog (8003) + консьюмер событий пользователей
cd services/catalog && uv sync --locked && uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8003
uv run python scripts/consume_user_events.py --daemon

# 4. Cart (8004)
cd services/cart && uv sync --locked && uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8004

# 5. Payments (8001) + outbox
cd services/payments && uv sync --locked && uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8001
uv run python scripts/process_outbox.py --daemon

# 6. Orders (8005 или 8000) + outbox + payment consumer
cd services/orders && uv sync --locked && uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8005
uv run python scripts/process_outbox.py --daemon
uv run python scripts/consume_payment_events.py --daemon

# 7. Notifications (фоновый воркер)
cd services/notifications && uv sync --locked && uv run alembic upgrade head
uv run python -m app.main
```

*(У каждого сервиса в каталоге `services/<name>/` есть свой `pyproject.toml`, `uv.lock`, `migrations/` и `tests/`.)*

---

## Тестирование и проверка кода

### Проверка всех 6 сервисов (Ruff + pytest)

```bash
for svc in users catalog cart orders payments notifications; do
  echo "=== $svc ==="
  (cd "services/$svc" && uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked pytest -q)
done
```

Автоформатирование в конкретном сервисе:

```bash
cd services/<name> && uv run --locked ruff format .
```

### Изолированные E2E-проверки ([Makefile](Makefile))

Все команды ниже запускают единый раннер [scripts/run_e2e.sh](scripts/run_e2e.sh) поверх `compose.yaml` + [compose.e2e.yaml](compose.e2e.yaml) с фиктивными значениями из [e2e.env](e2e.env) (корневой `.env` не требуется) и временными RSA-ключами (удаляются автоматически), **не трогая рабочий Compose и его volumes**:

```bash
make test-shop-e2e            # K6.2 + K6.3 + K6.4: Catalog (конкурентность), Cart, Orders (полный цикл + изоляция БД)
make test-gateway-e2e         # Этап 2: API Gateway (X-Request-ID, rate limit, XFF, CORS, ошибки, /gateway/health, TLS, порт 3000)
make test-storefront-e2e      # Ф2а: Витрина «Полка» (Playwright: auth cookie, F5, каталог, корзина, Mailpit, CSP, лимиты)
make test-logging-e2e         # Этап 3: Централизованные логи (JSON, request_id, маскирование, Loki/Alloy/Grafana)
make test-monitoring-e2e      # Этап 4: Мониторинг и алерты (Prometheus, Alertmanager, Grafana, outbox, scaling)
make test-users-e2e           # Связь Orders -> Users, авторизация и сохранение профиля после рестарта
make test-k4-e2e              # K4: outbox, RabbitMQ, Mailpit/SMS, redelivery, DLQ, multi-seller
make test-k5-e2e              # K5: Payments, сбои Orders/RabbitMQ, потерянный ответ Stripe, сверка, DLQ
make test-notifications-retry # Алиас к make test-k4-e2e
```

Прямой запуск через скрипт: `bash scripts/run_e2e.sh <shop|gateway|storefront|logging|monitoring|users|k4|k5>`.

### Витрина «Полка» (`frontend/`, порт `3000`)

- Через Compose витрина открывается на `http://localhost:3000` (обслуживается существующим Gateway: `/api/...` идёт с общими с портом `8000` лимитами, остальное — в не-root контейнер `frontend`).
- Для локальной разработки: `cd frontend && npm ci && npm run dev` (прокси `/api` на `http://localhost:8000`, переопределяется `VITE_API_PROXY_TARGET`).
- Ссылка сброса пароля по умолчанию ведёт на `http://localhost:3000/reset-password?token=...` (`PASSWORD_RESET_BASE_URL`), на `/reset-password` выставляется `Referrer-Policy: no-referrer`, токен сразу убирается из адресной строки.

---

## Основные API-эндпоинты

### 1. Users (`:8002`, через Gateway: `/auth`, `/users`)

- **`GET /health`** — проверка состояния сервиса.
- **`POST /users`** — регистрация (`email`, `password` от 15 до 128 символов) → `201 Created`, роль по умолчанию `customer`.
- **`POST /auth/login`** — вход (`email`, `password`) → `200 OK` с `access_token` (`RS256`, `15` минут), `token_type: "bearer"`, `expires_in`, `refresh_expires_in` (`Cache-Control: no-store`). Без заголовка `X-Auth-Mode` дополнительно возвращает `refresh_token` в JSON; с `X-Auth-Mode: cookie` отдаёт refresh-токен только в `HttpOnly; SameSite=Strict; Path=/api/auth` cookie (`Secure` по умолчанию). При блокировке/закрытии аккаунта возвращает `403`.
- **`POST /auth/refresh`** — ротация refresh-токена → `200 OK` с новой парой (при `X-Auth-Mode: cookie` берёт и обновляет только cookie, при ошибке удаляет cookie). Окно повторного использования `REFRESH_REUSE_GRACE_SECONDS=10` (0 отключает) для активной неотменённой сессии; после окна вся сессия отзывается (`401 INVALID_REFRESH_TOKEN`).
- **`POST /auth/logout`** — завершает текущую сессию (`204 No Content`, повтор безопасен, `Authorization` не требуется; при `X-Auth-Mode: cookie` читает и удаляет cookie). После обычного logout уже выданный access-токен может оставаться действительным до 15 минут.
- **`POST /auth/logout-all`** — завершает все сессии пользователя, удаляет cookie и сразу делает недействительными все access-токены через `token_version` → `204 No Content`.
- **`GET /users/me`** — профиль текущего пользователя (`id`, `email`, `role`, `display_name`).
- **`PATCH /users/me`** — обновление `display_name`.
- **`POST /users/me/change-password`** — смена пароля (`current_password`, `new_password` 15–128 символов) → `204 No Content`. Увеличивает `token_version` и отзывает все сессии.
- **`POST /auth/password-reset/request`** — запрос сброса пароля по `email` → `202 Accepted` (письмо с одноразовой ссылкой `?token=...` отправляется в Mailpit; есть rate limiting `429`).
- **`POST /auth/password-reset/confirm`** — установка нового пароля по `token` и `new_password` → `204 No Content`. Увеличивает `token_version` и отзывает все сессии.
- **`POST /users/{user_id}/block`**, **`/unblock`**, **`/close`** — администраторская модерация пользователей (`admin`); отзывает все сессии.
- **`GET /auth/public-key`** — публичный RSA-ключ и метаданные (`algorithm`, `issuer`, `audience`).
- **`GET /admin/users`** — постраничный список пользователей (только `admin`, параметры `limit`, `offset`, `email`, `role`, `status`; без `password_hash`, `token_version` и секретов).
- **`GET /internal/users/{user_id}`** — внутренний контракт проверки актуального статуса/роли/`token_version` (требует `X-Internal-Token`).

Подробности по refresh-токенам, ротации и очистке просроченных сессий (`scripts/cleanup_sessions.py`): [docs/auth.md](docs/auth.md).

### 2. Catalog (`:8003`, через Gateway: `/products`, `/categories`, `/users/me/products`)

- **`GET /health`** — проверка состояния сервиса.
- **`GET /products`** — список активных неархивированных товаров. Параметры: `q` (регистронезависимый поиск по `title` и `description` с `pg_trgm` GIN-индексами; спецсимволы `%`, `_`, `\` экранируются), `category_id`, `price_min`, `price_max` (включительно; `price_min > price_max` → `422`), `sort` (`newest`, `price_asc`, `price_desc`; стабильная пагинация с tie-breaker по `id`), `limit`, `offset`.
- **`GET /products/{product_id}`** — детали активного неархивированного товара (`404`, если отсутствует, `active: false` или архивирован).
- **`POST /products`** — создание товара (любой авторизованный пользователь; `seller_id` выставляется сервером из токена, явная передача `seller_id` в `POST`/`PATCH` отклоняется с `422`). Поля: `title`, `description` (необязательное, до 2000 символов, пустое/пробельное нормализуется в `null`), `image_url` (необязательное, до 2048 символов; допускаются только `https://` и относительный путь `/images/...`; запрещены `http`, `javascript`, `data`, `//host`, `..`, `\`, логин/пароль и управляющие символы; сервер ссылки не загружает), `price_minor` (целое >= 0), `currency` (`"EUR"`), `stock` (целое >= 0), `active`, `category_id`.
- **`PATCH /products/{product_id}`** — частичное обновление своего товара (в том числе неактивного; для чужого и несуществующего товара ответ одинаковый — `404`, для архивированного — `409 PRODUCT_ARCHIVED`). `description: null` или `""` очищает описание; `image_url: null` удаляет картинку.
- **`DELETE /products/{product_id}`** — идемпотентное архивирование своего товара (`204 No Content`, устанавливает `archived_at` и `active: false`). Архивный товар исчезает из публичного каталога и недоступен для покупки/добавления в корзину; в существующей корзине он отображается как `available: false`, а старые заказы и резервы продолжают работать (включая освобождение остатка при отмене). Чужой или несуществующий товар → `404`.
- **`GET /users/me/products`** — список товаров текущего продавца (на Gateway выделен приоритетным `^~`). Фильтр `archived`: `false` (по умолчанию), `true` (только архивные), `all` (все).
- **`GET /categories`** — список категорий.
- **`POST /categories`**, **`PATCH /categories/{category_id}`**, **`DELETE /categories/{category_id}`** — управление категориями (только `admin`).
- **`/internal/...`** — внутреннее получение товаров (в т. ч. batch, включая архивные с `is_archived: true`), резервирование (отклоняет новые резервы для архивных товаров, сохраняя идемпотентный повтор старых) и освобождение остатков (требует `X-Internal-Token`).

### 3. Cart (`:8004`, через Gateway: `/cart`)

- **`GET /health`** — проверка состояния сервиса.
- **`GET /cart`** — просмотр текущей корзины (`items`, `total_minor`, `currency: "EUR"`). Цены и доступность (`available`) подтягиваются динамически из Catalog.
- **`PUT /cart/items/{product_id}`** — идемпотентно задать количество товара (`{"quantity": 1..99}`).
- **`DELETE /cart/items/{product_id}`** — удалить позицию из корзины (`204 No Content`, идемпотентно).
- **`/internal/cart/{user_id}`** и **`POST /internal/...`** — снимок корзины с версиями позиций и идемпотентная очистка по `order_id` (требует `X-Internal-Token`).

### 4. Orders (`:8005`, через Gateway: `/orders`, `/seller/shipments`)

- **`GET /health`** — проверка состояния сервиса.
- **`POST /orders`** — оформление текущей корзины в заказ (`pending_payment`). Требует заголовок `Idempotency-Key: <UUID>` и тело с адресом доставки:
  ```json
  {
    "shipping_address": {
      "recipient_name": "Иван Петров",
      "phone": "+359888100200",
      "country_code": "BG",
      "city": "Sofia",
      "postal_code": "1000",
      "address_line1": "ul. Graf Ignatiev 10"
    }
  }
  ```
- **`GET /orders`** — список заказов текущего пользователя (`limit`, `offset`).
- **`GET /orders/{order_id}`** — детали заказа (снимки товаров/цен/адреса, отправления и флаг `has_payment_discrepancy` / `payment_discrepancies`).
- **`POST /orders/{order_id}/checkout-session`** — создание/возврат Stripe Checkout Session через `Payments`.
- **`POST /orders/{order_id}/cancel`** — идемпотентная отмена заказа. Для неоплаченного `pending_payment` переводит заказ в `cancelled`, освобождает резерв и отправляет email `order.cancelled`. Для оплаченного `paid` заказа (если **ни одна** посылка не отправлена) переводит заказ в `refund_pending` и ставит `order.refund_requested` в outbox для полного возврата через Stripe; повторный вызов безопасен. Если хотя бы одна посылка уже отправлена → `409 ORDER_ALREADY_SHIPPED`.
- **`POST /orders/{order_id}/shipments/{shipment_id}/deliver`** — подтверждение получения отправленной посылки покупателем или администратором (`200 OK`, повтор безопасен; неотправленная → `409 SHIPMENT_NOT_SHIPPED`, чужая → `404`). Когда доставлены все посылки, заказ переходит в `delivered` и отправляется email `order.delivered`.
- **`GET /seller/shipments`**, **`GET /seller/shipments/{shipment_id}`**, **`POST /seller/shipments/{shipment_id}/ship`** — работа продавца со своими отправлениями (строгий порядок блокировки `Order → Shipment` исключает одновременную отмену и отправку).

### 5. Payments (`:8001`, публичный `POST /webhooks/stripe` доступен через Gateway)

- **`GET /health`** — проверка состояния сервиса.
- **`POST /webhooks/stripe`** — приём подписанных webhook-событий Stripe (`Stripe-Signature`).
- **`GET /admin/refunds`**, **`POST /admin/refunds/{order_id}/retry`** — админ-API возвратов (доступны через Gateway и `/api/admin/...`, строгая проверка RS256 JWT + `Users` на `role=admin`, `status=active`, `token_version`). `retry` требует `reason` и берёт `actor` только из токена. Остальные `/internal/payments/*` остаются закрытыми.
- **`POST /internal/payments/checkout-sessions`**, **`POST /internal/payments/orders/{order_id}/cancel`**, **`POST /internal/payments/orders/{order_id}/refund`** — внутренние вызовы от `Orders` (требуют `X-Internal-Token`). Регистрируемый возврат выполняется асинхронно воркером `payments-outbox` с `idempotency_key` вне DB-транзакции:
  - временные ошибки, таймауты и `config_error` повторяются с растущей паузой (до `1` часа) и случайным разбросом (`jitter`) минимум **3 суток**; счётчик попыток сам не переводит возврат в `failed`;
  - перед поздним повтором (после окна `STRIPE_IDEMPOTENCY_WINDOW_SECONDS`, по умолчанию `23h`) проверяются уже существующие возвраты по `payment_intent`; ответ `charge_already_refunded` сверяется со Stripe без ошибки;
  - статус `succeeded`/`refunded` ставится **только** если сумма успешных возвратов в Stripe равна полной сумме заказа и валюта совпадает (частичный ручной возврат фиксируется как расхождение);
  - `charge.refunded` используется **только как сигнал** запросить актуальное состояние возврата из Stripe вне DB-транзакции;
  - `refund.failed` после `succeeded` не игнорируется: записывает расхождение `refund_failed_after_succeeded`, поднимает критический алерт `PaymentRefundFailure` и показывается в `scripts/refund_admin.py` (товар повторно не списывается, повторное письмо не отправляется).
- **`services/payments/scripts/refund_admin.py`** — команда администратора (по умолчанию только просмотр; `--retry --order-id <ID>` сначала сверяет Stripe и не создаёт второй возврат; каждое действие пишется в `payment_refund_audit_logs`).

---

## Быстрая проверка через Swagger UI

1. **Регистрация и логин** — `http://localhost:8002/docs`:
   - `POST /users` с `{"email": "test@example.com", "password": "VeryStrongPassword123!"}` → `201`.
   - `POST /auth/login` с теми же данными → скопируйте `access_token`.
2. **Авторизация**: нажимайте **`Authorize`** (замочек справа сверху) в нужном Swagger и вставляйте `access_token`.
3. **Создание товара** — `http://localhost:8003/docs` → `POST /products`:
   ```json
   {
     "title": "Test Item",
     "price_minor": 2500,
     "currency": "EUR",
     "stock": 10,
     "active": true
   }
   ```
4. **Добавление в корзину** — `http://localhost:8004/docs` → `PUT /cart/items/{product_id}` с `{"quantity": 2}`.
5. **Оформление заказа** — `http://localhost:8005/docs` → `POST /orders` с заголовком `Idempotency-Key` (любой UUID) и объектом `shipping_address` выше → `201`.
6. **Проверка смены/сброса пароля** — `http://localhost:8002/docs`:
   - Авторизованная смена: `POST /users/me/change-password` → `204` (старый JWT сразу перестаёт работать).
   - Сброс забытого пароля: `POST /auth/password-reset/request` → письмо в Mailpit (`http://localhost:8025`) → скопировать значение после `?token=` → `POST /auth/password-reset/confirm` → `204`.

---

## Платежи Stripe Checkout, отложенные методы и сверка

Модуль использует официальный Stripe Python SDK в режиме `mode="payment"` и поддерживает как мгновенные платежи (карты), так и отложенные (SEPA Direct Debit, банковские переводы).

### Таблица состояний и переходов

| Начальный статус заказа | Статус попытки (`attempt`) | Событие / Действие | Конечный статус заказа | Конечный статус попытки | Складской остаток |
|---|---|---|---|---|---|
| `pending_payment` | — / `expired` / `failed` | `POST /checkout-session` | `pending_payment` | `open` | Резерв сохранён |
| `pending_payment` | `open` | `POST /checkout-session` | `pending_payment` | `open` (тот же URL) | Резерв сохранён |
| `pending_payment` | `open` | Webhook `checkout.session.completed` (`paid`) | **`paid`** | **`completed`** | Резерв сохранён |
| `pending_payment` | `open` | Webhook `checkout.session.completed` (`unpaid`) | **`payment_processing`** | **`processing`** | Резерв сохранён (отмена/повторный линк → `409`) |
| `payment_processing` | `processing` | Webhook `checkout.session.async_payment_succeeded` | **`paid`** | **`completed`** | Резерв сохранён |
| `payment_processing` | `processing` | Webhook `checkout.session.async_payment_failed` (до срока) | **`pending_payment`** | **`failed`** | Резерв сохранён |
| `payment_processing` | `processing` | Webhook `checkout.session.async_payment_failed` (после срока) | **`expired`** | **`failed`** | **Восстанавливается** |
| `pending_payment` | `open` | Webhook `checkout.session.expired` (после срока) | **`expired`** | **`expired`** | **Восстанавливается** |
| `pending_payment` | `open` | `POST /orders/{id}/cancel` | **`cancelled`** | **`expired`** | **Восстанавливается** |
| `paid` (`unshipped`) | `completed` | `POST /orders/{id}/cancel` | **`refund_pending`** | `completed` (`refund`: `pending` → `submitting`) | Резерв сохранён |
| `refund_pending` | `completed` | Webhook `refund.updated` (`succeeded` на полную сумму и ту же валюту) / `payments-outbox` | **`refunded`** | `completed` (`refund`: **`succeeded`**) | **Восстанавливается (1 раз)** |
| `refund_pending` | `completed` | Ошибка Stripe / `refund.failed` / частичный возврат / `charge.refunded` при pending | `refund_pending` | `completed` (алерт `PaymentRefundFailure` / `PaymentRefundStuck` >1ч) | Резерв сохранён |
| `paid` (`shipped` / `partially_shipped`) | `completed` | `POST /orders/{id}/cancel` | `paid` | `completed` | Резерв сохранён (**`409 ORDER_ALREADY_SHIPPED`**) |
| `paid` | `completed` | `POST /orders/{id}/shipments/{sh_id}/deliver` (часть посылок) | `paid` (`partially_delivered`) | `completed` | Резерв сохранён |
| `paid` | `completed` | `POST /orders/{id}/shipments/{sh_id}/deliver` (все посылки) | **`delivered`** (`delivered`) | `completed` | Резерв сохранён |
| `payment_processing` | `processing` | `POST /orders/{id}/cancel` | `payment_processing` | `processing` | Резерв сохранён (**`409 ORDER_STATUS_CONFLICT`**) |
| `cancelled` / `expired` | `open` / `processing` | Запоздалый платёж (`paid`) | `cancelled` / `expired` | `completed` | Не меняется (**записывается расхождение**) |

#### Схема статусов

- **`orders.status`**: `pending_payment` → `payment_processing` → `paid` → `delivered`; отмена до оплаты → `cancelled` (или `expired` по таймауту); отмена оплаченного без отправок → `refund_pending` → `refunded` (только после подтверждения Stripe).
- **`orders.fulfillment_status`**: `unshipped` → `partially_shipped` → `shipped` → `partially_delivered` → `delivered`.
- **`shipments.status`**: `unshipped` → `shipped` → `delivered`.
- **`payment_refunds.status`**: `pending` → `submitting` → `pending_confirmation` → `succeeded` / `failed`.

#### Уведомления (события жизненного цикла)

| Событие | Каналы | Когда отправляется |
|---|---|---|
| `order.created` | **Email** (без SMS) | При создании заказа |
| `order.paid` | **Email + SMS** | После подтверждения оплаты |
| `shipment.shipped` | **Email + SMS** | При отправке посылки продавцом |
| `order.delivered` | **Email** (без SMS) | Когда доставлены все посылки заказа |
| `order.cancelled` | **Email** (без SMS) | При отмене неоплаченного заказа |
| `order.refunded` | **Email** (без SMS) | После подтверждения полного возврата Stripe |

> **Порядок выкатки:** сначала обновляйте `notifications` (чтобы консьюмер понимал новые события и не отправлял их в DLQ), затем `payments`, затем `orders`.

### Поток оплаты и уведомления

**1. Создание ссылки на оплату (синхронно):**
1. **Покупатель → Orders (`8005`)**: `POST /orders/{id}/checkout-session`
2. **Orders → Payments (`8001`)**: `POST /internal/payments/checkout-sessions` *(с `X-Internal-Token`)*
3. **Payments → Stripe**: создаёт Checkout Session *(с `Idempotency-Key`)*
4. **Stripe → Payments → Orders → Покупатель**: возвращается `checkout_url`

**2. Подтверждение оплаты и доставка письма (асинхронно через RabbitMQ):**
1. **Stripe → Payments (`8001`)**: `POST /webhooks/stripe` *(проверка `Stripe-Signature`; работает даже если `Orders` остановлен)*
2. **Payments (транзакция БД)**: помечает попытку `succeeded` и пишет событие в `payment_outbox_events`
3. **`payments-outbox` → RabbitMQ**: публикует `payment.succeeded` в `payments.events`
4. **`orders-payment-consumer` (транзакция БД)**: помечает заказ `paid`, пишет `order_inbox_events` и `order.paid` в `order_outbox_events` *(невалидный контракт уходит в DLQ)*
5. **`orders-outbox` → RabbitMQ → Notifications**: доставляет `order.paid` в `notifications.events`
6. **Notifications**: отправляет **Email** (Mailpit) и **SMS** (адаптер)

### Обязательные события Stripe Webhook, CLI и сверка

В настройках Webhook Endpoint в Stripe Dashboard (и в `stripe listen`) **необходимо включить все 8 событий**:
- **Checkout:** `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`
- **Refunds:** `refund.created`, `refund.updated`, `refund.failed`, `charge.refunded`

```bash
# Пересылка webhook-событий через Gateway (или напрямую в 8001 при compose.debug.yaml)
stripe listen \
  --events checkout.session.completed,checkout.session.async_payment_succeeded,checkout.session.async_payment_failed,checkout.session.expired,refund.created,refund.updated,refund.failed,charge.refunded \
  --forward-to http://localhost:8000/webhooks/stripe

# Ручной запуск сверки просроченных резервов и потерянных вебхуков
cd services/orders && uv run python scripts/reconcile_orders.py
cd services/payments && uv run python scripts/reconcile_payments.py

# Административная проверка и безопасный повтор возвратов (по умолчанию только просмотр)
cd services/payments && uv run python scripts/refund_admin.py
cd services/payments && uv run python scripts/refund_admin.py --retry --order-id <ORDER_ID> --actor <NAME> --reason "<PRICHINA>"
```

Тестовые карты Stripe Sandbox:
- Успех: `4242 4242 4242 4242` (любая будущая дата и CVC).
- Отказ: `4000 0000 0000 0002`.
- Отложенный метод (SEPA Direct Debit): IBAN `DE89 3704 0044 0532 0130 00`.

### Требования для Live-режима Stripe

- `STRIPE_MODE=live`
- `STRIPE_SECRET_KEY` с префиксом `sk_live_`
- `STRIPE_WEBHOOK_SECRET` из Stripe Production Dashboard (`whsec_...`)
- `STRIPE_SUCCESS_URL` и `STRIPE_CANCEL_URL` строго по `https://` (локальные дефолты для фронтенда: `http://localhost:3000/checkout/success?order_id={order_id}` и `http://localhost:3000/checkout/cancel?order_id={order_id}`; **статус заказа меняет только Stripe webhook**, а не открытие страницы успеха).

### Демо-данные (`make seed-demo`)

- Запускается только с явным разрешением и только для `localhost`:
  ```bash
  ALLOW_DEMO_SEED=true DEMO_BASE_URL=http://localhost:8000 make seed-demo
  ```
- Создаёт через API: 5 категорий, 24 товара (у одного `stock=0`) с описаниями, ценами, остатками и проверенными картинками (источники и лицензии: [docs/demo-images.md](docs/demo-images.md)), 2 продавца, 2 покупателя и 1 `admin` (через `services/users/scripts/ensure_admin.py` с передачей пароля через `stdin`).
- Случайные пароли сохраняются в `.demo-credentials` (права `0600`, файл в `.gitignore`). Повторный запуск идемпотентен и учитывает `429 Retry-After`.
- Автоматическая проверка совпадения `event.livemode` (несовпадение → `ignored`, `mode_mismatch`).

---

## Планируемые улучшения на будущее

- **JWKS (`GET /.well-known/jwks.json`)** вместо упрощённого `GET /auth/public-key` и статически примонтированного `jwt_public.pem`:
  - **Зачем нужно:** стандартный формат RFC 7517 (массив `keys` с `kid`, `n`, `e`) позволяет делать **ротацию ключей подписи JWT без простоя** (одновременно отдавая старый и новый ключи), а также работает из коробки со стандартными JWT-библиотеками (например, `PyJWKClient`) и API-шлюзами.
  - **Когда делать:** при переходе к полноценной ротации ключей или интеграции с внешними OIDC-совместимыми сервисами/шлюзами.

- **mTLS (Mutual TLS)** для межсервисного взаимодействия вместо статического `X-Internal-Token`:
  - **Зачем нужно:** при mTLS обе стороны (`Orders → Catalog`, `Orders → Cart`, `Orders → Payments`, `Catalog → Users`) подтверждают подлинность друг друга сертификатами и шифруют внутренний трафик. В отличие от общего секретного токена, приватный ключ сертификата не передаётся по сети, его сложнее случайно слить в логи или `.env`, а неавторизованный сервис отсекается ещё на уровне сети — до попадания запроса в код FastAPI. Кроме того, каждому сервису можно выдавать свой сертификат и ограничивать, к каким `/internal/...` маршрутам у него есть доступ.
  - **Когда делать:** при переносе в продакшен / Kubernetes (например, через service mesh вроде Istio или Linkerd, где управление сертификатами автоматизировано).
