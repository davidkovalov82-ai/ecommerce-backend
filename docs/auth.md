# Аутентификация, refresh-токены и сессии

В сервисе `services/users` реализована модель парных токенов: короткоживущий асимметричный **access-токен** (`RS256` JWT, по умолчанию 15 минут) и долгоживущий **refresh-токен** (по умолчанию 30 дней, настраивается через `REFRESH_TOKEN_EXPIRE_DAYS`).

## Хранение и формат

- **Refresh-токен**: криптографически случайная строка с префиксом `rt_` (`secrets.token_urlsafe(48)`, 384 бита энтропии).
- **В БД хранится только SHA-256 хеш** (`refresh_tokens.token_hash` с уникальным ограничением `uq_refresh_tokens_token_hash`). Исходный токен никогда не записывается в БД.
- Каждая выдача при входе создаёт запись в `auth_sessions`; ротации при обновлении создают новые строки в `refresh_tokens`, связанные через `replaced_by_id`.
- Ответы `/auth/login` и `/auth/refresh` содержат заголовки `Cache-Control: no-store` и `Pragma: no-cache`.

## Ротация и защита от кражи / гонок

`POST /auth/refresh` выполняет строгий порядок блокировок в PostgreSQL: `User → AuthSession → RefreshToken` (`FOR UPDATE`).

- При успешном обновлении старый refresh-токен помечается `used_at`, создаётся новый токен, и выдаётся новая пара (`access_token`, `refresh_token`, `expires_in`, `refresh_expires_in`).
- **Политика без grace-периода (strict zero-grace)**: повторное использование уже использованного refresh-токена немедленно расценивается как компрометация:
  - вся сессия (`auth_sessions`) и все её токены отзываются с причиной `refresh_token_reuse`;
  - отзыв фиксируется (`commit`) **до** возврата `401 INVALID_REFRESH_TOKEN`;
  - другие независимые сессии того же пользователя не затрагиваются.
- **Защита от гонок**: два одновременных `POST /auth/refresh` с одним токеном сериализуются через `FOR UPDATE`. Первый ротирует токен (`200`), второй видит `used_at != NULL`, отзывает сессию и получает `401` — две рабочие пары не создаются.

## Выход из аккаунта

- **`POST /auth/logout`** (`{"refresh_token": "..."}` → `204 No Content`):
  - завершает только указанную сессию (`revoked_reason = "logout"`);
  - не требует заголовка `Authorization` (можно выйти, даже если access-токен уже истёк);
  - повторный вызов и передача неизвестного токена безопасны и возвращают `204`;
  - **Важно**: `token_version` не увеличивается, чтобы не завершать другие устройства. Поэтому **уже выданный access-токен этой сессии может оставаться действительным до истечения своего срока (до 15 минут)**, но обновить его через refresh больше нельзя.
- **`POST /auth/logout-all`** (требует `Authorization: Bearer <access_token>` → `204 No Content`):
  - отзывает все активные сессии пользователя (`revoked_reason = "logout_all"`);
  - увеличивает `users.token_version`, что **немедленно** делает недействительными все access-токены во всех микросервисах (`Users`, `Catalog`, `Cart`, `Orders`).

## Отзыв всех сессий при критических событиях

В той же транзакции, что и основное изменение, отзываются все активные сессии и увеличивается `token_version`:
- смена пароля (`POST /users/me/change-password`) — `password_changed`;
- сброс пароля (`POST /auth/password-reset/confirm`) — `password_reset`;
- блокировка аккаунта (`POST /users/{id}/block`) — `account_blocked`;
- разблокировка (`POST /users/{id}/unblock`) — `account_unblocked` (ранее отозванные сессии не оживают);
- закрытие аккаунта (`POST /users/{id}/close`) — `account_closed`.

## Очистка просроченных сессий ограниченными порциями

Просроченные записи `auth_sessions` (`expires_at <= NOW()`) удаляются ограниченными порциями с `FOR UPDATE SKIP LOCKED` (каскадно удаляя связанные `refresh_tokens`):
- автоматически в фоновом воркере `users-outbox` раз в `SESSION_CLEANUP_INTERVAL_SECONDS` (по умолчанию `300` секунд, `1` порция размером `SESSION_CLEANUP_BATCH_SIZE`, по умолчанию `500`);
- вручную через CLI (не требует `INTERNAL_AUTH_TOKEN`):
  ```bash
  cd services/users
  uv run --locked python scripts/cleanup_sessions.py --batch-size 500 --max-batches 10
  ```

## Лимиты API Gateway и защита от утечки токенов

- Маршруты `= /auth/refresh`, `= /auth/logout` и `= /auth/logout-all` включены в строгую зону `auth_limit` (`10r/m`, `burst=5 nodelay`, `429 RATE_LIMIT_EXCEEDED` с `Retry-After: 6`).
- В `services/users/app/logging_config.py` добавлено редактирование строк `rt_...` (помимо `Bearer`, `eyJ...`, `access_token`, `refresh_token`, `token`).
- В `services/users/app/main.py` переопределён обработчик `RequestValidationError`: ответы `422` не возвращают поле `input`, исключая попадание сырых токенов и паролей в тексты ошибок.
- Метрики Prometheus используют только шаблоны маршрутов (`/auth/refresh`, `/auth/logout`, `/auth/logout-all`) или `unmatched`.
