# Maxi-Eva — бот Mattermost, MCP-сервер и выгрузка данных EvaTeam

Сервис интеграции Mattermost с корпоративной базой знаний EvaTeam:
- бот принимает запросы в личных сообщениях и командных каналах (polling или
  WebSocket), ищет документы по коду, названию, тегам и тексту и отвечает
  карточками со ссылками и сниппетами;
- HTTP endpoint `/integrations/mattermost/eva-search` обслуживает slash-команду
  `/eva`;
- MCP-сервер (`app/mcp_server.py`) отдаёт поиск/данные Eva локальному
  агенту (OpenCode, Claude Desktop, Cursor и др.) по Streamable HTTP или stdio;
- бот выгрузки `python -m app.eva.sync` тянет проекты, задачи, документы и
  пользователей из EvaTeam JSON-RPC API в JSON-файлы `data/eva/` по расписанию.

Источник знаний переключается `EVA_MODE`:
- `fake` — локальная Markdown-база `data/kb/` (для тестов и разработки);
- `api` — реальный EvaTeam JSON-RPC 2.2 API (`EVA_BASE` + `EVA_TOKEN`);
- `auto` (по умолчанию) — API, если задан `EVA_TOKEN` и `EVA_BASE` не `example`.

## Возможности

- HTTP endpoint `/integrations/mattermost/eva-search` для slash-команды
  `/eva` (FastAPI).
- MCP-сервер (`app/mcp_server.py`): инструменты `search_eva`,
  `answer_eva_question`, `get_eva_document`, `list_eva_projects`,
  `list_eva_tasks`, `list_eva_documents`, `health_eva`; транспорт Streamable
  HTTP (`http://127.0.0.1:8765/mcp`) или stdio.
- MCP-клиент бота (`app/mcp_client.py`): при `MCP_ENABLED=true` поиск идёт
  через MCP-сервер.
- Локальный раннер `app.runner`: ответы в DM и канальных упоминаниях через
  Mattermost REST API v4 (`POST /api/v4/posts`), транспорт `polling` или
  `websocket`.
- EvaTeam API клиент (`app/eva/client.py`): JSON-RPC 2.2, Bearer-токен,
  ретраи, пагинация `slice`, фильтрация `_acl_obj: deny`, `CmfDocument`,
  `CmfProject`, `CmfTask`, `CmfPerson`.
- Поиск по EvaWiki через API (`app/eva/api_search.py`): код документа,
  название/текст через `ILIKE` с fallback на `LIKE`, сниппеты, ссылки.
- Бот выгрузки данных (`app/eva/sync.py`): периодическая выгрузка сущностей
  EvaTeam в `data/eva/*.json` + `meta.json`.
- Ответы с `attachments`, упоминание автора в канале, ответ в ветку.
- Асинхронный TTL-кэш с singleflight, очередь фоновых задач, семафор к Eva.
- Тесты `pytest`, Dockerfile, `docker-compose.yml`, Makefile, GitHub Actions CI.

## Структура

```text
app/
├── main.py                 # FastAPI: /healthz и endpoint slash-команды
├── config.py               # настройки из !env/maxi-eva.env
├── cache.py                # async TTL-кэш + singleflight
├── tasks.py                # bounded очередь фоновых задач
├── formatting.py           # Markdown/attachments для Mattermost
├── runner.py               # слушатель Mattermost (polling/websocket)
├── mcp_server.py           # MCP-сервер (Streamable HTTP / stdio)
├── mcp_client.py           # MCP-клиент бота
├── mattermost/
│   ├── verify.py           # проверка токена slash-команды
│   ├── payload.py          # разбор payload
│   ├── client.py           # async REST API v4
│   └── websocket.py        # WS-клиент (этап 2)
└── eva/
    ├── client.py           # JSON-RPC 2.2 клиент EvaTeam, ретраи, пагинация
    ├── api_search.py       # поиск по EvaWiki через API
    ├── search.py           # поиск по фейковой Markdown-базе
    ├── fake_store.py       # загрузка Markdown-базы data/kb
    ├── service.py          # выбор бэкенда fake/api + операции для MCP
    └── sync.py             # выгрузка данных Eva API -> data/eva/*.json
data/kb/                    # фейковые документы DOC-000101..DOC-000110
data/eva/                   # результат синхронизации (создаётся sync-ботом)
scripts/check_mattermost.py # проверка API и отправка тестового сообщения
scripts/check_eva_api.py    # smoke-проверка EvaTeam API
tests/                      # pytest
!env/maxi-eva.env           # секреты (в .gitignore)
```

## Требования

- Python 3.10.12+ (совместимость проверена на Python 3.10.12: тесты 33 passed).
- Для Docker используется образ `python:3.10-slim`.

## Запуск

```bash
cd ~/Desktop/projects/maxi-eva
uv venv .venv
uv pip install -r requirements.txt
source .venv/bin/activate

# smoke-проверки
python scripts/check_mattermost.py
python scripts/check_eva_api.py
python scripts/check_bot.py            # бэкенд + пробный поиск перед запуском бота

# тесты
pytest

# MCP-сервер для локального агента
.venv/bin/python -m app.mcp_server --transport streamable-http --host 127.0.0.1 --port 8765

# локальный запуск HTTP endpoint slash-команды
uvicorn app.main:app --host 127.0.0.1 --port 8080

# локальный запуск слушателя сообщений бота
.venv/bin/python -m app.runner

# выгрузка данных EvaTeam API (один проход / цикл)
.venv/bin/python -m app.eva.sync --once
.venv/bin/python -m app.eva.sync --interval 300

# нагрузочный тест
.venv/bin/python scripts/concurrency_benchmark.py
```

При `MCP_ENABLED=true` бот и HTTP-endpoint вызывают MCP-сервер по `MCP_URL`.
Если `MCP_ENABLED=false`, используется прямой поиск через
`EvaKnowledgeService` (`data/kb` или EvaTeam API).

В режиме `.venv/bin/python -m app.runner` бот отвечает:
- на любое сообщение в личных сообщениях (DM) боту;
- в каналах — на упоминание `@<bot_username>` или сообщение, начинающееся с
  `/eva`, `!eva` или `eva`.

Ответ публикуется от имени бота через `POST /api/v4/posts`: в DM — в диалог,
в каналах — в тот же канал (при необходимости в ветку) с упоминанием автора.

Транспорт задаётся `MATTERMOST_TRANSPORT`:
- `polling` (по умолчанию) — опрос REST API (`/users/me/channels` и
  `/channels/{id}/posts`) каждые `MATTERMOST_POLL_INTERVAL` секунд;
- `websocket` — события `posted` через `/api/v4/websocket` (может требовать
  разрешённый origin в `AllowCorsFrom`).

Проверка slash-команды локально:

```bash
curl -sS -X POST http://127.0.0.1:8080/integrations/mattermost/eva-search \
  -d "command=/eva" \
  -d "text=регламент отпусков" \
  -d "token=dev-local-token" \
  -d "user_name=test" | python -m json.tool
```

## EvaTeam API

Заполните в `!env/maxi-eva.env`:

```dotenv
EVA_MODE=api
EVA_BASE=https://eva.company.ru
EVA_TOKEN=<токен сервисного пользователя>
EVA_VERIFY_SSL=true
EVA_CA_BUNDLE=
EVA_TIMEOUT=15
EVA_MAX_RETRIES=2
EVA_DOC_URL_TEMPLATE={base}/docs/{id}/{code}
EVA_SYNC_PATH=data/eva
EVA_SYNC_INTERVAL=300
EVA_SYNC_ENTITIES=projects,tasks,documents,users
```

Проверка: `python scripts/check_eva_api.py`, затем `python -m app.eva.sync --once`.
Результат — `data/eva/projects.json`, `tasks.json`, `documents.json`, `users.json`,
`meta.json`. При несовместимом поле в запросе sync автоматически повторяет
выгрузку с минимальным набором полей (`id`, `code`, `name`).

## MCP-сервер для локального агента

```bash
# Streamable HTTP (по умолчанию http://127.0.0.1:8765/mcp)
make mcp

# stdio (для локального MCP-клиента)
.venv/bin/python -m app.mcp_server --transport stdio
```

Инструменты: `search_eva`, `answer_eva_question`, `get_eva_document`,
`list_eva_projects`, `list_eva_tasks`, `list_eva_documents`, `health_eva`.
Пример конфигурации для OpenCode (`opencode.json`):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "maxi-eva": {
      "type": "remote",
      "url": "http://127.0.0.1:8765/mcp",
      "enabled": true
    }
  }
}
```

Вариант stdio (Claude Desktop/Cursor/OpenCode local) — команда
`/Users/user/Desktop/projects/maxi-eva/.venv/bin/python` с аргументами
`["-m", "app.mcp_server", "--transport", "stdio"]` и рабочей директорией
`/Users/user/Desktop/projects/maxi-eva`; настройки/токен берутся из
`!env/maxi-eva.env`.

## Сборка и запуск в Docker

```bash
make docker-build
make docker-run   # HTTP-сервис на :8080

# все сервисы: bot, mcp, api + sync
docker compose --profile sync up -d --build
docker compose --profile sync down
```

В `docker-compose.yml` описаны контейнеры `bot` (`app.runner`), `mcp`
(Streamable HTTP на `127.0.0.1:8765`), `api` (`uvicorn app.main:app` на :8080)
и `sync` (`app.eva.sync --interval 300`, профиль `sync`). Все читают
`!env/maxi-eva.env` и монтируют `./data:/app/data`.

## Сборка через Make

```bash
make venv       # создать .venv
make install    # установить зависимости
make test       # запустить тесты
make run        # FastAPI endpoint
make mcp        # MCP-сервер (порт 8765)
make bot        # локальный раннер бота
make check-eva  # smoke-проверка EvaTeam API
make check-bot  # предстартовая проверка бота (бэкенд + тестовый поиск)
make sync       # выгрузка Eva API один раз
make sync-loop  # цикл выгрузки Eva API
make bench      # нагрузочный тест
make docker-up  # docker compose up (bot, mcp, api, sync)
```

## Конфигурация

Секреты и настройки — в `!env/maxi-eva.env` (шаблон: `.env.example`).
Каталог `!env/` исключён из git и Docker-контекста; не коммитить секреты и
не логировать токены. Подробная документация проекта — в Obsidian-vault:
`01-PROJECTS/Maxi-Eva/`.
