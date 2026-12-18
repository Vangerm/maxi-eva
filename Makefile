SHELL := /bin/sh
PYTHON ?= .venv/bin/python
PYTEST ?= .venv/bin/pytest
UVICORN ?= .venv/bin/uvicorn
ENV_FILE ?= .env.example

.PHONY: help venv install test run mcp bot bench check-eva check-bot sync sync-loop docker-build docker-run docker-up docker-down

help:
	@echo "Доступные цели:"
	@echo "  make venv          — создать виртуальное окружение .venv"
	@echo "  make install       — установить зависимости"
	@echo "  make test          — запустить тесты"
	@echo "  make run           — запустить HTTP-сервис (slash endpoint)"
	@echo "  make mcp           — запустить MCP-сервер (Streamable HTTP, :8765/mcp)"
	@echo "  make bot           — запустить локального бота (polling/websocket)"
	@echo "  make check-eva     — проверить доступ к EvaTeam API (smoke)"
	@echo "  make check-bot     — предстартовая проверка бота (бэкенд + поиск)"
	@echo "  make sync          — выгрузить данные Eva API один раз в data/eva"
	@echo "  make sync-loop     — запустить цикл выгрузки Eva API"
	@echo "  make bench         — нагрузочный тест одновременных запросов/чатов"
	@echo "  make docker-build  — собрать Docker-образ"
	@echo "  make docker-run    — запустить контейнер с сервисом"
	@echo "  make docker-up     — поднять сервисы через docker compose"
	@echo "  make docker-down   — остановить docker compose"

venv:
	uv venv .venv

install:
	uv pip install -r requirements.txt

test:
	$(PYTEST) -q

run:
	$(UVICORN) app.main:app --host 127.0.0.1 --port 8080

mcp:
	$(PYTHON) -m app.mcp_server --transport streamable-http --host 127.0.0.1 --port 8765

bot:
	$(PYTHON) -m app.runner

check-eva:
	$(PYTHON) scripts/check_eva_api.py

check-bot:
	$(PYTHON) scripts/check_bot.py

sync:
	$(PYTHON) -m app.eva.sync --once

sync-loop:
	$(PYTHON) -m app.eva.sync --interval 300

bench:
	$(PYTHON) scripts/concurrency_benchmark.py

docker-build:
	docker build -t maxi-eva:local .

docker-run:
	docker run --rm -p 8080:8080 --env-file $(ENV_FILE) maxi-eva:local

docker-up:
	docker compose --profile sync up -d --build

docker-down:
	docker compose --profile sync down
