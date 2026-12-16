from __future__ import annotations

import pytest

from app.eva.client import EvaClient, EvaClientNotImplemented


@pytest.mark.asyncio
async def test_eva_client_stub_not_implemented():
    client = EvaClient("https://eva.example", "token")
    with pytest.raises(EvaClientNotImplemented):
        await client.call("CmfDocument.list")
