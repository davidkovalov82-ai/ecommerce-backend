.PHONY: help seed-demo test-shop-e2e test-gateway-e2e test-storefront-e2e test-logging-e2e test-monitoring-e2e test-users-e2e test-k4-e2e test-k5-e2e test-notifications-retry

help:
	@echo "E-Commerce Backend Makefile"
	@echo ""
	@echo "Доступные цели:"
	@echo "  make seed-demo                - Идемпотентное заполнение демо-данных через API (требует ALLOW_DEMO_SEED=true и localhost)."
	@echo "  make test-shop-e2e            - Изолированная E2E проверка Catalog + Cart + Orders (K6.2, K6.3, K6.4)."
	@echo "  make test-gateway-e2e         - Изолированная E2E проверка API Gateway (Request-ID, rate limit, CORS, ошибки, TLS)."
	@echo "  make test-storefront-e2e      - Изолированная E2E проверка витрины «Полка» (Playwright, auth cookie, Mailpit, порт 3000)."
	@echo "  make test-logging-e2e         - Изолированная E2E проверка централизованных логов (JSON, request_id, маскирование, Loki/Alloy/Grafana)."
	@echo "  make test-monitoring-e2e      - Изолированная E2E проверка мониторинга и алертов (Prometheus, Alertmanager, Grafana, outbox, scaling)."
	@echo "  make test-users-e2e           - Изолированная E2E проверка связи Orders -> Users и сохранения профиля после рестарта."
	@echo "  make test-k4-e2e              - Изолированная E2E проверка К4 (PostgreSQL, RabbitMQ, Mailpit, SMS, redelivery, DLQ)."
	@echo "  make test-k5-e2e              - Изолированная E2E проверка К5 (Payments, сбои Orders/RabbitMQ, сверка, DLQ)."
	@echo "  make test-notifications-retry - Алиас к make test-k4-e2e."

seed-demo:
	@cd services/orders && uv run --locked python ../../scripts/seed_demo.py

test-shop-e2e:
	@bash scripts/run_e2e.sh shop

test-gateway-e2e:
	@bash scripts/run_e2e.sh gateway

test-storefront-e2e:
	@bash scripts/run_e2e.sh storefront

test-logging-e2e:
	@bash scripts/run_e2e.sh logging

test-monitoring-e2e:
	@bash scripts/run_e2e.sh monitoring

test-users-e2e:
	@bash scripts/run_e2e.sh users

test-k4-e2e:
	@bash scripts/run_e2e.sh k4

test-k5-e2e:
	@bash scripts/run_e2e.sh k5

test-notifications-retry: test-k4-e2e
