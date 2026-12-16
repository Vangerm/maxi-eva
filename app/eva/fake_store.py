"""Фейковая база знаний: Markdown-файлы с frontmatter в data/kb.

Формат файла:

---
code: DOC-000101
title: Регламент отпусков
tags: [hr, отпуск]
updated: 2026-12-01
---

# Регламент отпусков

Текст документа...
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Dict, List


@dataclass
class Document:
    code: str
    title: str
    tags: List[str] = field(default_factory=list)
    updated: str = ""
    content: str = ""
    source_path: str = ""


def _parse_frontmatter(raw: str) -> tuple[Dict[str, str], str]:
    text = raw.replace("\r\n", "\n")
    if not text.startswith("---"):
        return {}, text

    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text

    meta_raw, body = parts[1], parts[2].lstrip("\n")
    meta: Dict[str, str] = {}
    for line in meta_raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta, body


def _parse_tags(value: str) -> List[str]:
    value = value.strip()
    if not value:
        return []
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return [t.strip().strip('"').strip("'") for t in value.split(",") if t.strip()]


class KnowledgeBase:
    """Загружает и хранит документы из каталога Markdown-файлов."""

    def __init__(self, kb_path: Path) -> None:
        self.kb_path = Path(kb_path)
        self.documents: List[Document] = []
        self.reload()

    def reload(self) -> None:
        docs: List[Document] = []
        if self.kb_path.exists():
            for path in sorted(self.kb_path.glob("*.md")):
                raw = path.read_text(encoding="utf-8")
                meta, body = _parse_frontmatter(raw)

                code = meta.get("code") or path.stem.upper()
                title = meta.get("title") or ""
                if not title:
                    m = re.search(r"^#\s+(.+)$", body, flags=re.MULTILINE)
                    title = m.group(1).strip() if m else path.stem

                updated = meta.get("updated", "")
                if updated:
                    try:
                        updated = date.fromisoformat(updated).isoformat()
                    except ValueError:
                        pass

                docs.append(
                    Document(
                        code=code,
                        title=title,
                        tags=_parse_tags(meta.get("tags", "")),
                        updated=updated,
                        content=body.strip(),
                        source_path=str(path.name),
                    )
                )
        self.documents = docs

    def all(self) -> List[Document]:
        return list(self.documents)
