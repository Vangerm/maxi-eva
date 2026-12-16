"""Асинхронный клиент Mattermost REST API v4."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx


class MattermostError(RuntimeError):
    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        self.message = message
        super().__init__(f"Mattermost API error {status_code}: {message}")


class MattermostClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        verify: bool = True,
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {token}"},
            verify=verify,
            timeout=timeout,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> "MattermostClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = await self._client.request(method, path, **kwargs)
        if response.status_code >= 400:
            message = ""
            try:
                data = response.json()
                message = data.get("message") or str(data)
            except Exception:
                message = response.text[:500]
            raise MattermostError(response.status_code, message)
        if not response.content:
            return None
        return response.json()

    async def get_me(self) -> Dict[str, Any]:
        return await self._request("GET", "/api/v4/users/me")

    async def get_my_teams(self) -> List[Dict[str, Any]]:
        return await self._request("GET", "/api/v4/users/me/teams")

    async def get_my_channels(self) -> List[Dict[str, Any]]:
        return await self._request("GET", "/api/v4/users/me/channels")

    async def get_user(self, user_id: str) -> Dict[str, Any]:
        return await self._request("GET", f"/api/v4/users/{user_id}")

    async def get_channel(self, channel_id: str) -> Dict[str, Any]:
        return await self._request("GET", f"/api/v4/channels/{channel_id}")

    async def get_channel_posts(
        self, channel_id: str, *, per_page: int = 30
    ) -> Dict[str, Any]:
        return await self._request(
            "GET", f"/api/v4/channels/{channel_id}/posts", params={"per_page": per_page}
        )

    async def post_message(
        self,
        channel_id: str,
        message: str,
        *,
        root_id: Optional[str] = None,
        props: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "channel_id": channel_id,
            "message": message,
        }
        if root_id:
            payload["root_id"] = root_id
        if props:
            payload["props"] = props
        return await self._request("POST", "/api/v4/posts", json=payload)

    async def send_response_url(self, response_url: str, payload: Dict[str, Any]) -> Any:
        """Отправка отложенного ответа на response_url slash-команды."""
        response = await self._client.post(response_url, json=payload)
        if response.status_code >= 400:
            raise MattermostError(response.status_code, response.text[:500])
        if not response.content:
            return None
        try:
            return response.json()
        except Exception:
            return response.text
