from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from app.mcp_client import _extract_payload

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_extract_payload_from_structured_result():
    class Result:
        structuredContent = {"result": {"status": "ok", "kb_documents": 10}}
        content = []

    assert _extract_payload(Result()) == {"status": "ok", "kb_documents": 10}


@pytest.mark.asyncio
async def test_mcp_stdio_server_search_tool():
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp_server", "--transport", "stdio"],
        cwd=str(PROJECT_ROOT),
        env={**os.environ, "EVA_MODE": "fake"},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            assert {"search_eva", "answer_eva_question", "health_eva", "get_eva_document", "list_eva_projects", "list_eva_tasks", "list_eva_documents"} <= names

            result = await session.call_tool(
                "search_eva", {"query": "регламент отпусков", "limit": 2}
            )
            assert not result.isError
            payload = _extract_payload(result)
            docs = payload["documents"]
            assert docs and docs[0]["code"] == "DOC-000101"
            assert docs[0]["source"] == "Fake KB"

            health = await session.call_tool("health_eva", {})
            assert _extract_payload(health)["status"] == "ok"
