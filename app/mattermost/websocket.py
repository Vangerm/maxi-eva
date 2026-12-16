"""WebSocket-клиент Mattermost API v4 (этап 2: реакции на @eva / DM).

Слушает событие `posted`, парсит JSON-строку `data.post` и вызывает
переданный async-колбэк. Для MVP slash-команды этот модуль не обязателен,
но структура проекта уже готова к его подключению.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Dict, Optional, Set

import websockets

logger = logging.getLogger(__name__)

PostHandler = Callable[[Dict[str, Any], Dict[str, Any]], Awaitable[None]]


def websocket_url(base_url: str) -> str:
    url = base_url.rstrip("/")
    if url.startswith("https://"):
        return "wss://" + url[len("https://") :] + "/api/v4/websocket"
    if url.startswith("http://"):
        return "ws://" + url[len("http://") :] + "/api/v4/websocket"
    return url + "/api/v4/websocket"


class MattermostWebSocketListener:
    def __init__(
        self,
        base_url: str,
        token: str,
        on_post: PostHandler,
        *,
        on_hello: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None,
        seen_limit: int = 1000,
    ) -> None:
        self.url = websocket_url(base_url)
        self.token = token
        self.on_post = on_post
        self.on_hello = on_hello
        self._seen_limit = seen_limit
        self._seen_order: list[str] = []
        self._seen: Set[str] = set()
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None

    def _remember(self, post_id: str) -> bool:
        """Возвращает False, если пост уже обработан."""
        if post_id in self._seen:
            return False
        self._seen.add(post_id)
        self._seen_order.append(post_id)
        if len(self._seen_order) > self._seen_limit:
            old = self._seen_order.pop(0)
            self._seen.discard(old)
        return True

    async def _handle_message(self, raw: str) -> None:
        message = json.loads(raw)
        event = message.get("event")
        if event == "hello":
            if self.on_hello:
                await self.on_hello(message.get("data", {}))
            return
        if event != "posted":
            return

        data = message.get("data", {}) or {}
        post_raw = data.get("post")
        if isinstance(post_raw, str):
            try:
                post = json.loads(post_raw)
            except json.JSONDecodeError:
                logger.warning("Не удалось разобрать data.post")
                return
        elif isinstance(post_raw, dict):
            post = post_raw
        else:
            return

        post_id = str(post.get("id") or "")
        if post_id and not self._remember(post_id):
            return
        await self.on_post(data, post)

    async def _run_connection(self) -> None:
        async with websockets.connect(
            self.url, ping_interval=20, ping_timeout=20
        ) as ws:
            await ws.send(
                json.dumps(
                    {
                        "seq": 1,
                        "action": "authentication_challenge",
                        "data": {"token": self.token},
                    }
                )
            )
            async for raw in ws:
                if self._stop_event.is_set():
                    break
                try:
                    await self._handle_message(raw)
                except Exception:
                    logger.exception("Ошибка обработки WebSocket-события")

    async def run_forever(self) -> None:
        backoff = 1.0
        while not self._stop_event.is_set():
            try:
                await self._run_connection()
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("WebSocket отключился: %s; переподключение через %.1f с", exc, backoff)
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(backoff * 2, 30.0)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self.run_forever())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
