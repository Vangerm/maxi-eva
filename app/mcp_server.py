"""MCP-сервер для взаимодействия бота и локального агента с базой знаний Eva.

Сервер поднимает MCP-инструменты:
- search_eva(query, limit) — поиск документов в базе знаний Eva;
- answer_eva_question(question, limit) — краткий ответ по верхнему результату;
- get_eva_document(code) — полный текст документа по коду;
- list_eva_projects(limit) — список проектов EvaTeam;
- list_eva_tasks(query, project_code, limit) — задачи EvaTeam;
- list_eva_documents(query, limit) — список/поиск документов по названию;
- health_eva() — проверка бэкенда (fake_kb или eva_api) и статуса синхронизации.

Источник данных выбирается ``EVA_MODE``: ``fake`` — Markdown-файлы
``data/kb/``; ``api``/``auto`` — реальный EvaTeam API через ``EvaClient``.
Контракт MCP-инструментов одинаков для обоих бэкендов.

Запуск HTTP (Streamable HTTP):
    python -m app.mcp_server --transport streamable-http --host 127.0.0.1 --port 8765
Запуск stdio (для локальных MCP-агентов и тестов):
    python -m app.mcp_server --transport stdio
"""
from __future__ import annotations

import argparse
import logging
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import FastMCP

from app.config import Settings, get_settings
from app.eva.service import EvaKnowledgeService

logger = logging.getLogger("app.mcp_server")


def create_mcp_server(
    settings: Optional[Settings] = None,
    *,
    host: Optional[str] = None,
    port: Optional[int] = None,
) -> FastMCP:
    cfg = settings or get_settings()
    knowledge = EvaKnowledgeService(cfg)

    mcp = FastMCP(
        "maxi-eva",
        instructions=(
            "Сервер поиска и выгрузки данных EvaTeam для бота Mattermost и "
            "локального агента. Используйте search_eva для поиска документов, "
            "answer_eva_question для краткого ответа, get_eva_document для "
            "полного текста, list_eva_projects/list_eva_tasks/list_eva_documents "
            "для обзора данных EvaTeam API."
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
        results = await knowledge.search(query, limit=safe_limit)
        documents: List[Dict[str, Any]] = [r.to_dict() for r in results]
        return {
            "query": query,
            "backend": knowledge.backend,
            "count": len(documents),
            "documents": documents,
        }

    @mcp.tool(
        name="answer_eva_question",
        description=(
            "Дать краткий ответ на вопрос по базе знаний Eva на основе наиболее "
            "подходящих документов. Возвращает сниппет лучшего документа и список "
            "источников."
        ),
    )
    async def answer_eva_question(question: str, limit: int = 3) -> Dict[str, Any]:
        question = (question or "").strip()
        safe_limit = max(1, min(int(limit or 3), 20))
        results = await knowledge.search(question, limit=safe_limit)
        documents = [r.to_dict() for r in results]
        if not results:
            answer = "В базе знаний ничего не найдено."
        else:
            top = results[0]
            answer = f"{top.title} ({top.code}): {top.snippet}"
        return {
            "question": question,
            "backend": knowledge.backend,
            "answer": answer,
            "documents": documents,
        }

    @mcp.tool(
        name="get_eva_document",
        description="Получить полный текст документа EvaWiki по коду (например, DOC-000101).",
    )
    async def get_eva_document(code: str, max_chars: int = 8000) -> Dict[str, Any]:
        doc = await knowledge.get_document(code)
        if not doc:
            return {"found": False, "code": code}
        content = str(doc.get("content") or "")
        limit = max(200, min(int(max_chars or 8000), 50000))
        doc["content"] = content[:limit]
        doc["truncated"] = len(content) > limit
        return {"found": True, "backend": knowledge.backend, "document": doc}

    @mcp.tool(
        name="list_eva_projects",
        description="Список проектов EvaTeam (CmfProject.list) через EvaTeam API.",
    )
    async def list_eva_projects(limit: int = 50) -> Dict[str, Any]:
        safe_limit = max(1, min(int(limit or 50), 200))
        items = await knowledge.list_projects(limit=safe_limit)
        return {"backend": knowledge.backend, "count": len(items), "projects": items}

    @mcp.tool(
        name="list_eva_tasks",
        description=(
            "Список задач EvaTeam (CmfTask.list) с фильтром по названию и/или "
            "коду проекта (префикс кода задачи, например VPN)."
        ),
    )
    async def list_eva_tasks(
        query: str = "",
        project_code: str = "",
        limit: int = 50,
    ) -> Dict[str, Any]:
        safe_limit = max(1, min(int(limit or 50), 200))
        items = await knowledge.list_tasks(
            query=query, project_code=project_code, limit=safe_limit
        )
        return {
            "backend": knowledge.backend,
            "count": len(items),
            "tasks": items,
        }

    @mcp.tool(
        name="list_eva_documents",
        description=(
            "Список документов EvaWiki (CmfDocument.list) или поиск по названию "
            "через EvaTeam API."
        ),
    )
    async def list_eva_documents(query: str = "", limit: int = 20) -> Dict[str, Any]:
        safe_limit = max(1, min(int(limit or 20), 100))
        items = await knowledge.list_documents(query=query, limit=safe_limit)
        return {
            "backend": knowledge.backend,
            "count": len(items),
            "documents": items,
        }

    @mcp.tool(
        name="health_eva",
        description="Проверить доступность MCP-сервера поиска Eva и активный бэкенд.",
    )
    async def health_eva() -> Dict[str, Any]:
        return await knowledge.health()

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
    logging.getLogger("httpx").setLevel(logging.WARNING)

    mcp = create_mcp_server(cfg, host=args.host, port=args.port)
    if args.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
