#!/usr/bin/env python3
"""Предстартовая проверка бота Maxi-Eva: конфиг, бэкенд и тестовый поиск.

Запускать перед `python -m app.runner`:

    python scripts/check_bot.py
    python scripts/check_bot.py --query "регламент отпусков"
    python scripts/check_bot.py --json

Скрипт показывает:
- какой файл !env загружен и какие переменные переопределены из shell;
- EVA_MODE / EVA_BASE / наличие EVA_TOKEN (без вывода секрета);
- реальный путь поиска (MCP или direct) и эффективный бэкенд (eva_api/fake_kb);
- результаты пробного поиска с источником (EvaWiki/Fake KB) и ссылкой.

Код возврата 1, если бот будет отвечать из фейковой базы data/kb или
если бэкенд Eva API недоступен.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import dotenv_values  # noqa: E402

from app.config import ENV_FILE, get_settings, use_eva_api  # noqa: E402
from app.eva.service import EvaKnowledgeService  # noqa: E402
from app.mcp_client import MCPKnowledgeClient  # noqa: E402

SENSITIVE_SUFFIXES = ("TOKEN", "SECRET", "PASSWORD", "KEY")


def _is_sensitive(name: str) -> bool:
    upper = name.upper()
    return any(upper.endswith(s) for s in SENSITIVE_SUFFIXES)


def _shell_overrides() -> List[str]:
    """Ключи EVA_/MCP_/MATTERMOST_, заданные в shell и отличающиеся от файла."""
    if not ENV_FILE.exists():
        return []
    file_values = dotenv_values(ENV_FILE)
    result: List[str] = []
    for key, file_val in file_values.items():
        if not key:
            continue
        if not key.startswith(("EVA_", "MCP_", "MATTERMOST_")):
            continue
        if key in os.environ and (os.environ.get(key) or "") != (file_val or ""):
            result.append(key)
    return sorted(result)


def _mask(name: str, value: str) -> str:
    if not value:
        return "<не задан>"
    if _is_sensitive(name):
        return f"<задан, len={len(value)}>"
    return value


async def run_check(query: str, limit: int) -> Dict[str, Any]:
    cfg = get_settings()
    overrides = _shell_overrides()
    knowledge = EvaKnowledgeService(cfg)
    mcp_client = MCPKnowledgeClient(cfg) if cfg.mcp_enabled else None

    info: Dict[str, Any] = {
        "env_file": str(ENV_FILE),
        "env_file_exists": ENV_FILE.exists(),
        "shell_overrides": overrides,
        "config": {
            "EVA_MODE": cfg.eva_mode,
            "EVA_BASE": cfg.eva_base,
            "EVA_TOKEN": _mask("EVA_TOKEN", cfg.eva_token),
            "EVA_VERIFY_SSL": cfg.eva_verify_ssl,
            "EVA_CA_BUNDLE": cfg.eva_ca_bundle or "<не задан>",
            "EVA_DOC_URL_TEMPLATE": cfg.eva_doc_url_template,
            "MCP_ENABLED": cfg.mcp_enabled,
            "MCP_URL": cfg.mcp_url,
        },
        "use_eva_api": use_eva_api(cfg),
        "local_backend": knowledge.backend,
        "mcp_backend": None,
        "effective_backend": knowledge.backend,
        "results": [],
        "errors": [],
    }

    if mcp_client is not None:
        try:
            health = await asyncio.wait_for(
                mcp_client.health(), timeout=float(cfg.mcp_timeout)
            )
            info["mcp_backend"] = str(health.get("backend") or "")
            if info["mcp_backend"]:
                info["effective_backend"] = info["mcp_backend"]
        except Exception as exc:
            info["errors"].append(f"MCP-сервер {cfg.mcp_url} недоступен: {exc}")

    if not info["errors"]:
        try:
            if mcp_client is not None:
                results = await asyncio.wait_for(
                    mcp_client.search(query, limit=limit),
                    timeout=float(cfg.eva_timeout),
                )
            else:
                results = await asyncio.wait_for(
                    knowledge.search(query, limit=limit),
                    timeout=float(cfg.eva_timeout),
                )
            info["results"] = [
                {
                    "code": r.code,
                    "title": r.title,
                    "source": r.source,
                    "url": r.url,
                    "snippet": (r.snippet or "")[:160],
                }
                for r in results
            ]
        except Exception as exc:
            info["errors"].append(f"Ошибка поиска: {exc}")

    await knowledge.close()

    # Проверяем, что бот реально не на фейковой базе.
    if info["effective_backend"] != "eva_api":
        info["errors"].append(
            "Эффективный бэкенд не eva_api — бот будет отвечать из фейковой "
            "базы data/kb. Проверьте EVA_MODE=api, EVA_BASE, EVA_TOKEN, "
            "MCP_ENABLED (для direct — false) и отсутствие shell-переменных."
        )
    if any((r.get("source") or "") == "Fake KB" for r in info["results"]):
        info["errors"].append("Поиск вернул документы с источником Fake KB")
    if info["effective_backend"] == "eva_api" and info["results"]:
        bad_source = [r for r in info["results"] if (r.get("source") or "") != "EvaWiki"]
        if bad_source:
            info["errors"].append(
                "Результаты Eva API без источника EvaWiki — проверьте, что "
                "перезапущен MCP-сервер/бот на актуальном коде (git pull)"
            )
    if any("/project/Document/" in (r.get("url") or "") for r in info["results"]):
        info["errors"].append(
            "Ссылки содержат старый маршрут /project/Document/ — проверьте "
            "EVA_DOC_URL_TEMPLATE и версию кода (git pull)"
        )
    return info


def _print_human(info: Dict[str, Any]) -> None:
    print(f"Файл настроек: {info['env_file']} (exists={info['env_file_exists']})")
    if info["shell_overrides"]:
        print(
            "ВНИМАНИЕ: переменные переопределены из shell (имеют приоритет "
            "над файлом): " + ", ".join(info["shell_overrides"])
        )
    cfg = info["config"]
    print("Конфигурация:")
    for key, value in cfg.items():
        print(f"  {key} = {value}")
    print(f"use_eva_api = {info['use_eva_api']}")
    print(f"local_backend = {info['local_backend']}")
    if info["mcp_backend"] is not None:
        print(f"mcp_backend = {info['mcp_backend']}")
    print(f"effective_backend = {info['effective_backend']}")
    print(f"Тестовый запрос: результатов={len(info['results'])}")
    for r in info["results"]:
        print(
            f"  [{r['source'] or '?'}] {r['code']} — {r['title']}\n"
            f"    {r['url']}\n"
            f"    {r['snippet']}"
        )
    if info["errors"]:
        print("ОШИБКИ/ПРЕДУПРЕЖДЕНИЯ:")
        for err in info["errors"]:
            print(f"  - {err}")
    else:
        print("OK: бот использует EvaTeam API (eva_api).")


async def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка бота Maxi-Eva перед запуском")
    parser.add_argument(
        "--query",
        default="регламент",
        help="пробный поисковый запрос (по умолчанию: регламент)",
    )
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--json", action="store_true", help="вывести JSON")
    args = parser.parse_args()

    info = await run_check(args.query, args.limit)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        _print_human(info)
    return 1 if info["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
