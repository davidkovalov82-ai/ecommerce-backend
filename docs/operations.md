# Операционные инструкции

## Смена паролей PostgreSQL и RabbitMQ в уже созданных volume

Переменные `POSTGRES_PASSWORD`, `*_APP_PASSWORD` и `RABBITMQ_DEFAULT_PASS` применяются **только при первой инициализации пустого volume**. Если `commerce_postgres_data` или `commerce_rabbitmq_data` уже существуют, изменение значений в `.env` само по себе не обновляет пароли внутри БД или брокера.

Удалять volume (`docker compose down -v`) **не требуется**.

---

### 1. Смена паролей ролей сервисов PostgreSQL

1. Подключитесь к работающему контейнеру `db` под администратором (укажите текущие значения из `.env`):

```bash
docker compose exec -T db psql -U "$POSTGRES_ADMIN_USER" -d commerce
```

2. Выполните `ALTER ROLE` для нужных ролей (используйте новые надёжные пароли):

```sql
ALTER ROLE commerce_app WITH PASSWORD 'NEW_ORDERS_DB_PASSWORD';
ALTER ROLE users WITH PASSWORD 'NEW_USERS_DB_PASSWORD';
ALTER ROLE catalog WITH PASSWORD 'NEW_CATALOG_DB_PASSWORD';
ALTER ROLE cart WITH PASSWORD 'NEW_CART_DB_PASSWORD';
ALTER ROLE payments WITH PASSWORD 'NEW_PAYMENTS_DB_PASSWORD';
ALTER ROLE notifications WITH PASSWORD 'NEW_NOTIFICATIONS_DB_PASSWORD';
```

3. Обновите соответствующие переменные в корневом `.env`:
   - `ORDERS_DB_PASSWORD`
   - `USERS_DB_PASSWORD`
   - `CATALOG_DB_PASSWORD`
   - `CART_DB_PASSWORD`
   - `PAYMENTS_DB_PASSWORD`
   - `NOTIFICATIONS_DB_PASSWORD`

4. Пересоздайте контейнеры, чтобы они получили новые переменные окружения:

```bash
docker compose up -d
```

5. Проверьте, что все API и воркеры стали `healthy`:

```bash
docker compose ps
```

---

### 2. Смена пароля администратора PostgreSQL (`POSTGRES_ADMIN_PASSWORD`)

1. Выполните `ALTER ROLE` внутри контейнера `db`:

```bash
docker compose exec -T db psql -U "$POSTGRES_ADMIN_USER" -d commerce \
  -c "ALTER ROLE \"${POSTGRES_ADMIN_USER}\" WITH PASSWORD 'NEW_ADMIN_PASSWORD';"
```

2. Обновите `POSTGRES_ADMIN_PASSWORD` в `.env`.
3. Выполните `docker compose up -d` и убедитесь, что `db` и `db-init` завершаются успешно.

> Примечание: если в старом volume административная роль была создана как `commerce`, оставьте `POSTGRES_ADMIN_USER=commerce` в `.env` (или сначала создайте новую суперпользовательскую роль и переключитесь на неё).

---

### 3. Смена логина/пароля RabbitMQ

1. Если нужно только сменить пароль существующего пользователя:

```bash
docker compose exec -T rabbitmq rabbitmqctl change_password "$RABBITMQ_USER" 'NEW_RABBITMQ_PASSWORD'
```

2. Если нужно создать нового пользователя (например, уйти от `guest`):

```bash
docker compose exec -T rabbitmq rabbitmqctl add_user new_rmq_user 'NEW_RABBITMQ_PASSWORD'
docker compose exec -T rabbitmq rabbitmqctl set_user_tags new_rmq_user administrator
docker compose exec -T rabbitmq rabbitmqctl set_permissions -p / new_rmq_user ".*" ".*" ".*"
```

3. Обновите `RABBITMQ_USER` и `RABBITMQ_PASSWORD` в корневом `.env`.
4. Пересоздайте воркеры (и удалите старого пользователя `guest` после проверки, если он больше не нужен):

```bash
docker compose up -d
docker compose ps
# После того как все воркеры healthy:
# docker compose exec -T rabbitmq rabbitmqctl delete_user guest
```

> Проверьте `docker compose logs --tail=50 users-outbox catalog-user-consumer orders-outbox orders-payment-consumer payments-outbox notifications`, чтобы убедиться в отсутствии ошибок `ACCESS_REFUSED`.
