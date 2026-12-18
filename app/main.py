"""HTTP-сервис бота: endpoint для slash-команды Mattermost."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.cache import TTLCache
from app.config import Settings, get_settings
from app.eva.service import EvaKnowledgeService
from app.formatting import format_error, format_search_response
from app.mattermost.payload import help_text, parse_payload
from app.mattermost.verify import verify_token
from app.mcp_client import MCPKnowledgeClient

logger = logging.getLogger("app")


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    cfg = settings or get_settings()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    knowledge = EvaKnowledgeService(cfg)
    search_service = knowledge.fake

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        await knowledge.close()

    app = FastAPI(
        title="Maxi-Eva Mattermost bot",
        version="0.2.0",
        lifespan=lifespan,
    )
    cache = TTLCache(ttl=cfg.search_cache_ttl)
    eva_semaphore = asyncio.Semaphore(cfg.eva_max_concurrency)
    mcp_client = MCPKnowledgeClient(cfg) if cfg.mcp_enabled else None

    app.state.settings = cfg
    app.state.knowledge = knowledge
    app.state.search_service = search_service
    app.state.cache = cache
    app.state.eva_semaphore = eva_semaphore
    app.state.mcp_client = mcp_client

    @app.get("/healthz")
    async def healthz() -> Dict[str, Any]:
        info = await knowledge.health()
        info["mcp_enabled"] = cfg.mcp_enabled
        return info

    @app.post("/integrations/mattermost/eva-search")
    async def eva_search(request: Request) -> JSONResponse:
        content_type = (request.headers.get("content-type") or "").lower()
        if "application/json" in content_type:
            raw: Dict[str, Any] = await request.json()
        else:
            form = await request.form()
            raw = {key: form.get(key) for key in form.keys()}

        headers = {k: v for k, v in request.headers.items()}
        if not verify_token(
            cfg.mattermost_command_token,
            headers,
            raw,
            allow_empty_in_dev=cfg.app_env == "dev",
        ):
            logger.warning("Отклонён запрос с неверным токеном slash-команды")
            return JSONResponse(
                format_error("Неверный токен запроса Mattermost."),
                status_code=401,
            )

        payload = parse_payload(raw)
        query = payload.query
        command = payload.command or "/eva"
        logger.info(
            "slash-команда user=%s channel=%s query=%r",
            payload.user_name or payload.user_id,
            payload.channel_id,
            query[:200],
        )

        if not query:
            return JSONResponse(
                format_error(help_text(command), response_type=cfg.mm_response_type)
            )

        cache_key = f"search:{query.lower()}:{cfg.search_max_results}"
        try:
            async def run_search() -> Any:
                async with eva_semaphore:
                    if mcp_client is not None:
                        return await mcp_client.search(query, limit=cfg.search_max_results)
                    return await knowledge.search(query, limit=cfg.search_max_results)

            results = await asyncio.wait_for(
                cache.get_or_create(cache_key, run_search),
                timeout=cfg.eva_timeout,
            )
        except asyncio.TimeoutError:
            logger.warning("Таймаут поиска по запросу %r", query[:200])
            return JSONResponse(
                format_error(
                    "Поиск занял слишком много времени. Попробуйте позже.",
                    response_type=cfg.mm_response_type,
                )
            )
        except Exception:
            logger.exception("Ошибка поиска по запросу %r", query[:200])
            return JSONResponse(
                format_error(
                    "Не удалось выполнить поиск. Попробуйте позже.",
                    response_type=cfg.mm_response_type,
                )
            )

        response = format_search_response(
            query,
            results,
            response_type=cfg.mm_response_type,
            max_results=cfg.search_max_results,
        )
        return JSONResponse(response)

    return app


app = create_app()
