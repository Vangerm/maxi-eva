from __future__ import annotations

import json
from typing import Any, Callable, Dict, List

import httpx
import pytest

from app.eva.client import EvaApiError, EvaClient


def make_client(
    handler: Callable[[httpx.Request], httpx.Response],
    **kwargs: Any,
) -> EvaClient:
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return EvaClient(
        "https://eva.test",
        kwargs.pop("token", "secret-token"),
        client=http,
        max_retries=kwargs.pop("max_retries", 0),
        backoff=0.001,
        **kwargs,
    )


def _json(request: httpx.Request) -> Dict[str, Any]:
    return json.loads(request.content.decode("utf-8"))


@pytest.mark.asyncio
async def test_call_success_sends_jsonrpc_and_bearer():
    seen: List[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.2",
                "result": [{"code": "DOC-000101", "name": "Регламент отпусков"}],
                "error": None,
            },
        )

    client = make_client(handler)
    try:
        result = await client.call(
            "CmfDocument.list",
            kwargs={"slice": [0, 10]},
            fields=["id", "code", "name"],
            no_meta=True,
        )
    finally:
        await client.close()

    assert result[0]["code"] == "DOC-000101"
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert request.url.params["m"] == "CmfDocument.list"
    assert request.headers["authorization"] == "Bearer secret-token"
    body = _json(request)
    assert body["jsonrpc"] == "2.2"
    assert body["method"] == "CmfDocument.list"
    assert body["callid"]
    assert body["kwargs"]["fields"] == ["id", "code", "name"]
    assert body["kwargs"]["no_meta"] is True
    assert body["kwargs"]["slice"] == [0, 10]


@pytest.mark.asyncio
async def test_call_raises_on_rpc_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.2",
                "result": None,
                "error": {"code": "access_denied", "message": "Нет доступа"},
            },
        )

    client = make_client(handler)
    try:
        with pytest.raises(EvaApiError) as exc_info:
            await client.call("CmfProject.list")
    finally:
        await client.close()
    assert exc_info.value.code == "access_denied"
    assert "CmfProject.list" in str(exc_info.value)


@pytest.mark.asyncio
async def test_list_all_paginates_and_filters_deny():
    calls: List[List[int]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = _json(request)
        sl = body["kwargs"]["slice"]
        calls.append(sl)
        if sl[0] == 0:
            items = [
                {"code": "A-1", "name": "One"},
                {"code": "A-2", "name": "Denied", "_acl_obj": "deny"},
            ]
        else:
            items = [{"code": "A-3", "name": "Three"}]
        return httpx.Response(200, json={"jsonrpc": "2.2", "result": items, "error": None})

    client = make_client(handler)
    try:
        items = await client.list_all("CmfTask.list", page_size=2)
    finally:
        await client.close()

    assert [i["code"] for i in items] == ["A-1", "A-3"]
    assert calls == [[0, 2], [2, 4]]


@pytest.mark.asyncio
async def test_call_retries_on_5xx():
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(
            200,
            json={"jsonrpc": "2.2", "result": {"name": "Иван"}, "error": None},
        )

    client = make_client(handler, max_retries=1)
    try:
        user = await client.get_current_user()
    finally:
        await client.close()

    assert user["name"] == "Иван"
    assert attempts["n"] == 2


@pytest.mark.asyncio
async def test_call_without_token_raises():
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        return httpx.Response(200, json={"result": []})

    client = make_client(handler, token="")
    try:
        with pytest.raises(EvaApiError) as exc_info:
            await client.call("User.getCurrentUser")
    finally:
        await client.close()
    assert exc_info.value.code == "auth"


@pytest.mark.asyncio
async def test_get_document_by_code_uses_filter():
    bodies: List[Dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = _json(request)
        bodies.append(body)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.2",
                "result": {
                    "code": "DOC-000101",
                    "name": "Регламент отпусков",
                    "text_render": "Текст",
                },
                "error": None,
            },
        )

    client = make_client(handler)
    try:
        doc = await client.get_document("DOC-000101", fields=["code", "name"])
    finally:
        await client.close()

    assert doc is not None and doc["code"] == "DOC-000101"
    assert bodies[0]["kwargs"]["filter"] == ["code", "==", "DOC-000101"]
