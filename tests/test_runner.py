from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from app.config import load_settings
from app.runner import BotRunner, extract_query

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_extract_query_direct_message_any_text():
    assert extract_query("регламент отпусков", "ainton", is_direct=True) == "регламент отпусков"
    assert extract_query("", "ainton", is_direct=True) == ""


def test_extract_query_channel_triggers():
    assert extract_query("просто сообщение", "ainton", is_direct=False) is None
    assert extract_query("@ainton регламент отпусков", "ainton", is_direct=False) == "регламент отпусков"
    assert extract_query("@ainton, регламент отпусков", "ainton", is_direct=False) == "регламент отпусков"
    assert extract_query("Привет @ainton: вопрос про VPN", "ainton", is_direct=False) == "Привет вопрос про VPN"
    assert extract_query("!eva vpn", "ainton", is_direct=False) == "vpn"
    assert extract_query("eva больничный", "ainton", is_direct=False) == "больничный"
    assert extract_query("/eva ", "ainton", is_direct=False) == ""


@pytest.mark.asyncio
async def test_runner_search_uses_knowledge_service():
    cfg = dataclasses.replace(
        load_settings(),
        eva_mode="fake",
        mcp_enabled=False,
        kb_path=PROJECT_ROOT / "data" / "kb",
    )
    runner = BotRunner(cfg)
    called = []

    async def fake_search(query, limit=None):
        called.append((query, limit))
        return []

    runner.knowledge.search = fake_search  # type: ignore[method-assign]
    try:
        await runner._search("проверка")
    finally:
        await runner.knowledge.close()
    assert called == [("проверка", cfg.search_max_results)]
