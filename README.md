# letterAI

Веб-приложение для работы с почтой Mail.ru: синхронизация писем, выжимки, новости,
адреса, напоминания, умный поиск, PWA и полная загрузка архива почты на диск.

## Стек

- Python 3 + FastAPI + Uvicorn
- SQLite (WAL): основная база `webapp/data/letterai.db`
- Vanilla JS/CSS без сборщика: `webapp/static/`
- Локальная модель Ollama (по умолчанию `qwen3.5:9b`) для анализа писем
- IMAP Mail.ru только на чтение (`BODY.PEEK`, ничего не помечается и не удаляется)

## Запуск

```bash
./run_webapp.sh          # http://127.0.0.1:8765
```

Зависимости ставятся на лету через `uv`; при отсутствии сети используйте
`UV_OFFLINE=1`.

## Структура

```
webapp/            основное приложение
  app.py           FastAPI: API и статика
  db.py            схема SQLite, запросы, умный поиск
  digest.py        выжимки, новости, адреса
  analyzer.py      анализ писем и цепочек через Ollama
  imap_sync.py     синхронизация почты (с SINCE_DATE)
  workers.py       фоновые потоки: синк, анализ, ссылки, бэкап
  static/          интерфейс (index.html, app.js, styles.css, PWA)
archive/           модуль «Архив»: полная загрузка почты на диск
  config.py        диск, лимиты, режимы
  db.py            своя база archive.db (папки, письма, вложения)
  sync.py          двухфазная загрузка с чекпоинтами
  api.py           /api/archive/*
tools/             вспомогательные скрипты (IMAP, разбор писем, таблицы)
run_webapp.sh      запуск приложения
```

## Модуль «Архив»

Качает **всю** почту Mail.ru (все папки, без ограничения даты) на внешний диск.

- Расположение: `/media/alexice/TEST/letterAI-archive/` (`LETTERAI_ARCHIVE_DIR`)
  - `data/archive.db` — метаданные и тексты
  - `raw/` — сырые `.eml` по папкам (для крупных писем — усечённые `.partial.eml` с текстом)
  - `attachments/` — вложения отдельными файлами
- Режим «сначала тексты»: заголовки всех писем → тексты → вложения крупных писем
  отдельной докачкой (кнопка в интерфейсе).
- Вложения крупнее 15 МБ (`LETTERAI_ARCHIVE_MAX_ATTACHMENT_MB`) не дублируются на диск:
  они остаются внутри сырого `.eml`.
- Возобновляемость: чекпоинт по UID в каждой папке; прерванная загрузка продолжается.
- Автозапуск при старте приложения (`LETTERAI_ARCHIVE_AUTOSTART=0` отключает).
- Спам, корзина и черновики скачиваются, но помечены классом папки.
- Исследование структуры писем и план разбора: `archive/SURVEY.md`.

API: `GET /api/archive/status`, `GET /api/archive/messages`,
`GET /api/archive/message/{id}`, `POST /api/archive/sync`,
`POST /api/archive/stop`, `POST /api/archive/backfill`.

## Конфигурация

Переменные окружения: `LETTERAI_DB`, `LETTERAI_SINCE`, `LETTERAI_SYNC_MIN`,
`LETTERAI_MAX_ATTACHMENT_MB`, `LETTERAI_MODEL`, `LETTERAI_HOST`, `LETTERAI_PORT`,
`LETTERAI_ARCHIVE_DIR`, `LETTERAI_ARCHIVE_AUTOSTART`,
`LETTERAI_ARCHIVE_MAX_ATTACHMENT_MB`, `OLLAMA_HOST`.

## Данные и секреты

`env/` (пароль приложения Mail.ru), базы, вложения и бэкапы в репозиторий не попадают
(`.gitignore`). Пароль IMAP хранится только локально в `env/parol.txt`.
