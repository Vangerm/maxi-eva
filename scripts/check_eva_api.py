#!/usr/bin/env python3
"""Smoke-проверка EvaTeam API: токен и выборки по сущностям.

Примеры:
    python scripts/check_eva_api.py
    python scripts/check_eva_api.py --limit 5

Примечание: метод User.getCurrentUser есть не на всех инстансах EvaTeam
(может вернуть -32601 Method not found). Это не ошибка подключения —
проверка продолжается на рабочих методах CmfProject/CmfDocument/CmfTask/CmfPerson.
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
from app.eva.client import EvaApiError, EvaClient  # noqa: E402


def _is_method_not_found(exc: EvaApiError) -> bool:
    message = str(exc.message or "").lower()
    return str(exc.code) == "-32601" or "method not found" in message


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()

    cfg = get_settings()
    if not cfg.eva_base or "example" in cfg.eva_base:
        print("Не задан реальный EVA_BASE в !env/maxi-eva.env")
        return 2
    if not cfg.eva_token:
        print("Не задан EVA_TOKEN в !env/maxi-eva.env")
        return 2

    async with EvaClient(
        cfg.eva_base,
        cfg.eva_token,
        timeout=float(cfg.eva_timeout),
        verify=cfg.eva_verify_ssl,
        ca_bundle=cfg.eva_ca_bundle,
        max_retries=cfg.eva_max_retries,
    ) as client:
        try:
            me = await client.get_current_user()
            print(
                "me:",
                me.get("id"),
                me.get("name") or me.get("login"),
                "email=",
                me.get("email"),
            )
        except EvaApiError as exc:
            if _is_method_not_found(exc):
                print(
                    "me: метод User.getCurrentUser не поддерживается на этом "
                    "инстансе (-32601) — проверяю рабочие методы сущностей"
                )
            else:
                print("me: предупреждение:", exc)

        checks = [
            (
                "projects",
                "CmfProject.list",
                ["id", "code", "name"],
            ),
            (
                "documents",
                "CmfDocument.list",
                ["id", "code", "name", "cmf_modified_at"],
            ),
            (
                "tasks",
                "CmfTask.list",
                ["id", "code", "name"],
            ),
            (
                "users",
                "CmfPerson.list",
                ["id", "name", "login"],
            ),
        ]
        failed = 0
        for name, method, fields in checks:
            try:
                items = await client.list_all(
                    method,
                    fields=fields,
                    page_size=args.limit,
                    max_items=args.limit,
                )
                sample = [
                    (item.get("code") or item.get("id"), item.get("name"))
                    for item in items[:3]
                ]
                print(f"{name}: ok, count={len(items)}, sample={sample}")
            except EvaApiError as exc:
                failed += 1
                print(f"{name}: error: {exc}")
        return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
