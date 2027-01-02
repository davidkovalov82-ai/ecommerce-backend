#!/usr/bin/env bash
set -euo pipefail

export PATH="${HOME}/.local/bin:${PATH}"
if [ -z "${DOCKER_CONFIG:-}" ] && [ ! -d "${HOME}/.docker/cli-plugins" ]; then
  mkdir -p /tmp/docker/cli-plugins
  ln -sf /Applications/Docker.app/Contents/Resources/cli-plugins/docker-compose /tmp/docker/cli-plugins/docker-compose 2>/dev/null || true
  export DOCKER_CONFIG=/tmp/docker
fi

SUITE="${1:-}"
case "${SUITE}" in
  shop|gateway|storefront|logging|monitoring|users|k4|k5)
    ;;
  *)
    echo "Usage: $0 <shop|gateway|storefront|logging|monitoring|users|k4|k5>" >&2
    exit 2
    ;;
esac

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT_NAME="commerce-${SUITE}-e2e"
BASE_COMPOSE="${ROOT_DIR}/compose.yaml"
E2E_COMPOSE="${ROOT_DIR}/compose.e2e.yaml"
E2E_ENV="${ROOT_DIR}/e2e.env"

COMPOSE_ARGS=(-p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${E2E_COMPOSE}")
if [ -n "${E2E_EXTRA_COMPOSE_FILE:-}" ]; then
  COMPOSE_ARGS+=(-f "${E2E_EXTRA_COMPOSE_FILE}")
fi
UV_DIR="${ROOT_DIR}/services/orders"
VERIFY_SCRIPT="${ROOT_DIR}/scripts/${SUITE}_e2e_verify.py"
LOG_SERVICES=()

KEYS_DIR="$(mktemp -d "${ROOT_DIR}/.tmp_keys_${PROJECT_NAME}_XXXXXX")"
TLS_DIR=""
OBS_TMP_DIR=""
TLS_CONTAINER_NAME="commerce-gateway-tls-e2e-check"
TLS_HTTPS_PORT="28443"
PROD_RL_CONTAINER_NAME="commerce-gateway-prod-rl-e2e-check"
PROD_RL_PORT="28090"
PROD_RL_STOREFRONT_PORT="28091"
STOREFRONT_CREDS_FILE=""

pick_free_port() {
  local start_port="$1"
  local end_port="$2"
  python3 - "$start_port" "$end_port" <<'PY'
import socket
import sys

start_port = int(sys.argv[1])
end_port = int(sys.argv[2])
for port in range(start_port, end_port + 1):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            continue
        print(port)
        sys.exit(0)
sys.stderr.write(f"No free port found in range {start_port}..{end_port}\n")
sys.exit(1)
PY
}

bash "${ROOT_DIR}/scripts/prepare_e2e_keys.sh" "${KEYS_DIR}"
export USERS_E2E_JWT_PRIVATE_KEY_PATH="${KEYS_DIR}/jwt_private.pem"
export USERS_E2E_JWT_PUBLIC_KEY_PATH="${KEYS_DIR}/jwt_public.pem"

HOST_UID="$(id -u)"
HOST_GID="$(id -g)"
if [ "${HOST_UID}" -eq 0 ]; then
  export USERS_CONTAINER_UID=10001
  export USERS_CONTAINER_GID=10001
  chown 10001:10001 "${USERS_E2E_JWT_PRIVATE_KEY_PATH}"
else
  export USERS_CONTAINER_UID="${HOST_UID}"
  export USERS_CONTAINER_GID="${HOST_GID}"
fi

case "${SUITE}" in
  shop)
    LOG_SERVICES=(gateway orders orders-payment-consumer orders-outbox cart catalog payments notifications)
    ;;
  gateway)
    ALLOWED_ORIGIN="http://allowed.example.test"
    TLS_DIR="$(mktemp -d "${ROOT_DIR}/.tmp_keys_tls_${PROJECT_NAME}_XXXXXX")"
    bash "${ROOT_DIR}/scripts/generate_gateway_tls_cert.sh" "${TLS_DIR}"
    export GATEWAY_CORS_ALLOWED_ORIGINS="${ALLOWED_ORIGIN}"
    LOG_SERVICES=(gateway)
    ;;
  storefront)
    export REFRESH_COOKIE_SECURE="false"
    export PASSWORD_RESET_BASE_URL="http://gateway:3000/reset-password"
    export STRIPE_SUCCESS_URL="http://gateway:3000/checkout/success?order_id={order_id}"
    export STRIPE_CANCEL_URL="http://gateway:3000/checkout/cancel?order_id={order_id}"
    PROD_RL_CONTAINER_NAME="commerce-gateway-storefront-prod-rl-e2e-check"
    STOREFRONT_CREDS_FILE="$(mktemp "${ROOT_DIR}/.tmp_storefront_creds_XXXXXX")"
    rm -f "${STOREFRONT_CREDS_FILE}"
    LOG_SERVICES=(gateway frontend users catalog cart media seaweedfs orders orders-payment-consumer orders-outbox payments payments-outbox stripe-mock)
    ;;
  logging)
    OBS_COMPOSE="${ROOT_DIR}/compose.observability.yaml"
    COMPOSE_ARGS+=(-f "${OBS_COMPOSE}")
    export OBSERVABILITY_COMPOSE_PROJECT="${PROJECT_NAME}"
    export GRAFANA_PORT="$(pick_free_port 23000 23999)"
    export GRAFANA_ADMIN_USER="admin"
    export GRAFANA_ADMIN_PASSWORD="e2e-grafana-secret-${RANDOM}-ok"
    LOG_SERVICES=(loki alloy grafana)
    ;;
  monitoring)
    echo "==> Validating production Prometheus config and alert rules with promtool..."
    docker run --rm \
      -v "${ROOT_DIR}/observability/prometheus/prometheus.yml:/etc/prometheus/prometheus.yml:ro" \
      -v "${ROOT_DIR}/observability/prometheus/rules:/etc/prometheus/rules:ro" \
      --entrypoint /bin/promtool prom/prometheus:v3.2.1 check config /etc/prometheus/prometheus.yml
    docker run --rm \
      -v "${ROOT_DIR}/observability/prometheus/rules:/etc/prometheus/rules:ro" \
      --entrypoint /bin/promtool prom/prometheus:v3.2.1 check rules /etc/prometheus/rules/alerts.yml
    docker run --rm \
      -v "${ROOT_DIR}/observability/prometheus/rules:/etc/prometheus/rules:ro" \
      -v "${ROOT_DIR}/observability/prometheus/tests:/etc/prometheus/tests:ro" \
      --entrypoint /bin/promtool prom/prometheus:v3.2.1 test rules /etc/prometheus/tests/alerts_test.yml

    OBS_TMP_DIR="$(mktemp -d "${ROOT_DIR}/.tmp_obs_${PROJECT_NAME}_XXXXXX")"
    mkdir -p "${OBS_TMP_DIR}/rules"
    sed -e 's/scrape_interval: 15s/scrape_interval: 2s/g' \
        -e 's/evaluation_interval: 15s/evaluation_interval: 2s/g' \
        -e 's/scrape_timeout: 10s/scrape_timeout: 2s/g' \
        -e 's/refresh_interval: 15s/refresh_interval: 2s/g' \
        "${ROOT_DIR}/observability/prometheus/prometheus.yml" > "${OBS_TMP_DIR}/prometheus.yml"
    sed -e 's/for: [0-9]*m/for: 5s/g' \
        "${ROOT_DIR}/observability/prometheus/rules/alerts.yml" > "${OBS_TMP_DIR}/rules/alerts.yml"
    sed -e 's/resolve_timeout: 5m/resolve_timeout: 10s/g' \
        -e 's/group_wait: 30s/group_wait: 2s/g' \
        -e 's/group_interval: 5m/group_interval: 5s/g' \
        -e 's/repeat_interval: 4h/repeat_interval: 30s/g' \
        "${ROOT_DIR}/observability/alertmanager/alertmanager.yml" > "${OBS_TMP_DIR}/alertmanager.yml"
    cat > "${OBS_TMP_DIR}/scale-catalog.yaml" <<'YAML'
services:
  catalog:
    ports: !reset []
YAML

    OBS_COMPOSE="${ROOT_DIR}/compose.observability.yaml"
    export MONITORING_SCALE_COMPOSE_FILE="${OBS_TMP_DIR}/scale-catalog.yaml"
    COMPOSE_ARGS+=(-f "${OBS_COMPOSE}" -f "${MONITORING_SCALE_COMPOSE_FILE}")
    export PROMETHEUS_CONFIG_FILE="${OBS_TMP_DIR}/prometheus.yml"
    export PROMETHEUS_RULES_DIR="${OBS_TMP_DIR}/rules"
    export ALERTMANAGER_CONFIG_FILE="${OBS_TMP_DIR}/alertmanager.yml"
    export OBSERVABILITY_COMPOSE_PROJECT="${PROJECT_NAME}"
    export GRAFANA_PORT="$(pick_free_port 23000 23999)"
    export GRAFANA_ADMIN_USER="admin"
    export GRAFANA_ADMIN_PASSWORD="e2e-grafana-secret-${RANDOM}-ok"
    LOG_SERVICES=(prometheus alertmanager grafana postgres-exporter rabbitmq payments-outbox orders-outbox)
    ;;
  users)
    LOG_SERVICES=(users-outbox catalog-user-consumer)
    ;;
  k4)
    UV_DIR="${ROOT_DIR}/services/notifications"
    LOG_SERVICES=(notifications orders-outbox payments-outbox)
    ;;
  k5)
    LOG_SERVICES=(payments payments-outbox orders orders-payment-consumer)
    ;;
esac

cleanup() {
  local exit_code=$?
  if [ "${exit_code}" -ne 0 ]; then
    echo "==> Failure detected (exit code: ${exit_code}). Dumping logs for ${SUITE}..."
    if [ "${SUITE}" = "gateway" ]; then
      docker logs "${TLS_CONTAINER_NAME}" 2>&1 || true
      docker logs "${PROD_RL_CONTAINER_NAME}" 2>&1 || true
    fi
    for svc in "${LOG_SERVICES[@]}"; do
      docker compose "${COMPOSE_ARGS[@]}" logs "${svc}" || true
    done
  fi
  if [ "${SUITE}" = "gateway" ] || [ "${SUITE}" = "storefront" ]; then
    docker rm -f "${TLS_CONTAINER_NAME}" "${PROD_RL_CONTAINER_NAME}" >/dev/null 2>&1 || true
  fi
  echo "==> Cleaning up isolated ${SUITE} E2E stack (${PROJECT_NAME})..."
  docker compose "${COMPOSE_ARGS[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "${KEYS_DIR:-}" "${TLS_DIR:-}" "${OBS_TMP_DIR:-}" "${STOREFRONT_CREDS_FILE:-}"
}
trap cleanup EXIT INT TERM

cd "${ROOT_DIR}"

echo "==> [1/2] Starting isolated ${SUITE} E2E stack (${PROJECT_NAME})..."
if [ "${SUITE}" = "monitoring" ]; then
  docker compose "${COMPOSE_ARGS[@]}" up -d --build --wait --scale catalog=2
else
  docker compose "${COMPOSE_ARGS[@]}" up -d --build --wait
fi

if [ "${SUITE}" = "gateway" ]; then
  echo "==> Starting temporary TLS gateway container (gateway/nginx.tls.conf)..."
  docker run -d --name "${TLS_CONTAINER_NAME}" \
    --network "${PROJECT_NAME}_default" \
    -p "127.0.0.1:${TLS_HTTPS_PORT}:443" \
    -e "GATEWAY_CORS_ALLOWED_ORIGINS=${ALLOWED_ORIGIN}" \
    -v "${ROOT_DIR}/gateway/nginx.tls.conf:/etc/nginx/nginx.conf:ro" \
    -v "${ROOT_DIR}/gateway/conf:/etc/nginx/gateway:ro" \
    -v "${ROOT_DIR}/gateway/docker-entrypoint.d/25-cors-map.sh:/docker-entrypoint.d/25-cors-map.sh:ro" \
    -v "${TLS_DIR}:/etc/nginx/certs:ro" \
    nginx:1.27.5-alpine >/dev/null

  for _ in $(seq 1 30); do
    if curl -fsS --cacert "${TLS_DIR}/localhost.crt" "https://127.0.0.1:${TLS_HTTPS_PORT}/gateway/health" >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done

  echo "==> Starting temporary prod-config HTTP gateway container (gateway/nginx.conf)..."
  docker run -d --name "${PROD_RL_CONTAINER_NAME}" \
    --network "${PROJECT_NAME}_default" \
    -p "127.0.0.1:${PROD_RL_PORT}:80" \
    -p "127.0.0.1:${PROD_RL_STOREFRONT_PORT}:3000" \
    -e "GATEWAY_CORS_ALLOWED_ORIGINS=${ALLOWED_ORIGIN}" \
    -v "${ROOT_DIR}/gateway/nginx.conf:/etc/nginx/nginx.conf:ro" \
    -v "${ROOT_DIR}/gateway/conf:/etc/nginx/gateway:ro" \
    -v "${ROOT_DIR}/gateway/docker-entrypoint.d/25-cors-map.sh:/docker-entrypoint.d/25-cors-map.sh:ro" \
    nginx:1.27.5-alpine >/dev/null

  for _ in $(seq 1 30); do
    if curl -fsS "http://127.0.0.1:${PROD_RL_PORT}/gateway/health" >/dev/null 2>&1 && \
       curl -fsS "http://127.0.0.1:${PROD_RL_STOREFRONT_PORT}/gateway/health" >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
fi

if [ "${SUITE}" = "storefront" ]; then
  echo "==> Starting temporary prod-config gateway container for shared port 80/3000 rate-limit checks..."
  docker run -d --name "${PROD_RL_CONTAINER_NAME}" \
    --network "${PROJECT_NAME}_default" \
    -v "${ROOT_DIR}/gateway/nginx.conf:/etc/nginx/nginx.conf:ro" \
    -v "${ROOT_DIR}/gateway/conf:/etc/nginx/gateway:ro" \
    -v "${ROOT_DIR}/gateway/docker-entrypoint.d/25-cors-map.sh:/docker-entrypoint.d/25-cors-map.sh:ro" \
    nginx:1.27.5-alpine >/dev/null

  for _ in $(seq 1 30); do
    if docker exec "${PROD_RL_CONTAINER_NAME}" curl -fsS "http://127.0.0.1:3000/gateway/health" >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done

  echo "==> Seeding Russian demo data on isolated storefront stack..."
  ALLOW_DEMO_SEED=true \
    DEMO_BASE_URL="http://127.0.0.1:28300" \
    COMPOSE_PROJECT_NAME="${PROJECT_NAME}" \
    DEMO_COMPOSE_FILES="-f compose.yaml -f compose.e2e.yaml" \
    DEMO_COMPOSE_ENV_FILE="e2e.env" \
    DEMO_CREDENTIALS_FILE="${STOREFRONT_CREDS_FILE}" \
    make seed-demo

  echo "==> [2/2] Running Playwright storefront E2E verification..."
  rm -rf "${ROOT_DIR}/frontend/test-results" "${ROOT_DIR}/frontend/playwright-report"
  mkdir -p "${ROOT_DIR}/frontend/test-results" "${ROOT_DIR}/frontend/playwright-report"
  PW_EXTRA_ARGS=()
  if [ -n "${CAPTURE_SCREENSHOTS_DIR:-}" ]; then
    mkdir -p "${CAPTURE_SCREENSHOTS_DIR}"
    PW_EXTRA_ARGS+=(-v "${CAPTURE_SCREENSHOTS_DIR}:/tmp/polka-screenshots" -e "CAPTURE_SCREENSHOTS_DIR=/tmp/polka-screenshots")
  fi
  docker run --rm \
    --network "${PROJECT_NAME}_default" \
    -v "${ROOT_DIR}/frontend:/src/frontend:ro" \
    -v "${STOREFRONT_CREDS_FILE}:/tmp/demo-credentials:ro" \
    -v "${ROOT_DIR}/frontend/test-results:/work/frontend/test-results" \
    -v "${ROOT_DIR}/frontend/playwright-report:/work/frontend/playwright-report" \
    "${PW_EXTRA_ARGS[@]+"${PW_EXTRA_ARGS[@]}"}" \
    -w /work/frontend \
    -e "STOREFRONT_URL=http://gateway:3000" \
    -e "MAILPIT_URL=http://mailpit:8025" \
    -e "STRIPE_MOCK_URL=http://stripe-mock:8081" \
    -e "STRIPE_WEBHOOK_SECRET=whsec_k4_e2e_secret_stripe_commerce_32_bytes_ok" \
    -e "GATEWAY_PROD_URL=http://${PROD_RL_CONTAINER_NAME}:80" \
    -e "GATEWAY_PROD_STOREFRONT_URL=http://${PROD_RL_CONTAINER_NAME}:3000" \
    -e "DEMO_CREDENTIALS_PATH=/tmp/demo-credentials" \
    mcr.microsoft.com/playwright:v1.52.0-noble \
    sh -ec 'mkdir -p /work/frontend && cp /src/frontend/package.json /src/frontend/package-lock.json /src/frontend/playwright.config.ts /work/frontend/ && cp -R /src/frontend/e2e /work/frontend/e2e && npm ci --no-audit --no-fund && npx --no-install playwright test'

  echo "==> [DONE] storefront E2E suite completed successfully."
  exit 0
fi

echo "==> [2/2] Running ${SUITE} E2E verification..."
(
  cd "${UV_DIR}"
  export COMPOSE_PROJECT_NAME="${PROJECT_NAME}"
  export COMPOSE_BASE_FILE="${BASE_COMPOSE}"
  export COMPOSE_FILE="${E2E_COMPOSE}"
  export COMPOSE_ENV_FILE="${E2E_ENV}"
  if [ "${SUITE}" = "gateway" ]; then
    export GATEWAY_URL="http://127.0.0.1:28000"
    export GATEWAY_STOREFRONT_URL="http://127.0.0.1:28300"
    export GATEWAY_PROD_URL="http://127.0.0.1:${PROD_RL_PORT}"
    export GATEWAY_PROD_STOREFRONT_URL="http://127.0.0.1:${PROD_RL_STOREFRONT_PORT}"
    export GATEWAY_TLS_URL="https://127.0.0.1:${TLS_HTTPS_PORT}"
    export GATEWAY_TLS_CERT_PATH="${TLS_DIR}/localhost.crt"
    export GATEWAY_ALLOWED_ORIGIN="${ALLOWED_ORIGIN}"
  elif [ "${SUITE}" = "logging" ] || [ "${SUITE}" = "monitoring" ]; then
    export GATEWAY_URL="http://127.0.0.1:28000"
    export GRAFANA_URL="http://127.0.0.1:${GRAFANA_PORT}"
    export MAILPIT_URL="http://127.0.0.1:28025"
  fi
  uv run --locked python "${VERIFY_SCRIPT}"
)

if [ "${SUITE}" = "users" ]; then
  echo "==> Verifying Users restart preserves profile updates..."
  TEST_USER_EMAIL=$(docker compose "${COMPOSE_ARGS[@]}" exec -T db psql -U users_app -d users -tAc \
    "SELECT email FROM users ORDER BY id ASC LIMIT 1;")

  if [ -n "${TEST_USER_EMAIL}" ]; then
    docker compose "${COMPOSE_ARGS[@]}" exec -T db psql -U users_app -d users \
      -c "UPDATE users SET display_name = 'Preserved Seller Profile' WHERE email = '${TEST_USER_EMAIL}';"

    docker compose "${COMPOSE_ARGS[@]}" restart users

    echo "    Waiting for Users service to become healthy after restart..."
    USERS_CID=$(docker compose "${COMPOSE_ARGS[@]}" ps -q users)
    until [ -n "${USERS_CID}" ] && [ "$(docker inspect --format='{{json .State.Health.Status}}' "${USERS_CID}" 2>/dev/null)" = '"healthy"' ]; do
      sleep 1
      USERS_CID=$(docker compose "${COMPOSE_ARGS[@]}" ps -q users)
    done

    UPDATED_NAME=$(docker compose "${COMPOSE_ARGS[@]}" exec -T db psql -U users_app -d users -tAc \
      "SELECT display_name FROM users WHERE email = '${TEST_USER_EMAIL}';")

    if [ "${UPDATED_NAME}" != "Preserved Seller Profile" ]; then
      echo "ERROR: Profile change was overwritten after Users restart! Got: '${UPDATED_NAME}'"
      exit 1
    fi
    echo "==> Profile preserved across Users restart ('${UPDATED_NAME}')."
  fi
fi

echo "==> [DONE] ${SUITE} E2E suite completed successfully."
