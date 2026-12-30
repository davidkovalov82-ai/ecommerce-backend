#!/usr/bin/env bash
set -euo pipefail

export PATH="${HOME}/.local/bin:${PATH}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT_NAME="commerce-k6-3-clean"
BASE_COMPOSE="${ROOT_DIR}/compose.yaml"
COMPOSE_FILE="${ROOT_DIR}/compose.e2e.yaml"
E2E_ENV="${ROOT_DIR}/e2e.env"

KEYS_DIR="$(mktemp -d "${ROOT_DIR}/.tmp_keys_${PROJECT_NAME}_XXXXXX")"
bash "${ROOT_DIR}/scripts/prepare_e2e_keys.sh" "${KEYS_DIR}"
export USERS_E2E_JWT_PRIVATE_KEY_PATH="${KEYS_DIR}/jwt_private.pem"
export USERS_E2E_JWT_PUBLIC_KEY_PATH="${KEYS_DIR}/jwt_public.pem"

cleanup() {
  local exit_code=$?
  if [ "${exit_code}" -ne 0 ]; then
    echo "==> Failure detected (exit code: ${exit_code}). Dumping service logs..."
    docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${COMPOSE_FILE}" logs cart || true
    docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${COMPOSE_FILE}" logs catalog || true
    docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${COMPOSE_FILE}" logs orders || true
  fi
  echo "==> Cleaning up isolated clean stand stack (${PROJECT_NAME})..."
  docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${COMPOSE_FILE}" down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "${KEYS_DIR:-}"
}
trap cleanup EXIT

cd "${ROOT_DIR}"

echo "==> [1/2] Starting isolated clean stand infrastructure (Cart, Catalog, Orders, Users)..."
docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${COMPOSE_FILE}" up -d --build --wait

echo "==> [2/2] Running K6.3 standalone Cart E2E verification..."
(
  cd "${ROOT_DIR}/services/orders"
  export COMPOSE_PROJECT_NAME="${PROJECT_NAME}"
  export COMPOSE_BASE_FILE="${BASE_COMPOSE}"
  export COMPOSE_FILE="${COMPOSE_FILE}"
  export COMPOSE_ENV_FILE="${E2E_ENV}"
  uv run --locked python "${ROOT_DIR}/scripts/cart_e2e_verify.py"
)

echo "==> [DONE] K6.3 standalone Cart test completed successfully on clean stand."
