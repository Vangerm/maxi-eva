from __future__ import annotations

from pathlib import Path

from app.eva.search import SearchService

PROJECT_ROOT = Path(__file__).resolve().parent.parent
KB_PATH = PROJECT_ROOT / "data" / "kb"


def make_service() -> SearchService:
    return SearchService(KB_PATH, base_url="https://eva.example", max_results=5, snippet_len=200)


def test_search_by_code():
    svc = make_service()
    results = svc.search("DOC-000101")
    assert results
    assert results[0].code == "DOC-000101"
    assert results[0].url.endswith("/DOC-000101")


def test_search_by_title_and_content():
    svc = make_service()
    by_title = svc.search("регламент отпусков")
    assert by_title and by_title[0].code == "DOC-000101"

    by_content = svc.search("14 календарных дней")
    assert by_content and by_content[0].code == "DOC-000101"


def test_search_empty_and_unknown():
    svc = make_service()
    assert svc.search("   ") == []
    assert svc.search("абракадабра-нет-такого") == []
