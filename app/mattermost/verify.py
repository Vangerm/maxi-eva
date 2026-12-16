"""Проверка токена входящих запросов от Mattermost."""
from __future__ import annotations

import hmac
from typing import Mapping, Optional


def extract_token(headers: Mapping[str, str], payload: Mapping[str, object]) -> str:
    """Достаёт токен из заголовка Authorization или поля token в теле."""
    auth = ""
    for key, value in headers.items():
        if key.lower() == "authorization":
            auth = value or ""
            break
    if auth:
        parts = auth.split(None, 1)
        if len(parts) == 2 and parts[0].lower() in {"bearer", "token"}:
            return parts[1].strip()
        return auth.strip()
    token = payload.get("token")
    return str(token).strip() if token else ""


def verify_token(
    expected: str,
    headers: Mapping[str, str],
    payload: Mapping[str, object],
    *,
    allow_empty_in_dev: bool = False,
) -> bool:
    """Constant-time проверка токена slash-команды/вебхука."""
    if not expected:
        return allow_empty_in_dev
    actual = extract_token(headers, payload)
    if not actual:
        return False
    return hmac.compare_digest(expected, actual)
