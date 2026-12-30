#!/usr/bin/env bash
set -euo pipefail

export PATH="${HOME}/.local/bin:${PATH}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT_NAME="commerce-logging-e2e"
BASE_COMPOSE="${ROOT_DIR}/compose.yaml"
E2E_COMPOSE="${ROOT_DIR}/compose.e2e.yaml"
OBS_COMPOSE="${ROOT_DIR}/compose.observability.yaml"
E2E_ENV="${ROOT_DIR}/e2e.env"

KEYS_DIR="$(mktemp -d "${ROOT_DIR}/.tmp_keys_${PROJECT_NAME}_XXXXXX")"
bash "${ROOT_DIR}/scripts/prepare_e2e_keys.sh" "${KEYS_DIR}"
export USERS_E2E_JWT_PRIVATE_KEY_PATH="${KEYS_DIR}/jwt_private.pem"
export USERS_E2E_JWT_PUBLIC_KEY_PATH="${KEYS_DIR}/jwt_public.pem"
export OBSERVABILITY_COMPOSE_PROJECT="${PROJECT_NAME}"
export GRAFANA_PORT="53000"
export GRAFANA_ADMIN_USER="admin"
export GRAFANA_ADMIN_PASSWORD="e2e-grafana-secret-${RANDOM}-ok"

cleanup() {
  local exit_code=$?
  if [ "${exit_code}" -ne 0 ]; then
    echo "==> Failure detected (exit code: ${exit_code}). Dumping observability logs..."
    docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${E2E_COMPOSE}" -f "${OBS_COMPOSE}" logs loki alloy grafana || true
  fi
  echo "==> Cleaning up isolated Logging E2E stack (${PROJECT_NAME})..."
  docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${E2E_COMPOSE}" -f "${OBS_COMPOSE}" down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "${KEYS_DIR:-}"
}
trap cleanup EXIT INT TERM

cd "${ROOT_DIR}"

echo "==> [1/2] Starting isolated E2E + Observability stack (Loki, Alloy, Grafana)..."
docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${E2E_COMPOSE}" -f "${OBS_COMPOSE}" up -d --build --wait

echo "==> [2/2] Running Stage 3 Centralized Logging E2E verification..."
(
  cd "${ROOT_DIR}/services/orders"
  export COMPOSE_PROJECT_NAME="${PROJECT_NAME}"
  export GATEWAY_URL="http://127.0.0.1:58000"
  export GRAFANA_URL="http://127.0.0.1:${GRAFANA_PORT}"
  export MAILPIT_URL="http://127.0.0.1:58025"
  uv run --locked python "${ROOT_DIR}/scripts/logging_e2e_verify.py"
)

echo "==> [DONE] Stage 3 Centralized Logging E2E test completed successfully."
