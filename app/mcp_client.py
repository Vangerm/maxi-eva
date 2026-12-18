"""Асинхронный MCP-клиент бота для вызова инструментов MCP-сервера Maxi-Eva."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from app.config import Settings
from app.eva.search import SearchResult

logger = logging.getLogger("app.mcp_client")
logging.getLogger("mcp.client.streamable_http").setLevel(logging.WARNING)
logging.getLogger("mcp").setLevel(logging.WARNING)


class MCPKnowledgeError(RuntimeError):
    pass


def _extract_payload(call_result: Any) -> Dict[str, Any]:
    """Достаёт JSON-payload из результата MCP call_tool."""
    structured = getattr(call_result, "structuredContent", None)
    if isinstance(structured, dict):
        # FastMCP может оборачивать результат в {"result": {...}}
        if "documents" in structured or "status" in structured or "answer" in structured:
            return structured
        nested = structured.get("result")
        if isinstance(nested, dict):
            return nested

    content = getattr(call_result, "content", None) or []
    for item in content:
        text = getattr(item, "text", None)
        if not text:
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            if "documents" in parsed or "status" in parsed or "answer" in parsed:
                return parsed
            nested = parsed.get("result")
            if isinstance(nested, dict):
                return nested
    raise MCPKnowledgeError("MCP-сервер вернул неожиданный формат ответа")


class MCPKnowledgeClient:
    """Клиент инструмента `search_eva` на MCP-сервере.

    Каждый вызов открывает независимую Streamable HTTP MCP-сессию, поэтому
    одновременные запросы из разных чатов не делят между собой одно
    состояние и обрабатываются параллельно.
    """

    def __init__(self, settings: Settings) -> None:
        self.url = settings.mcp_url
        self.timeout = settings.mcp_timeout
        self.max_results = settings.search_max_results

    async def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            async with streamablehttp_client(
                self.url,
                timeout=self.timeout,
                sse_read_timeout=self.timeout,
            ) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await asyncio.wait_for(session.initialize(), timeout=self.timeout)
                    result = await asyncio.wait_for(
                        session.call_tool(name, arguments),
                        timeout=self.timeout,
                    )
                    if getattr(result, "isError", False):
                        raise MCPKnowledgeError(
                            f"MCP tool {name} returned error: {getattr(result, 'content', '')}"
                        )
                    return _extract_payload(result)
        except MCPKnowledgeError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise MCPKnowledgeError(f"Ошибка обращения к MCP-серверу {self.url}: {exc}") from exc

    async def search(self, query: str, limit: Optional[int] = None) -> List[SearchResult]:
        payload = await self.call_tool(
            "search_eva",
            {"query": query, "limit": limit or self.max_results},
        )
        documents = payload.get("documents") or []
        results: List[SearchResult] = []
        for doc in documents:
            if not isinstance(doc, dict):
                continue
            results.append(
                SearchResult(
                    code=str(doc.get("code") or ""),
                    title=str(doc.get("title") or ""),
                    snippet=str(doc.get("snippet") or ""),
                    updated=str(doc.get("updated") or ""),
                    tags=list(doc.get("tags") or []),
                    score=int(doc.get("score") or 0),
                    url=str(doc.get("url") or ""),
                    source=str(doc.get("source") or ""),
                )
            )
        return results

    async def health(self) -> Dict[str, Any]:
        return await self.call_tool("health_eva", {})

    async def ask(self, question: str, limit: int = 3) -> Dict[str, Any]:
        return await self.call_tool(
            "answer_eva_question",
            {"question": question, "limit": limit},
        )
