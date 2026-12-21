"""SQLite-хранилище веб-приложения letterAI."""
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from . import config
from .utils import (
    SIGNAL_LABELS, detect_signals, email_signal_text, is_relevant_email, json_loads,
    match_signal_types, normalize_message_id, normalize_signal_type, now_iso,
    parse_date_filter, parse_smart_query, short_domain, signal_labels,
    signal_types_csv, stem_term,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder TEXT NOT NULL,
    uid TEXT NOT NULL,
    message_id TEXT,
    in_reply_to TEXT,
    refs TEXT,
    thread_key TEXT NOT NULL,
    subject TEXT,
    from_name TEXT,
    from_email TEXT,
    to_addrs TEXT,
    cc_addrs TEXT,
    date_iso TEXT,
    date_display TEXT,
    body_text TEXT,
    body_html TEXT,
    snippet TEXT,
    is_sent INTEGER DEFAULT 0,
    has_attachments INTEGER DEFAULT 0,
    attachment_count INTEGER DEFAULT 0,
    link_count INTEGER DEFAULT 0,
    signals TEXT,
    signal_types TEXT DEFAULT '',
    analysis_status TEXT DEFAULT 'pending',
    analysis_error TEXT,
    analysis_attempts INTEGER DEFAULT 0,
    summary TEXT,
    category TEXT,
    client TEXT,
    brand TEXT,
    campaign TEXT,
    manager TEXT,
    planned_start TEXT,
    planned_end TEXT,
    key_points TEXT,
    action TEXT,
    confidence REAL,
    search_text TEXT,
    analyzed_at TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(folder, uid)
);

CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email_id INTEGER NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
    filename TEXT,
    content_type TEXT,
    size INTEGER,
    path TEXT,
    is_inline INTEGER DEFAULT 0,
    kind TEXT,
    created_at TEXT,
    UNIQUE(email_id, filename, size)
);

CREATE TABLE IF NOT EXISTS links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email_id INTEGER NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    domain TEXT,
    description TEXT,
    status TEXT DEFAULT 'unchecked',
    http_code INTEGER,
    final_url TEXT,
    error TEXT,
    checked_at TEXT,
    UNIQUE(email_id, url)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email_id INTEGER NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
    title TEXT,
    event_date TEXT,
    event_type TEXT,
    description TEXT,
    created_at TEXT,
    UNIQUE(email_id, title, event_date, event_type)
);

CREATE TABLE IF NOT EXISTS thread_summaries (
    thread_key TEXT PRIMARY KEY,
    summary TEXT,
    timeline TEXT,
    decisions TEXT,
    open_questions TEXT,
    next_actions TEXT,
    key_dates TEXT,
    replies_analysis TEXT,
    signals TEXT,
    model TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS url_checks (
    url TEXT PRIMARY KEY,
    status TEXT,
    http_code INTEGER,
    final_url TEXT,
    error TEXT,
    checked_at TEXT
);

CREATE TABLE IF NOT EXISTS sync_state (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS ui_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS push_subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint TEXT NOT NULL UNIQUE,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    user_agent TEXT,
    created_at TEXT,
    last_seen_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_emails_date ON emails(date_iso);
CREATE INDEX IF NOT EXISTS idx_emails_thread ON emails(thread_key);
CREATE INDEX IF NOT EXISTS idx_emails_analysis ON emails(analysis_status);
CREATE INDEX IF NOT EXISTS idx_emails_client ON emails(client);
CREATE INDEX IF NOT EXISTS idx_emails_manager ON emails(manager);
CREATE INDEX IF NOT EXISTS idx_emails_from ON emails(from_email);
CREATE INDEX IF NOT EXISTS idx_emails_brand ON emails(brand);
CREATE INDEX IF NOT EXISTS idx_emails_folder ON emails(folder);
CREATE INDEX IF NOT EXISTS idx_links_status ON links(status);
CREATE INDEX IF NOT EXISTS idx_links_url ON links(url);
CREATE INDEX IF NOT EXISTS idx_events_date ON events(event_date);
"""

# Миграции для уже существующей БД (ALTER TABLE ... ADD COLUMN).
MIGRATIONS = [
    ("emails", "is_sent", "ALTER TABLE emails ADD COLUMN is_sent INTEGER DEFAULT 0"),
    ("emails", "signals", "ALTER TABLE emails ADD COLUMN signals TEXT"),
    ("emails", "signal_types", "ALTER TABLE emails ADD COLUMN signal_types TEXT DEFAULT ''"),
    ("thread_summaries", "replies_analysis",
     "ALTER TABLE thread_summaries ADD COLUMN replies_analysis TEXT"),
    ("thread_summaries", "signals", "ALTER TABLE thread_summaries ADD COLUMN signals TEXT"),
]


def _apply_migrations(conn: sqlite3.Connection) -> None:
    for table, column, ddl in MIGRATIONS:
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            conn.execute(ddl)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_emails_sent ON emails(is_sent)")
    conn.commit()


def _lower_ru(value) -> str:
    """lower() с кириллицей: встроенный SQLite lower() работает только с ASCII."""
    return (value or "").lower() if isinstance(value, str) else ""


def get_conn() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.create_function("lower_ru", 1, _lower_ru, deterministic=True)
    return conn


def init_db() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
    config.THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        _apply_migrations(conn)
        conn.execute("UPDATE emails SET analysis_status='pending' WHERE analysis_status='running'")
        conn.execute("UPDATE links SET status='unchecked' WHERE status='checking'")
        conn.commit()


def backup_database(dest_path) -> str:
    """Онлайн-снимок БД через backup API SQLite (без остановки приложения)."""
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    source = get_conn()
    target = sqlite3.connect(str(dest))
    try:
        source.backup(target)
        target.commit()
    finally:
        target.close()
        source.close()
    return str(dest)


def backfill_signals() -> int:
    """Проставляет эвристические сигналы письмам, у которых их ещё нет."""
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT * FROM emails
               WHERE signals IS NULL OR signals='' OR signals='[]'
                  OR signal_types IS NULL OR signal_types=''"""
        ).fetchall()
        updated = 0
        for row in rows:
            data = dict(row)
            signals = detect_signals(
                email_signal_text(data.get("subject"), data.get("body_text"), data.get("is_sent"))
            )
            if not signals:
                continue
            data["signals"] = signals
            data["signal_types"] = signal_types_csv(signals)
            conn.execute(
                "UPDATE emails SET signals=?, signal_types=?, search_text=? WHERE id=?",
                (
                    json.dumps(signals, ensure_ascii=False),
                    data["signal_types"],
                    _search_text(data),
                    data["id"],
                ),
            )
            updated += 1
        conn.commit()
    return updated


def refresh_sent_signals() -> int:
    """Пересчитывает сигналы «Отправленные» только по нашему тексту ответа (без цитат)."""
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM emails WHERE is_sent=1").fetchall()
        updated = 0
        for row in rows:
            data = dict(row)
            signals = detect_signals(
                email_signal_text(data.get("subject"), data.get("body_text"), 1)
            )
            new_json = json.dumps(signals, ensure_ascii=False) if signals else ""
            new_types = signal_types_csv(signals)
            if (data.get("signals") or "") == new_json and (data.get("signal_types") or "") == new_types:
                continue
            data["signals"] = signals
            data["signal_types"] = new_types
            conn.execute(
                "UPDATE emails SET signals=?, signal_types=?, search_text=? WHERE id=?",
                (new_json, new_types, _search_text(data), data["id"]),
            )
            updated += 1
        conn.commit()
    return updated


def _incoming_link_sets(conn) -> tuple[set[str], set[str]]:
    """thread_key всех входящих и их Message-ID — для связи «Отправленные» с полученными."""
    thread_keys: set[str] = set()
    message_ids: set[str] = set()
    for row in conn.execute(
        "SELECT thread_key, message_id FROM emails WHERE is_sent=0"
    ):
        if row["thread_key"]:
            thread_keys.add(row["thread_key"])
        mid = normalize_message_id(row["message_id"])
        if mid:
            message_ids.add(mid)
    return thread_keys, message_ids


def backfill_relevance() -> dict[str, int]:
    """Пропускает нерелевантные письма (см. utils.is_relevant_email).

    pending -> skipped для писем не по правилам; skipped -> pending для
    отправленных, которые стали связаны с входящими (или поставлены вручную).
    """
    skipped = 0
    restored = 0
    with get_conn() as conn:
        thread_keys, message_ids = _incoming_link_sets(conn)
        now = now_iso()
        rows = conn.execute(
            "SELECT * FROM emails WHERE analysis_status IN ('pending','skipped')"
        ).fetchall()
        for row in rows:
            data = dict(row)
            relevant = is_relevant_email(data, thread_keys, message_ids)
            if data["analysis_status"] == "pending" and not relevant:
                conn.execute(
                    "UPDATE emails SET analysis_status='skipped', analysis_error=NULL,"
                    " updated_at=? WHERE id=?",
                    (now, data["id"]),
                )
                skipped += 1
            elif data["analysis_status"] == "skipped" and relevant:
                conn.execute(
                    "UPDATE emails SET analysis_status='pending', analysis_error=NULL,"
                    " updated_at=? WHERE id=?",
                    (now, data["id"]),
                )
                restored += 1
        conn.commit()
    return {"skipped": skipped, "restored": restored}


def get_ui_state(key: str = "default") -> dict:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM ui_state WHERE key=?", (key,)).fetchone()
    return json_loads(row["value"], {}) if row else {}


def save_ui_state(value: dict, key: str = "default") -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO ui_state (key, value, updated_at) VALUES (?,?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
            (key, json.dumps(value or {}, ensure_ascii=False), now_iso()),
        )
        conn.commit()


def add_push_subscription(endpoint: str, p256dh: str, auth: str, user_agent: str = "") -> None:
    now = now_iso()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO push_subscriptions (endpoint, p256dh, auth, user_agent, created_at, last_seen_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(endpoint) DO UPDATE SET
                 p256dh=excluded.p256dh, auth=excluded.auth,
                 user_agent=excluded.user_agent, last_seen_at=excluded.last_seen_at""",
            (endpoint, p256dh, auth, user_agent[:300], now, now),
        )
        conn.commit()


def remove_push_subscription(endpoint: str) -> int:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM push_subscriptions WHERE endpoint=?", (endpoint,))
        conn.commit()
        return cur.rowcount


def list_push_subscriptions() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM push_subscriptions ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def _search_text(data: dict) -> str:
    signals = data.get("signals")
    if isinstance(signals, str):
        signals = json_loads(signals, [])
    parts = [
        data.get("subject"), data.get("from_name"), data.get("from_email"),
        data.get("to_addrs"), data.get("body_text"), data.get("summary"),
        data.get("client"), data.get("brand"), data.get("campaign"),
        data.get("manager"), data.get("category"),
        data.get("signal_types"), signal_labels(signals),
        json.dumps(signals, ensure_ascii=False) if signals else "",
    ]
    value = "\n".join(str(p or "") for p in parts)
    return value.lower()[:40000]


def upsert_email(data: dict) -> tuple[int, bool]:
    """Вставляет письмо или обновляет «сырые» поля. Возвращает (id, создано)."""
    now = now_iso()
    signals = data.get("signals") or []
    signals_json = json.dumps(signals, ensure_ascii=False) if signals else ""
    signal_types = data.get("signal_types") or signal_types_csv(signals)
    with get_conn() as conn:
        row = conn.execute(
            """SELECT id, analysis_status, summary, client, brand, campaign,
                      manager, category, signals, signal_types
               FROM emails WHERE folder=? AND uid=?""",
            (data["folder"], data["uid"]),
        ).fetchone()
        if row:
            email_id = row["id"]
            merged = dict(data)
            for key in ("summary", "client", "brand", "campaign", "manager", "category"):
                merged[key] = row[key]
            if row["signals"]:
                merged["signals"] = json_loads(row["signals"], [])
            if row["signal_types"]:
                merged["signal_types"] = row["signal_types"]
            conn.execute(
                """UPDATE emails SET message_id=?, in_reply_to=?, refs=?, thread_key=?,
                   subject=?, from_name=?, from_email=?, to_addrs=?, cc_addrs=?,
                   date_iso=?, date_display=?, body_text=?, body_html=?, snippet=?,
                   is_sent=?,
                   signals=CASE WHEN signals IS NULL OR signals='' THEN ? ELSE signals END,
                   signal_types=CASE WHEN signal_types IS NULL OR signal_types=''
                                     THEN ? ELSE signal_types END,
                   has_attachments=?, attachment_count=?, link_count=?,
                   search_text=?, updated_at=? WHERE id=?""",
                (
                    data.get("message_id"), data.get("in_reply_to"), data.get("refs"),
                    data.get("thread_key"), data.get("subject"), data.get("from_name"),
                    data.get("from_email"), data.get("to_addrs"), data.get("cc_addrs"),
                    data.get("date_iso"), data.get("date_display"),
                    data.get("body_text"), data.get("body_html"), data.get("snippet"),
                    int(bool(data.get("is_sent"))),
                    signals_json, signal_types,
                    int(bool(data.get("attachment_count"))),
                    data.get("attachment_count") or 0, data.get("link_count") or 0,
                    _search_text(merged), now, email_id,
                ),
            )
            conn.commit()
            return email_id, False

        cur = conn.execute(
            """INSERT INTO emails (
                folder, uid, message_id, in_reply_to, refs, thread_key, subject,
                from_name, from_email, to_addrs, cc_addrs, date_iso, date_display,
                body_text, body_html, snippet, is_sent, has_attachments, attachment_count,
                link_count, signals, signal_types, analysis_status, search_text,
                created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                data["folder"], data["uid"], data.get("message_id"),
                data.get("in_reply_to"), data.get("refs"), data["thread_key"],
                data.get("subject"), data.get("from_name"), data.get("from_email"),
                data.get("to_addrs"), data.get("cc_addrs"), data.get("date_iso"),
                data.get("date_display"), data.get("body_text"), data.get("body_html"),
                data.get("snippet"), int(bool(data.get("is_sent"))),
                int(bool(data.get("attachment_count"))),
                data.get("attachment_count") or 0, data.get("link_count") or 0,
                signals_json, signal_types,
                "pending", _search_text(data), now, now,
            ),
        )
        conn.commit()
        return int(cur.lastrowid), True


def update_email_counts(email_id: int, attachment_count: int, link_count: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE emails SET attachment_count=?, link_count=?, has_attachments=? WHERE id=?",
            (attachment_count, link_count, int(attachment_count > 0), email_id),
        )
        conn.commit()


def attachment_exists(email_id: int, filename: str, size: int) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM attachments WHERE email_id=? AND filename=? AND size=?",
            (email_id, filename, size),
        ).fetchone()
        return bool(row)


def insert_attachment(email_id: int, filename: str, content_type: str,
                      size: int, path: str | None, is_inline: bool, kind: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO attachments
               (email_id, filename, content_type, size, path, is_inline, kind, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (email_id, filename, content_type, size, path, int(is_inline), kind, now_iso()),
        )
        conn.commit()
        return cur.rowcount > 0


def insert_link(email_id: int, url: str, description: str = "") -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO links (email_id, url, domain, description, status)
               VALUES (?,?,?,?, 'unchecked')""",
            (email_id, url, short_domain(url), description),
        )
        conn.commit()
        return cur.rowcount > 0


def set_analysis_status(email_id: int, status: str, error: str | None = None) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE emails SET analysis_status=?, analysis_error=?, updated_at=? WHERE id=?",
            (status, error, now_iso(), email_id),
        )
        if status == "error":
            conn.execute(
                "UPDATE emails SET analysis_attempts=analysis_attempts+1 WHERE id=?",
                (email_id,),
            )
        conn.commit()


def reanalyze_email(email_id: int) -> None:
    with get_conn() as conn:
        conn.execute(
            """UPDATE emails SET analysis_status='pending', analysis_error='manual_queue',
               analysis_attempts=0, updated_at=? WHERE id=?""",
            (now_iso(), email_id),
        )
        conn.commit()


def save_analysis(email_id: int, result: dict) -> None:
    now = now_iso()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM emails WHERE id=?", (email_id,)).fetchone()
        if not row:
            return
        base = dict(row)
        base.update(result)
        sets = result.get("signals") or []
        signals_json = json.dumps(sets, ensure_ascii=False) if sets else ""
        base["signals"] = sets
        base["signal_types"] = result.get("signal_types") or signal_types_csv(sets)
        conn.execute(
            """UPDATE emails SET summary=?, category=?, client=?, brand=?, campaign=?,
               manager=?, planned_start=?, planned_end=?, key_points=?, action=?,
               confidence=?, signals=?, signal_types=?, search_text=?,
               analysis_status='done', analysis_error=NULL, analyzed_at=?, updated_at=?
               WHERE id=?""",
            (
                result.get("summary"), result.get("category"), result.get("client"),
                result.get("brand"), result.get("campaign"), result.get("manager"),
                result.get("planned_start"), result.get("planned_end"),
                json.dumps(result.get("key_points") or [], ensure_ascii=False),
                result.get("action"), result.get("confidence"),
                signals_json, base["signal_types"],
                _search_text(base), now, now, email_id,
            ),
        )
        conn.execute("DELETE FROM events WHERE email_id=?", (email_id,))
        for event in result.get("events") or []:
            event_date = event.get("date")
            title = (event.get("title") or "").strip()
            if not event_date or not title:
                continue
            conn.execute(
                """INSERT OR IGNORE INTO events
                   (email_id, title, event_date, event_type, description, created_at)
                   VALUES (?,?,?,?,?,?)""",
                (
                    email_id, title[:300], event_date,
                    (event.get("type") or "other")[:40],
                    (event.get("description") or "")[:1000], now,
                ),
            )
        conn.commit()


def _email_row(row: sqlite3.Row) -> dict:
    data = dict(row)
    data["key_points"] = json_loads(data.get("key_points"), [])
    data["signals"] = json_loads(data.get("signals"), [])
    data["is_sent"] = int(data.get("is_sent") or 0)
    return data


def get_email(email_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM emails WHERE id=?", (email_id,)).fetchone()
        if not row:
            return None
        data = _email_row(row)
        data["attachments"] = [dict(r) for r in conn.execute(
            "SELECT * FROM attachments WHERE email_id=? ORDER BY is_inline, filename", (email_id,)
        ).fetchall()]
        data["links"] = [dict(r) for r in conn.execute(
            "SELECT * FROM links WHERE email_id=? ORDER BY id", (email_id,)
        ).fetchall()]
        data["events"] = [dict(r) for r in conn.execute(
            "SELECT * FROM events WHERE email_id=? ORDER BY event_date, id", (email_id,)
        ).fetchall()]
        data["thread_count"] = conn.execute(
            "SELECT COUNT(*) FROM emails WHERE thread_key=?", (data["thread_key"],)
        ).fetchone()[0]
        data["thread"] = get_thread_messages(data["thread_key"], conn=conn)
        data["thread_summary"] = get_thread_summary(data["thread_key"], conn=conn)
        return data


def get_thread_messages(thread_key: str, conn: sqlite3.Connection | None = None) -> list[dict]:
    own = conn is None
    if own:
        conn = get_conn()
    try:
        rows = conn.execute(
            """SELECT id, subject, from_name, from_email, date_iso, date_display,
                      snippet, attachment_count, link_count, analysis_status,
                      client, brand, campaign, summary, is_sent, signal_types
               FROM emails WHERE thread_key=?
               ORDER BY COALESCE(date_iso,'') ASC, id ASC""",
            (thread_key,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        if own:
            conn.close()


def get_attachment(attachment_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM attachments WHERE id=?", (attachment_id,)).fetchone()
        return dict(row) if row else None


def get_link(link_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM links WHERE id=?", (link_id,)).fetchone()
        return dict(row) if row else None


def get_thread_summary(thread_key: str, conn: sqlite3.Connection | None = None) -> dict | None:
    own = conn is None
    if own:
        conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM thread_summaries WHERE thread_key=?", (thread_key,)
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        for key in ("timeline", "decisions", "open_questions", "next_actions",
                    "key_dates", "signals"):
            data[key] = json_loads(data.get(key), [])
        return data
    finally:
        if own:
            conn.close()


def save_thread_summary(thread_key: str, result: dict, model: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO thread_summaries
               (thread_key, summary, timeline, decisions, open_questions,
                next_actions, key_dates, replies_analysis, signals, model, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(thread_key) DO UPDATE SET
                 summary=excluded.summary, timeline=excluded.timeline,
                 decisions=excluded.decisions, open_questions=excluded.open_questions,
                 next_actions=excluded.next_actions, key_dates=excluded.key_dates,
                 replies_analysis=excluded.replies_analysis, signals=excluded.signals,
                 model=excluded.model, updated_at=excluded.updated_at""",
            (
                thread_key, result.get("summary"),
                json.dumps(result.get("timeline") or [], ensure_ascii=False),
                json.dumps(result.get("decisions") or [], ensure_ascii=False),
                json.dumps(result.get("open_questions") or [], ensure_ascii=False),
                json.dumps(result.get("next_actions") or [], ensure_ascii=False),
                json.dumps(result.get("key_dates") or [], ensure_ascii=False),
                result.get("replies_analysis") or "",
                json.dumps(result.get("signals") or [], ensure_ascii=False),
                model, now_iso(),
            ),
        )
        conn.commit()


def _like_escape(value: str) -> str:
    """Экранирует спецсимволы LIKE (используется с ESCAPE '\\')."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _smart_conditions(query: str, alias: str = "emails") -> tuple[list[str], list, dict]:
    """Разбирает умный запрос: операторы (от:, бренд:, дата:), "фразы", слова.

    Возвращает (SQL-условия, параметры, диапазон дат из запроса).
    Порядок параметров совпадает с порядком условий.
    """
    smart = parse_smart_query(query)
    conds: list[str] = []
    params: list = []

    def like(column: str, value: str) -> str:
        params.append(f"%{_like_escape(value.strip().lower())}%")
        return f"lower_ru(COALESCE({column},'')) LIKE ? ESCAPE '\\'"

    field_columns = {
        "from": (f"{alias}.from_email", f"{alias}.from_name"),
        "to": (f"{alias}.to_addrs", f"{alias}.cc_addrs"),
        "subject": (f"{alias}.subject",),
        "brand": (f"{alias}.brand",),
        "client": (f"{alias}.client",),
        "manager": (f"{alias}.manager",),
        "category": (f"{alias}.category",),
        "folder": (f"{alias}.folder",),
    }
    date_from = ""
    date_to = ""

    def add_date_bound(start: str, end: str) -> None:
        nonlocal date_from, date_to
        if start and (not date_from or start > date_from):
            date_from = start
        if end and (not date_to or end < date_to):
            date_to = end

    for name, values in smart["fields"].items():
        if name in ("date", "since", "until"):
            continue
        if name == "attachment":
            for value in values:
                params.append(f"%{_like_escape(value.strip().lower())}%")
                conds.append(
                    f"EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = {alias}.id"
                    " AND lower_ru(a.filename) LIKE ? ESCAPE '\\')"
                )
            continue
        if name == "signal":
            for value in values:
                types = match_signal_types(value)
                if types:
                    parts = []
                    for stype in types:
                        params.append(f"%,{_like_escape(stype)},%")
                        parts.append(
                            f"(',' || COALESCE({alias}.signal_types,'') || ',')"
                            " LIKE ? ESCAPE '\\'"
                        )
                    conds.append("(" + " OR ".join(parts) + ")")
                else:
                    conds.append(like(f"{alias}.search_text", value))
            continue
        columns = field_columns.get(name)
        if not columns:
            continue
        for value in values:
            if len(columns) == 1:
                conds.append(like(columns[0], value))
            else:
                parts = []
                for column in columns:
                    params.append(f"%{_like_escape(value.strip().lower())}%")
                    parts.append(f"lower_ru(COALESCE({column},'')) LIKE ? ESCAPE '\\'")
                conds.append("(" + " OR ".join(parts) + ")")

    # даты: дата:декабрь / дата:17.12 / с:01.12 / до:31.12
    for value in smart["fields"].get("date", []):
        add_date_bound(*parse_date_filter(value))
    for value in smart["fields"].get("since", []):
        add_date_bound(parse_date_filter(value)[0], "")
    for value in smart["fields"].get("until", []):
        add_date_bound("", parse_date_filter(value)[1])
    if date_from:
        conds.append(f"substr({alias}.date_iso,1,10) >= ?")
        params.append(date_from)
    if date_to:
        conds.append(f"substr({alias}.date_iso,1,10) <= ?")
        params.append(date_to)

    # слова: по основам слов в полном тексте (+ имена файлов), "фразы" — точные
    for term in smart["terms"]:
        stem = stem_term(term)
        if stem:
            text_cond = like(f"{alias}.search_text", stem)
            params.append(f"%{_like_escape(stem)}%")
            file_cond = (
                f"EXISTS (SELECT 1 FROM attachments a WHERE a.email_id = {alias}.id"
                " AND lower_ru(a.filename) LIKE ? ESCAPE '\\')"
            )
            conds.append(f"({text_cond} OR {file_cond})")
    for phrase in smart["phrases"]:
        conds.append(like(f"{alias}.search_text", phrase))

    return conds, params, {"date_from": date_from, "date_to": date_to}


def _build_where(filters: dict) -> tuple[str, list]:
    where: list[str] = []
    params: list = []
    q = (filters.get("q") or "").strip()
    smart_dates = {"date_from": "", "date_to": ""}
    if q:
        conds, extra, smart_dates = _smart_conditions(q, "emails")
        if conds:
            where.extend(conds)
            params.extend(extra)
        else:  # запрос без распознаваемых токенов — ищем как раньше
            where.append("search_text LIKE ? ESCAPE '\\'")
            params.append(f"%{_like_escape(q.lower())}%")
    from_email = (filters.get("from_email") or "").strip().lower()
    if from_email:
        where.append("lower_ru(COALESCE(from_email,'')) LIKE ? ESCAPE '\\'")
        params.append(f"%{_like_escape(from_email)}%")
    for key in ("client", "manager", "category", "folder"):
        value = (filters.get(key) or "").strip()
        if value:
            where.append(f"{key} = ?")
            params.append(value)
    # даты: фильтры из подвала пересекаются с датами из умного запроса
    date_from = (filters.get("date_from") or "").strip()
    date_to = (filters.get("date_to") or "").strip()
    if smart_dates["date_from"]:
        date_from = max(date_from, smart_dates["date_from"]) if date_from else smart_dates["date_from"]
    if smart_dates["date_to"]:
        date_to = min(date_to, smart_dates["date_to"]) if date_to else smart_dates["date_to"]
    if date_from:
        where.append("substr(date_iso,1,10) >= ?")
        params.append(date_from)
    if date_to:
        where.append("substr(date_iso,1,10) <= ?")
        params.append(date_to)
    if filters.get("has_attachments"):
        where.append("attachment_count > 0")
    if filters.get("has_links"):
        where.append("link_count > 0")
    if filters.get("is_sent"):
        where.append("is_sent = 1")
    if filters.get("signal_type"):
        where.append("(',' || COALESCE(signal_types,'') || ',') LIKE ? ESCAPE '\\'")
        params.append(f"%,{_like_escape(filters['signal_type'])},%")
    if filters.get("analysis_status"):
        where.append("analysis_status = ?")
        params.append(filters["analysis_status"])
    if filters.get("thread_key"):
        where.append("thread_key = ?")
        params.append(filters["thread_key"])
    return ("WHERE " + " AND ".join(where)) if where else "", params


EMAIL_LIST_FIELDS = """
    id, folder, uid, subject, from_name, from_email, date_iso, date_display,
    snippet, summary, category, client, brand, campaign, manager,
    planned_start, planned_end, attachment_count, link_count,
    is_sent, signal_types,
    analysis_status, analysis_error, thread_key, confidence,
    (SELECT COUNT(*) FROM emails e2 WHERE e2.thread_key = emails.thread_key) AS thread_count
"""


def query_emails(filters: dict, limit: int = 30, offset: int = 0) -> tuple[list[dict], int]:
    where, params = _build_where(filters)
    with get_conn() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM emails {where}", params).fetchone()[0]
        rows = conn.execute(
            f"""SELECT {EMAIL_LIST_FIELDS} FROM emails {where}
                ORDER BY COALESCE(date_iso,'') DESC, id DESC
                LIMIT ? OFFSET ?""",
            params + [limit, offset],
        ).fetchall()
        return [dict(r) for r in rows], total


def get_filters() -> dict:
    with get_conn() as conn:
        def values(column: str) -> list[str]:
            rows = conn.execute(
                f"SELECT DISTINCT {column} FROM emails WHERE {column} IS NOT NULL AND {column} <> '' ORDER BY {column}"
            ).fetchall()
            return [r[0] for r in rows]

        date_row = conn.execute(
            "SELECT MIN(substr(date_iso,1,10)), MAX(substr(date_iso,1,10)) FROM emails WHERE date_iso IS NOT NULL"
        ).fetchone()
        return {
            "clients": values("client"),
            "managers": values("manager"),
            "categories": values("category"),
            "folders": values("folder"),
            "date_min": date_row[0],
            "date_max": date_row[1],
        }


_MONTH_SUGGESTIONS = [
    (1, "январь", "января"), (2, "февраль", "февраля"), (3, "март", "марта"),
    (4, "апрель", "апреля"), (5, "май", "мая"), (6, "июнь", "июня"),
    (7, "июль", "июля"), (8, "август", "августа"), (9, "сентябрь", "сентября"),
    (10, "октябрь", "октября"), (11, "ноябрь", "ноября"), (12, "декабрь", "декабря"),
]

_SIGNAL_SUGGESTIONS = [
    ("запуск", "Запуск"),
    ("не прислали", "Не прислали"),
    ("нет макета", "Нет макета"),
    ("нет креатива", "Нет креатива"),
    ("вопрос о запуске", "Вопрос о запуске"),
    ("проблема запуска", "Проблема запуска"),
]


def _suggest_quote(value: str) -> str:
    clean = (value or "").replace('"', " ").strip()
    return f'"{clean}"' if (" " in clean or ":" in clean) else clean


def search_suggestions(q: str = "", field: str = "", limit: int = 12) -> list[dict]:
    """Подсказки для умного поиска: значения полей писем под фрагмент из ввода.

    field — каноническое имя оператора (brand, from, date, …) или "" для
    общего поиска по всем типам. Пустой фрагмент даёт «популярное»:
    частые бренды и отправители, сигналы, текущий месяц.
    """
    fragment = (q or "").strip().strip('"').lower()
    field = (field or "").strip().lower()
    limit = max(1, min(int(limit or 12), 20))
    like_pat = f"%{_like_escape(fragment)}%"
    start_pat = f"{_like_escape(fragment)}%"

    def item(stype: str, label: str, query: str) -> dict:
        return {"type": stype, "label": label, "query": query}

    def column_values(conn, column: str, stype: str, operator: str,
                      per_limit: int) -> list[dict]:
        rows = conn.execute(
            f"""SELECT {column} AS value, COUNT(*) AS c FROM emails
                WHERE {column} IS NOT NULL AND {column} <> ''
                  AND lower_ru({column}) LIKE ? ESCAPE '\\'
                GROUP BY {column}
                ORDER BY (lower_ru({column}) LIKE ? ESCAPE '\\') DESC, c DESC
                LIMIT ?""",
            (like_pat, start_pat, per_limit),
        ).fetchall()
        return [item(stype, r["value"], f"{operator}:{_suggest_quote(r['value'])}")
                for r in rows]

    def sender_values(conn) -> list[dict]:
        rows = conn.execute(
            """SELECT from_name, from_email, COUNT(*) AS c FROM emails
               WHERE from_email IS NOT NULL AND from_email <> ''
                 AND (lower_ru(from_email) LIKE ? ESCAPE '\\'
                      OR lower_ru(COALESCE(from_name,'')) LIKE ? ESCAPE '\\')
               GROUP BY from_email, from_name
               ORDER BY (lower_ru(from_email) LIKE ? ESCAPE '\\'
                         OR lower_ru(COALESCE(from_name,'')) LIKE ? ESCAPE '\\') DESC, c DESC
               LIMIT 3""",
            (like_pat, like_pat, start_pat, start_pat),
        ).fetchall()
        result = []
        for r in rows:
            label = f"{r['from_name']} <{r['from_email']}>" if r["from_name"] else r["from_email"]
            result.append(item("from", label, f"от:{_suggest_quote(r['from_email'])}"))
        return result

    def domain_values(conn) -> list[dict]:
        rows = conn.execute(
            """SELECT dom, COUNT(*) AS c FROM (
                   SELECT substr(lower_ru(from_email), instr(from_email, '@') + 1) AS dom
                   FROM emails WHERE from_email LIKE '%@%'
                 )
               WHERE dom <> '' AND dom LIKE ? ESCAPE '\\'
               GROUP BY dom
               ORDER BY (dom LIKE ? ESCAPE '\\') DESC, c DESC
               LIMIT 2""",
            (like_pat, start_pat),
        ).fetchall()
        return [item("from", r["dom"], f"от:{r['dom']}") for r in rows]

    def subject_values(conn) -> list[dict]:
        rows = conn.execute(
            """SELECT subject FROM emails
               WHERE subject IS NOT NULL AND subject <> ''
                 AND lower_ru(subject) LIKE ? ESCAPE '\\'
               GROUP BY subject
               ORDER BY MAX(date_iso) DESC
               LIMIT 3""",
            (like_pat,),
        ).fetchall()
        result = []
        for r in rows:
            clean = " ".join((r["subject"] or "").split()).strip()
            if clean:
                label = clean if len(clean) <= 90 else clean[:90] + "…"
                result.append(item("subject", label, f"тема:{_suggest_quote(clean[:120])}"))
        return result

    def attachment_values(conn) -> list[dict]:
        rows = conn.execute(
            """SELECT filename FROM attachments
               WHERE filename <> '' AND lower_ru(filename) LIKE ? ESCAPE '\\'
               GROUP BY filename
               ORDER BY MAX(email_id) DESC
               LIMIT 2""",
            (like_pat,),
        ).fetchall()
        return [item("attachment", r["filename"],
                     f"файл:{_suggest_quote(r['filename'])}") for r in rows]

    def signal_values() -> list[dict]:
        result = []
        for key, label in _SIGNAL_SUGGESTIONS:
            if not fragment or fragment in key or fragment in label.lower():
                result.append(item("signal", label, f"сигнал:{_suggest_quote(key)}"))
        return result[:3]

    def date_values(conn, prefix: str = "дата") -> list[dict]:
        result = []
        now_month = datetime.now().month
        for number, nominative, genitive in _MONTH_SUGGESTIONS:
            matches = (
                not fragment and number == now_month
                or fragment and (fragment in nominative or fragment in genitive
                                 or nominative.startswith(fragment)
                                 or genitive.startswith(fragment))
            )
            if matches:
                label = nominative.capitalize()
                result.append(item("date", label, f"{prefix}:{nominative}"))
        if fragment.isdigit() or re.fullmatch(r"[\d./-]+", fragment or ""):
            rows = conn.execute(
                "SELECT DISTINCT substr(date_iso,1,10) AS d FROM emails"
                " WHERE date_iso IS NOT NULL ORDER BY d DESC LIMIT 120"
            ).fetchall()
            for r in rows:
                iso = r["d"]
                if not iso or len(iso) != 10:
                    continue
                dotted = f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}"
                dotted_short = dotted[:5]
                forms = (iso, dotted, dotted_short, iso[:7], iso[8:10])
                if any(form.startswith(fragment) or fragment in form for form in forms):
                    result.append(item("date", dotted, f"{prefix}:{dotted}"))
                if len(result) >= 3:
                    break
        return result[:3]

    with get_conn() as conn:
        builders = {
            "brand": lambda: column_values(conn, "brand", "brand", "бренд", 4),
            "client": lambda: column_values(conn, "client", "client", "клиент", 3),
            "manager": lambda: column_values(conn, "manager", "manager", "менеджер", 3),
            "category": lambda: column_values(conn, "category", "category", "категория", 3),
            "folder": lambda: column_values(conn, "folder", "folder", "папка", 3),
            "from": lambda: sender_values(conn),
            "to": lambda: [],
            "subject": lambda: subject_values(conn),
            "attachment": lambda: attachment_values(conn),
            "signal": signal_values,
            "date": lambda: date_values(conn, "дата"),
            "since": lambda: date_values(conn, "с"),
            "until": lambda: date_values(conn, "до"),
        }
        if field in builders:
            # для отправителя добавляем домены вторым рядом
            result = builders[field]()
            if field == "from":
                result = result[:2] + domain_values(conn) + result[2:]
            return result[:limit]
        if field:
            return []
        groups: dict[str, list[dict]] = {}
        for name in ("brand", "from", "signal", "client", "subject", "attachment",
                     "date", "manager", "category", "folder"):
            groups[name] = builders[name]()
        if fragment:
            groups["domain"] = domain_values(conn)
        result = []
        index = 0
        order = ["brand", "from", "domain", "signal", "client", "subject",
                 "attachment", "date", "manager", "category", "folder"]
        while len(result) < limit:
            progressed = False
            for name in order:
                values = groups.get(name) or []
                if index < len(values):
                    candidate = values[index]
                    if candidate["query"] not in {r["query"] for r in result}:
                        result.append(candidate)
                    progressed = True
                    if len(result) >= limit:
                        break
            if not progressed:
                break
            index += 1
        return result


def _reminder_scope(alias: str = "m") -> tuple[str, list]:
    """SQL-условие: письмо из папок напоминаний и от нужного домена (config)."""
    folder_conds: list[str] = []
    params: list = []
    for folder in config.REMINDER_FOLDERS:
        folder_conds.append(f"(lower_ru({alias}.folder) = ? OR lower_ru({alias}.folder) LIKE ?)")
        params.extend([folder.lower(), folder.lower() + "/%"])
    domain_conds: list[str] = []
    for domain in config.REMINDER_DOMAINS:
        domain_conds.append(f"lower_ru(COALESCE({alias}.from_email,'')) LIKE ?")
        params.append(f"%@{domain.lower()}%")
    folders_sql = " OR ".join(folder_conds) or "1=0"
    domains_sql = " OR ".join(domain_conds) or "1=0"
    return f"(({folders_sql}) AND ({domains_sql}))", params


def get_reminders(from_date: str, to_date: str, include_overdue: bool = False) -> list[dict]:
    where = ["e.event_date IS NOT NULL", "e.event_date <= ?"]
    params: list = [to_date]
    if not include_overdue:
        where.append("e.event_date >= ?")
        params.append(from_date)
    scope_sql, scope_params = _reminder_scope("m")
    where.append(scope_sql)
    params.extend(scope_params)
    with get_conn() as conn:
        rows = conn.execute(
            f"""SELECT e.id, e.email_id, e.title, e.event_date, e.event_type,
                       e.description, m.subject, m.client, m.brand, m.campaign,
                       m.from_email, m.folder, m.uid
                FROM events e JOIN emails m ON m.id = e.email_id
                WHERE {' AND '.join(where)}
                ORDER BY e.event_date ASC, e.id ASC""",
            params,
        ).fetchall()
    today = date.today()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["days_left"] = (date.fromisoformat(item["event_date"]) - today).days
        except ValueError:
            item["days_left"] = None
        result.append(item)
    return result


_REMINDER_TAG_RULES = [
    ("согласование", re.compile(r"соглас", re.I)),
    ("утверждение", re.compile(r"утвержд|утверд", re.I)),
    ("в работу", re.compile(r"в\s+работу|беру\s+в\s+работу|взял[аи]?\s+в\s+работу", re.I)),
    ("не прислали", re.compile(r"не\s+прислал|не\s+пришл|не\s+выслал", re.I)),
    ("правки", re.compile(r"правк", re.I)),
    ("дедлайн", re.compile(r"дедлайн|срочн", re.I)),
]


def get_tagged_reminders(limit: int = 150) -> list[dict]:
    """Письма из папок напоминаний с тегами: согласование, в работу, утверждение, алерты."""
    scope_sql, scope_params = _reminder_scope("m")
    with get_conn() as conn:
        rows = conn.execute(
            f"""SELECT m.id, m.subject, m.date_iso, m.brand, m.client, m.campaign,
                       m.signal_types, m.category, m.body_text, m.is_sent, m.from_email
                FROM emails m
                WHERE {scope_sql} AND m.date_iso IS NOT NULL
                ORDER BY m.date_iso DESC, m.id DESC""",
            scope_params,
        ).fetchall()
    result: list[dict] = []
    for row in rows:
        item = dict(row)
        text = email_signal_text(
            item.get("subject"), item.get("body_text"), item.get("is_sent")
        )[:8000]
        tags: list[str] = []
        for name, rx in _REMINDER_TAG_RULES:
            if rx.search(text):
                tags.append(name)
        category = (item.get("category") or "").strip()
        if category and re.search(r"соглас|утвержд", category, re.I) and category not in tags:
            tags.append(category)
        for raw_type in (item.get("signal_types") or "").split(","):
            raw_type = raw_type.strip()
            if not raw_type:
                continue
            stype = normalize_signal_type(raw_type)
            label = SIGNAL_LABELS.get(stype, stype)
            if label not in tags:
                tags.append(label)
        if not tags:
            continue
        result.append({
            "email_id": item["id"],
            "subject": item.get("subject") or "(без темы)",
            "date_iso": item.get("date_iso") or "",
            "brand": item.get("brand") or "",
            "client": item.get("client") or "",
            "campaign": item.get("campaign") or "",
            "from_email": item.get("from_email") or "",
            "is_sent": bool(item.get("is_sent")),
            "tags": tags[:8],
        })
        if len(result) >= limit:
            break
    return result


def get_stats() -> dict:
    with get_conn() as conn:
        def scalar(sql: str, params: tuple = ()) -> int:
            return int(conn.execute(sql, params).fetchone()[0] or 0)

        scope_sql, scope_params = _reminder_scope("m")
        upcoming = scalar(
            "SELECT COUNT(*) FROM events e JOIN emails m ON m.id = e.email_id "
            "WHERE e.event_date >= date('now') AND e.event_date <= date('now', '+30 day') "
            f"AND {scope_sql}",
            tuple(scope_params),
        )

        def signal_count(stype: str) -> int:
            return scalar(
                "SELECT COUNT(*) FROM emails WHERE (',' || COALESCE(signal_types,'') || ',') LIKE ?",
                (f"%,{stype},%",),
            )

        return {
            "emails_total": scalar("SELECT COUNT(*) FROM emails"),
            "sent_total": scalar("SELECT COUNT(*) FROM emails WHERE is_sent=1"),
            "sent_analyzed": scalar(
                "SELECT COUNT(*) FROM emails WHERE is_sent=1 AND analysis_status='done'"
            ),
            "analyzed": scalar("SELECT COUNT(*) FROM emails WHERE analysis_status='done'"),
            "pending": scalar("SELECT COUNT(*) FROM emails WHERE analysis_status IN ('pending','running')"),
            "errors": scalar("SELECT COUNT(*) FROM emails WHERE analysis_status='error'"),
            "skipped": scalar("SELECT COUNT(*) FROM emails WHERE analysis_status='skipped'"),
            "attachments": scalar("SELECT COUNT(*) FROM attachments"),
            "links": scalar("SELECT COUNT(*) FROM links"),
            "links_ok": scalar("SELECT COUNT(*) FROM links WHERE status='ok'"),
            "links_auth": scalar("SELECT COUNT(*) FROM links WHERE status='auth'"),
            "links_broken": scalar("SELECT COUNT(*) FROM links WHERE status IN ('broken','error')"),
            "events": scalar("SELECT COUNT(*) FROM events"),
            "events_upcoming": upcoming,
            "threads": scalar("SELECT COUNT(DISTINCT thread_key) FROM emails"),
            "emails_with_signals": scalar(
                "SELECT COUNT(*) FROM emails WHERE COALESCE(signal_types,'') <> ''"
            ),
            "signals_missing_layout": signal_count("missing_layout"),
            "signals_missing_creative": signal_count("missing_creative"),
            "signals_not_sent": signal_count("not_sent"),
            "signals_launch_question": signal_count("launch_question"),
            "signals_launch_problem": signal_count("launch_problem"),
        }


def get_pending_email() -> dict | None:
    """Следующее релевантное письмо в очереди; нерелевантные помечает skipped."""
    with get_conn() as conn:
        thread_keys, message_ids = _incoming_link_sets(conn)
        now = now_iso()
        while True:
            rows = conn.execute(
                """SELECT id, from_email, subject, body_text, is_sent, thread_key,
                          in_reply_to, refs, analysis_error
                   FROM emails WHERE analysis_status='pending'
                   ORDER BY COALESCE(date_iso,'') DESC, id DESC LIMIT 200"""
            ).fetchall()
            if not rows:
                return None
            skip_ids: list[int] = []
            found_id = None
            for row in rows:
                data = dict(row)
                if is_relevant_email(data, thread_keys, message_ids):
                    found_id = data["id"]
                    break
                skip_ids.append(data["id"])
            if skip_ids:
                placeholders = ",".join("?" for _ in skip_ids)
                conn.execute(
                    "UPDATE emails SET analysis_status='skipped', analysis_error=NULL,"
                    f" updated_at=? WHERE id IN ({placeholders})",
                    (now, *skip_ids),
                )
                conn.commit()
            if found_id is not None:
                return {"id": found_id}


def get_unchecked_links(limit: int = 5) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT id, email_id, url FROM links
               WHERE status IN ('unchecked','checking')
               ORDER BY id LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_url_cache(url: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM url_checks WHERE url=?", (url,)).fetchone()
        return dict(row) if row else None


def save_url_check(url: str, result: dict) -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO url_checks (url, status, http_code, final_url, error, checked_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(url) DO UPDATE SET
                 status=excluded.status, http_code=excluded.http_code,
                 final_url=excluded.final_url, error=excluded.error,
                 checked_at=excluded.checked_at""",
            (
                url, result.get("status"), result.get("http_code"),
                result.get("final_url"), result.get("error"), now_iso(),
            ),
        )
        conn.commit()


def apply_link_check(url: str, result: dict) -> None:
    with get_conn() as conn:
        conn.execute(
            """UPDATE links SET status=?, http_code=?, final_url=?, error=?, checked_at=?
               WHERE url=?""",
            (
                result.get("status"), result.get("http_code"), result.get("final_url"),
                result.get("error"), now_iso(), url,
            ),
        )
        conn.commit()


def sync_state_get(key: str, default: str | None = None) -> str | None:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM sync_state WHERE key=?", (key,)).fetchone()
        return row[0] if row else default


def sync_state_set(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO sync_state (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        conn.commit()


def sync_state_all() -> dict:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM sync_state").fetchall()
        return {r[0]: r[1] for r in rows}


def get_threads(limit: int = 30, offset: int = 0, q: str = "") -> tuple[list[dict], int]:
    where = ""
    params: list = []
    if q and q.strip():
        conds, extra, _dates = _smart_conditions(q.strip(), "e")
        if conds:
            where = "WHERE " + " AND ".join(conds)
            params = extra
        else:
            where = "WHERE e.search_text LIKE ? ESCAPE '\\'"
            params.append(f"%{_like_escape(q.strip().lower())}%")
    with get_conn() as conn:
        total = conn.execute(
            f"SELECT COUNT(DISTINCT e.thread_key) FROM emails e {where}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"""SELECT e.thread_key,
                       COUNT(*) AS message_count,
                       MAX(e.date_iso) AS last_date,
                       MIN(e.date_iso) AS first_date,
                       (SELECT id FROM emails e2 WHERE e2.thread_key=e.thread_key
                        ORDER BY COALESCE(e2.date_iso,'') DESC LIMIT 1) AS latest_email_id,
                       (SELECT subject FROM emails e3 WHERE e3.thread_key=e.thread_key
                        ORDER BY COALESCE(e3.date_iso,'') DESC LIMIT 1) AS subject,
                       GROUP_CONCAT(DISTINCT NULLIF(e.client,'')) AS clients,
                       SUM(CASE WHEN e.is_sent=1 THEN 1 ELSE 0 END) AS sent_count,
                       GROUP_CONCAT(DISTINCT NULLIF(e.signal_types,'')) AS signal_types,
                       (SELECT summary FROM thread_summaries ts
                        WHERE ts.thread_key=e.thread_key) AS thread_summary
                FROM emails e {where}
                GROUP BY e.thread_key
                ORDER BY last_date DESC
                LIMIT ? OFFSET ?""",
            params + [limit, offset],
        ).fetchall()
        return [dict(r) for r in rows], int(total)
