"""Полная загрузка почтового архива Mail.ru на диск (модуль «Архив»).

Режим «сначала тексты»: при узком канале не тратим его на многогигабайтные
вложения. Три прохода:
  1) заголовки всех писем во всех папках (лёгкие FETCH BODY.PEEK[HEADER]);
  2) тексты: письма ≤ FULL_MAX_KB качаются целиком (.eml + мелкие вложения),
     крупные — заголовки + первые PARTIAL_TEXT_KB тела (текст без вложений);
  3) вложения крупных писем — отдельной докачкой (позже).
Чекпоинты по UID в каждую папку: прервали и продолжили без потерь.
"""
import hashlib
import os
import re
import sys
import threading
import time
from datetime import datetime
from email import policy
from email.header import decode_header, make_header
from email.parser import BytesParser
from types import SimpleNamespace

from . import config, db

TOOLS_DIR = config.BASE_DIR / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from imap_common import connect  # noqa: E402
from imap_tools import AND  # noqa: E402

# переиспользуем готовые утилиты разбора из основного приложения
from webapp import events  # noqa: E402
from webapp.utils import html_to_text, parse_addr, safe_filename, snippet  # noqa: E402

_sync_lock = threading.Lock()
_stop = threading.Event()
_thread: threading.Thread | None = None
_status_lock = threading.Lock()
_status: dict = {
    "available": True,
    "running": False,
    "phase": "idle",          # idle | scan | headers | text | done | error
    "folder": "",
    "message": "",
    "processed": 0,
    "created": 0,
    "errors": 0,
    "attachments": 0,
    "attachment_bytes": 0,
    "folders_total": 0,
    "folders_done": 0,
    "started_at": None,
    "finished_at": None,
    "error": None,
}


def _set(**kwargs) -> None:
    with _status_lock:
        _status.update(kwargs)
    _publish()


def get_status() -> dict:
    with _status_lock:
        result = dict(_status)
    try:
        db.init_db()
        result["stats"] = db.folders_stats()
        result["content"] = db.content_stats()
        result["folders"] = db.folders_list()
        result["done"] = db.state_get("full_sync_done") == "1"
        result["root"] = str(config.ARCHIVE_ROOT)
        result["attachment_limit_mb"] = config.ATTACHMENT_MAX_MB
        result["full_max_kb"] = config.FULL_MAX_KB
    except Exception as exc:
        result["available"] = False
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def _publish() -> None:
    """Отправляет текущий статус в SSE (тихая замена опроса)."""
    with _status_lock:
        payload = dict(_status)
    events.publish({"type": "archive", "status": payload})


# ---------- служебное ----------

def _folder_class(name: str, flags) -> str:
    low = name.lower()
    flags = tuple(str(f).lower() for f in (flags or ()))
    if "\\spam" in flags or low == "спам":
        return "spam"
    if "\\trash" in flags or low == "корзина":
        return "trash"
    if "\\drafts" in flags or low == "черновики":
        return "drafts"
    if "\\sent" in flags or name == "Отправленные":
        return "sent"
    if "\\inbox" in flags or name == "INBOX":
        return "inbox"
    if low.startswith("экраны"):
        return "screens"
    if name.startswith("INBOX/"):
        return "inbox-sub"
    return "other"


def _folder_safe(name: str) -> str:
    return name.replace("/", "_").replace("\\", "_")


def _header(msg, name: str) -> str:
    try:
        value = msg.headers.get(name)
        if isinstance(value, (list, tuple)):
            return value[0] if value else ""
        return value or ""
    except Exception:
        return ""


def _dedup_hash(msg, message_id: str, body_text: str) -> str:
    basis = message_id or "|".join([
        msg.subject or "", str(msg.date or ""), msg.from_ or "", body_text[:500],
    ])
    return hashlib.sha256(basis.encode("utf-8", "replace")).hexdigest()


def _write_raw(data: bytes, folder: str, uid: int, suffix: str = ".eml") -> str:
    """Сохраняет сырьё; возвращает путь относительно ARCHIVE_ROOT."""
    target_dir = config.RAW_DIR / _folder_safe(folder)
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{uid}{suffix}"
    path.write_bytes(data)
    return str(path.relative_to(config.ARCHIVE_ROOT))


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _set_socket_timeout(mb) -> None:
    """Таймаут сокета: зависший FETCH не блокирует поток навсегда."""
    try:
        sock = getattr(getattr(mb, "client", None), "sock", None)
        if sock is not None:
            sock.settimeout(config.IMAP_TIMEOUT_SEC)
    except Exception:
        pass


def _refresh_sizes(mb, folder: str, lo: int, hi: int) -> None:
    """Уточняет реальные размеры писем (RFC822.SIZE).

    При headers_only imap-tools отдаёт размер только заголовков, а не всего
    письма, поэтому дозапрашиваем размеры пачкой (без тел писем).
    """
    try:
        typ, data = mb.client.uid("FETCH", f"{lo}:{hi}", "(UID RFC822.SIZE)")
    except Exception:
        return
    if typ != "OK":
        return
    sizes: dict[int, int] = {}
    for part in data or ():
        meta = part[0] if isinstance(part, tuple) else part
        if isinstance(meta, bytes):
            meta = meta.decode("utf-8", "replace")
        if not isinstance(meta, str):
            continue
        m_uid = re.search(r"UID (\d+)", meta)
        m_size = re.search(r"RFC822\.SIZE (\d+)", meta)
        if m_uid and m_size:
            sizes[int(m_uid.group(1))] = int(m_size.group(1))
    if sizes:
        db.update_message_sizes(folder, sizes)


def _addr_list(value) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(x) for x in value)
    return str(value or "")


def _meta(msg, folder: str, folder_class: str) -> dict:
    dt = msg.date or datetime.now().astimezone()
    from_name, from_email = "", ""
    try:
        from_name = (msg.from_values.name or "").strip()
        from_email = (msg.from_values.email or "").strip().lower()
    except Exception:
        from_name, from_email = parse_addr(msg.from_ or "")
    flags = ",".join(getattr(f, "value", str(f)) for f in (msg.flags or ()))
    return {
        "folder": folder,
        "uid": int(msg.uid),
        "message_id": _header(msg, "message-id"),
        "subject": msg.subject or "",
        "date_iso": dt.isoformat(),
        "from_name": from_name,
        "from_email": from_email,
        "to_addrs": _addr_list(msg.to),
        "cc_addrs": _addr_list(msg.cc),
        "in_reply_to": _header(msg, "in-reply-to"),
        "size_bytes": int(msg.size or 0),
        "flags": flags,
        "list_unsubscribe": 1 if _header(msg, "list-unsubscribe") else 0,
        "is_sent": int(folder_class == "sent"),
    }


# ---------- проход 1: заголовки ----------

def _store_headers(msg, folder: str, folder_class: str) -> bool:
    meta = _meta(msg, folder, folder_class)
    meta.update({
        "dedup_hash": _dedup_hash(msg, meta["message_id"], ""),
        "body_text": "",
        "snippet": "",
        "has_attachments": 0,
        "raw_path": None,
        "content_state": "headers",
    })
    _, created = db.insert_message(meta)
    return created


# ---------- проход 2: тексты ----------

def _store_full(msg, folder: str, folder_class: str) -> tuple[int, int]:
    """Полное письмо (мелкое): .eml, разбор, вложения. Возвращает (вложений, байт)."""
    state = db.message_state(folder, msg.uid)
    if state == "full":
        return 0, 0
    html = msg.html or ""
    text = msg.text or ""
    body_text = text.strip() or html_to_text(html)
    raw = msg.obj.as_bytes()
    raw_path = _write_raw(raw, folder, msg.uid)
    meta = _meta(msg, folder, folder_class)
    meta.update({
        "dedup_hash": _dedup_hash(msg, meta["message_id"], body_text),
        "body_text": body_text,
        "snippet": snippet(body_text),
        "has_attachments": 1 if msg.attachments else 0,
        "raw_path": raw_path,
        "content_state": "full",
    })
    email_id, _ = db.insert_message(meta)
    db.update_message_content(email_id, **{k: v for k, v in meta.items()
                                           if k not in ("folder", "uid")})
    att_count, att_bytes = _save_attachments(email_id, msg)
    return att_count, att_bytes


def _save_attachments(message_id: int, msg) -> tuple[int, int]:
    """Вложения из сообщения imap_tools отдельными файлами до лимита."""
    return _save_attachments_list(message_id, list(msg.attachments or ()))


def _attachment_filename(filename: str, index: int) -> str:
    """Безопасное имя файла вложения: чинит битую кодировку и режет по байтам.

    ext4 не даёт имя длиннее 255 байт, а кириллица занимает 2 байта на символ;
    safe_filename режет по символам, поэтому дорезаем по UTF-8 байтам.
    """
    fallback = f"attachment_{index + 1}"
    name = safe_filename(filename or fallback, fallback=fallback)
    if "\ufffd" in name or any(ord(ch) < 32 for ch in name):
        ext = os.path.splitext(name)[1]
        name = fallback + (ext if re.fullmatch(r"\.[A-Za-z0-9]{1,8}", ext) else "")
    stem, suffix = os.path.splitext(name)
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", suffix):
        suffix = ".bin" if suffix else ""
    while len((stem + suffix).encode("utf-8")) > 180 and stem:
        stem = stem[:-1]
    if not stem:
        stem = fallback
    return stem + suffix


def _save_attachments_list(message_id: int, atts) -> tuple[int, int]:
    """Вложения (объекты с filename/payload/content_type) отдельными файлами."""
    max_bytes = config.ATTACHMENT_MAX_MB * 1024 * 1024
    count = 0
    total = 0
    folder = config.ATTACHMENTS_DIR / str(message_id)
    for index, att in enumerate(atts):
        filename = att.filename or f"attachment_{index + 1}"
        payload = att.payload or b""
        content_type = att.content_type or "application/octet-stream"
        if max_bytes and len(payload) > max_bytes:
            # крупнее лимита: только метаданные, тело остаётся в .eml
            db.insert_attachment(message_id, filename, content_type, len(payload),
                                 None, 1)
            continue
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / _attachment_filename(filename, index)
            stem, suffix = path.stem, path.suffix
            index2 = 2
            while path.exists():
                path = folder / f"{stem}_{index2}{suffix}"
                index2 += 1
            path.write_bytes(payload)
            db.insert_attachment(message_id, filename, content_type, len(payload),
                                 str(path.relative_to(config.ARCHIVE_ROOT)), 0)
            count += 1
            total += len(payload)
        except OSError as exc:
            print(f"[archive] вложение {filename!r} письма id={message_id} "
                  f"не сохранено: {type(exc).__name__}: {exc}", flush=True)
            db.insert_attachment(message_id, filename, content_type, len(payload),
                                 None, 1)
    return count, total


def _body_from_message(parsed) -> str:
    """Текст письма из разобранного MIME (plain, иначе html → текст)."""
    plain: list[str] = []
    html: list[str] = []
    for part in parsed.walk():
        if part.get_content_maintype() != "text":
            continue
        if part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        try:
            payload = part.get_content()
        except Exception:
            payload = part.get_payload(decode=True) or b""
            if isinstance(payload, bytes):
                payload = payload.decode("utf-8", "replace")
        if not isinstance(payload, str) or not payload.strip():
            continue
        if ctype == "text/plain":
            plain.append(payload.strip())
        else:
            converted = html_to_text(payload).strip()
            if converted:
                html.append(converted)
    return "\n\n".join(plain).strip() or "\n\n".join(html).strip()


def _attachments_from_message(parsed) -> list:
    """Вложения из разобранного MIME (части с именем файла или disposition=attachment)."""
    out = []
    for part in parsed.walk():
        if part.is_multipart():
            continue
        try:
            filename = part.get_filename()
            disposition = part.get_content_disposition()
            if not filename and disposition != "attachment":
                continue
            if not filename and part.get_content_maintype() == "text":
                continue
            if part.get_content_maintype() == "message":
                continue
            payload = part.get_payload(decode=True) or b""
            if not isinstance(payload, bytes):
                continue
            if filename:
                try:
                    filename = str(make_header(decode_header(filename)))
                except Exception:
                    pass
            out.append(SimpleNamespace(
                filename=filename or f"attachment_{len(out) + 1}",
                payload=payload,
                content_type=part.get_content_type() or "application/octet-stream",
            ))
        except Exception:
            continue
    return out


def _adopt_local_raw(row: dict, folder: str) -> tuple[int, int]:
    """Разбирает уже лежащий на диске .eml в базу: текст, вложения, размер.

    Нужен после сбоя на проходе текстов: сырьё записалось, а метаданные — нет.
    Сеть не используется.
    """
    rel = f"raw/{_folder_safe(folder)}/{row['uid']}.eml"
    path = config.ARCHIVE_ROOT / rel
    raw = path.read_bytes()
    parsed = BytesParser(policy=policy.default).parsebytes(raw)
    body = _body_from_message(parsed)
    atts = _attachments_from_message(parsed)
    att_count, att_bytes = _save_attachments_list(row["id"], atts)
    db.update_message_content(
        row["id"],
        body_text=body,
        snippet=snippet(body),
        has_attachments=1 if atts else 0,
        raw_path=rel,
        content_state="full",
        size_bytes=len(raw),
    )
    return att_count, att_bytes


def _extract_text(raw: bytes) -> str:
    """Текст из усечённого MIME: text/plain и text/html, без вложений."""
    try:
        msg = BytesParser(policy=policy.default).parsebytes(raw)
    except Exception:
        return ""
    texts = []
    for part in msg.walk():
        if part.get_content_maintype() != "text":
            continue
        if part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        try:
            payload = part.get_content()
        except Exception:
            payload = part.get_payload(decode=True) or b""
            if isinstance(payload, bytes):
                payload = payload.decode("utf-8", "replace")
        if not isinstance(payload, str) or not payload.strip():
            continue
        if ctype == "text/html":
            payload = html_to_text(payload)
        if payload.strip():
            texts.append(payload.strip())
    return "\n\n".join(texts)


def _store_partial(mb, row: dict, folder: str) -> None:
    """Крупное письмо: заголовки + первые PARTIAL_TEXT_KB тела, без вложений."""
    uid = row["uid"]
    limit = config.PARTIAL_TEXT_KB * 1024
    typ, data = mb.client.uid(
        "FETCH", str(uid), f"(BODY.PEEK[HEADER] BODY.PEEK[TEXT]<0.{limit}>)"
    )
    if typ != "OK":
        raise RuntimeError(f"FETCH uid={uid}: {typ}")
    head, body = b"", b""
    for part in data:
        if not isinstance(part, tuple):
            continue
        meta, payload = part
        if b"BODY[HEADER]" in meta:
            head = payload
        elif b"BODY[TEXT]" in meta:
            body = payload
    raw = head + b"\r\n" + body
    raw_path = _write_raw(raw, folder, uid, suffix=".partial.eml")
    text = _extract_text(raw)
    db.update_message_content(
        row["id"], body_text=text, snippet=snippet(text), raw_path=raw_path,
        content_state="text",
    )


def _download_contents(mb, folder: str, folder_class: str) -> None:
    """Проход 2 по папке: тексты всех писем с заголовками."""
    rows = db.headers_pending(folder)
    if not rows:
        return
    # если .eml уже лежит на диске (например, после сбоя индексации) —
    # разбираем локально, не тратя канал
    raw_dir = config.RAW_DIR / _folder_safe(folder)
    local = [r for r in rows if (raw_dir / f"{r['uid']}.eml").exists()]
    if local:
        _set(phase="text", message=f"{folder}: разбор сохранённых копий {len(local)} писем")
        for idx, row in enumerate(local, 1):
            if _stop.is_set():
                break
            try:
                att_count, att_bytes = _adopt_local_raw(row, folder)
                with _status_lock:
                    _status["processed"] += 1
                    _status["attachments"] += att_count
                    _status["attachment_bytes"] += att_bytes
            except Exception as exc:
                with _status_lock:
                    _status["errors"] += 1
                print(f"[archive] ошибка разбора uid={row['uid']} в {folder}: "
                      f"{type(exc).__name__}: {exc}", flush=True)
            if idx % 25 == 0 or idx == len(local):
                _set(message=f"{folder}: разбор копий {idx}/{len(local)}")
                _publish()
        if _stop.is_set():
            return
        rows = db.headers_pending(folder)
        if not rows:
            return
    _set(phase="text", message=f"{folder}: тексты {len(rows)} писем")
    index = 0
    while index < len(rows) and not _stop.is_set():
        run: list[dict] = []
        while (index < len(rows) and len(run) < config.BATCH_SIZE
               and (rows[index]["size_bytes"] or 0) <= config.FULL_MAX_KB * 1024
               and (not run or rows[index]["uid"] == run[-1]["uid"] + 1)):
            run.append(rows[index])
            index += 1
        if run:
            lo, hi = run[0]["uid"], run[-1]["uid"]
            for msg in mb.fetch(AND(uid=f"{lo}:{hi}"), mark_seen=False):
                if _stop.is_set():
                    break
                try:
                    att_count, att_bytes = _store_full(msg, folder, folder_class)
                    with _status_lock:
                        _status["processed"] += 1
                        _status["attachments"] += att_count
                        _status["attachment_bytes"] += att_bytes
                except Exception as exc:
                    with _status_lock:
                        _status["errors"] += 1
                    print(f"[archive] ошибка письма uid={getattr(msg, 'uid', '?')} "
                          f"в {folder}: {type(exc).__name__}: {exc}", flush=True)
        else:
            row = rows[index]
            index += 1
            try:
                _store_partial(mb, row, folder)
                with _status_lock:
                    _status["processed"] += 1
            except Exception as exc:
                with _status_lock:
                    _status["errors"] += 1
                print(f"[archive] ошибка текста uid={row['uid']} в {folder}: "
                      f"{type(exc).__name__}: {exc}", flush=True)
        _set(message=f"{folder}: тексты {index}/{len(rows)}")
        _publish()
        time.sleep(config.BATCH_PAUSE_SEC)


# ---------- сканирование и папки ----------

def _scan_folders(mb) -> None:
    """Все непустые папки ящика: классы и суммарные счётчики."""
    _set(phase="scan", message="Сканирую папки ящика…")
    for info in mb.folder.list():
        flags = tuple(str(f).lower() for f in (getattr(info, "flags", None) or ()))
        if "\\noselect" in flags:
            continue
        name = info.name
        try:
            status = mb.folder.status(name, ["MESSAGES"])
            total = int(status.get("MESSAGES") or 0)
        except Exception:
            total = 0
        db.folder_upsert(name, _folder_class(name, flags), total_uids=total)
        if total == 0:
            db.folder_update(name, status="done", synced_at=_now())


def _sync_folder(mb, folder: dict) -> None:
    name = folder["name"]
    fclass = folder["folder_class"]
    _set(folder=name, message=f"{name}: готовлюсь…")

    mb.folder.set(name, readonly=True)
    uid_validity = None
    try:
        uid_validity = int(mb.folder.status(name, ["UIDVALIDITY"]).get("UIDVALIDITY") or 0)
    except Exception:
        pass

    row = next((f for f in db.folders_list() if f["name"] == name), None)
    last_uid = 0
    if row:
        last_uid = row["last_uid"] or 0
        if uid_validity and row["uid_validity"] and row["uid_validity"] != uid_validity:
            # сервер сменил UIDVALIDITY: нумерация обнулилась, качаем заново
            last_uid = 0
            db.folder_update(name, downloaded=0)

    criteria = AND(uid=f"{last_uid + 1}:*") if last_uid else AND(all=True)
    uids = sorted(int(u) for u in mb.uids(criteria))
    if uid_validity:
        db.folder_update(name, uid_validity=uid_validity, synced_at=_now())

    if uids:
        _set(phase="headers", message=f"{name}: заголовки {len(uids)} писем")
        for start in range(0, len(uids), config.HEADERS_BATCH):
            if _stop.is_set():
                break
            chunk = uids[start:start + config.HEADERS_BATCH]
            lo, hi = chunk[0], chunk[-1]
            for msg in mb.fetch(AND(uid=f"{lo}:{hi}"), mark_seen=False,
                                headers_only=True):
                if _stop.is_set():
                    break
                try:
                    if _store_headers(msg, name, fclass):
                        with _status_lock:
                            _status["created"] += 1
                except Exception as exc:
                    with _status_lock:
                        _status["errors"] += 1
                    print(f"[archive] ошибка заголовков uid={getattr(msg, 'uid', '?')} "
                          f"в {name}: {type(exc).__name__}: {exc}", flush=True)
            _refresh_sizes(mb, name, lo, hi)
            db.folder_update(name, last_uid=hi, synced_at=_now())
            _set(message=f"{name}: заголовки {min(start + len(chunk), len(uids))}/{len(uids)}")
            _publish()
            time.sleep(config.BATCH_PAUSE_SEC)

    # проход 2: тексты (по строкам БД, а не по last_uid)
    _download_contents(mb, name, fclass)

    downloaded = db.folder_message_count(name)
    if _stop.is_set():
        db.folder_update(name, downloaded=downloaded, synced_at=_now())
        _set(message=f"{name}: остановлено, можно продолжить")
    else:
        db.folder_update(name, status="done", downloaded=downloaded,
                         synced_at=_now(), error=None)
        _set(message=f"{name}: готово")


# ---------- главный цикл ----------

def _run() -> None:
    connection_errors = 0
    folder_attempts: dict[str, int] = {}
    fatal: str | None = None
    try:
        db.init_db()
    except Exception as exc:
        _set(running=False, phase="error", error=f"База недоступна: {exc}",
             message=f"Диск {config.ARCHIVE_ROOT} не смонтирован?", finished_at=_now())
        return

    _set(running=True, phase="scan", error=None, started_at=_now(),
         finished_at=None, processed=0, created=0, errors=0,
         attachments=0, attachment_bytes=0, message="Подключение к Mail.ru…")
    _publish()

    try:
        while not _stop.is_set():
            try:
                with connect() as mb:
                    _set_socket_timeout(mb)
                    _scan_folders(mb)
                    if not db.folders_pending():
                        break  # всё просканировано и загружено
                    stats = db.folders_stats()
                    _set(folders_total=stats["folders"], folders_done=stats["folders_done"])
                    pending_before = [f["name"] for f in db.folders_pending()]
                    for folder in db.folders_pending():
                        if _stop.is_set():
                            break
                        attempts = folder_attempts.get(folder["name"], 0)
                        if attempts >= config.MAX_FOLDER_ATTEMPTS:
                            db.folder_update(folder["name"], status="error",
                                             error=f"попытки исчерпаны ({attempts})")
                            continue
                        try:
                            _sync_folder(mb, folder)
                            folder_attempts[folder["name"]] = 0
                        except Exception as exc:
                            folder_attempts[folder["name"]] = attempts + 1
                            db.folder_update(folder["name"], error=str(exc)[:300])
                            print(f"[archive] папка {folder['name']}: "
                                  f"{type(exc).__name__}: {exc}", flush=True)
                            raise  # обрыв связи — переходим к реконнекту
                    if not db.folders_pending():
                        break
                    pending_after = [f["name"] for f in db.folders_pending()]
                    if pending_after == pending_before:
                        fatal = ("нет прогресса по папкам: "
                                 + ", ".join(pending_after[:5]))
                        _set(error=fatal,
                             message="Загрузка остановлена: папки не обрабатываются")
                        break
            except Exception as exc:
                connection_errors += 1
                if connection_errors > config.MAX_CONNECTION_RETRIES:
                    _set(running=False, phase="error", error=str(exc),
                         message=f"Связь не восстановилась: {exc}", finished_at=_now())
                    return
                _set(phase="headers", error=str(exc),
                     message=f"Связь прервана ({exc}); повтор через "
                             f"{config.RETRY_PAUSE_SEC} с "
                             f"[{connection_errors}/{config.MAX_CONNECTION_RETRIES}]")
                if _stop.wait(config.RETRY_PAUSE_SEC):
                    break
                continue
            connection_errors = 0
        if _stop.is_set():
            _set(running=False, phase="idle", message="Остановлено вручную",
                 finished_at=_now())
        elif fatal:
            _set(running=False, phase="error", error=fatal, finished_at=_now())
        else:
            db.state_set("full_sync_done", "1")
            db.state_set("last_full_sync_at", _now())
            stats = db.folders_stats()
            _set(running=False, phase="done", folder="", error=None,
                 message=(f"Тексты загружены: писем {stats['messages']}, "
                          f"вложений {stats['attachments']}"),
                 finished_at=_now(), folders_done=stats["folders_done"])
    finally:
        _publish()


# ---------- управление ----------

def start(force: bool = False) -> dict:
    """Запускает фоновую загрузку. force=True — возобновление/дособор."""
    global _thread
    if not config.ARCHIVE_ROOT.exists():
        return {"ok": False,
                "message": f"Диск не смонтирован: {config.ARCHIVE_ROOT}"}
    with _sync_lock:
        if _thread and _thread.is_alive():
            return {"ok": False, "message": "Загрузка уже идёт"}
        db.init_db()
        if not force and db.state_get("full_sync_done") == "1":
            return {"ok": False, "message": "Архив уже загружен"}
        if force:
            # повторный проход: все папки снова в очередь, чекпоинты (last_uid)
            # целы — качнутся только новые письма; заголовки до-качаются
            with db.get_conn() as conn:
                conn.execute("UPDATE folders SET status='pending', error=NULL")
                conn.commit()
        _stop.clear()
        _thread = threading.Thread(target=_run, name="archive-sync", daemon=True)
        _thread.start()
    return {"ok": True, "message": "Загрузка запущена"}


def auto_start() -> dict:
    """Старт при запуске приложения: возобновляет незавершённую загрузку."""
    if not config.AUTOSTART:
        return {"ok": False, "message": "Автозапуск выключен"}
    try:
        db.init_db()
        if db.state_get("full_sync_done") == "1":
            return {"ok": False, "message": "Архив уже загружен"}
    except Exception as exc:
        return {"ok": False, "message": f"База архива недоступна: {exc}"}
    return start(force=True)


# ---------- проход 3: докачка крупных писем целиком ----------

def _backfill_run() -> None:
    """Докачивает крупные письма полностью (.eml + вложения), по одному."""
    attempts: dict[int, int] = {}
    try:
        db.init_db()
    except Exception as exc:
        _set(running=False, phase="error", error=f"База недоступна: {exc}",
             finished_at=_now())
        return
    _set(running=True, phase="backfill", error=None, started_at=_now(),
         finished_at=None, processed=0, created=0, errors=0,
         attachments=0, attachment_bytes=0,
         message="Докачка крупных писем целиком…")
    _publish()
    folder_classes = {f["name"]: f["folder_class"] for f in db.folders_list()}
    try:
        while not _stop.is_set():
            rows = [r for r in db.partial_messages()
                    if attempts.get(r["id"], 0) < config.MAX_FOLDER_ATTEMPTS]
            if not rows:
                break
            try:
                with connect() as mb:
                    _set_socket_timeout(mb)
                    current_folder = None
                    for row in rows:
                        if _stop.is_set():
                            break
                        if row["folder"] != current_folder:
                            mb.folder.set(row["folder"], readonly=True)
                            current_folder = row["folder"]
                        try:
                            got = False
                            for msg in mb.fetch(AND(uid=str(row["uid"])), mark_seen=False):
                                got = True
                                att_count, att_bytes = _store_full(
                                    msg, row["folder"],
                                    folder_classes.get(row["folder"], "other"))
                                with _status_lock:
                                    _status["processed"] += 1
                                    _status["attachments"] += att_count
                                    _status["attachment_bytes"] += att_bytes
                            if not got:
                                # письма уже нет на сервере — больше не ждём
                                db.update_message_content(row["id"], content_state="missing")
                            # усечённую копию больше не храним
                            partial = (config.RAW_DIR / _folder_safe(row["folder"])
                                       / f"{row['uid']}.partial.eml")
                            if partial.exists():
                                partial.unlink()
                        except Exception as exc:
                            attempts[row["id"]] = attempts.get(row["id"], 0) + 1
                            with _status_lock:
                                _status["errors"] += 1
                            print(f"[archive] докачка uid={row['uid']} "
                                  f"в {row['folder']}: {type(exc).__name__}: {exc}",
                                  flush=True)
                            raise  # обрыв связи — переподключение
                        _set(message=f"докачка: {row['folder']} uid={row['uid']} "
                                     f"({_status['processed']} готово)")
                        _publish()
                        time.sleep(config.BATCH_PAUSE_SEC)
            except Exception as exc:
                _set(phase="backfill", error=str(exc),
                     message=f"Связь прервана ({exc}); повтор…")
                if _stop.wait(config.RETRY_PAUSE_SEC):
                    break
                continue
        if _stop.is_set():
            _set(running=False, phase="idle", message="Остановлено вручную",
                 finished_at=_now())
        else:
            left = len(db.partial_messages())
            db.state_set("attachments_backfill_done", "1" if not left else "0")
            _set(running=False, phase="done", error=None,
                 message=f"Докачка завершена; осталось усечённых: {left}",
                 finished_at=_now())
    finally:
        _publish()


def backfill_start() -> dict:
    """Запускает докачку крупных писем целиком (вложения)."""
    global _thread
    if not config.ARCHIVE_ROOT.exists():
        return {"ok": False, "message": f"Диск не смонтирован: {config.ARCHIVE_ROOT}"}
    with _sync_lock:
        if _thread and _thread.is_alive():
            return {"ok": False, "message": "Загрузка уже идёт"}
        _stop.clear()
        _thread = threading.Thread(target=_backfill_run, name="archive-backfill",
                                   daemon=True)
        _thread.start()
    return {"ok": True, "message": "Докачка вложений запущена"}


def stop() -> dict:
    _stop.set()
    _set(message="Останавливаю…")
    return {"ok": True, "message": "Остановка запрошена"}
