"""Заглушка будущего клиента EvaTeam JSON-RPC 2.2.

Пока бот работает с фейковой базой из data/kb (см. fake_store.py и
search.py). После получения доступа к EvaTeam здесь появится асинхронный
клиент с Bearer-токеном, filter/slice/fields и обработкой ошибок.
"""
from __future__ import annotations

from typing import Any, Dict, Optional


class EvaClientNotImplemented(NotImplementedError):
    pass


class EvaClient:
    def __init__(self, base_url: str, token: str, *, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    async def call(
        self,
        method: str,
        *,
        kwargs: Optional[Dict[str, Any]] = None,
        args: Optional[list] = None,
    ) -> Dict[str, Any]:
        raise EvaClientNotImplemented(
            "EvaTeam API пока не подключён; используется фейковая база data/kb"
        )
