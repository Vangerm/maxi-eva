"""Поиск по EvaWiki (CmfDocument) через реальный EvaTeam API.

Использует те же правила ранжирования, что и фейковый SearchService:
код документа > точное название > название > текст. Тяжёлые поля
(``text``/``text_render``) запрашиваются отдельно через ``CmfDocument.get``
только для отобранных кандидатов.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
from typing import Any, Dict, List, Optional

from app.eva.client import EvaApiError, EvaClient, _as_list
from app.eva.search import CODE_RE, SearchResult, _make_snippet, _normalize
from app.eva.urls import DEFAULT_DOC_URL_TEMPLATE, build_document_url

logger = logging.getLogger("app.eva.api_search")

TAG_RE = re.compile(r"<[^>]+>")
DOC_FIELDS = ["id", "code", "name", "cmf_modified_at"]
DETAIL_FIELDS = [
    "id",
    "code",
    "name",
    "cmf_modified_at",
    "text",
    "text_render",
]


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _clean_text(raw: Any) -> str:
    text = str(raw or "")
    text = html.unescape(text)
    text = TAG_RE.sub(" ", text)
    return " ".join(text.split())


def _date_str(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    m = re.match(r"(\d{4}-\d{2}-\d{2})", text)
    return m.group(1) if m else text[:40]


class EvaApiSearchService:
    def __init__(
        self,
        client: EvaClient,
        *,
        base_url: str = "",
        max_results: int = 5,
        snippet_len: int = 300,
        doc_url_template: str = DEFAULT_DOC_URL_TEMPLATE,
    ) -> None:
        self.client = client
        self.base_url = (base_url or client.base_url).rstrip("/")
        self.max_results = max_results
        self.snippet_len = snippet_len
        self.doc_url_template = doc_url_template or DEFAULT_DOC_URL_TEMPLATE

    async def _list_by_text(
        self,
        query: str,
        *,
        field: str,
        limit: int,
    ) -> List[Dict[str, Any]]:
        pattern = f"%{_escape_like(query)}%"
        for operator in ("ILIKE", "LIKE"):
            try:
                result = await self.client.call(
                    "CmfDocument.list",
                    kwargs={
                        "filter": [[field, operator, pattern]],
                        "slice": [0, max(1, limit)],
                        "order_by": ["-cmf_modified_at"],
                    },
                    fields=DOC_FIELDS,
                    no_meta=True,
                )
                return [
                    item
                    for item in _as_list(result)
                    if item.get("_acl_obj") != "deny"
                ]
            except EvaApiError as exc:
                logger.warning(
                    "CmfDocument.list filter %s %s не сработал: %s", field, operator, exc
                )
                continue
        return []

    async def _details(self, code: str) -> Dict[str, Any]:
        try:
            doc = await self.client.get_document(code, fields=DETAIL_FIELDS)
            return doc or {}
        except EvaApiError as exc:
            logger.warning("Не удалось получить документ %s: %s", code, exc)
            return {}

    async def search(self, query: str, limit: Optional[int] = None) -> List[SearchResult]:
        q_raw = (query or "").strip()
        q = _normalize(q_raw)
        if not q:
            return []

        limit = max(1, int(limit or self.max_results))
        words = [w for w in re.split(r"\s+", q) if len(w) >= 2]
        scores: Dict[str, int] = {}
        candidates: Dict[str, Dict[str, Any]] = {}

        def add(item: Dict[str, Any], score: int) -> None:
            code = str(item.get("code") or item.get("id") or "")
            if not code:
                return
            candidates[code] = item
            if score > scores.get(code, 0):
                scores[code] = score

        # 1. Точный код документа.
        for match in CODE_RE.findall(q_raw):
            code = match.upper()
            doc = await self._details(code)
            if doc:
                add(doc, 1000)

        # 2. Поиск по названию.
        name_docs = await self._list_by_text(q_raw, field="name", limit=limit * 2)
        for doc in name_docs:
            title = _normalize(str(doc.get("name") or doc.get("title") or ""))
            if title == q:
                score = 600
            elif q in title:
                score = 500
            elif any(w in title for w in words):
                score = 400
            else:
                score = 300
            add(doc, score)

        # 3. Поиск по тексту (если результатов по названию мало).
        if len(scores) < limit:
            text_docs = await self._list_by_text(q_raw, field="text", limit=limit)
            for doc in text_docs:
                add(doc, 200)

        if not scores:
            return []

        # 4. Догружаем текст и метаданные для кандидатов.
        ordered_codes = sorted(
            candidates.keys(),
            key=lambda c: (scores.get(c, 0), c),
            reverse=True,
        )[: max(limit * 2, limit)]

        semaphore = asyncio.Semaphore(5)

        async def enrich(code: str) -> tuple[str, Dict[str, Any]]:
            doc = dict(candidates[code])
            has_text = bool(doc.get("text_render") or doc.get("text"))
            if not has_text:
                async with semaphore:
                    details = await self._details(code)
                if details:
                    doc = {**doc, **details}
            return code, doc

        enriched = await asyncio.gather(
            *(enrich(code) for code in ordered_codes), return_exceptions=True
        )

        results: List[SearchResult] = []
        for item in enriched:
            if isinstance(item, BaseException):
                continue
            code, doc = item
            title = str(doc.get("name") or doc.get("title") or code)
            content = _clean_text(doc.get("text_render") or doc.get("text") or "")
            results.append(
                SearchResult(
                    code=code,
                    title=title,
                    snippet=_make_snippet(content, q_raw, self.snippet_len),
                    updated=_date_str(doc.get("cmf_modified_at") or doc.get("updated")),
                    tags=[],
                    score=scores.get(code, 0),
                    url=build_document_url(
                        self.base_url,
                        code,
                        doc_id=str(doc.get("id") or ""),
                        template=self.doc_url_template,
                    ),
                    source="EvaWiki",
                )
            )

        results.sort(key=lambda r: (r.score, r.updated, r.code), reverse=True)
        return results[:limit]
