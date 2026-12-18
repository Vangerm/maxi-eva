"""Асинхронный клиент EvaTeam JSON-RPC 2.2 API.

Протокол:
    POST {base}/api/?m={method}
    Authorization: Bearer <token>
    Content-Type: application/json

Тело запроса:
    {"jsonrpc": "2.2", "method": "...", "callid": "<uuid>",
     "kwargs": {...}, "args": [...]}

Клиент поддерживает:
- таймауты и проверку TLS (в т.ч. корпоративный CA через ca_bundle);
- ретраи для сетевых ошибок и HTTP 5xx (только безопасные методы);
- проверку RPC-ошибки в поле ``error`` даже при HTTP 200;
- пагинацию ``slice`` (``list_all``) и фильтрацию записей с ``_acl_obj: deny``;
- типовые обёртки над проектами, задачами, документами и пользователями.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Dict, Iterable, List, Optional

import httpx

logger = logging.getLogger("app.eva.client")


class EvaApiError(RuntimeError):
    """Ошибка HTTP- или JSON-RPC-уровня EvaTeam API."""

    def __init__(
        self,
        method: str,
        code: Any = None,
        message: str = "",
        *,
        http_status: Optional[int] = None,
    ) -> None:
        self.method = method
        self.code = code
        self.message = message
        self.http_status = http_status
        details = f"код {code}: {message}" if code is not None else message
        if http_status is not None:
            details = f"HTTP {http_status}: {details}"
        super().__init__(f"Eva API error in {method}: {details}")


class EvaClientNotImplemented(NotImplementedError):
    """Оставлено для обратной совместимости импортов."""


def _is_retryable_status(status: int) -> bool:
    return status == 429 or status >= 500


def _as_list(result: Any) -> List[Dict[str, Any]]:
    """Приводит result ``list/get`` к списку словарей."""
    if result is None:
        return []
    if isinstance(result, list):
        return [item for item in result if isinstance(item, dict)]
    if isinstance(result, dict):
        # Некоторые версии инстанса заворачивают выборку в result/items/data.
        for key in ("result", "items", "data"):
            nested = result.get(key)
            if isinstance(nested, list):
                return [item for item in nested if isinstance(item, dict)]
        return [result]
    return []


def _unwrap_document(result: Any) -> Optional[Dict[str, Any]]:
    items = _as_list(result)
    if not items:
        return None
    return items[0]


class EvaClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 15.0,
        verify: bool = True,
        ca_bundle: str = "",
        max_retries: int = 2,
        backoff: float = 0.5,
        client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.token = (token or "").strip()
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.backoff = backoff
        self._verify: Any = ca_bundle if ca_bundle else verify
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=timeout,
            verify=self._verify,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> "EvaClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    def _headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def raw_call(
        self,
        method: str,
        *,
        kwargs: Optional[Dict[str, Any]] = None,
        args: Optional[List[Any]] = None,
    ) -> Dict[str, Any]:
        """Выполняет JSON-RPC запрос и возвращает весь конверт ответа."""
        if not self.base_url:
            raise EvaApiError(method, "config", "не задан EVA_BASE")
        if not self.token:
            raise EvaApiError(method, "auth", "не задан EVA_TOKEN")

        payload: Dict[str, Any] = {
            "jsonrpc": "2.2",
            "method": method,
            "callid": str(uuid.uuid4()),
        }
        if kwargs:
            payload["kwargs"] = kwargs
        if args is not None:
            payload["args"] = args

        url = f"{self.base_url}/api/?m={method}"
        last_exc: Optional[Exception] = None

        for attempt in range(self.max_retries + 1):
            try:
                response = await self._client.post(
                    url,
                    json=payload,
                    headers=self._headers(),
                )
                if _is_retryable_status(response.status_code):
                    raise httpx.HTTPStatusError(
                        f"HTTP {response.status_code}",
                        request=response.request,
                        response=response,
                    )
                if response.status_code >= 400:
                    message = response.text[:500]
                    try:
                        data = response.json()
                        if isinstance(data, dict):
                            err = data.get("error")
                            if isinstance(err, dict):
                                message = err.get("message") or message
                            elif data.get("message"):
                                message = str(data.get("message"))
                    except Exception:
                        pass
                    raise EvaApiError(
                        method,
                        http_status=response.status_code,
                        message=message,
                    )
                try:
                    data = response.json()
                except ValueError as exc:
                    raise EvaApiError(
                        method,
                        "invalid_json",
                        f"ответ не JSON: {response.text[:200]}",
                        http_status=response.status_code,
                    ) from exc
                if not isinstance(data, dict):
                    raise EvaApiError(
                        method,
                        "invalid_response",
                        "ответ API не является JSON-объектом",
                    )
                if data.get("error"):
                    err = data["error"]
                    if isinstance(err, dict):
                        raise EvaApiError(
                            method,
                            err.get("code"),
                            str(err.get("message") or err),
                        )
                    raise EvaApiError(method, "rpc", str(err))
                return data
            except EvaApiError:
                raise
            except (httpx.TransportError, httpx.TimeoutException, httpx.HTTPStatusError) as exc:
                last_exc = exc
                if attempt >= self.max_retries:
                    break
                delay = self.backoff * (2 ** attempt)
                logger.warning(
                    "Eva API %s: %s, повтор через %.1f с (%s/%s)",
                    method,
                    exc,
                    delay,
                    attempt + 1,
                    self.max_retries,
                )
                await asyncio.sleep(delay)

        status = None
        if isinstance(last_exc, httpx.HTTPStatusError):
            status = last_exc.response.status_code
        raise EvaApiError(
            method,
            "transport",
            str(last_exc) if last_exc else "неизвестная ошибка",
            http_status=status,
        )

    async def call(
        self,
        method: str,
        *,
        kwargs: Optional[Dict[str, Any]] = None,
        args: Optional[List[Any]] = None,
        fields: Optional[Iterable[str]] = None,
        no_meta: bool = False,
    ) -> Any:
        """Выполняет запрос и возвращает поле ``result``."""
        merged: Dict[str, Any] = dict(kwargs or {})
        if fields is not None and "fields" not in merged:
            merged["fields"] = list(fields)
        if no_meta:
            merged.setdefault("no_meta", True)
        data = await self.raw_call(method, kwargs=merged, args=args)
        return data.get("result")

    async def list_all(
        self,
        method: str,
        *,
        fields: Optional[Iterable[str]] = None,
        filter: Any = None,  # noqa: A002 - имя как в API EvaTeam
        page_size: int = 200,
        order_by: Optional[Iterable[str]] = None,
        max_items: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Постранично загружает список через ``slice``.

        Останавливается, когда пришло меньше ``page_size`` записей. Записи
        с ``_acl_obj == "deny"`` отбрасываются.
        """
        page_size = max(1, int(page_size))
        items: List[Dict[str, Any]] = []
        offset = 0
        while True:
            if max_items is not None and len(items) >= max_items:
                break
            kwargs: Dict[str, Any] = {
                "slice": [offset, offset + page_size],
            }
            if filter is not None:
                kwargs["filter"] = filter
            if order_by:
                kwargs["order_by"] = list(order_by)
            result = await self.call(
                method,
                kwargs=kwargs,
                fields=fields,
                no_meta=True,
            )
            batch = _as_list(result)
            allowed = [item for item in batch if item.get("_acl_obj") != "deny"]
            items.extend(allowed)
            if len(batch) < page_size:
                break
            offset += page_size
        if max_items is not None:
            return items[:max_items]
        return items

    async def count(self, method: str, *, filter: Any = None) -> int:  # noqa: A002
        kwargs: Dict[str, Any] = {}
        if filter is not None:
            kwargs["filter"] = filter
        result = await self.call(method, kwargs=kwargs, no_meta=True)
        if isinstance(result, bool):
            return int(result)
        if isinstance(result, (int, float)):
            return int(result)
        if isinstance(result, str) and result.isdigit():
            return int(result)
        if isinstance(result, dict):
            for key in ("count", "result", "total"):
                value = result.get(key)
                if isinstance(value, (int, float)):
                    return int(value)
                if isinstance(value, list):
                    return len(value)
        if isinstance(result, list):
            return len(result)
        return 0

    async def get(
        self,
        method: str,
        *,
        id: Optional[str] = None,  # noqa: A002 - id как в API
        code: Optional[str] = None,
        fields: Optional[Iterable[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Получает один объект по коду (через filter) или по id (через args)."""
        if code is not None:
            result = await self.call(
                method,
                kwargs={"filter": ["code", "==", code]},
                fields=fields,
                no_meta=True,
            )
            return _unwrap_document(result)
        if id is not None:
            result = await self.call(method, args=[id], fields=fields, no_meta=True)
            return _unwrap_document(result)
        raise ValueError("EvaClient.get: нужен id или code")

    # ---- Типовые обёртки над сущностями ----

    async def get_current_user(self) -> Dict[str, Any]:
        result = await self.call("User.getCurrentUser", kwargs={})
        if isinstance(result, list):
            return result[0] if result else {}
        return result if isinstance(result, dict) else {}

    async def list_projects(
        self, *, limit: int = 50, fields: Optional[Iterable[str]] = None
    ) -> List[Dict[str, Any]]:
        return await self.list_all(
            "CmfProject.list",
            fields=fields or ["id", "code", "name"],
            page_size=max(1, min(int(limit), 200)),
            max_items=limit,
            order_by=["code"],
        )

    async def list_tasks(
        self,
        *,
        limit: int = 50,
        filter: Any = None,  # noqa: A002
        fields: Optional[Iterable[str]] = None,
    ) -> List[Dict[str, Any]]:
        return await self.list_all(
            "CmfTask.list",
            fields=fields or ["id", "code", "name", "parent", "status", "responsible"],
            filter=filter,
            page_size=max(1, min(int(limit), 200)),
            max_items=limit,
            order_by=["code"],
        )

    async def list_documents(
        self,
        *,
        limit: int = 200,
        filter: Any = None,  # noqa: A002
        fields: Optional[Iterable[str]] = None,
    ) -> List[Dict[str, Any]]:
        return await self.list_all(
            "CmfDocument.list",
            fields=fields
            or ["id", "code", "name", "cmf_modified_at", "text", "text_render"],
            filter=filter,
            page_size=max(1, min(int(limit), 100)),
            max_items=limit,
            order_by=["code"],
        )

    async def get_document(
        self,
        code: str,
        *,
        fields: Optional[Iterable[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        return await self.get(
            "CmfDocument.get",
            code=code,
            fields=fields
            or ["id", "code", "name", "parent", "cmf_modified_at", "text", "text_render"],
        )
