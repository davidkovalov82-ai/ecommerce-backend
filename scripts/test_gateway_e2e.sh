#!/usr/bin/env bash
set -euo pipefail

export PATH="${HOME}/.local/bin:${PATH}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT_NAME="commerce-gateway-e2e"
BASE_COMPOSE="${ROOT_DIR}/compose.yaml"
COMPOSE_FILE="${ROOT_DIR}/compose.e2e.yaml"
E2E_ENV="${ROOT_DIR}/e2e.env"
TLS_CONTAINER_NAME="commerce-gateway-tls-e2e-check"
TLS_HTTPS_PORT="58443"
PROD_RL_CONTAINER_NAME="commerce-gateway-prod-rl-e2e-check"
PROD_RL_PORT="58090"
ALLOWED_ORIGIN="http://allowed.example.test"

KEYS_DIR="$(mktemp -d "${ROOT_DIR}/.tmp_keys_${PROJECT_NAME}_XXXXXX")"
TLS_DIR="$(mktemp -d "${ROOT_DIR}/.tmp_keys_tls_${PROJECT_NAME}_XXXXXX")"
bash "${ROOT_DIR}/scripts/prepare_e2e_keys.sh" "${KEYS_DIR}"
bash "${ROOT_DIR}/scripts/generate_gateway_tls_cert.sh" "${TLS_DIR}"
export USERS_E2E_JWT_PRIVATE_KEY_PATH="${KEYS_DIR}/jwt_private.pem"
export USERS_E2E_JWT_PUBLIC_KEY_PATH="${KEYS_DIR}/jwt_public.pem"
export GATEWAY_CORS_ALLOWED_ORIGINS="${ALLOWED_ORIGIN}"

cleanup() {
  local exit_code=$?
  if [ "${exit_code}" -ne 0 ]; then
    echo "==> Failure detected (exit code: ${exit_code}). Dumping gateway logs..."
    docker logs "${TLS_CONTAINER_NAME}" 2>&1 || true
    docker logs "${PROD_RL_CONTAINER_NAME}" 2>&1 || true
    docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${COMPOSE_FILE}" logs gateway || true
  fi
  docker rm -f "${TLS_CONTAINER_NAME}" "${PROD_RL_CONTAINER_NAME}" >/dev/null 2>&1 || true
  echo "==> Cleaning up isolated Gateway E2E stack (${PROJECT_NAME})..."
  docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${COMPOSE_FILE}" down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "${KEYS_DIR:-}" "${TLS_DIR:-}"
}
trap cleanup EXIT INT TERM

cd "${ROOT_DIR}"

echo "==> [1/3] Starting isolated E2E stack with CORS allowlist (${ALLOWED_ORIGIN})..."
docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${COMPOSE_FILE}" up -d --build --wait

echo "==> [2/3] Starting temporary TLS gateway container using gateway/nginx.tls.conf..."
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

echo "==> [3/4] Starting temporary prod-config HTTP gateway container (gateway/nginx.conf)..."
docker run -d --name "${PROD_RL_CONTAINER_NAME}" \
  --network "${PROJECT_NAME}_default" \
  -p "127.0.0.1:${PROD_RL_PORT}:80" \
  -e "GATEWAY_CORS_ALLOWED_ORIGINS=${ALLOWED_ORIGIN}" \
  -v "${ROOT_DIR}/gateway/nginx.conf:/etc/nginx/nginx.conf:ro" \
  -v "${ROOT_DIR}/gateway/conf:/etc/nginx/gateway:ro" \
  -v "${ROOT_DIR}/gateway/docker-entrypoint.d/25-cors-map.sh:/docker-entrypoint.d/25-cors-map.sh:ro" \
  nginx:1.27.5-alpine >/dev/null

for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${PROD_RL_PORT}/gateway/health" >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

echo "==> [4/4] Running Stage 2 Gateway E2E verification..."
(
  cd "${ROOT_DIR}/services/orders"
  export COMPOSE_PROJECT_NAME="${PROJECT_NAME}"
  export COMPOSE_BASE_FILE="${BASE_COMPOSE}"
  export COMPOSE_FILE="${COMPOSE_FILE}"
  export COMPOSE_ENV_FILE="${E2E_ENV}"
  export GATEWAY_URL="http://127.0.0.1:58000"
  export GATEWAY_PROD_URL="http://127.0.0.1:${PROD_RL_PORT}"
  export GATEWAY_TLS_URL="https://127.0.0.1:${TLS_HTTPS_PORT}"
  export GATEWAY_TLS_CERT_PATH="${TLS_DIR}/localhost.crt"
  export GATEWAY_ALLOWED_ORIGIN="${ALLOWED_ORIGIN}"
  uv run --locked python "${ROOT_DIR}/scripts/gateway_e2e_verify.py"
)

echo "==> [DONE] Stage 2 Gateway E2E test completed successfully."
