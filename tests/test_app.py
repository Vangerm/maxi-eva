from __future__ import annotations

import dataclasses
from pathlib import Path

import httpx
import pytest

from app.config import load_settings
from app.main import create_app

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def make_app():
    cfg = dataclasses.replace(
        load_settings(),
        kb_path=PROJECT_ROOT / "data" / "kb",
        mattermost_command_token="test-command-token",
        app_env="test",
        eva_mode="fake",
        mcp_enabled=False,
        eva_timeout=5,
        search_max_results=3,
    )
    return create_app(cfg)


@pytest.mark.asyncio
async def test_healthz():
    app = make_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["kb_documents"] >= 5


@pytest.mark.asyncio
async def test_slash_command_search():
    app = make_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/integrations/mattermost/eva-search",
            data={
                "command": "/eva",
                "text": "отпуск",
                "token": "test-command-token",
                "channel_id": "ch1",
                "user_name": "ivanov",
            },
        )
    assert r.status_code == 200
    body = r.json()
    assert body["attachments"]
    assert body["attachments"][0]["title_link"].endswith("DOC-000101")


@pytest.mark.asyncio
async def test_slash_command_rejects_bad_token():
    app = make_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/integrations/mattermost/eva-search",
            data={"text": "отпуск", "token": "wrong"},
        )
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_slash_command_empty_query_help():
    app = make_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/integrations/mattermost/eva-search",
            json={"command": "/eva", "text": "", "token": "test-command-token"},
        )
    assert r.status_code == 200
    assert "/eva" in r.json()["text"]
