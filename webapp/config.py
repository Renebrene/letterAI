"""Конфигурация веб-приложения letterAI."""
import os
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
WEBAPP_DIR = BASE_DIR / "webapp"
DATA_DIR = WEBAPP_DIR / "data"
STORAGE_DIR = WEBAPP_DIR / "storage"
ATTACHMENTS_DIR = STORAGE_DIR / "attachments"
THUMBS_DIR = STORAGE_DIR / "thumbs"
DB_PATH = Path(os.getenv("LETTERAI_DB", str(DATA_DIR / "letterai.db")))

# Ночной бэкап: снимок БД + зеркало вложений, хранение снимков БД — 7 дней
BACKUP_DIR = Path(os.getenv("LETTERAI_BACKUP_DIR", str(WEBAPP_DIR / "backups")))
BACKUP_HOUR = 3
BACKUP_RETENTION_DAYS = 7

# Письма начиная с этой даты (включительно)
SINCE_DATE = date.fromisoformat(os.getenv("LETTERAI_SINCE", "2026-09-01"))

# Периодичность фоновой синхронизации
SYNC_INTERVAL_MIN = int(os.getenv("LETTERAI_SYNC_MIN", "15"))
# Максимальный размер одного вложения, МБ (0 = без ограничения)
MAX_ATTACHMENT_MB = int(os.getenv("LETTERAI_MAX_ATTACHMENT_MB", "300"))

OLLAMA_URL = os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
MODEL_EMAIL = os.getenv("LETTERAI_MODEL", "qwen3.5:9b")
MODEL_THREAD = os.getenv("LETTERAI_THREAD_MODEL", "qwen3.5:9b")
MODEL_THREAD_DEEP = os.getenv("LETTERAI_THREAD_MODEL_DEEP", "deepseek-r1:14b")

HOST = os.getenv("LETTERAI_HOST", "127.0.0.1")
PORT = int(os.getenv("LETTERAI_PORT", "8765"))

# Папки: INBOX — только верхний уровень; «экраны» — вместе с подпапками,
# кроме служебной «ы»; «Отправленные» — наши ответы и исходящие письма.
INBOX_FOLDER = "INBOX"
SENT_FOLDER = os.getenv("LETTERAI_SENT_FOLDER", "Отправленные")
SCREEN_ROOT = "экраны"
EXCLUDED_FOLDERS = {"экраны/ы"}

# Напоминания показываем только из этих папок (вместе с подпапками)
# и только для писем от этих доменов.
REMINDER_FOLDERS = (INBOX_FOLDER, SCREEN_ROOT)
REMINDER_DOMAINS = ("albion.su",)
