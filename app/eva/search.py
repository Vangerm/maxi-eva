"""Поиск по фейковой базе знаний (интерфейс и результаты близки к EvaWiki)."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional

from app.eva.fake_store import Document, KnowledgeBase
from app.eva.urls import build_document_url

CODE_RE = re.compile(r"\bDOC-\d+\b", re.IGNORECASE)


@dataclass
class SearchResult:
    code: str
    title: str
    snippet: str
    updated: str = ""
    tags: List[str] = None  # type: ignore[assignment]
    score: int = 0
    url: str = ""
    source: str = ""

    def __post_init__(self) -> None:
        if self.tags is None:
            self.tags = []

    def to_dict(self) -> dict:
        return asdict(self)


def _normalize(text: str) -> str:
    return " ".join((text or "").lower().replace("ё", "е").split())


def _make_snippet(content: str, query: str, max_len: int) -> str:
    text = re.sub(r"[#>*_`]+", " ", content)
    text = " ".join(text.split())
    if not text:
        return ""

    q = query.strip().lower()
    pos = text.lower().find(q) if q else -1
    if pos < 0:
        return text[:max_len].rstrip() + ("…" if len(text) > max_len else "")

    half = max(0, (max_len - len(q)) // 2)
    start = max(0, pos - half)
    end = min(len(text), start + max_len)
    snippet = text[start:end].strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(text):
        snippet = snippet + "…"
    return snippet


class SearchService:
    """Ищет документы по коду, названию, тегам и тексту."""

    def __init__(
        self,
        kb_path: Path,
        base_url: str = "https://eva.example",
        max_results: int = 5,
        snippet_len: int = 300,
    ) -> None:
        self.kb = KnowledgeBase(kb_path)
        self.base_url = base_url.rstrip("/")
        self.max_results = max_results
        self.snippet_len = snippet_len

    def reload(self) -> None:
        self.kb.reload()

    def search(self, query: str, limit: Optional[int] = None) -> List[SearchResult]:
        q_raw = (query or "").strip()
        q = _normalize(q_raw)
        if not q:
            return []

        limit = limit if limit is not None else self.max_results
        words = [w for w in re.split(r"\s+", q) if len(w) >= 2]
        code_matches = [m.group(0).lower() for m in CODE_RE.finditer(q_raw)]

        scored: List[tuple[int, Document]] = []
        for doc in self.kb.all():
            title = _normalize(doc.title)
            content = _normalize(doc.content)
            tags = " ".join(_normalize(t) for t in doc.tags)
            code = doc.code.lower()
            haystack = " ".join([code, title, tags, content])

            score = 0
            if code_matches and any(cm == code for cm in code_matches):
                score = 1000
            elif code_matches and any(cm in code for cm in code_matches):
                score = 800
            elif q == title:
                score = 600
            elif q in title:
                score = 500
            elif any(w in title for w in words):
                score = 400
            elif q in tags or any(w in tags for w in words):
                score = 300
            elif q in content:
                score = 200
            elif words and all(w in haystack for w in words):
                score = 100

            if score > 0:
                scored.append((score, doc))

        # Сортировка: score по убыванию, затем updated по убыванию, затем code.
        scored.sort(key=lambda item: (item[0], item[1].updated, item[1].code), reverse=True)

        results: List[SearchResult] = []
        for score, doc in scored[:limit]:
            results.append(
                SearchResult(
                    code=doc.code,
                    title=doc.title,
                    snippet=_make_snippet(doc.content, q_raw, self.snippet_len),
                    updated=doc.updated,
                    tags=list(doc.tags),
                    score=score,
                    url=build_document_url(self.base_url, doc.code),
                    source="Fake KB",
                )
            )
        return results
