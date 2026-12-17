# Maxi-Eva — бот Mattermost для поиска по базе знаний

Сервис интеграции Mattermost с корпоративной базой знаний EvaTeam: бот
принимает запросы в личных сообщениях и командных каналах, ищет документы
по коду, названию, тегам и тексту и отвечает карточками со ссылками и
сниппетами.

Пока вместо EvaTeam используется фейковая база знаний — Markdown-файлы в
`data/kb/` с frontmatter (`code`, `title`, `tags`, `updated`). Слой Eva
изолирован в `app/eva/`: позже `fake_store.py`/`search.py` заменяются на
реальный JSON-RPC-клиент `client.py`.

## Возможности

- HTTP endpoint `/integrations/mattermost/eva-search` для slash-команды
  `/eva` (FastAPI).
- MCP-сервер (`app/mcp_server.py`) между Mattermost-ботом и поиском по
  базе знаний: инструменты `search_eva`, `answer_eva_question`, `health_eva`;
  транспорт Streamable HTTP (`http://127.0.0.1:8765/mcp`) или stdio.
- MCP-клиент бота (`app/mcp_client.py`): при `MCP_ENABLED=true` поиск идёт
  через MCP-сервер, который сейчас работает поверх фейковой базы `data/kb/`,
  а позже будет подключать локальную модель/EvaTeam API.
- Локальный раннер `app.runner`: ответы в DM и канальных упоминаниях через
  Mattermost REST API v4 (`POST /api/v4/posts`), транспорт `polling` или
  `websocket`.
- Поиск по фейковой базе знаний (`data/kb/*.md`): код документа, название,
  теги, текст; сниппеты и ранжирование.
- Ответы с `attachments`, упоминание автора в канале, ответ в ветку.
- Асинхронный TTL-кэш с singleflight и очередь фоновых задач.
- Тесты `pytest`, Dockerfile, Makefile и GitHub Actions CI.

## Структура

```text
app/
├── main.py                 # FastAPI: /healthz и endpoint slash-команды
├── config.py               # настройки из !env/maxi-eva.env
├── cache.py                # async TTL-кэш + singleflight
├── tasks.py                # bounded очередь фоновых задач
├── formatting.py           # Markdown/attachments для Mattermost
├── mattermost/
│   ├── verify.py           # проверка токена slash-команды
│   ├── payload.py          # разбор payload
│   ├── client.py           # async REST API v4
│   └── websocket.py        # заготовка WS-клиента (этап 2)
└── eva/
    ├── fake_store.py       # загрузка Markdown-базы
    ├── search.py           # поиск по коду/названию/тегам/тексту
    └── client.py           # заглушка будущего Eva API клиента
data/kb/                    # фейковые документы DOC-000101..DOC-000105
scripts/check_mattermost.py # проверка API и отправка тестового сообщения
tests/                      # pytest
!env/maxi-eva.env           # секреты (в .gitignore)
```

## Запуск

```bash
cd ~/Desktop/python_progects/maxi-eva
uv venv .venv
uv pip install -r requirements.txt
source .venv/bin/activate

# проверка API Mattermost (токен берётся из !env/maxi-eva.env)
python scripts/check_mattermost.py
python scripts/check_mattermost.py --channel-id <channel_id> --post "Проверка API"

# тесты
pytest

# MCP-сервер для взаимодействия бота с поиском по базе знаний
.venv/bin/python -m app.mcp_server --transport streamable-http --host 127.0.0.1 --port 8765

# локальный запуск сервиса (HTTP endpoint для slash-команды)
uvicorn app.main:app --host 127.0.0.1 --port 8080

# локальный запуск слушателя сообщений (WebSocket + ответы через REST API)
.venv/bin/python -m app.runner

# нагрузочный тест: несколько пользователей одновременно в разных чатах
.venv/bin/python scripts/concurrency_benchmark.py
```

При `MCP_ENABLED=true` (см. `.env.example`/`!env/maxi-eva.env`) бот и
HTTP-endpoint вызывают MCP-сервер по `MCP_URL`. Если `MCP_ENABLED=false`,
используется прямой поиск `app/eva/search.py` (удобно для unit-тестов).
MCP-сервер также можно запустить в stdio-режиме:
`python -m app.mcp_server --transport stdio`.

В режиме `.venv/bin/python -m app.runner` бот отвечает:
- на любое сообщение в личных сообщениях (DM) боту;
- в каналах — на упоминание `@ainton` или сообщение, начинающееся с `/eva`,
  `!eva` или `eva`.

Ответ публикуется от имени бота через `POST /api/v4/posts`.
В DM бот отвечает обычным сообщением в диалог, в каналах — в тот же канал
и упоминает автора (`@username`), а если сообщение было в ветке — отвечает
в ту же ветку.

Для работы в командном канале бота нужно пригласить в команду и канал
Mattermost (сейчас бот не состоит ни в одной команде и видит только свои
DM). После приглашения polling автоматически появляет новый канал в
`/api/v4/users/me/channels`. В канале бот срабатывает на упоминание
`@<bot_username>` или сообщение, начинающееся с `/eva`, `!eva`, `eva`.
Дополнительно можно указать `MATTERMOST_CHANNEL_ID` для опроса конкретного
канала.

Транспорт задаётся `MATTERMOST_TRANSPORT`:
- `polling` (по умолчанию) — опрос REST API (`/users/me/channels` и
  `/channels/{id}/posts`) каждые `MATTERMOST_POLL_INTERVAL` секунд. Работает
  без входящего HTTP и без WebSocket.
- `websocket` — слушать события `posted` через `/api/v4/websocket`. На
  `talks-dev.maxidom.ru` этот вариант сейчас получает HTTP 400 от CORS
  (`AllowCorsFrom`), пока администратор не добавит разрешённый origin.

Проверка slash-команды локально:

```bash
curl -sS -X POST http://127.0.0.1:8080/integrations/mattermost/eva-search \
  -d "command=/eva" \
  -d "text=регламент отпусков" \
  -d "token=dev-local-token" \
  -d "user_name=test" | python -m json.tool
```

После получения доступа к Mattermost: создать slash-команду `/eva` с
Request URL, указывающим на `/integrations/mattermost/eva-search`, и
прописать её токен в `MATTERMOST_COMMAND_TOKEN`. Если URL сервиса
внутренний, на сервере Mattermost должен быть разрешён доступ к нему
(trusted internal connection / AllowUntrustedInternalConnections).

## Сборка и запуск в Docker

```bash
# собрать образ
make docker-build
# или: docker build -t maxi-eva:local .

# запустить HTTP-сервис (slash endpoint)
make docker-run
# или: docker run --rm -p 8080:8080 --env-file !env/maxi-eva.env maxi-eva:local
```

Для запуска раннера в контейнере замените команду:

```bash
docker run --rm --env-file !env/maxi-eva.env maxi-eva:local \
  python -m app.runner
```

MCP-сервер при необходимости запускается отдельным контейнером:

```bash
docker run --rm -p 8765:8765 --env-file !env/maxi-eva.env maxi-eva:local \
  python -m app.mcp_server --transport streamable-http --host 0.0.0.0 --port 8765
```

## Сборка через Make

```bash
make venv       # создать .venv
make install    # установить зависимости
make test       # запустить тесты
make run        # FastAPI endpoint
make mcp        # MCP-сервер (порт 8765)
make bot        # локальный раннер бота
make bench      # нагрузочный тест одновременных запросов/чатов
make docker-build
```

В GitHub Actions (`.github/workflows/ci.yml`) на каждый push/PR запускаются
тесты и сборка Docker-образа.

## Конфигурация

Секреты и настройки — в `!env/maxi-eva.env` (шаблон: `.env.example`).
Каталог `!env/` исключён из git и Docker-контекста; не коммитить секреты и
не логировать токены.
