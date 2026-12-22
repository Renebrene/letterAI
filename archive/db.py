"""База модуля «Архив»: папки с чекпоиндами, письма, вложения.

Своя SQLite-база на диске TEST — независима от webapp/data/letterai.db.
Чекпоинты (folders.last_uid + uid_validity) позволяют прерывать и
возобновлять загрузку без повторной оплаты трафика.
"""
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_state (
  key TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS folders (
  name TEXT PRIMARY KEY,
  folder_class TEXT NOT NULL DEFAULT 'other',
  uid_validity INTEGER,
  last_uid INTEGER NOT NULL DEFAULT 0,
  total_uids INTEGER NOT NULL DEFAULT 0,
  downloaded INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'pending',
  error TEXT,
  synced_at TEXT
);

CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  folder TEXT NOT NULL,
  uid INTEGER NOT NULL,
  message_id TEXT,
  dedup_hash TEXT NOT NULL,
  subject TEXT,
  date_iso TEXT,
  from_name TEXT,
  from_email TEXT,
  to_addrs TEXT,
  cc_addrs TEXT,
  in_reply_to TEXT,
  body_text TEXT,
  snippet TEXT,
  size_bytes INTEGER,
  flags TEXT,
  has_attachments INTEGER NOT NULL DEFAULT 0,
  list_unsubscribe INTEGER NOT NULL DEFAULT 0,
  is_sent INTEGER NOT NULL DEFAULT 0,
  raw_path TEXT,
  -- сколько содержимого скачано: headers (только заголовки) |
  -- text (заголовки + текст без вложений) | full (полный .eml + вложения)
  content_state TEXT NOT NULL DEFAULT 'full',
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(folder, uid)
);

CREATE INDEX IF NOT EXISTS idx_msg_date ON messages(date_iso);
CREATE INDEX IF NOT EXISTS idx_msg_dedup ON messages(dedup_hash);
CREATE INDEX IF NOT EXISTS idx_msg_from ON messages(from_email);
CREATE INDEX IF NOT EXISTS idx_msg_folder ON messages(folder);

CREATE TABLE IF NOT EXISTS attachments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  filename TEXT,
  content_type TEXT,
  size_bytes INTEGER,
  storage_path TEXT,
  skipped INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_att_message ON attachments(message_id);
"""


def get_conn() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(config.DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        # миграция для уже созданной базы
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(messages)")}
        if "content_state" not in cols:
            conn.execute("ALTER TABLE messages ADD COLUMN content_state "
                         "TEXT NOT NULL DEFAULT 'full'")
        conn.commit()


# ---------- sync_state ----------

def state_get(key: str, default: str | None = None) -> str | None:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM sync_state WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def state_set(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO sync_state(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        conn.commit()


# ---------- папки ----------

def folders_list() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT f.*, "
            "(SELECT COUNT(*) FROM messages m WHERE m.folder=f.name AND m.content_state='headers') AS n_headers, "
            "(SELECT COUNT(*) FROM messages m WHERE m.folder=f.name AND m.content_state='text') AS n_text, "
            "(SELECT COUNT(*) FROM messages m WHERE m.folder=f.name AND m.content_state='full') AS n_full "
            "FROM folders f ORDER BY "
            "CASE WHEN f.name='INBOX' THEN 0 WHEN f.folder_class='sent' THEN 1 ELSE 2 END, "
            "f.name"
        ).fetchall()
    return [dict(row) for row in rows]


def folders_pending() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM folders WHERE status NOT IN ('done', 'error') ORDER BY "
            "CASE WHEN name='INBOX' THEN 0 WHEN folder_class='sent' THEN 1 ELSE 2 END, "
            "name"
        ).fetchall()
    return [dict(row) for row in rows]


def folder_upsert(name: str, folder_class: str, total_uids: int = 0) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO folders(name, folder_class, total_uids) VALUES(?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET folder_class=excluded.folder_class, "
            "total_uids=excluded.total_uids",
            (name, folder_class, total_uids),
        )
        conn.commit()


def folder_update(name: str, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{key}=?" for key in fields)
    with get_conn() as conn:
        conn.execute(f"UPDATE folders SET {cols} WHERE name=?", (*fields.values(), name))
        conn.commit()


def folders_stats() -> dict:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS folders, "
            "COALESCE(SUM(downloaded), 0) AS downloaded, "
            "COALESCE(SUM(total_uids), 0) AS total, "
            "COALESCE(SUM(CASE WHEN status='done' THEN 1 ELSE 0 END), 0) AS done "
            "FROM folders"
        ).fetchone()
        msgs = conn.execute(
            "SELECT COUNT(*) AS n, MIN(date_iso) AS first, MAX(date_iso) AS last "
            "FROM messages"
        ).fetchone()
        atts = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(size_bytes), 0) AS bytes "
            "FROM attachments"
        ).fetchone()
    return {
        "folders": row["folders"],
        "folders_done": row["done"],
        "downloaded_uids": row["downloaded"],
        "total_uids": row["total"],
        "messages": msgs["n"],
        "first_date": msgs["first"],
        "last_date": msgs["last"],
        "attachments": atts["n"],
        "attachment_bytes": atts["bytes"],
    }


# ---------- письма ----------

def find_by_hash(dedup_hash: str) -> int | None:
    """Существует ли уже такое письмо (дедуп между папками)."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM messages WHERE dedup_hash=? LIMIT 1", (dedup_hash,)
        ).fetchone()
    return row["id"] if row else None


def insert_message(data: dict) -> tuple[int, bool]:
    """Вставляет письмо. Возвращает (id, created). Дубль по (folder, uid) не создаётся."""
    cols = ", ".join(data.keys())
    marks = ", ".join("?" for _ in data)
    with get_conn() as conn:
        try:
            cur = conn.execute(
                f"INSERT INTO messages({cols}) VALUES({marks})", tuple(data.values())
            )
            conn.commit()
            return cur.lastrowid, True
        except sqlite3.IntegrityError:
            row = conn.execute(
                "SELECT id FROM messages WHERE folder=? AND uid=?",
                (data.get("folder"), data.get("uid")),
            ).fetchone()
            if row:
                return row["id"], False
            raise


def insert_attachment(message_id: int, filename: str, content_type: str,
                      size_bytes: int, storage_path: str | None, skipped: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO attachments(message_id, filename, content_type, size_bytes, "
            "storage_path, skipped) VALUES(?, ?, ?, ?, ?, ?)",
            (message_id, filename, content_type, size_bytes, storage_path, skipped),
        )
        conn.commit()


# ---------- содержимое письма: заголовки → текст → полное ----------

def headers_pending(folder: str) -> list[dict]:
    """Письма папки, у которых скачаны только заголовки (нужен текст)."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, uid, size_bytes, message_id FROM messages "
            "WHERE folder=? AND content_state='headers' ORDER BY uid",
            (folder,),
        ).fetchall()
    return [dict(row) for row in rows]


def message_state(folder: str, uid: int) -> str | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT content_state FROM messages WHERE folder=? AND uid=?",
            (folder, uid),
        ).fetchone()
    return row["content_state"] if row else None


def update_message_content(row_id: int, **fields) -> None:
    """Обновляет содержимое письма. row_id — первичный ключ messages.id;
    имя параметра отличается от поля message_id, чтобы не было конфликта kwargs."""
    if not fields:
        return
    cols = ", ".join(f"{key}=?" for key in fields)
    with get_conn() as conn:
        conn.execute(f"UPDATE messages SET {cols} WHERE id=?",
                     (*fields.values(), row_id))
        conn.commit()


def update_message_sizes(folder: str, sizes: dict[int, int]) -> None:
    """Массово уточняет size_bytes после заголовочного прохода."""
    if not sizes:
        return
    with get_conn() as conn:
        conn.executemany(
            "UPDATE messages SET size_bytes=? WHERE folder=? AND uid=?",
            [(size, folder, uid) for uid, size in sizes.items()],
        )
        conn.commit()


def content_stats() -> dict:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT content_state, COUNT(*) AS n FROM messages GROUP BY content_state"
        ).fetchall()
    return {row["content_state"]: row["n"] for row in rows}


def folder_message_count(folder: str) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE folder=?", (folder,)
        ).fetchone()
    return row["n"] if row else 0


def recent_messages(folder: str = "", q: str = "", limit: int = 30) -> list[dict]:
    """Последние скачанные письма (для предпросмотра во вкладке «Архив»)."""
    where, params = [], []
    if folder:
        where.append("folder=?")
        params.append(folder)
    if q:
        like = f"%{q}%"
        where.append("(subject LIKE ? OR from_email LIKE ? OR body_text LIKE ?)")
        params.extend([like, like, like])
    sql = ("SELECT id, folder, uid, subject, date_iso, from_email, from_name, "
           "snippet, content_state, size_bytes, has_attachments, raw_path "
           "FROM messages")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY date_iso DESC LIMIT ?"
    params.append(max(1, min(int(limit or 30), 200)))
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def partial_messages(limit: int = 1000) -> list[dict]:
    """Крупные письма, у которых скачан только текст (вложения ждут докачки)."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, folder, uid, size_bytes FROM messages "
            "WHERE content_state='text' ORDER BY size_bytes ASC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def message_detail(message_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["attachments"] = [
            dict(att) for att in conn.execute(
                "SELECT id, filename, content_type, size_bytes, storage_path, skipped "
                "FROM attachments WHERE message_id=? ORDER BY id", (message_id,)
            ).fetchall()
        ]
    return data
