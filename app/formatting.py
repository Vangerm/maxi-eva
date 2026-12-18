"""Формирование ответов для Mattermost (Markdown + attachments)."""
from __future__ import annotations

from typing import Any, Dict, Iterable, List

MAX_POST_LENGTH = 16383


def _plural_docs(n: int) -> str:
    n_abs = abs(n) % 100
    n1 = n_abs % 10
    if 10 < n_abs < 20:
        return "документов"
    if n1 == 1:
        return "документ"
    if 2 <= n1 <= 4:
        return "документа"
    return "документов"


def format_search_response(
    query: str,
    results: Iterable[Any],
    *,
    response_type: str = "ephemeral",
    max_results: int = 5,
) -> Dict[str, Any]:
    """Превращает результаты поиска в JSON-ответ slash-команды Mattermost."""
    items: List[Any] = list(results)[:max_results]
    query_text = query.strip()

    if not items:
        return {
            "response_type": response_type,
            "text": (
                f"В базе знаний ничего не нашлось по запросу «{query_text}». "
                "Попробуйте изменить формулировку или указать код документа "
                "(например, `DOC-000101`)."
            ),
        }

    attachments: List[Dict[str, Any]] = []
    for item in items:
        tags = getattr(item, "tags", None) or []
        source = getattr(item, "source", "") or "Fake KB"
        footer_parts = [source, getattr(item, "code", "")]
        updated = getattr(item, "updated", "")
        if updated:
            footer_parts.append(f"обновлён {updated}")
        if tags:
            footer_parts.append("теги: " + ", ".join(tags))

        attachments.append(
            {
                "color": "#1f6feb",
                "title": f"{getattr(item, 'title', 'Без названия')} ({getattr(item, 'code', '')})",
                "title_link": getattr(item, "url", ""),
                "text": getattr(item, "snippet", "") or "Описание отсутствует.",
                "footer": " • ".join(p for p in footer_parts if p),
            }
        )

    text = (
        f"Нашёл {len(items)} {_plural_docs(len(items))} в базе знаний "
        f"по запросу «{query_text}»:"
    )
    # Запас на служебные поля; при необходимости можно разбить на несколько
    # сообщений, но для 5 коротких сниппетов лимит не достигается.
    if len(text) > MAX_POST_LENGTH:
        text = text[:MAX_POST_LENGTH]

    return {
        "response_type": response_type,
        "text": text,
        "attachments": attachments,
    }


def format_error(text: str, *, response_type: str = "ephemeral") -> Dict[str, Any]:
    return {"response_type": response_type, "text": text}
