#!/usr/bin/env python3
"""Проверка доступности Mattermost API и отправка тестового сообщения.

Примеры:
    python scripts/check_mattermost.py
    python scripts/check_mattermost.py --post "Привет от бота"
    python scripts/check_mattermost.py --channel-id <id> --post "Проверка"
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import get_settings  # noqa: E402
from app.mattermost.client import MattermostClient, MattermostError  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--post", help="Текст тестового сообщения")
    parser.add_argument("--channel-id", help="ID канала для отправки")
    parser.add_argument("--root-id", help="ID поста для ответа в ветке")
    args = parser.parse_args()

    cfg = get_settings()
    if not cfg.mattermost_url:
        print("Не задан MATTERMOST_URL")
        return 2
    if not cfg.mattermost_bot_token:
        print("Не задан MATTERMOST_BOT_TOKEN")
        return 2

    async with MattermostClient(
        cfg.mattermost_url,
        cfg.mattermost_bot_token,
        verify=cfg.mattermost_verify_ssl,
        timeout=cfg.http_timeout,
    ) as client:
        me = await client.get_me()
        print(
            "me:",
            me.get("id"),
            me.get("username"),
            "is_bot=",
            me.get("is_bot"),
            "roles=",
            me.get("roles"),
        )

        teams = await client.get_my_teams()
        print("teams:", [(t.get("id"), t.get("name")) for t in teams])

        channels = await client.get_my_channels()
        print(
            "channels:",
            [(c.get("id"), c.get("type"), c.get("name")) for c in channels],
        )

        if args.post:
            channel_id = args.channel_id or cfg.mattermost_channel_id
            if not channel_id:
                print("Не задан --channel-id или MATTERMOST_CHANNEL_ID")
                return 2
            try:
                post = await client.post_message(
                    channel_id,
                    args.post,
                    root_id=args.root_id,
                )
                print("posted:", post.get("id"), "channel:", post.get("channel_id"))
            except MattermostError as exc:
                print("post error:", exc)
                return 1
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except MattermostError as exc:
        print("Mattermost error:", exc)
        raise SystemExit(1)
