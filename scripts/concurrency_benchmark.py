#!/usr/bin/env python3
"""Нагрузочная проверка: несколько пользователей одновременно, разные чаты.

Сценарии:
1. Прямые параллельные вызовы MCP-сервера (search_eva).
2. Параллельные HTTP-запросы к slash-endpoint бота (маршрут Mattermost →
   Bot Service → MCP-сервер → база знаний), проверка, что каждый пользователь
   в своём чате получил правильный документ.
3. Параллельная обработка сообщений в BotRunner (разные DM/каналы, разные
   пользователи), проверка изоляции ответов по чатам.

Скрипт сам поднимает MCP-сервер на свободном порту, печатает отчёт и при
необходимости сохраняет его в файл (`--output`).
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import load_settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.mcp_client import MCPKnowledgeClient  # noqa: E402
from app.runner import BotRunner  # noqa: E402

CASES: List[Tuple[str, str]] = [
    ("отпуск", "DOC-000101"),
    ("VPN", "DOC-000102"),
    ("больничный", "DOC-000109"),
    ("командировки", "DOC-000107"),
    ("переговорные", "DOC-000106"),
    ("Service Desk", "DOC-000108"),
    ("политика информационной безопасности", "DOC-000110"),
    ("онбординг", "DOC-000104"),
    ("закупки", "DOC-000105"),
    ("дежурств", "DOC-000103"),
]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((p / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


async def wait_mcp_ready(url: str, timeout: float = 15.0) -> None:
    cfg = dataclasses.replace(load_settings(), mcp_enabled=True, mcp_url=url, mcp_timeout=5)
    client = MCPKnowledgeClient(cfg)
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            await client.health()
            return
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            await asyncio.sleep(0.3)
    raise RuntimeError(f"MCP-сервер не готов: {last_error}")


async def scenario_mcp_direct(url: str, total: int = 24) -> Dict[str, Any]:
    cfg = dataclasses.replace(
        load_settings(),
        mcp_enabled=True,
        mcp_url=url,
        mcp_timeout=15,
    )
    client = MCPKnowledgeClient(cfg)
    started = time.perf_counter()
    latencies: List[float] = []
    expected: List[Tuple[int, str, str]] = []

    async def worker(i: int) -> Tuple[int, str, List[str], float]:
        query, expected_code = CASES[i % len(CASES)]
        t0 = time.perf_counter()
        results = await client.search(query, limit=3)
        dt = time.perf_counter() - t0
        return i, expected_code, [r.code for r in results], dt

    results = await asyncio.gather(*[worker(i) for i in range(total)])
    total_time = time.perf_counter() - started
    errors = []
    for i, expected_code, codes, dt in results:
        latencies.append(dt * 1000)
        if expected_code not in codes:
            errors.append({"i": i, "expected": expected_code, "got": codes})
    return {
        "name": "MCP direct search_eva",
        "total": total,
        "concurrency": total,
        "errors": errors,
        "elapsed_sec": round(total_time, 3),
        "latency_ms": {
            "avg": round(sum(latencies) / len(latencies), 1),
            "p50": round(percentile(latencies, 50), 1),
            "p95": round(percentile(latencies, 95), 1),
            "max": round(max(latencies), 1),
        },
        "all_correct": not errors,
    }


async def scenario_http_slash(
    url: str, *, total: int = 24, users: int = 8, chats: int = 8
) -> Dict[str, Any]:
    cfg = dataclasses.replace(
        load_settings(),
        mcp_enabled=True,
        mcp_url=url,
        mcp_timeout=15,
        eva_timeout=15,
        eva_max_concurrency=max(8, total),
        search_cache_ttl=0,  # отключаем кэш, чтобы каждый запрос шёл в MCP
        mattermost_command_token="bench-token",
        app_env="test",
    )
    app = create_app(cfg)
    transport = httpx.ASGITransport(app=app)
    latencies: List[float] = []
    errors: List[Dict[str, Any]] = []

    async with httpx.AsyncClient(transport=transport, base_url="http://bench") as client:
        async def request(i: int) -> Tuple[int, str, str, int, List[str], float]:
            query, expected_code = CASES[i % len(CASES)]
            user_name = f"user{i % users}"
            channel_id = f"chat{i % chats}"
            t0 = time.perf_counter()
            r = await client.post(
                "/integrations/mattermost/eva-search",
                data={
                    "command": "/eva",
                    "text": query,
                    "token": "bench-token",
                    "user_id": f"uid-{user_name}",
                    "user_name": user_name,
                    "channel_id": channel_id,
                },
            )
            dt = time.perf_counter() - t0
            titles: List[str] = []
            if r.status_code == 200:
                body = r.json()
                titles = [
                    a.get("title", "")
                    for a in (body.get("attachments") or [])
                    if isinstance(a, dict)
                ]
            return i, user_name, channel_id, r.status_code, titles, dt

        started = time.perf_counter()
        results = await asyncio.gather(*[request(i) for i in range(total)])
        elapsed = time.perf_counter() - started

    for i, user, channel, status, titles, dt in results:
        latencies.append(dt * 1000)
        query, expected_code = CASES[i % len(CASES)]
        if status != 200 or not titles or f"({expected_code})" not in titles[0]:
            errors.append(
                {
                    "i": i,
                    "user": user,
                    "channel": channel,
                    "query": query,
                    "status": status,
                    "expected": expected_code,
                    "got_titles": titles[:3],
                }
            )
    return {
        "name": "HTTP slash endpoint → MCP (parallel users/chats)",
        "total": total,
        "users": users,
        "chats": chats,
        "errors": errors,
        "elapsed_sec": round(elapsed, 3),
        "latency_ms": {
            "avg": round(sum(latencies) / len(latencies), 1),
            "p50": round(percentile(latencies, 50), 1),
            "p95": round(percentile(latencies, 95), 1),
            "max": round(max(latencies), 1),
        },
        "all_correct": not errors,
    }


class FakeMattermostClient:
    def __init__(self) -> None:
        self.replies: List[Dict[str, Any]] = []

    async def get_user(self, user_id: str) -> Dict[str, Any]:
        return {"id": user_id, "username": f"user_{user_id}"}

    async def post_message(
        self,
        channel_id: str,
        message: str,
        *,
        root_id: str | None = None,
        props: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        await asyncio.sleep(0.005)
        reply = {
            "channel_id": channel_id,
            "message": message,
            "root_id": root_id,
            "props": props or {},
        }
        self.replies.append(reply)
        return {"id": f"reply-{len(self.replies)}", **reply}


async def scenario_runner_chats(url: str, *, total: int = 12, chats: int = 6) -> Dict[str, Any]:
    cfg = dataclasses.replace(
        load_settings(),
        mcp_enabled=True,
        mcp_url=url,
        mcp_timeout=15,
        eva_timeout=15,
        eva_max_concurrency=max(8, total),
        search_cache_ttl=0,
    )
    runner = BotRunner(cfg)
    fake = FakeMattermostClient()
    runner.client = fake  # type: ignore[assignment]
    runner.bot_id = "bot-user"
    runner.bot_username = "ainton"
    latencies: List[float] = []

    async def handle(i: int) -> Tuple[int, str, float]:
        query, expected_code = CASES[i % len(CASES)]
        channel_id = f"chat-{i % chats}"
        is_channel = i % 2 == 1
        message = f"@ainton {query}" if is_channel else query
        post = {
            "id": f"post-{i}",
            "channel_id": channel_id,
            "user_id": f"u{i % chats}",
            "message": message,
            "root_id": "",
        }
        ctx = {"channel_id": channel_id, "channel_type": "O" if is_channel else "D"}
        t0 = time.perf_counter()
        await runner.handle_post(ctx, post)
        return i, expected_code, time.perf_counter() - t0

    started = time.perf_counter()
    results = await asyncio.gather(*[handle(i) for i in range(total)])
    elapsed = time.perf_counter() - started

    errors: List[Dict[str, Any]] = []
    for i, expected_code, dt in results:
        latencies.append(dt * 1000)
    if len(fake.replies) != total:
        errors.append({"reason": "reply_count_mismatch", "expected": total, "got": len(fake.replies)})

    # Проверяем, что каждый чат получил ровно свои ответы (по коду документа).
    expected_by_channel: Dict[str, List[str]] = {}
    for i in range(total):
        _, code = CASES[i % len(CASES)]
        expected_by_channel.setdefault(f"chat-{i % chats}", []).append(code)
    got_by_channel: Dict[str, List[str]] = {}
    for reply in fake.replies:
        channel = str(reply["channel_id"])
        titles = [
            a.get("title", "")
            for a in ((reply.get("props") or {}).get("attachments") or [])
            if isinstance(a, dict)
        ]
        got_by_channel.setdefault(channel, []).append(" ".join(titles))
    for channel, expected_codes in expected_by_channel.items():
        got = got_by_channel.get(channel, [])
        if len(got) != len(expected_codes):
            errors.append({"channel": channel, "expected_count": len(expected_codes), "got": got})
            continue
        for code, title in zip(expected_codes, got):
            if f"({code})" not in title:
                errors.append({"channel": channel, "expected": code, "got": title})
    return {
        "name": "BotRunner concurrent messages (different users/chats)",
        "total": total,
        "chats": chats,
        "errors": errors,
        "elapsed_sec": round(elapsed, 3),
        "latency_ms": {
            "avg": round(sum(latencies) / len(latencies), 1),
            "p50": round(percentile(latencies, 50), 1),
            "p95": round(percentile(latencies, 95), 1),
            "max": round(max(latencies), 1),
        },
        "all_correct": not errors,
    }


def format_report(results: List[Dict[str, Any]]) -> str:
    lines = ["Maxi-Eva: проверка одновременных запросов из разных чатов", ""]
    for r in results:
        lines.append(f"[{r['name']}]")
        lines.append(
            f"  запросов={r['total']}, ошибок={len(r['errors'])}, "
            f"итого={r['elapsed_sec']} c, корректно={r['all_correct']}"
        )
        lines.append(
            "  latency_ms: avg={avg}, p50={p50}, p95={p95}, max={max}".format(
                **r["latency_ms"]
            )
        )
        if r["errors"]:
            lines.append("  errors: " + json.dumps(r["errors"], ensure_ascii=False)[:1000])
        lines.append("")
    return "\n".join(lines)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", help="Файл для сохранения текстового отчёта")
    parser.add_argument("--json-output", help="Файл для сохранения JSON-результатов")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    port = args.port or free_port()
    mcp_url = f"http://127.0.0.1:{port}/mcp"
    log_path = Path("/tmp/maxi-eva-mcp-bench.log")
    log_file = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "app.mcp_server",
            "--transport",
            "streamable-http",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(PROJECT_ROOT),
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    try:
        await wait_mcp_ready(mcp_url)
        results = [
            await scenario_mcp_direct(mcp_url),
            await scenario_http_slash(mcp_url),
            await scenario_runner_chats(mcp_url),
        ]
        report = format_report(results)
        print(report)
        if args.output:
            Path(args.output).write_text(report, encoding="utf-8")
        if args.json_output:
            Path(args.json_output).write_text(
                json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        ok = all(r["all_correct"] for r in results)
        return 0 if ok else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        log_file.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
