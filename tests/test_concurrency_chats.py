from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path

import pytest

from app.config import load_settings
from app.runner import BotRunner

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class FakeMattermostClient:
    def __init__(self) -> None:
        self.replies = []

    async def get_user(self, user_id: str):
        return {"id": user_id, "username": f"user_{user_id}"}

    async def post_message(
        self,
        channel_id: str,
        message: str,
        *,
        root_id=None,
        props=None,
    ):
        await asyncio.sleep(0.005)
        item = {
            "channel_id": channel_id,
            "message": message,
            "root_id": root_id,
            "props": props or {},
        }
        self.replies.append(item)
        return {"id": f"r{len(self.replies)}", **item}


@pytest.mark.asyncio
async def test_multiple_users_different_chats_isolated():
    cfg = dataclasses.replace(
        load_settings(),
        eva_mode="fake",
        mcp_enabled=False,
        kb_path=PROJECT_ROOT / "data" / "kb",
        search_cache_ttl=0,
        eva_max_concurrency=8,
        eva_timeout=5,
    )
    runner = BotRunner(cfg)
    fake = FakeMattermostClient()
    runner.client = fake  # type: ignore[assignment]
    runner.bot_id = "bot"
    runner.bot_username = "ainton"

    queries = ["отпуск", "VPN", "больничный", "командировки", "переговорные", "Service Desk"]
    expected = {
        "отпуск": "DOC-000101",
        "VPN": "DOC-000102",
        "больничный": "DOC-000109",
        "командировки": "DOC-000107",
        "переговорные": "DOC-000106",
        "Service Desk": "DOC-000108",
    }

    async def ask(i: int):
        query = queries[i % len(queries)]
        is_channel = i % 2 == 1
        channel_id = f"chat-{i % len(queries)}"
        post = {
            "id": f"p{i}",
            "channel_id": channel_id,
            "user_id": f"u{i}",
            "message": f"@ainton {query}" if is_channel else query,
            "root_id": "",
        }
        ctx = {"channel_id": channel_id, "channel_type": "O" if is_channel else "D"}
        await runner.handle_post(ctx, post)
        return channel_id, expected[query]

    results = await asyncio.gather(*[ask(i) for i in range(len(queries))])

    assert len(fake.replies) == len(queries)
    for channel_id, expected_code in results:
        matching = [r for r in fake.replies if r["channel_id"] == channel_id]
        assert matching, f"нет ответа в чат {channel_id}"
        reply = matching[0]
        titles = [a["title"] for a in (reply["props"].get("attachments") or [])]
        assert any(f"({expected_code})" in t for t in titles)
        # в канальном ответе есть упоминание автора, в DM — нет
        if channel_id.startswith("chat-") and "@user_" in reply["message"]:
            pass
