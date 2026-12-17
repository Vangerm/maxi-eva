SHELL := /bin/sh
PYTHON ?= .venv/bin/python
PYTEST ?= .venv/bin/pytest
UVICORN ?= .venv/bin/uvicorn
ENV_FILE ?= .env.example

.PHONY: help venv install test run mcp bot bench docker-build docker-run

help:
	@echo "Доступные цели:"
	@echo "  make venv          — создать виртуальное окружение .venv"
	@echo "  make install       — установить зависимости"
	@echo "  make test          — запустить тесты"
	@echo "  make run           — запустить HTTP-сервис (slash endpoint)"
	@echo "  make mcp           — запустить MCP-сервер (Streamable HTTP, :8765/mcp)"
	@echo "  make bot           — запустить локального бота (WebSocket/polling)"
	@echo "  make bench         — нагрузочный тест одновременных запросов/чатов"
	@echo "  make docker-build  — собрать Docker-образ"
	@echo "  make docker-run    — запустить контейнер с сервисом"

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

bench:
	$(PYTHON) scripts/concurrency_benchmark.py

docker-build:
	docker build -t maxi-eva:local .

docker-run:
	docker run --rm -p 8080:8080 --env-file $(ENV_FILE) maxi-eva:local
