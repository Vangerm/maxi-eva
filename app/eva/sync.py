"""Бот выгрузки данных из EvaTeam API в локальное хранилище.

Запуск разово:
    python -m app.eva.sync --once

Запуск по расписанию (цикл с интервалом):
    python -m app.eva.sync --interval 300

Что выгружается (настраивается ``EVA_SYNC_ENTITIES``):
- projects  -> CmfProject.list  -> data/eva/projects.json
- tasks     -> CmfTask.list     -> data/eva/tasks.json
- documents -> CmfDocument.list -> data/eva/documents.json (с текстом)
- users     -> CmfPerson.list   -> data/eva/users.json
- meta.json — время синхронизации, количество записей, ошибки по сущностям.

Запись атомарная (tmp + rename), токен в лог не попадает.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from app.config import PROJECT_ROOT, Settings, get_settings, use_eva_api
from app.eva.client import EvaApiError, EvaClient

logger = logging.getLogger("app.eva.sync")

ENTITY_CONFIG: Dict[str, Dict[str, Any]] = {
    "projects": {
        "method": "CmfProject.list",
        "fields": ["id", "code", "name"],
        "fallback_fields": ["id", "code", "name"],
        "page_size": 200,
    },
    "tasks": {
        "method": "CmfTask.list",
        "fields": [
            "id",
            "code",
            "name",
            "parent",
            "status",
            "responsible",
            "cmf_created_at",
            "cmf_modified_at",
        ],
        "fallback_fields": ["id", "code", "name"],
        "page_size": 200,
    },
    "documents": {
        "method": "CmfDocument.list",
        "fields": ["id", "code", "name", "cmf_modified_at", "text", "text_render"],
        "fallback_fields": ["id", "code", "name", "cmf_modified_at"],
        "page_size": 100,
    },
    "users": {
        "method": "CmfPerson.list",
        "fields": ["id", "name", "login", "email"],
        "fallback_fields": ["id", "name"],
        "page_size": 200,
    },
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(path)


class EvaSyncService:
    def __init__(
        self,
        cfg: Settings,
        *,
        client: Optional[EvaClient] = None,
        out_dir: Optional[Path] = None,
    ) -> None:
        self.cfg = cfg
        self.out_dir = Path(out_dir) if out_dir else Path(cfg.eva_sync_path)
        self._owns_client = client is None
        self.client = client or EvaClient(
            cfg.eva_base,
            cfg.eva_token,
            timeout=float(cfg.eva_timeout),
            verify=cfg.eva_verify_ssl,
            ca_bundle=cfg.eva_ca_bundle,
            max_retries=cfg.eva_max_retries,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.close()

    async def _fetch_entity(self, name: str) -> List[Dict[str, Any]]:
        spec = ENTITY_CONFIG[name]
        try:
            return await self.client.list_all(
                spec["method"],
                fields=spec["fields"],
                page_size=spec["page_size"],
                order_by=["code"],
            )
        except EvaApiError as exc:
            logger.warning(
                "%s: поля %s не приняты (%s), пробуем минимальный набор",
                name,
                spec["fields"],
                exc,
            )
            return await self.client.list_all(
                spec["method"],
                fields=spec["fallback_fields"],
                page_size=spec["page_size"],
                order_by=["code"],
            )

    async def sync_once(self, entities: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        selected = [
            e.strip().lower()
            for e in (entities or self.cfg.eva_sync_entities.split(","))
            if e.strip()
        ]
        unknown = [e for e in selected if e not in ENTITY_CONFIG]
        if unknown:
            raise ValueError(f"Неизвестные сущности: {', '.join(unknown)}")
        if not selected:
            selected = list(ENTITY_CONFIG.keys())

        started = time.monotonic()
        synced_at = _utc_now()
        summary: Dict[str, Any] = {}

        for name in selected:
            try:
                items = await self._fetch_entity(name)
                payload = {
                    "entity": name,
                    "synced_at": synced_at,
                    "count": len(items),
                    "items": items,
                }
                _atomic_write_json(self.out_dir / f"{name}.json", payload)
                summary[name] = {"ok": True, "count": len(items)}
                logger.info("Синхронизировано %s: %d записей", name, len(items))
            except Exception as exc:
                summary[name] = {
                    "ok": False,
                    "count": 0,
                    "error": str(exc)[:500],
                }
                logger.error("Ошибка синхронизации %s: %s", name, exc)

        meta = {
            "synced_at": synced_at,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "eva_base": self.cfg.eva_base,
            "out_dir": str(self.out_dir),
            "entities": summary,
        }
        _atomic_write_json(self.out_dir / "meta.json", meta)
        return meta

    async def run_forever(
        self,
        interval: int,
        entities: Optional[Iterable[str]] = None,
    ) -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:
                pass

        while not stop.is_set():
            try:
                meta = await self.sync_once(entities)
                ok = sum(1 for v in meta["entities"].values() if v.get("ok"))
                logger.info(
                    "Цикл синхронизации завершён: успешно %s/%s за %s мс",
                    ok,
                    len(meta["entities"]),
                    meta["duration_ms"],
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Ошибка цикла синхронизации Eva")
            try:
                await asyncio.wait_for(stop.wait(), timeout=max(1, interval))
                return
            except asyncio.TimeoutError:
                continue


async def _amain(args: argparse.Namespace) -> int:
    cfg = get_settings()
    if not use_eva_api(cfg):
        print(
            "EvaTeam API не включён: установите EVA_MODE=api (или auto) и "
            "заполните EVA_BASE/EVA_TOKEN в !env/maxi-eva.env"
        )
        return 2
    if not cfg.eva_token:
        print("Не задан EVA_TOKEN (нужен токен сервисного пользователя EvaTeam)")
        return 2

    out_dir = Path(args.out) if args.out else cfg.eva_sync_path
    if not out_dir.is_absolute():
        out_dir = PROJECT_ROOT / out_dir

    service = EvaSyncService(cfg, out_dir=out_dir)
    entities = args.entities.split(",") if args.entities else None
    try:
        if args.interval:
            logger.info(
                "Запуск цикла Eva Sync: интервал=%s с, out=%s", args.interval, out_dir
            )
            await service.run_forever(args.interval, entities)
        else:
            meta = await service.sync_once(entities)
            print(json.dumps(meta, ensure_ascii=False, indent=2))
            return 0 if all(v.get("ok") for v in meta["entities"].values()) else 1
        return 0
    finally:
        await service.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Maxi-Eva: выгрузка данных EvaTeam API")
    parser.add_argument(
        "--once",
        action="store_true",
        help="выполнить один проход и выйти (по умолчанию, если не задан --interval)",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=0,
        help="интервал повтора в секундах (0 — один проход)",
    )
    parser.add_argument(
        "--entities",
        default="",
        help="список сущностей через запятую: projects,tasks,documents,users",
    )
    parser.add_argument("--out", default="", help="каталог для JSON-файлов")
    args = parser.parse_args()

    cfg = get_settings()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    try:
        raise SystemExit(asyncio.run(_amain(args)))
    except KeyboardInterrupt:
        raise SystemExit(130)


if __name__ == "__main__":
    main()
