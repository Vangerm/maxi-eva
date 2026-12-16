"""Ограниченная очередь фоновых задач (MVP-вариант без внешнего Redis)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Optional, Tuple

logger = logging.getLogger(__name__)

Job = Callable[..., Awaitable[Any]]


class AsyncJobQueue:
    """Bounded asyncio-очередь с фиксированным числом воркеров."""

    def __init__(self, maxsize: int = 100, workers: int = 4) -> None:
        self.maxsize = maxsize
        self.workers = workers
        self._queue: asyncio.Queue[Optional[Tuple[Job, tuple, dict]]] = asyncio.Queue(
            maxsize=maxsize
        )
        self._worker_tasks: list[asyncio.Task] = []
        self._started = False

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        for i in range(self.workers):
            self._worker_tasks.append(
                asyncio.create_task(self._worker(i), name=f"job-worker-{i}")
            )

    async def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        for _ in self._worker_tasks:
            await self._queue.put(None)
        await asyncio.gather(*self._worker_tasks, return_exceptions=True)
        self._worker_tasks.clear()

    async def submit(self, job: Job, *args: Any, **kwargs: Any) -> bool:
        try:
            self._queue.put_nowait((job, args, kwargs))
            return True
        except asyncio.QueueFull:
            return False

    def qsize(self) -> int:
        return self._queue.qsize()

    async def join(self) -> None:
        await self._queue.join()

    async def _worker(self, index: int) -> None:
        while True:
            item = await self._queue.get()
            if item is None:
                self._queue.task_done()
                return
            job, args, kwargs = item
            try:
                await job(*args, **kwargs)
            except Exception:
                logger.exception("Ошибка фоновой задачи (worker %s)", index)
            finally:
                self._queue.task_done()
