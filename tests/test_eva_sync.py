from __future__ import annotations

import json
import dataclasses
from pathlib import Path

import pytest

from app.config import load_settings
from app.eva.client import EvaApiError
from app.eva.sync import EvaSyncService


class FakeEvaClient:
    def __init__(self, fail_methods=()):
        self.fail_methods = set(fail_methods)
        self.calls = []

    async def list_all(self, method, **kwargs):
        self.calls.append((method, kwargs))
        if method in self.fail_methods:
            raise RuntimeError("boom")
        if method == "CmfProject.list":
            return [{"id": "p1", "code": "PRJ", "name": "Проект"}]
        if method == "CmfTask.list":
            return [{"id": "t1", "code": "PRJ-1", "name": "Задача"}]
        if method == "CmfDocument.list":
            return [{"id": "d1", "code": "DOC-1", "name": "Документ", "text": "Текст"}]
        if method == "CmfPerson.list":
            return [{"id": "u1", "name": "Иван", "login": "ivan"}]
        return []

    async def close(self):
        pass


@pytest.mark.asyncio
async def test_sync_once_writes_entity_files_and_meta(tmp_path: Path):
    cfg = dataclasses.replace(
        load_settings(),
        eva_mode="api",
        eva_base="https://eva.test",
        eva_token="token",
        eva_sync_path=tmp_path,
    )
    client = FakeEvaClient(fail_methods={"CmfPerson.list"})
    service = EvaSyncService(cfg, client=client, out_dir=tmp_path)
    meta = await service.sync_once(["projects", "tasks", "documents", "users"])

    assert meta["entities"]["projects"] == {"ok": True, "count": 1}
    assert meta["entities"]["tasks"]["ok"] is True
    assert meta["entities"]["documents"]["count"] == 1
    assert meta["entities"]["users"]["ok"] is False
    assert "boom" in meta["entities"]["users"]["error"]

    docs = json.loads((tmp_path / "documents.json").read_text(encoding="utf-8"))
    assert docs["count"] == 1
    assert docs["items"][0]["code"] == "DOC-1"
    saved_meta = json.loads((tmp_path / "meta.json").read_text(encoding="utf-8"))
    assert saved_meta["synced_at"] == meta["synced_at"]
    assert (tmp_path / "projects.json").exists()
    assert (tmp_path / "tasks.json").exists()
    assert not (tmp_path / "users.json").exists()


@pytest.mark.asyncio
async def test_sync_falls_back_to_minimal_fields(tmp_path: Path):
    class FallbackClient(FakeEvaClient):
        async def list_all(self, method, **kwargs):
            fields = kwargs.get("fields")
            if method == "CmfTask.list" and fields and "status" in fields:
                self.calls.append((method, kwargs))
                raise EvaApiError(method, "field", "unknown field status")
            return await super().list_all(method, **kwargs)

    cfg = dataclasses.replace(
        load_settings(),
        eva_mode="api",
        eva_base="https://eva.test",
        eva_token="token",
        eva_sync_path=tmp_path,
    )
    client = FallbackClient()
    service = EvaSyncService(cfg, client=client, out_dir=tmp_path)
    meta = await service.sync_once(["tasks"])
    assert meta["entities"]["tasks"]["ok"] is True
    task_calls = [kw for method, kw in client.calls if method == "CmfTask.list"]
    assert len(task_calls) == 2
    assert task_calls[1]["fields"] == ["id", "code", "name"]


def test_use_eva_api_modes():
    from app.config import use_eva_api

    base = load_settings()
    assert use_eva_api(dataclasses.replace(base, eva_mode="fake", eva_token="t", eva_base="https://eva.test")) is False
    assert use_eva_api(dataclasses.replace(base, eva_mode="api", eva_token="", eva_base="https://eva.test")) is True
    assert use_eva_api(dataclasses.replace(base, eva_mode="auto", eva_token="", eva_base="https://eva.test")) is False
    assert use_eva_api(dataclasses.replace(base, eva_mode="auto", eva_token="t", eva_base="https://eva.example")) is False
    assert use_eva_api(dataclasses.replace(base, eva_mode="auto", eva_token="t", eva_base="https://eva.company.ru")) is True
