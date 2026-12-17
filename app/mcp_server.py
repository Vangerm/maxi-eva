"""MCP-сервер для взаимодействия Mattermost-бота с поиском по базе знаний.

Сервер поднимает MCP-инструменты:
- search_eva(query, limit) — поиск документов в базе знаний Eva;
- answer_eva_question(question, limit) — краткий ответ по верхнему результату
  (точка расширения для локальной модели);
- health_eva() — проверка доступности и количество документов в базе.

Сейчас источником данных служит фейковая база `data/kb/` (SearchService).
Позже поиск заменяется на локальную модель/EvaTeam API внутри `app/eva/`,
а контракт MCP-инструментов для бота остаётся прежним.

Запуск HTTP (Streamable HTTP):
    python -m app.mcp_server --transport streamable-http --host 127.0.0.1 --port 8765
Запуск stdio (для MCP-клиентов и тестов):
    python -m app.mcp_server --transport stdio
"""
from __future__ import annotations

import argparse
import logging
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import FastMCP

from app.config import Settings, get_settings
from app.eva.search import SearchService

logger = logging.getLogger("app.mcp_server")


def create_mcp_server(
    settings: Optional[Settings] = None,
    *,
    host: Optional[str] = None,
    port: Optional[int] = None,
) -> FastMCP:
    cfg = settings or get_settings()
    search_service = SearchService(
        kb_path=cfg.kb_path,
        base_url=cfg.eva_base,
        max_results=cfg.search_max_results,
        snippet_len=cfg.search_snippet_len,
    )

    mcp = FastMCP(
        "maxi-eva",
        instructions=(
            "Сервер поиска по базе знаний Eva для бота Mattermost. "
            "Используйте search_eva для поиска документов и answer_eva_question "
            "для краткого ответа по базе знаний."
        ),
        host=host or cfg.mcp_host,
        port=port or cfg.mcp_port,
        streamable_http_path="/mcp",
    )

    @mcp.tool(
        name="search_eva",
        description=(
            "Найти документы в базе знаний Eva по коду, названию, тегам или тексту. "
            "Возвращает список документов с кодом, названием, сниппетом, ссылкой, "
            "датой обновления и тегами."
        ),
    )
    async def search_eva(query: str, limit: int = 5) -> Dict[str, Any]:
        query = (query or "").strip()
        if not query:
            return {"query": query, "count": 0, "documents": []}
        safe_limit = max(1, min(int(limit or 5), 50))
        results = search_service.search(query, limit=safe_limit)
        documents: List[Dict[str, Any]] = [r.to_dict() for r in results]
        return {"query": query, "count": len(documents), "documents": documents}

    @mcp.tool(
        name="answer_eva_question",
        description=(
            "Дать краткий ответ на вопрос по базе знаний Eva на основе наиболее "
            "подходящих документов. Сейчас возвращает сниппет лучшего документа; "
            "точка подключения локальной модели."
        ),
    )
    async def answer_eva_question(question: str, limit: int = 3) -> Dict[str, Any]:
        question = (question or "").strip()
        safe_limit = max(1, min(int(limit or 3), 20))
        results = search_service.search(question, limit=safe_limit)
        documents = [r.to_dict() for r in results]
        if not results:
            answer = "В базе знаний ничего не найдено."
        else:
            top = results[0]
            answer = f"{top.title} ({top.code}): {top.snippet}"
        return {
            "question": question,
            "answer": answer,
            "documents": documents,
        }

    @mcp.tool(
        name="health_eva",
        description="Проверить доступность MCP-сервера поиска Eva и размер базы знаний.",
    )
    async def health_eva() -> Dict[str, Any]:
        return {
            "status": "ok",
            "backend": "fake_kb",
            "kb_documents": len(search_service.kb.all()),
            "kb_path": str(search_service.kb.kb_path),
        }

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="MCP-сервер Maxi-Eva")
    parser.add_argument(
        "--transport",
        choices=["streamable-http", "stdio"],
        default="streamable-http",
    )
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()

    cfg = get_settings()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("mcp").setLevel(logging.WARNING)

    mcp = create_mcp_server(cfg, host=args.host, port=args.port)
    if args.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
