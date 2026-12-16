"""Разбор входящих payload от Mattermost (slash-команда, webhook)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional


@dataclass
class SlashCommandPayload:
    command: str = ""
    text: str = ""
    channel_id: str = ""
    channel_name: str = ""
    team_id: str = ""
    team_domain: str = ""
    user_id: str = ""
    user_name: str = ""
    response_url: str = ""
    trigger_id: str = ""
    post_id: str = ""
    token: str = ""

    @property
    def query(self) -> str:
        return " ".join(self.text.split())


def parse_payload(data: Mapping[str, Any]) -> SlashCommandPayload:
    """Приводит form/JSON payload Mattermost к единому виду."""
    def s(key: str) -> str:
        value = data.get(key, "")
        return "" if value is None else str(value).strip()

    return SlashCommandPayload(
        command=s("command"),
        text=s("text"),
        channel_id=s("channel_id"),
        channel_name=s("channel_name"),
        team_id=s("team_id"),
        team_domain=s("team_domain"),
        user_id=s("user_id"),
        user_name=s("user_name"),
        response_url=s("response_url"),
        trigger_id=s("trigger_id"),
        post_id=s("post_id"),
        token=s("token"),
    )


def help_text(command: str = "/eva") -> str:
    cmd = command or "/eva"
    return (
        f"Используйте: `{cmd} <запрос>`. Например: `{cmd} регламент отпусков` "
        f"или `{cmd} DOC-000101`."
    )
