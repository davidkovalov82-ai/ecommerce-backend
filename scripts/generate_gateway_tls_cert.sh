#!/usr/bin/env bash
# Генерирует локальный самоподписанный TLS-сертификат для gateway (SAN: localhost, 127.0.0.1).
# Ключ и сертификат НЕ коммитятся в Git.
set -euo pipefail

OUT_DIR="${1:-gateway/certs}"
mkdir -p "${OUT_DIR}"

KEY_PATH="${OUT_DIR}/localhost.key"
CERT_PATH="${OUT_DIR}/localhost.crt"

openssl req \
  -x509 \
  -newkey rsa:2048 \
  -nodes \
  -days 365 \
  -subj "/CN=localhost" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" \
  -keyout "${KEY_PATH}" \
  -out "${CERT_PATH}" >/dev/null 2>&1

chmod 600 "${KEY_PATH}"
chmod 644 "${CERT_PATH}"

echo "Generated local TLS certificate: ${CERT_PATH} (key: ${KEY_PATH}, permissions: 600)"
