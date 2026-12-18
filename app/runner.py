"""Локальный запуск бота: слушает WebSocket Mattermost и отвечает в DM/каналах.

Запуск:
    .venv/bin/python -m app.runner

Бот отвечает:
- на любое сообщение в личных сообщениях (DM);
- в каналах — на упоминание @<bot_username>, либо если сообщение начинается
  с /eva, !eva или eva.
"""
from __future__ import annotations

import asyncio
import logging
import re
import signal
import time
from typing import Any, Dict, Optional, Tuple

from app.cache import TTLCache
from app.config import Settings, get_settings
from app.eva.service import EvaKnowledgeService
from app.formatting import format_error, format_search_response
from app.mattermost.client import MattermostClient
from app.mattermost.payload import help_text
from app.mattermost.websocket import MattermostWebSocketListener
from app.mcp_client import MCPKnowledgeClient
from app.tasks import AsyncJobQueue

logger = logging.getLogger("app.runner")


def extract_query(
    message: str, bot_username: str, *, is_direct: bool
) -> Optional[str]:
    """Извлекает поисковый запрос из сообщения.

    Возвращает None, если сообщение не адресовано боту (в канале без
    упоминания/триггера). Пустая строка означает «бот вызван, но запрос пуст».
    """
    text = " ".join((message or "").split())
    if not text:
        return "" if is_direct else None

    bot = (bot_username or "").lstrip("@").lower()
    mention = f"@{bot}" if bot else ""
    lower = text.lower()

    triggered = is_direct
    if mention and re.search(rf"(?<!\w){re.escape(mention)}(?!\w)", text, flags=re.IGNORECASE):
        # Убираем упоминание бота вместе с возможной пунктуацией после него.
        text = re.sub(
            rf"(?<!\w){re.escape(mention)}(?!\w)[,:;.!?]*",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = " ".join(text.split()).strip()
        triggered = True

    lower = text.lower()
    for prefix in ("/eva", "!eva"):
        if lower == prefix:
            return ""
        if lower.startswith(prefix + " "):
            text = text[len(prefix) :].strip()
            triggered = True
            break
    else:
        first, _, rest = text.partition(" ")
        if first.lower() == "eva":
            text = rest.strip()
            triggered = True

    if not triggered:
        return None
    return text.strip()


class BotRunner:
    def __init__(self, cfg: Settings) -> None:
        self.cfg = cfg
        self.knowledge = EvaKnowledgeService(cfg)
        self.search_service = self.knowledge.fake
        self.cache = TTLCache(ttl=cfg.search_cache_ttl)
        self.queue = AsyncJobQueue(
            maxsize=100, workers=max(4, cfg.eva_max_concurrency)
        )
        self.semaphore = asyncio.Semaphore(cfg.eva_max_concurrency)
        self.mcp_client = MCPKnowledgeClient(cfg) if cfg.mcp_enabled else None
        self.client: Optional[MattermostClient] = None
        self.listener: Optional[MattermostWebSocketListener] = None
        self.bot_id = ""
        self.bot_username = cfg.mattermost_bot_username
        self._channel_types: Dict[str, str] = {}
        self._stop_event = asyncio.Event()
        self._client_ready = asyncio.Event()
        self._seen_posts: set[str] = set()
        self._user_names: Dict[str, str] = {}
        self._started_ms = int(time.time() * 1000)
        self._poll_task: Optional[asyncio.Task] = None

    async def _search(self, query: str):
        async def factory():
            async with self.semaphore:
                if self.mcp_client is not None:
                    return await self.mcp_client.search(
                        query, limit=self.cfg.search_max_results
                    )
                return await self.knowledge.search(
                    query, limit=self.cfg.search_max_results
                )

        key = f"search:{query.lower()}:{self.cfg.search_max_results}"
        return await self.cache.get_or_create(key, factory)

    async def _channel_type(self, channel_id: str, data: Dict[str, Any]) -> str:
        cached = self._channel_types.get(channel_id)
        if cached:
            return cached
        event_type = str(data.get("channel_type") or "")
        if event_type:
            self._channel_types[channel_id] = event_type
            return event_type
        if self.client:
            try:
                channel = await self.client.get_channel(channel_id)
                ctype = str(channel.get("type") or "")
                if ctype:
                    self._channel_types[channel_id] = ctype
                    return ctype
            except Exception:
                logger.exception("Не удалось получить тип канала %s", channel_id)
        return ""

    async def _username(self, user_id: str) -> str:
        if not user_id or not self.client:
            return ""
        cached = self._user_names.get(user_id)
        if cached:
            return cached
        try:
            user = await self.client.get_user(user_id)
            name = str(user.get("username") or "")
            if name:
                self._user_names[user_id] = name
            return name
        except Exception:
            return ""

    async def _send_response(
        self,
        channel_id: str,
        message: str,
        props: Optional[Dict[str, Any]] = None,
        root_id: Optional[str] = None,
    ) -> None:
        assert self.client is not None
        await self.client.post_message(
            channel_id, message, root_id=root_id, props=props
        )

    async def handle_post(self, data: Dict[str, Any], post: Dict[str, Any]) -> None:
        if not self.client:
            return
        post_id = str(post.get("id") or "")
        user_id = str(post.get("user_id") or "")
        channel_id = str(post.get("channel_id") or data.get("channel_id") or "")
        message = str(post.get("message") or "")

        if user_id == self.bot_id:
            return
        props_raw = post.get("props") or {}
        if isinstance(props_raw, dict) and props_raw.get("from_bot") == "true":
            return

        channel_type = await self._channel_type(channel_id, data)
        is_direct = channel_type == "D"
        query = extract_query(message, self.bot_username, is_direct=is_direct)
        if query is None:
            return

        logger.info(
            "Вопрос: user=%s channel=%s type=%s query=%r",
            post.get("user_id"),
            channel_id,
            channel_type,
            query[:200],
        )

        help_cmd = "/eva"
        if not query:
            await self._send_response(
                channel_id, help_text(help_cmd)
            )
            return

        try:
            results = await asyncio.wait_for(
                self._search(query), timeout=self.cfg.eva_timeout
            )
        except asyncio.TimeoutError:
            logger.warning("Таймаут поиска: %r", query[:200])
            await self._send_response(
                channel_id, "Поиск занял слишком много времени. Попробуйте позже."
            )
            return
        except Exception:
            logger.exception("Ошибка поиска: %r", query[:200])
            await self._send_response(
                channel_id, "Не удалось выполнить поиск. Попробуйте позже."
            )
            return

        response = format_search_response(
            query,
            results,
            response_type="in_channel",
            max_results=self.cfg.search_max_results,
        )
        attachments = response.get("attachments")
        props = {"attachments": attachments} if attachments else None
        message_text = str(response.get("text") or "")

        # В каналах отвечаем в тот же канал: если сообщение было в ветке —
        # продолжаем ветку, иначе публикуем обычное сообщение в канал и
        # упоминаем автора, чтобы он увидел ответ в контексте чата.
        root_id = None
        if not is_direct:
            original_root = str(post.get("root_id") or "")
            root_id = original_root or None
            username = await self._username(user_id)
            if username:
                message_text = f"@{username} {message_text}"

        await self._send_response(
            channel_id,
            message_text,
            props=props,
            root_id=root_id,
        )
        logger.info(
            "Ответ отправлен: channel=%s type=%s results=%s",
            channel_id,
            channel_type or "?",
            len(results),
        )

    async def _on_post(self, data: Dict[str, Any], post: Dict[str, Any]) -> None:
        ok = await self.queue.submit(self.handle_post, data, post)
        if not ok:
            logger.warning("Очередь переполнена, сообщение %s пропущено", post.get("id"))

    async def _on_hello(self, data: Dict[str, Any]) -> None:
        logger.info("WebSocket подключён: server_version=%s", data.get("server_version"))
        self._client_ready.set()

    async def _poll_once(self, *, baseline: bool = False) -> int:
        """Один проход опроса каналов бота. Возвращает число новых сообщений."""
        assert self.client is not None
        channels = await self.client.get_my_channels()
        submitted = 0
        by_id: Dict[str, Dict[str, Any]] = {}
        for channel in channels:
            channel_id = str(channel.get("id") or "")
            if channel_id:
                by_id[channel_id] = channel

        # Дополнительный канал из конфига (если бота пригласили не во все
        # нужные каналы и мы хотим опрашивать конкретный channel_id).
        extra_channel_id = self.cfg.mattermost_channel_id
        if extra_channel_id and extra_channel_id not in by_id:
            by_id[extra_channel_id] = {"id": extra_channel_id, "type": ""}

        for channel_id, channel in by_id.items():
            channel_type = str(channel.get("type") or "")
            if channel_type:
                self._channel_types[channel_id] = channel_type
            elif channel_id not in self._channel_types:
                # Тип канала для дополнительного channel_id получим лениво.
                channel_type = await self._channel_type(channel_id, {})

            try:
                data = await self.client.get_channel_posts(channel_id, per_page=30)
            except Exception as exc:
                logger.warning(
                    "Не удалось получить посты канала %s: %s", channel_id, exc
                )
                continue
            posts_map = data.get("posts") or {}
            order = data.get("order") or list(posts_map.keys())
            posts = [posts_map[pid] for pid in order if pid in posts_map]
            posts.sort(key=lambda p: int(p.get("create_at") or 0))

            for post in posts:
                post_id = str(post.get("id") or "")
                if not post_id or post_id in self._seen_posts:
                    continue
                self._seen_posts.add(post_id)

                if baseline:
                    continue
                if str(post.get("user_id") or "") == self.bot_id:
                    continue
                create_at = int(post.get("create_at") or 0)
                if create_at and create_at < self._started_ms:
                    continue

                ctx = {"channel_id": channel_id, "channel_type": channel_type}
                await self._on_post(ctx, post)
                submitted += 1
        return submitted

    async def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.cfg.mattermost_poll_interval,
                )
                return
            except asyncio.TimeoutError:
                pass
            try:
                await self._poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Ошибка опроса Mattermost: %s", exc)

    async def run(self) -> None:
        self.client = MattermostClient(
            self.cfg.mattermost_url,
            self.cfg.mattermost_bot_token,
            verify=self.cfg.mattermost_verify_ssl,
            timeout=self.cfg.http_timeout,
        )
        me = await self.client.get_me()
        self.bot_id = str(me.get("id") or "")
        self.bot_username = str(me.get("username") or self.bot_username)
        mcp_backend = ""
        if self.mcp_client is not None:
            try:
                health = await asyncio.wait_for(
                    self.mcp_client.health(),
                    timeout=min(5.0, float(self.cfg.mcp_timeout)),
                )
                mcp_backend = str(health.get("backend") or "")
            except Exception as exc:
                logger.warning(
                    "MCP-сервер %s недоступен при старте: %s",
                    self.cfg.mcp_url,
                    exc,
                )

        search_via = (
            f"mcp:{self.cfg.mcp_url}({mcp_backend or 'unknown'})"
            if self.cfg.mcp_enabled
            else "direct"
        )
        effective_backend = mcp_backend if self.cfg.mcp_enabled and mcp_backend else self.knowledge.backend
        logger.info(
            "Бот запущен: id=%s username=%s url=%s transport=%s search_via=%s "
            "backend=%s local_backend=%s kb=%s",
            self.bot_id,
            self.bot_username,
            self.cfg.mattermost_url,
            self.cfg.mattermost_transport,
            search_via,
            effective_backend,
            self.knowledge.backend,
            self.search_service.kb.kb_path,
        )
        if effective_backend == "fake_kb":
            logger.warning(
                "Бот использует ФЕЙКОВУЮ базу data/kb. Для Eva API: "
                "EVA_MODE=api, EVA_BASE=https://eva.dc0.maxidom.ru, EVA_TOKEN=..., "
                "MCP_ENABLED=false (или перезапустите MCP-сервер с тем же !env)."
            )

        # Ждём сигнал остановки.
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._stop_event.set)
            except NotImplementedError:
                pass

        await self.queue.start()

        if self.cfg.mattermost_transport == "websocket":
            self.listener = MattermostWebSocketListener(
                self.cfg.mattermost_url,
                self.cfg.mattermost_bot_token,
                self._on_post,
                on_hello=self._on_hello,
            )
            self.listener.start()
        else:
            # Polling: сразу запоминаем существующие посты как прочитанные,
            # чтобы не отвечать на старые сообщения.
            self._started_ms = int(time.time() * 1000)
            try:
                await self._poll_once(baseline=True)
                channels_count = len(self._channel_types)
                logger.info(
                    "Polling запущен: каналов=%s, интервал=%.1f с",
                    channels_count,
                    self.cfg.mattermost_poll_interval,
                )
            except Exception as exc:
                logger.warning("Начальный опрос не удался: %s", exc)
            self._poll_task = asyncio.create_task(self._poll_loop())

        await self._stop_event.wait()

        logger.info("Остановка бота…")
        if self._poll_task:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except (asyncio.CancelledError, Exception):
                pass
        if self.listener:
            await self.listener.stop()
        await self.queue.stop()
        if self.client:
            await self.client.close()
        await self.knowledge.close()
        logger.info("Бот остановлен")


async def main() -> None:
    cfg = get_settings()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    runner = BotRunner(cfg)
    try:
        await runner.run()
    except asyncio.CancelledError:
        pass


if __name__ == "__main__":
    asyncio.run(main())
