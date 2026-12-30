#!/usr/bin/env bash
set -euo pipefail

export PATH="${HOME}/.local/bin:${PATH}"
if [ -z "${DOCKER_CONFIG:-}" ] && [ ! -d "${HOME}/.docker/cli-plugins" ]; then
  mkdir -p /tmp/docker/cli-plugins
  ln -sf /Applications/Docker.app/Contents/Resources/cli-plugins/docker-compose /tmp/docker/cli-plugins/docker-compose 2>/dev/null || true
  export DOCKER_CONFIG=/tmp/docker
fi
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT_NAME="commerce-k4-e2e"
BASE_COMPOSE="${ROOT_DIR}/compose.yaml"
COMPOSE_FILE="${ROOT_DIR}/compose.e2e.yaml"
E2E_ENV="${ROOT_DIR}/e2e.env"

KEYS_DIR="$(mktemp -d "${ROOT_DIR}/.tmp_keys_${PROJECT_NAME}_XXXXXX")"
bash "${ROOT_DIR}/scripts/prepare_e2e_keys.sh" "${KEYS_DIR}"
export USERS_E2E_JWT_PRIVATE_KEY_PATH="${KEYS_DIR}/jwt_private.pem"
export USERS_E2E_JWT_PUBLIC_KEY_PATH="${KEYS_DIR}/jwt_public.pem"

cleanup() {
  echo "==> Cleaning up isolated E2E stack (${PROJECT_NAME}) without touching working compose..."
  docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${COMPOSE_FILE}" down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "${KEYS_DIR:-}"
}
trap cleanup EXIT INT TERM

cd "${ROOT_DIR}"

echo "==> [1/3] Starting isolated E2E infrastructure (Postgres, RabbitMQ, Mailpit, Commerce, Notifications)..."
docker compose -p "${PROJECT_NAME}" --env-file "${E2E_ENV}" -f "${BASE_COMPOSE}" -f "${COMPOSE_FILE}" up -d --build --wait

echo "==> [2/3] Running all 5 K4 E2E scenarios + isolation/DLQ checks..."
(
  cd "${ROOT_DIR}/services/notifications"
  uv run --locked python "${ROOT_DIR}/scripts/k4_e2e_verify.py"
)

echo "==> [3/3] K4 isolated E2E suite completed successfully."
