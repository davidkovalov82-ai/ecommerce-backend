# Users Service

Микросервис за регистрация, автентикация и управление на потребителски акаунти в платформата за електронна търговия.

## Архитектура
Проектът следва стриктна трислойна архитектура:
- **API слой (`app/api.py`, `app/schemas.py`)**: Обработва HTTP заявките, Pydantic валидацията и трансформацията на бизнес грешки към стандартизирани HTTP статуси.
- **Service слой (`app/service.py`)**: Изпълнява бизнес сценариите (регистрация с хеширане на пароли, автентикация със защита от timing attack, проверка на блокировки) и определя границите на SQLAlchemy транзакциите (`commit`/`rollback`).
- **Repository слой (`app/repository.py`)**: Изпълнява SQL заявките към таблицата `users` с изолирана сесия.

## Асиметрични JWT токени (RS256) и refresh сесии
- Users издава access JWT токени, подписани с частен RSA 2048 ключ (`RS256`), със срок по подразбиране 15 минути (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`).
- Публичният ключ се предоставя през `GET /auth/public-key` за локална проверка от външни микросервизи (Commerce, Orders и др.) без необходимост от обратна връзка при всяка заявка.
- Задължителни claims: `sub` (потребителско ID), `role`, `email`, `token_version`, `iss` (`ecommerce-users`), `aud` (`ecommerce`), `iat`, `exp`.
- При `POST /auth/login` се създава сесия в `auth_sessions` и се издава случаен refresh токен (`rt_...`, по подразбиране 30 дни чрез `REFRESH_TOKEN_EXPIRE_DAYS`). В БД се пази само SHA-256 хешът му (`refresh_tokens.token_hash`). При `X-Auth-Mode: cookie` refresh токенът се връща само в `HttpOnly; SameSite=Strict; Path=/api/auth` cookie (`REFRESH_COOKIE_SECURE=true` по подразбиране; `false` само за локален HTTP).
- `POST /auth/refresh` ротира refresh токена; повторна употреба в прозореца `REFRESH_REUSE_GRACE_SECONDS` (по подразбиране `10`, `0` изключва) при активна сесия издава нова двойка без да мести `used_at`, а след прозореца отменя цялата сесия (`401 INVALID_REFRESH_TOKEN`).
- `POST /auth/logout` отменя текущата сесия (`204`, повторът е безопасен; издаденият access токен може да остане валиден до 15 минути; в cookie режим чете и изтрива cookie).
- `POST /auth/logout-all` отменя всички сесии, изтрива cookie и веднага инвалидира access токените чрез `token_version` (`204`).
- Смяна/нулиране на парола, блокиране и закриване на акаунт отменят всички сесии.
- Изтеклите сесии и изтеклите `refresh_tokens` (включително при активни сесии) се изтриват на ограничени порции от `users-outbox` (`SESSION_CLEANUP_BATCH_SIZE`, `SESSION_CLEANUP_INTERVAL_SECONDS`) или ръчно чрез:
  ```bash
  uv run --locked python scripts/cleanup_sessions.py --batch-size 500 --max-batches 10
  ```
- Частният ключ **не се качва в Git**.

## Локална настройка и ключове

1. Генериране на двойка RSA ключове:
   ```bash
   cd services/users
   uv run python scripts/generate_keys.py
   ```
   Това създава локални `jwt_private.pem` и `jwt_public.pem` (добавени в `.gitignore`).

2. Настройка на `.env`:
   ```bash
   cp .env.example .env
   ```

3. Инсталиране на зависимостите:
   ```bash
   uv sync --locked --dev
   ```

4. Прилагане на миграции:
   ```bash
   uv run --locked alembic upgrade head
   ```

5. Стартиране на локалния сървър за разработка:
   ```bash
   uv run --locked uvicorn app.main:app --host 0.0.0.0 --port 8002 --reload
   ```

## Тестове и линтинг

- Изпълнение на пълния тестов пакет (използва изолирана база `users_test` и Mailpit):
  ```bash
  uv run --locked pytest -q
  ```
- Изпълнение конкретно на интеграционната проверка за възстановяване на парола през Mailpit:
  ```bash
  uv run --locked pytest tests/test_password_reset_mailpit.py
  ```
- Проверка на код и форматиране с Ruff:
  ```bash
  uv run --locked ruff check .
  uv run --locked ruff format --check .
  ```

## SMTP и Mailpit
За изпращане на имейли за възстановяване на парола Users използва SMTP:
- По подразбиране в Docker Compose: `SMTP_HOST=mailpit`, `SMTP_PORT=1025`, `SMTP_FROM=noreply@example.com`.
- Локално за разработка/тестове се свързва към Mailpit на `localhost:1025`, а получените писма могат да се преглеждат в Web UI на `http://localhost:8025`.

## Стартиране с Docker Compose
```bash
docker compose up -d users
```
Сервисът ще бъде достъпен на порт `8002`, със здравен статус на `GET http://localhost:8002/health`.

