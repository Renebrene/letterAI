"""Синхронизация почты Mail.ru (read-only) в локальную БД."""
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from . import config, db
from .utils import (
    attachment_kind, detect_signals, email_signal_text, extract_links, html_to_text,
    normalize_subject, now_iso, parse_addr, safe_filename, signal_types_csv, snippet,
    thread_key,
)

TOOLS_DIR = config.BASE_DIR / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from imap_common import connect  # noqa: E402
from imap_tools import AND  # noqa: E402

_sync_lock = threading.Lock()
_status_lock = threading.Lock()
_status: dict = {
    "running": False,
    "phase": "idle",
    "folder": "",
    "message": "",
    "processed": 0,
    "created": 0,
    "total": 0,
    "started_at": None,
    "finished_at": None,
    "error": None,
}


def _set_status(**kwargs) -> None:
    with _status_lock:
        _status.update(kwargs)


def get_status() -> dict:
    with _status_lock:
        result = dict(_status)
    if not result.get("running"):
        persisted = db.sync_state_all()
        result["last_sync_started"] = persisted.get("last_sync_started")
        result["last_sync_finished"] = persisted.get("last_sync_finished")
        result["last_sync_status"] = persisted.get("last_sync_status")
        result["last_sync_message"] = persisted.get("last_sync_message")
        result["last_sync_created"] = persisted.get("last_sync_created")
        if not result.get("finished_at"):
            result["finished_at"] = persisted.get("last_sync_finished")
    return result


def _header(msg, name: str) -> str | None:
    try:
        value = msg.headers.get(name)
        if isinstance(value, (list, tuple)):
            return value[0] if value else None
        return value
    except Exception:
        return None


def _folder_infos(mb) -> list[tuple[str, tuple]]:
    """Возвращает [(имя, flags)] для всех папок ящика."""
    result = []
    for info in mb.folder.list():
        flags = tuple(str(flag).lower() for flag in (getattr(info, "flags", None) or ()))
        result.append((info.name, flags))
    return result


def target_folders(mb) -> tuple[list[str], set[str]]:
    """Папки для синхронизации и имена папки «Отправленные»."""
    infos = _folder_infos(mb)
    names = [name for name, _ in infos]
    sent_names = {
        name for name, flags in infos
        if "\\sent" in flags or name == config.SENT_FOLDER
    }
    result: list[str] = []
    if config.INBOX_FOLDER in names:
        result.append(config.INBOX_FOLDER)
    # «Отправленные» — наши ответы и исходящие письма
    sent_target = config.SENT_FOLDER if config.SENT_FOLDER in sent_names else next(iter(sorted(sent_names)), None)
    if sent_target and sent_target not in result:
        result.append(sent_target)
    for name in names:
        low = name.lower()
        if low == config.SCREEN_ROOT or low.startswith(config.SCREEN_ROOT + "/"):
            if low not in config.EXCLUDED_FOLDERS and name not in result:
                result.append(name)
    # INBOX первым, «Отправленные» второй, остальные — по алфавиту
    head = [f for f in result if f == config.INBOX_FOLDER or f == sent_target]
    rest = sorted(f for f in result if f not in head)
    return head + rest, sent_names


def _save_attachment(email_id: int, filename: str, payload: bytes,
                     content_type: str, is_inline: bool, kind: str) -> str | None:
    max_bytes = config.MAX_ATTACHMENT_MB * 1024 * 1024
    if max_bytes and len(payload) > max_bytes:
        return None
    folder = config.ATTACHMENTS_DIR / str(email_id)
    folder.mkdir(parents=True, exist_ok=True)
    safe = safe_filename(filename)
    path = folder / safe
    stem, suffix = path.stem, path.suffix
    index = 2
    while path.exists():
        path = folder / f"{stem}_{index}{suffix}"
        index += 1
    path.write_bytes(payload)
    return str(path.relative_to(config.STORAGE_DIR))


def _sync_message(msg, counters: dict) -> tuple[bool, int, int]:
    uid = str(msg.uid)
    dt = msg.date or datetime.now().astimezone()
    from_name, from_email = "", ""
    try:
        from_name = (msg.from_values.name or "").strip()
        from_email = (msg.from_values.email or "").strip().lower()
    except Exception:
        from_name, from_email = parse_addr(msg.from_ or "")

    subject = msg.subject or ""
    html = msg.html or ""
    text = msg.text or ""
    body_text = text.strip() or html_to_text(html)
    message_id = _header(msg, "message-id") or ""
    in_reply_to = _header(msg, "in-reply-to") or ""
    refs = _header(msg, "references") or ""
    tkey = thread_key(subject, message_id)
    to_addrs = msg.to or ""
    if isinstance(to_addrs, (list, tuple)):
        to_addrs = ", ".join(str(x) for x in to_addrs)
    cc_addrs = msg.cc or ""
    if isinstance(cc_addrs, (list, tuple)):
        cc_addrs = ", ".join(str(x) for x in cc_addrs)

    folder = counters["_folder"]
    is_sent = int(folder in counters.get("_sent_folders", set()) or folder == config.SENT_FOLDER)
    signals = detect_signals(email_signal_text(subject, body_text, is_sent))
    data = {
        "folder": folder,
        "uid": uid,
        "message_id": message_id,
        "in_reply_to": in_reply_to,
        "refs": refs,
        "thread_key": tkey,
        "subject": subject,
        "from_name": from_name,
        "from_email": from_email,
        "to_addrs": to_addrs,
        "cc_addrs": cc_addrs,
        "date_iso": dt.isoformat(),
        "date_display": dt.strftime("%d.%m.%Y %H:%M"),
        "body_text": body_text,
        "body_html": html,
        "snippet": snippet(body_text),
        "is_sent": is_sent,
        "signals": signals,
        "signal_types": signal_types_csv(signals),
        "attachment_count": 0,
        "link_count": 0,
    }
    email_id, created = db.upsert_email(data)

    att_count = 0
    for index, att in enumerate(msg.attachments):
        filename = att.filename or f"attachment_{index + 1}"
        payload = att.payload or b""
        content_type = att.content_type or "application/octet-stream"
        kind = attachment_kind(filename, content_type)
        is_inline = bool(att.content_id) or (att.content_disposition or "").lower() == "inline"
        if not db.attachment_exists(email_id, filename, len(payload)):
            saved = _save_attachment(email_id, filename, payload, content_type, is_inline, kind)
            db.insert_attachment(
                email_id, filename, content_type, len(payload), saved, is_inline, kind
            )
        att_count += 1

    links = extract_links(body_text, html)
    for url in links:
        db.insert_link(email_id, url, "ссылка из письма")
    link_count = len(links)
    db.update_email_counts(email_id, att_count, link_count)

    if created:
        counters["created"] += 1
    return created, att_count, link_count


def sync_all(folders: list[str] | None = None, limit: int = 0,
             progress=None) -> dict:
    """Синхронизирует папки. Возвращает краткий итог."""
    if not _sync_lock.acquire(blocking=False):
        return {"ok": False, "message": "Синхронизация уже идёт"}

    started = now_iso()
    counters = {"processed": 0, "created": 0, "errors": 0, "attachments": 0, "links": 0,
                "folders": 0, "_folder": "", "_sent_folders": set()}
    _set_status(running=True, phase="connect", folder="", message="Подключение к Mail.ru…",
                processed=0, created=0, total=0, started_at=started, finished_at=None,
                error=None)
    db.sync_state_set("last_sync_started", started)
    try:
        with connect() as mb:
            discovered, sent_names = target_folders(mb)
            counters["_sent_folders"] = sent_names
            targets = folders or discovered
            if folders:
                # даже при ручном списке папок определяем «Отправленные» по флагу
                for name, flags in _folder_infos(mb):
                    if "\\sent" in flags or name == config.SENT_FOLDER:
                        counters["_sent_folders"].add(name)
            _set_status(phase="folders", message=f"Папок к обработке: {len(targets)}")
            for folder in targets:
                try:
                    mb.folder.set(folder, readonly=True)
                    query = AND(date_gte=config.SINCE_DATE)
                    total = len(list(mb.uids(query)))
                except Exception as exc:
                    print(f"[sync] папка {folder}: ошибка {exc}", flush=True)
                    continue
                if total == 0:
                    continue
                counters["folders"] += 1
                _set_status(phase="sync", folder=folder, total=counters["processed"] + total,
                            message=f"{folder}: {total} писем")
                processed_in_folder = 0
                for msg in mb.fetch(query, mark_seen=False, reverse=True):
                    processed_in_folder += 1
                    counters["_folder"] = folder
                    try:
                        created, att_count, link_count = _sync_message(msg, counters)
                        counters["processed"] += 1
                        counters["attachments"] += att_count
                        counters["links"] += link_count
                    except Exception as exc:
                        counters["errors"] += 1
                        print(f"[sync] ошибка письма uid={getattr(msg, 'uid', '?')} "
                              f"в {folder}: {type(exc).__name__}: {exc}", flush=True)
                    if processed_in_folder % 3 == 0 or processed_in_folder == total:
                        _set_status(
                            processed=counters["processed"],
                            created=counters["created"],
                            message=f"{folder}: {processed_in_folder}/{total}",
                        )
                        if progress:
                            progress(counters)
                    if limit and counters["processed"] >= limit:
                        break
                if limit and counters["processed"] >= limit:
                    break

        finished = now_iso()
        message = (f"Обработано {counters['processed']}, новых {counters['created']}, "
                   f"ошибок {counters['errors']}")
        db.sync_state_set("last_sync_finished", finished)
        db.sync_state_set("last_sync_status", "ok")
        db.sync_state_set("last_sync_message", message)
        db.sync_state_set("last_sync_created", str(counters["created"]))
        _set_status(running=False, phase="idle", folder="", message=message,
                    processed=counters["processed"], created=counters["created"],
                    finished_at=finished, error=None)
        return {"ok": True, "message": message, **counters}
    except Exception as exc:
        finished = now_iso()
        message = f"Ошибка синхронизации: {type(exc).__name__}: {exc}"
        db.sync_state_set("last_sync_finished", finished)
        db.sync_state_set("last_sync_status", "error")
        db.sync_state_set("last_sync_message", message)
        _set_status(running=False, phase="error", message=message, finished_at=finished,
                    error=message)
        return {"ok": False, "message": message, **counters}
    finally:
        _sync_lock.release()


if __name__ == "__main__":
    print("Функция sync_all() доступна для вызова из приложения.")
