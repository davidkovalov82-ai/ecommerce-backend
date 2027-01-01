"""Тестов помощник за генериране на JWT access токени в тестовете на Orders."""

import os
from datetime import UTC, datetime, timedelta

import jwt


def create_test_access_token(
    user_id: int,
    secret: str | None = None,
    private_key: str | None = None,
    algorithm: str = "RS256",
    expire_minutes: int = 15,
    token_version: int = 0,
    role: str = "customer",
    email: str = "",
    issuer: str = "ecommerce-users",
    audience: str = "ecommerce",
) -> str:
    """Генерира подписан JWT access-токен само за тестове и интеграция."""
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "role": role,
        "email": email,
        "token_version": token_version,
        "iss": issuer,
        "aud": audience,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=expire_minutes)).timestamp()),
    }
    key = private_key
    if not key and secret and "BEGIN" in str(secret):
        key = secret
    if not key and secret and algorithm == "HS256":
        return jwt.encode(payload, secret, algorithm="HS256")
    if not key:
        key = os.environ.get("JWT_PRIVATE_KEY", "")
    if not key:
        raise ValueError("RSA private key is required to sign RS256 token")

    return jwt.encode(payload, key, algorithm="RS256")
