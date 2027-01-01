# Аутентификация, refresh-токены и сессии

В сервисе `services/users` реализована модель парных токенов: короткоживущий асимметричный **access-токен** (`RS256` JWT, по умолчанию 15 минут) и долгоживущий **refresh-токен** (по умолчанию 30 дней, настраивается через `REFRESH_TOKEN_EXPIRE_DAYS`).

## Префикс `/api` в API Gateway

- Все публичные маршруты доступны как по прежним адресам (`/products`, `/auth/login`, ...), так и с префиксом `/api/...` (`/api/products`, `/api/auth/login`, ...).
- В nginx выполняется однократный `rewrite ^/api/(.+)$ /$1 last;` до выбора `location`, поэтому действуют **те же** лимиты (с общими счётчиками по `$binary_remote_addr`), CORS, `X-Request-ID` и JSON-ошибки. Обход лимитов через `/api` невозможен.
- `/api`, `/api/`, `/api/internal*` и `/api/metrics*` (включая вложенные и URL-encoded пути) возвращают `404` JSON.

## Хранение и формат

- **Refresh-токен**: криптографически случайная строка с префиксом `rt_` (`secrets.token_urlsafe(48)`, 384 бита энтропии).
- **В БД хранится только SHA-256 хеш** (`refresh_tokens.token_hash` с уникальным ограничением `uq_refresh_tokens_token_hash`). Исходный токен никогда не записывается в БД.
- Каждая выдача при входе создаёт запись в `auth_sessions`; ротации при обновлении создают новые строки в `refresh_tokens`, связанные через индексированный `replaced_by_id` (`ix_refresh_tokens_replaced_by_id`).
- В `login_user` после блокировки строки пользователя (`FOR UPDATE`) проверяется, что `password_hash` не изменился со времени проверки пароля (`hmac.compare_digest`). При параллельной смене пароля возвращается `401 INVALID_CREDENTIALS` без создания сессии.
- Ответы `/auth/login` и `/auth/refresh` содержат заголовки `Cache-Control: no-store` и `Pragma: no-cache`.

## Браузерный режим cookie (`X-Auth-Mode: cookie`) и JSON-режим

- **JSON-режим (по умолчанию, без заголовка `X-Auth-Mode`)**: работает без изменений — `refresh_token` передаётся и возвращается в теле JSON, cookie не читается, не устанавливается и не сбрасывается.
- **Браузерный режим (`X-Auth-Mode: cookie`)**:
  - `login` и `refresh` возвращают `refresh_token` **только** в `Set-Cookie` и не включают его в JSON (`access_token`, `token_type`, `expires_in`, `refresh_expires_in` остаются в JSON);
  - параметры cookie: `HttpOnly`, `SameSite=Strict`, `Path=/api/auth`, без `Domain`, `Max-Age` равен сроку токена; `Secure` включён по умолчанию (`REFRESH_COOKIE_SECURE=true`, значение `false` допускается **только** для локального HTTP без TLS);
  - `refresh` и `logout` читают токен из cookie **только** при наличии `X-Auth-Mode: cookie`;
  - `logout`, `logout-all` и неудачный `refresh` (в cookie-режиме) удаляют cookie (`Max-Age=0`, `expires=0`, те же `Path`/`SameSite`/`HttpOnly`/`Secure`);
  - неподдерживаемое значение `X-Auth-Mode` возвращает `400 INVALID_AUTH_MODE`;
  - `X-Auth-Mode` **не добавлен** в разрешённые CORS-заголовки: фронтенд работает на том же домене (`/api/...`).

## Ротация, окно повторного использования (`REFRESH_REUSE_GRACE_SECONDS`) и гонки

`POST /auth/refresh` выполняет строгий порядок блокировок в PostgreSQL: `User → AuthSession → RefreshToken` (`FOR UPDATE`).

- При первом использовании старый токен помечается `used_at`, создаётся новый токен в той же сессии, и выдаётся новая пара токенов.
- **Окно повтора `REFRESH_REUSE_GRACE_SECONDS` (по умолчанию `10`, `0` отключает)**:
  - повтор уже использованного токена в пределах этого окна при **активной** и **неотменённой** сессии (например, при параллельных запросах вкладок браузера) выдаёт новую пару в той же сессии;
  - `used_at` исходного токена **не сдвигается**, чтобы окно нельзя было продлевать бесконечно;
  - после истечения окна (или при `REFRESH_REUSE_GRACE_SECONDS=0`) вся сессия (`auth_sessions`) и все её токены отзываются с причиной `refresh_token_reuse`, отзыв фиксируется (`commit`) **до** возврата `401 INVALID_REFRESH_TOKEN`; другие сессии пользователя не затрагиваются;
  - после `logout`, `logout-all`, смены/сброса пароля, блокировки, закрытия аккаунта или истечения срока сессии окно **не действует**.

## Выход из аккаунта

- **`POST /auth/logout`** → `204 No Content`:
  - завершает только указанную сессию (`revoked_reason = "logout"`);
  - в cookie-режиме удаляет cookie; не требует заголовка `Authorization`;
  - повторный вызов и неизвестный токен безопасны (`204`);
  - **Важно**: `token_version` не увеличивается, чтобы не завершать другие устройства. Поэтому **уже выданный access-токен этой сессии может оставаться действительным до 15 минут**, но обновить его через refresh больше нельзя.
- **`POST /auth/logout-all`** (требует `Authorization: Bearer <access_token>` → `204 No Content`):
  - отзывает все активные сессии пользователя (`revoked_reason = "logout_all"`);
  - удаляет refresh cookie;
  - увеличивает `users.token_version`, что **немедленно** делает недействительными все access-токены во всех микросервисах (`Users`, `Catalog`, `Cart`, `Orders`).

## Отзыв всех сессий при критических событиях

В той же транзакции, что и основное изменение, отзываются все активные сессии и увеличивается `token_version`:
- смена пароля (`POST /users/me/change-password`) — `password_changed`;
- сброс пароля (`POST /auth/password-reset/confirm`) — `password_reset`;
- блокировка аккаунта (`POST /users/{id}/block`) — `account_blocked`;
- разблокировка (`POST /users/{id}/unblock`) — `account_unblocked` (ранее отозванные сессии не оживают);
- закрытие аккаунта (`POST /users/{id}/close`) — `account_closed`.

## Очистка просроченных сессий и токенов ограниченными порциями

Ограниченными порциями с `FOR UPDATE SKIP LOCKED` удаляются:
1. просроченные записи `auth_sessions` (`expires_at <= NOW()`) — каскадно со всеми их токенами;
2. просроченные `refresh_tokens` (`expires_at <= NOW()`), в том числе у **активных** долгоживущих сессий.

Очистка выполняется автоматически в воркере `users-outbox` раз в `SESSION_CLEANUP_INTERVAL_SECONDS` (по умолчанию `300` секунд, по `1` порции размером `SESSION_CLEANUP_BATCH_SIZE`, по умолчанию `500`), а также вручную через CLI (не требует `INTERNAL_AUTH_TOKEN`):
```bash
cd services/users
uv run --locked python scripts/cleanup_sessions.py --batch-size 500 --max-batches 10
```

## Лимиты API Gateway и защита от утечки токенов

- `auth_limit` (`10r/m`, `burst=5 nodelay`, `Retry-After: 6`): `/auth/login`, `/users`, `/auth/password-reset/request`, `/auth/password-reset/confirm`, `/users/me/change-password` (общие счётчики с `/api/...`).
- `auth_refresh_limit` (`30r/m`, `burst=10 nodelay`, `Retry-After: 2`): `/auth/refresh`, `/auth/logout`, `/auth/logout-all` (общие счётчики с `/api/...`).
- В `services/users/app/logging_config.py` редактируются `rt_...`, `Cookie`, `Set-Cookie`, `Bearer`, `eyJ...`, `access_token`, `refresh_token`, `token` и поле `path`.
- Кастомный обработчик `RequestValidationError` не возвращает поле `input` в ответах `422`.
- Метрики Prometheus используют только шаблоны маршрутов или `unmatched`.
