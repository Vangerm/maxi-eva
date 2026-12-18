from __future__ import annotations

import json
from typing import Any, Dict

import httpx
import pytest

from app.eva.api_search import EvaApiSearchService
from app.eva.client import EvaClient


def make_search(handler) -> EvaApiSearchService:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = EvaClient("https://eva.test", "token", client=http, max_retries=0)
    return EvaApiSearchService(client, base_url="https://eva.test", max_results=5, snippet_len=120)


def _body(request: httpx.Request) -> Dict[str, Any]:
    return json.loads(request.content.decode("utf-8"))


@pytest.mark.asyncio
async def test_api_search_by_name_and_text():
    filters_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = _body(request)
        method = body["method"]
        kwargs = body.get("kwargs") or {}
        if method == "CmfDocument.list":
            flt = kwargs.get("filter")
            filters_seen.append(flt)
            field = flt[0][0] if isinstance(flt, list) and flt and isinstance(flt[0], list) else None
            if field == "name":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.2",
                        "result": [
                            {
                                "id": "CmfDocument:1",
                                "code": "DOC-000101",
                                "name": "Регламент отпусков",
                                "cmf_modified_at": "2026-12-01T10:00:00",
                            }
                        ],
                        "error": None,
                    },
                )
            return httpx.Response(
                200, json={"jsonrpc": "2.2", "result": [], "error": None}
            )
        if method == "CmfDocument.get":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.2",
                    "result": {
                        "id": "CmfDocument:1",
                        "code": "DOC-000101",
                        "name": "Регламент отпусков",
                        "cmf_modified_at": "2026-12-01T10:00:00",
                        "text_render": "<p>Сотрудник подаёт заявление на отпуск за 14 календарных дней</p>",
                    },
                    "error": None,
                },
            )
        raise AssertionError(f"unexpected method {method}")

    service = make_search(handler)
    try:
        results = await service.search("отпуск", limit=3)
    finally:
        await service.client.close()

    assert results
    top = results[0]
    assert top.code == "DOC-000101"
    assert top.title == "Регламент отпусков"
    assert top.source == "EvaWiki"
    assert top.url == "https://eva.test/docs/CmfDocument:1/DOC-000101"
    assert "14 календарных дней" in top.snippet
    assert "<p>" not in top.snippet
    assert filters_seen and filters_seen[0] == [["name", "ILIKE", "%отпуск%"]]


@pytest.mark.asyncio
async def test_api_search_by_code():
    def handler(request: httpx.Request) -> httpx.Response:
        body = _body(request)
        if body["method"] == "CmfDocument.get":
            assert body["kwargs"]["filter"] == ["code", "==", "DOC-000101"]
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.2",
                    "result": {
                        "code": "DOC-000101",
                        "name": "Регламент отпусков",
                        "text": "Отпуск 14 дней",
                        "cmf_modified_at": "2026-12-01",
                    },
                    "error": None,
                },
            )
        # name list shouldn't be needed for exact code, but may be called
        return httpx.Response(200, json={"jsonrpc": "2.2", "result": [], "error": None})

    service = make_search(handler)
    try:
        results = await service.search("DOC-000101", limit=3)
    finally:
        await service.client.close()
    assert results and results[0].code == "DOC-000101"
    assert results[0].score >= 1000


@pytest.mark.asyncio
async def test_api_search_falls_back_to_like():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = _body(request)
        if body["method"] == "CmfDocument.list":
            flt = (body.get("kwargs") or {}).get("filter")
            op = flt[0][1]
            seen.append(op)
            if op == "ILIKE":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.2",
                        "error": {"code": "bql", "message": "ILIKE not supported"},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.2",
                    "result": [{"code": "DOC-000102", "name": "VPN регламент"}],
                    "error": None,
                },
            )
        return httpx.Response(200, json={"jsonrpc": "2.2", "result": {}, "error": None})

    service = make_search(handler)
    try:
        results = await service.search("VPN", limit=2)
    finally:
        await service.client.close()
    assert "ILIKE" in seen and "LIKE" in seen
    assert results and results[0].code == "DOC-000102"


def test_build_document_url_custom_and_fallback():
    from app.eva.urls import build_document_url

    assert (
        build_document_url("https://eva.test", "DOC-1", doc_id="CmfDocument:abc")
        == "https://eva.test/docs/CmfDocument:abc/DOC-1"
    )
    assert (
        build_document_url(
            "https://eva.test",
            "DOC-1",
            doc_id="CmfDocument:abc",
            template="{base}/docs/maksidom/{code}",
        )
        == "https://eva.test/docs/maksidom/DOC-1"
    )
    # без id (фейковая база) — старый маршрут
    assert (
        build_document_url("https://eva.test", "DOC-1")
        == "https://eva.test/project/Document/DOC-1"
    )
