"""Единый слой знаний: фейковая база data/kb или реальный EvaTeam API.

Выбор бэкенда определяется ``EVA_MODE`` (см. ``app.config.use_eva_api``):
- ``fake`` — Markdown-документы из ``KB_PATH``;
- ``api`` / ``auto`` — JSON-RPC EvaTeam API (``CmfDocument``, ``CmfProject``,
  ``CmfTask``, ``CmfPerson``).
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import Settings, use_eva_api
from app.eva.api_search import EvaApiSearchService
from app.eva.client import EvaApiError, EvaClient
from app.eva.search import SearchResult, SearchService
from app.eva.urls import build_document_url

logger = logging.getLogger("app.eva.service")


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class EvaKnowledgeService:
    def __init__(self, cfg: Settings) -> None:
        self.cfg = cfg
        self.fake = SearchService(
            kb_path=cfg.kb_path,
            base_url=cfg.eva_base,
            max_results=cfg.search_max_results,
            snippet_len=cfg.search_snippet_len,
        )
        self.use_api = use_eva_api(cfg)
        self.client: Optional[EvaClient] = None
        self.api_search: Optional[EvaApiSearchService] = None
        if self.use_api:
            self.client = EvaClient(
                cfg.eva_base,
                cfg.eva_token,
                timeout=float(cfg.eva_timeout),
                verify=cfg.eva_verify_ssl,
                ca_bundle=cfg.eva_ca_bundle,
                max_retries=cfg.eva_max_retries,
            )
            self.api_search = EvaApiSearchService(
                self.client,
                base_url=cfg.eva_base,
                max_results=cfg.search_max_results,
                snippet_len=cfg.search_snippet_len,
                doc_url_template=cfg.eva_doc_url_template,
            )

    @property
    def backend(self) -> str:
        return "eva_api" if self.use_api else "fake_kb"

    async def close(self) -> None:
        if self.client is not None:
            await self.client.close()

    def sync_meta(self) -> Optional[Dict[str, Any]]:
        meta_path = Path(self.cfg.eva_sync_path) / "meta.json"
        if not meta_path.exists():
            return None
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    async def search(self, query: str, limit: Optional[int] = None) -> List[SearchResult]:
        if not self.use_api:
            return await asyncio.to_thread(self.fake.search, query, limit)
        assert self.api_search is not None
        return await self.api_search.search(query, limit=limit)

    async def health(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {
            "status": "ok",
            "backend": self.backend,
            "kb_documents": len(self.fake.kb.all()),
            "kb_path": str(self.fake.kb.kb_path),
        }
        if self.use_api:
            info["eva_base"] = self.cfg.eva_base
            info["eva_token_configured"] = bool(self.cfg.eva_token)
        meta = self.sync_meta()
        if meta:
            info["sync"] = {
                "synced_at": meta.get("synced_at"),
                "entities": {
                    name: {
                        "count": (details or {}).get("count", 0),
                        "ok": (details or {}).get("ok", False),
                    }
                    for name, details in (meta.get("entities") or {}).items()
                },
            }
        return info

    # ---- Дополнительные операции для MCP-инструментов ----

    async def get_document(self, code: str) -> Optional[Dict[str, Any]]:
        code = (code or "").strip().upper()
        if not code:
            return None
        if not self.use_api:
            for doc in self.fake.kb.all():
                if doc.code.upper() == code:
                    return {
                        "code": doc.code,
                        "title": doc.title,
                        "content": doc.content,
                        "updated": doc.updated,
                        "tags": list(doc.tags),
                        "url": build_document_url(
                            self.cfg.eva_base,
                            doc.code,
                            template=self.cfg.eva_doc_url_template,
                        ),
                    }
            return None
        assert self.client is not None
        doc = await self.client.get_document(code)
        if not doc:
            return None
        content = doc.get("text_render") or doc.get("text") or ""
        return {
            "code": str(doc.get("code") or code),
            "title": str(doc.get("name") or doc.get("title") or code),
            "content": str(content),
            "updated": str(doc.get("cmf_modified_at") or ""),
            "tags": [],
            "url": build_document_url(
                self.cfg.eva_base,
                str(doc.get("code") or code),
                doc_id=str(doc.get("id") or ""),
                template=self.cfg.eva_doc_url_template,
            ),
        }

    async def list_projects(self, limit: int = 50) -> List[Dict[str, Any]]:
        if not self.use_api:
            return []
        assert self.client is not None
        return await self.client.list_projects(limit=limit)

    async def list_tasks(
        self,
        *,
        query: str = "",
        project_code: str = "",
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        if not self.use_api:
            return []
        assert self.client is not None
        filters: List[Any] = []
        if project_code:
            filters.append(["code", "LIKE", f"{_escape_like(project_code.strip())}-%"])
        q = (query or "").strip()
        if q:
            base_filters = list(filters)
            last_error: Optional[Exception] = None
            for operator in ("ILIKE", "LIKE"):
                current = base_filters + [
                    ["name", operator, f"%{_escape_like(q)}%"]
                ]
                try:
                    return await self.client.list_tasks(
                        limit=limit,
                        filter=current if len(current) > 1 else current[0],
                        fields=["id", "code", "name", "parent"],
                    )
                except EvaApiError as exc:
                    last_error = exc
                    logger.warning("CmfTask.list %s не сработал: %s", operator, exc)
            raise last_error or EvaApiError("CmfTask.list", "rpc", "ошибка фильтра")
        return await self.client.list_tasks(
            limit=limit,
            filter=(filters if len(filters) > 1 else filters[0]) if filters else None,
            fields=["id", "code", "name", "parent"],
        )

    async def list_documents(
        self, *, query: str = "", limit: int = 20
    ) -> List[Dict[str, Any]]:
        if not self.use_api:
            docs = self.fake.kb.all()[:limit]
            return [
                {
                    "code": d.code,
                    "title": d.title,
                    "updated": d.updated,
                    "tags": list(d.tags),
                }
                for d in docs
            ]
        assert self.client is not None
        q = (query or "").strip()
        if not q:
            items = await self.client.list_all(
                "CmfDocument.list",
                fields=["id", "code", "name", "cmf_modified_at"],
                page_size=max(1, min(int(limit), 100)),
                order_by=["-cmf_modified_at"],
                max_items=limit,
            )
        else:
            items = []
            for operator in ("ILIKE", "LIKE"):
                try:
                    items = await self.client.list_all(
                        "CmfDocument.list",
                        fields=["id", "code", "name", "cmf_modified_at"],
                        filter=["name", operator, f"%{_escape_like(q)}%"],
                        page_size=max(1, min(int(limit), 100)),
                        order_by=["-cmf_modified_at"],
                        max_items=limit,
                    )
                    break
                except EvaApiError as exc:
                    logger.warning("CmfDocument.list %s не сработал: %s", operator, exc)
        return [
            {
                "code": str(item.get("code") or ""),
                "title": str(item.get("name") or ""),
                "updated": str(item.get("cmf_modified_at") or ""),
                "url": build_document_url(
                    self.cfg.eva_base,
                    str(item.get("code") or ""),
                    doc_id=str(item.get("id") or ""),
                    template=self.cfg.eva_doc_url_template,
                ),
            }
            for item in items
        ]
