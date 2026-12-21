"""Конфигурация модуля «Архив»: куда и как качаем полную почту Mail.ru."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent  # корень репозитория

# Диск TEST — большой объём под сырой архив (переопределяется LETTERAI_ARCHIVE_DIR)
ARCHIVE_ROOT = Path(
    os.getenv("LETTERAI_ARCHIVE_DIR", "/media/alexice/TEST/letterAI-archive")
)
DATA_DIR = ARCHIVE_ROOT / "data"
DB_PATH = DATA_DIR / "archive.db"
RAW_DIR = ARCHIVE_ROOT / "raw"
ATTACHMENTS_DIR = ARCHIVE_ROOT / "attachments"

# Вложения крупнее лимита — сохраняем только метаданные:
# полный .eml всё равно лежит в raw/, значит ничего не теряется.
ATTACHMENT_MAX_MB = int(os.getenv("LETTERAI_ARCHIVE_MAX_ATTACHMENT_MB", "15"))

# Автозапуск загрузки при старте приложения (0 — только по кнопке)
AUTOSTART = os.getenv("LETTERAI_ARCHIVE_AUTOSTART", "1") != "0"

BATCH_SIZE = 20           # писем в одном FETCH тела — щадящий режим против троттлинга
HEADERS_BATCH = 100       # заголовков за один FETCH при лёгком проходе
BATCH_PAUSE_SEC = 0.5     # пауза между пачками
IMAP_TIMEOUT_SEC = 600   # таймаут сокета: медленный канал не должен рвать большие письма
RETRY_PAUSE_SEC = 10      # пауза при обрыве связи
MAX_CONNECTION_RETRIES = 30
MAX_FOLDER_ATTEMPTS = 3   # попыток на папку, прежде чем пометить ошибкой

# Два режима загрузки содержимого:
#   письмо ≤ FULL_MAX_KB      → качаем целиком (.eml + вложения);
#   письмо >  FULL_MAX_KB     → качаем заголовки + первые PARTIAL_TEXT_KB тела
#                               (текст письма), вложения — отдельной докачкой.
FULL_MAX_KB = 200
PARTIAL_TEXT_KB = 256
