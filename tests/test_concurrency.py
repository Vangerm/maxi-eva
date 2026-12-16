from __future__ import annotations

import asyncio

import pytest

from app.cache import TTLCache
from app.tasks import AsyncJobQueue


@pytest.mark.asyncio
async def test_ttl_cache_singleflight():
    cache = TTLCache(ttl=60)
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return "value"

    results = await asyncio.gather(
        *[cache.get_or_create("same-key", factory) for _ in range(5)]
    )
    assert results == ["value"] * 5
    assert calls == 1


@pytest.mark.asyncio
async def test_job_queue_processes_jobs():
    queue = AsyncJobQueue(maxsize=2, workers=2)
    await queue.start()
    done = []

    async def job(x):
        await asyncio.sleep(0.01)
        done.append(x)

    try:
        assert await queue.submit(job, 1)
        assert await queue.submit(job, 2)
        await asyncio.wait_for(queue.join(), timeout=2)
        assert sorted(done) == [1, 2]

        # очередь переполнена: submit возвращает False, не блокируясь
        assert await queue.submit(job, 3)
        assert await queue.submit(job, 4)
        assert not await queue.submit(job, 5)
        await asyncio.wait_for(queue.join(), timeout=2)
    finally:
        await queue.stop()
