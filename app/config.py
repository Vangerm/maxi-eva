"""Конфигурация сервиса из переменных окружения / !env/maxi-eva.env."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / "!env" / "maxi-eva.env"

# Загружаем файл секретов, если он есть. Переменные окружения имеют приоритет.
if ENV_FILE.exists():
    load_dotenv(ENV_FILE, override=False)


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    value = os.getenv(name)
    if not value:
        return default
    return int(value)


@dataclass(frozen=True)
class Settings:
    app_env: str
    log_level: str

    # Mattermost
    mattermost_url: str
    mattermost_verify_ssl: bool
    mattermost_command_token: str
    mattermost_bot_token: str
    mattermost_team_id: str
    mattermost_channel_id: str
    mattermost_bot_username: str
    mattermost_transport: str
    mattermost_poll_interval: float
    mm_response_type: str

    # EvaTeam API: mode = auto | api | fake
    eva_mode: str
    eva_base: str
    eva_token: str
    eva_verify_ssl: bool
    eva_ca_bundle: str
    eva_timeout: int
    eva_max_retries: int
    eva_doc_url_template: str

    # Бот выгрузки данных Eva -> локальное хранилище (JSON)
    eva_sync_path: Path
    eva_sync_interval: int
    eva_sync_entities: str

    # MCP-сервер между ботом Mattermost и поиском по Eva/локальной моделью
    mcp_enabled: bool
    mcp_url: str
    mcp_timeout: float
    mcp_host: str
    mcp_port: int

    # Поиск, кэш, конкурентность
    kb_path: Path
    search_max_results: int
    search_snippet_len: int
    search_cache_ttl: int
    eva_max_concurrency: int
    http_timeout: float


def load_settings() -> Settings:
    kb_raw = os.getenv("KB_PATH", "data/kb")
    kb_path = Path(kb_raw)
    if not kb_path.is_absolute():
        kb_path = PROJECT_ROOT / kb_path

    sync_raw = os.getenv("EVA_SYNC_PATH", "data/eva")
    sync_path = Path(sync_raw)
    if not sync_path.is_absolute():
        sync_path = PROJECT_ROOT / sync_path

    return Settings(
        app_env=os.getenv("APP_ENV", "dev").strip().lower(),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        mattermost_url=os.getenv("MATTERMOST_URL", "").rstrip("/"),
        mattermost_verify_ssl=_bool("MATTERMOST_VERIFY_SSL", True),
        mattermost_command_token=os.getenv("MATTERMOST_COMMAND_TOKEN", "").strip(),
        mattermost_bot_token=os.getenv("MATTERMOST_BOT_TOKEN", "").strip(),
        mattermost_team_id=os.getenv("MATTERMOST_TEAM_ID", "").strip(),
        mattermost_channel_id=os.getenv("MATTERMOST_CHANNEL_ID", "").strip(),
        mattermost_bot_username=os.getenv("MATTERMOST_BOT_USERNAME", "eva").strip(),
        mattermost_transport=os.getenv("MATTERMOST_TRANSPORT", "polling").strip().lower(),
        mattermost_poll_interval=float(os.getenv("MATTERMOST_POLL_INTERVAL", "1.5")),
        mm_response_type=os.getenv("MM_RESPONSE_TYPE", "ephemeral").strip(),
        eva_mode=os.getenv("EVA_MODE", "auto").strip().lower(),
        eva_base=os.getenv("EVA_BASE", "https://eva.example").rstrip("/"),
        eva_token=os.getenv("EVA_TOKEN", "").strip(),
        eva_verify_ssl=_bool("EVA_VERIFY_SSL", True),
        eva_ca_bundle=os.getenv("EVA_CA_BUNDLE", "").strip(),
        eva_timeout=_int("EVA_TIMEOUT", 15),
        eva_max_retries=_int("EVA_MAX_RETRIES", 2),
        eva_doc_url_template=os.getenv(
            "EVA_DOC_URL_TEMPLATE", "{base}/docs/{id}/{code}"
        ).strip(),
        eva_sync_path=sync_path,
        eva_sync_interval=_int("EVA_SYNC_INTERVAL", 300),
        eva_sync_entities=os.getenv(
            "EVA_SYNC_ENTITIES", "projects,tasks,documents,users"
        ).strip(),
        mcp_enabled=_bool("MCP_ENABLED", False),
        mcp_url=os.getenv("MCP_URL", "http://127.0.0.1:8765/mcp").strip(),
        mcp_timeout=float(os.getenv("MCP_TIMEOUT", "15")),
        mcp_host=os.getenv("MCP_HOST", "127.0.0.1").strip(),
        mcp_port=_int("MCP_PORT", 8765),
        kb_path=kb_path,
        search_max_results=_int("SEARCH_MAX_RESULTS", 5),
        search_snippet_len=_int("SEARCH_SNIPPET_LEN", 300),
        search_cache_ttl=_int("SEARCH_CACHE_TTL", 300),
        eva_max_concurrency=_int("EVA_MAX_CONCURRENCY", 8),
        http_timeout=float(os.getenv("HTTP_TIMEOUT", "5")),
    )


_settings: Optional[Settings] = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


def reset_settings_cache() -> None:
    """Для тестов: сбросить закэшированный объект настроек."""
    global _settings
    _settings = None


def use_eva_api(cfg: Settings) -> bool:
    """Использовать ли реальный EvaTeam API вместо фейковой базы data/kb.

    ``EVA_MODE=api`` — всегда API (ошибка, если нет токена);
    ``EVA_MODE=fake`` — всегда локальная база;
    ``EVA_MODE=auto`` — API, если задан непустой токен и адрес не пример.
    """
    mode = (cfg.eva_mode or "auto").strip().lower()
    if mode == "api":
        return True
    if mode == "fake":
        return False
    token = (cfg.eva_token or "").strip()
    base = (cfg.eva_base or "").strip().lower()
    return bool(token) and bool(base) and "example" not in base
