from __future__ import annotations

from app.eva.search import SearchResult
from app.formatting import format_error, format_search_response


def test_format_empty_results():
    resp = format_search_response("нет такого", [])
    assert resp["response_type"] == "ephemeral"
    assert "ничего не нашлось" in resp["text"].lower()


def test_format_results_attachments():
    results = [
        SearchResult(
            code="DOC-000101",
            title="Регламент отпусков",
            snippet="Заявление за 14 дней...",
            updated="2026-12-01",
            tags=["hr"],
            url="https://eva.example/project/Document/DOC-000101",
        )
    ]
    resp = format_search_response("отпуск", results)
    assert resp["response_type"] == "ephemeral"
    assert "1 документ" in resp["text"]
    assert len(resp["attachments"]) == 1
    att = resp["attachments"][0]
    assert att["title_link"].endswith("DOC-000101")
    assert "Fake KB" in att["footer"]


def test_format_error():
    assert format_error("Ошибка")["text"] == "Ошибка"
