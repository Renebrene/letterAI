"""Веб-приложение letterAI: письма, осмысление, ссылки, вложения, напоминания."""
import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import analyzer, config, db, digest, events, linkcheck
from . import imap_sync
from .workers import workers

from archive import api as archive_api
from archive import sync as archive_sync


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    events.bind_loop(asyncio.get_running_loop())
    backfilled = db.backfill_signals()
    if backfilled:
        print(f"[signals] эвристические сигналы проставлены для {backfilled} писем", flush=True)
    relevance = db.backfill_relevance()
    if relevance["skipped"] or relevance["restored"]:
        print(
            f"[relevance] пропущено нерелевантных: {relevance['skipped']}, "
            f"восстановлено в очередь: {relevance['restored']}",
            flush=True,
        )
    workers.start()
    # модуль «Архив»: возобновляет незавершённую полную загрузку почты
    archive_result = archive_sync.auto_start()
    if archive_result.get("ok"):
        print(f"[archive] {archive_result['message']}", flush=True)
    yield
    archive_sync.stop()
    workers.stop()


app = FastAPI(title="letterAI", version="1.0.0", lifespan=lifespan)
app.include_router(archive_api.router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = config.WEBAPP_DIR / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class AnalyzeRequest(BaseModel):
    model: Optional[str] = None


@app.get("/")
def index():
    """Главная страница: подставляет версию статики в URL, чтобы браузер
    не отдавал устаревший app.js/styles.css из своего кеша."""
    source = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    body = source.replace("__STATIC_VERSION__", _static_version())
    return Response(body, media_type="text/html; charset=utf-8")


def _static_version() -> str:
    """Короткий хеш статики: меняется при обновлении интерфейса."""
    digest_hash = hashlib.sha1()
    for name in ("app.js", "styles.css", "index.html", "manifest.webmanifest", "sw.js"):
        try:
            digest_hash.update((STATIC_DIR / name).read_bytes())
        except OSError:
            continue
    return digest_hash.hexdigest()[:12]


@app.middleware("http")
async def _no_cache_static(request, call_next):
    """Интерфейс всегда свежий: без Cache-Control браузер кеширует статику
    эвристически и может показать устаревший CSS/JS после обновления."""
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/static/") or path in (
        "/manifest.webmanifest", "/sw.js",
    ):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(
        STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json"
    )


@app.get("/sw.js")
def service_worker():
    source = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
    body = source.replace("__CACHE_VERSION__", _static_version())
    return Response(
        body,
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
    )


@app.get("/api/events")
async def api_events():
    """SSE-поток событий сервера (синхронизация, новые письма, анализ)."""
    async def stream():
        yield "retry: 5000\n\n"
        async for event in events.subscribe():
            payload = json.dumps(event, ensure_ascii=False)
            yield f"event: {event.get('type', 'message')}\ndata: {payload}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


class UiStateRequest(BaseModel):
    state: dict = {}


@app.get("/api/ui-state")
def ui_state_get():
    return {"state": db.get_ui_state()}


@app.put("/api/ui-state")
def ui_state_put(body: UiStateRequest):
    db.save_ui_state(body.state)
    return {"ok": True}


@app.get("/api/health")
def health():
    models = analyzer.ollama_models(timeout=2.0)
    stats = db.get_stats()
    return {
        "ok": True,
        "stats": stats,
        "ollama": {
            "url": config.OLLAMA_URL,
            "available": bool(models),
            "models": models,
            "model_email": analyzer.pick_model(config.MODEL_EMAIL, analyzer.EMAIL_FALLBACK_MODELS, models),
            "model_thread": analyzer.pick_model(config.MODEL_THREAD, analyzer.THREAD_FALLBACK_MODELS, models),
            "model_thread_deep": analyzer.pick_model(config.MODEL_THREAD_DEEP, analyzer.THREAD_FALLBACK_MODELS, models),
        },
        "sync": imap_sync.get_status(),
    }


@app.get("/api/stats")
def stats():
    data = db.get_stats()
    models = analyzer.ollama_models(timeout=1.5)
    data["ollama_ok"] = bool(models)
    data["model_email"] = analyzer.pick_model(config.MODEL_EMAIL, analyzer.EMAIL_FALLBACK_MODELS, models)
    data["model_thread"] = analyzer.pick_model(config.MODEL_THREAD, analyzer.THREAD_FALLBACK_MODELS, models)
    data["model_thread_deep"] = analyzer.pick_model(config.MODEL_THREAD_DEEP, analyzer.THREAD_FALLBACK_MODELS, models)
    return data


@app.get("/api/filters")
def filters():
    return db.get_filters()


@app.get("/api/search-suggestions")
def search_suggestions(q: str = "", field: str = ""):
    return {"items": db.search_suggestions(q=q, field=field)}


@app.get("/api/emails")
def list_emails(
    q: str = "",
    client: str = "",
    manager: str = "",
    category: str = "",
    folder: str = "",
    date_from: str = "",
    date_to: str = "",
    has_attachments: bool = False,
    has_links: bool = False,
    is_sent: bool = False,
    signal_type: str = "",
    from_email: str = "",
    analysis_status: str = "",
    thread_key: str = "",
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    filters_dict = {
        "q": q, "client": client, "manager": manager, "category": category,
        "folder": folder, "date_from": date_from, "date_to": date_to,
        "has_attachments": has_attachments, "has_links": has_links,
        "is_sent": is_sent, "signal_type": signal_type, "from_email": from_email,
        "analysis_status": analysis_status, "thread_key": thread_key,
    }
    items, total = db.query_emails(filters_dict, limit=limit, offset=offset)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@app.get("/api/emails/{email_id}")
def get_email(email_id: int):
    email = db.get_email(email_id)
    if not email:
        raise HTTPException(status_code=404, detail="Письмо не найдено")
    return email


@app.post("/api/emails/{email_id}/analyze")
def analyze_email(email_id: int, body: Optional[AnalyzeRequest] = None):
    email = db.get_email(email_id)
    if not email:
        raise HTTPException(status_code=404, detail="Письмо не найдено")
    # помечаем running, чтобы фоновый обработчик не взял письмо параллельно
    db.set_analysis_status(email_id, "running")
    try:
        result = analyzer.analyze_email(email_id, model=(body.model if body else None))
        return {"ok": True, "analysis": result, "email": db.get_email(email_id)}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "email": db.get_email(email_id)}


@app.get("/api/reminders")
def reminders(
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    include_overdue: bool = True,
):
    today = date.today()
    start = from_date or (today - timedelta(days=30)).isoformat()
    end = to_date or (today + timedelta(days=180)).isoformat()
    items = db.get_reminders(start, end, include_overdue=include_overdue)
    return {
        "items": items,
        "tagged": db.get_tagged_reminders(),
        "from": start,
        "to": end,
        "today": today.isoformat(),
    }


@app.get("/api/digest/days")
def digest_days():
    return digest.get_days()


@app.get("/api/digest/day")
def digest_day(date: str = ""):
    try:
        return digest.build_day(date or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/digest/brands")
def digest_brands():
    days = digest.get_days()
    return {
        "items": digest.list_brands(),
        "date_min": days["date_min"],
        "date_max": days["date_max"],
        "total_days": days["total_days"],
    }


@app.get("/api/digest/brand")
def digest_brand(
    brand: str = Query(...),
    from_date: str = Query("", alias="from"),
    to_date: str = Query("", alias="to"),
):
    try:
        return digest.build_brand_history(brand, from_date or None, to_date or None)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/digest/senders")
def digest_senders(
    from_date: str = Query("", alias="from"),
    to_date: str = Query("", alias="to"),
):
    try:
        return digest.list_senders(from_date or None, to_date or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/digest/news")
def digest_news(
    from_date: str = Query("", alias="from"),
    to_date: str = Query("", alias="to"),
    limit: int = Query(200, ge=1, le=500),
):
    try:
        return digest.build_news(from_date or None, to_date or None, limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/threads")
def threads(q: str = "", limit: int = Query(30, ge=1, le=100),
            offset: int = Query(0, ge=0)):
    items, total = db.get_threads(limit=limit, offset=offset, q=q)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@app.post("/api/threads/analyze")
def analyze_thread(body: AnalyzeRequest, thread_key: str = Query(...)):
    messages = db.get_thread_messages(thread_key)
    if not messages:
        raise HTTPException(status_code=404, detail="Цепочка не найдено")
    try:
        result = analyzer.analyze_thread(thread_key, model=body.model)
        return {"ok": True, "summary": result}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@app.post("/api/sync")
def sync(folders: str = "", limit: int = 0):
    folder_list = [f.strip() for f in folders.split(",") if f.strip()] or None
    started = workers.trigger_sync(folders=folder_list, limit=limit)
    return {"started": started, "status": imap_sync.get_status()}


@app.get("/api/sync/status")
def sync_status():
    return imap_sync.get_status()


@app.post("/api/links/{link_id}/check")
def check_link(link_id: int):
    link = db.get_link(link_id)
    if not link:
        raise HTTPException(status_code=404, detail="Ссылка не найдена")
    result = linkcheck.check_link_row(link)
    return {"ok": True, "link": db.get_link(link_id), "result": result}


@app.get("/api/attachments/{attachment_id}")
def attachment(attachment_id: int, download: bool = False):
    row = db.get_attachment(attachment_id)
    if not row:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    if not row.get("path"):
        raise HTTPException(status_code=404, detail="Файл не скачан (слишком большой)")
    path = (config.STORAGE_DIR / row["path"]).resolve()
    storage = config.STORAGE_DIR.resolve()
    if storage not in path.parents or not path.exists():
        raise HTTPException(status_code=404, detail="Файл отсутствует на диске")
    disposition = "attachment" if download else "inline"
    return FileResponse(
        path,
        filename=row.get("filename") or path.name,
        media_type=row.get("content_type") or "application/octet-stream",
        content_disposition_type=disposition,
    )


@app.get("/api/attachments/{attachment_id}/thumb")
def attachment_thumb(attachment_id: int):
    row = db.get_attachment(attachment_id)
    if not row or not row.get("path"):
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    if row.get("kind") != "image" and not (row.get("content_type") or "").startswith("image/"):
        raise HTTPException(status_code=404, detail="Миниатюра только для изображений")
    source = (config.STORAGE_DIR / row["path"]).resolve()
    if not source.exists():
        raise HTTPException(status_code=404, detail="Файл отсутствует")
    thumb = config.THUMBS_DIR / f"{attachment_id}.jpg"
    try:
        if not thumb.exists() or thumb.stat().st_mtime < source.stat().st_mtime:
            from PIL import Image

            with Image.open(source) as image:
                image = image.convert("RGB")
                image.thumbnail((640, 480))
                thumb.parent.mkdir(parents=True, exist_ok=True)
                image.save(thumb, "JPEG", quality=85)
        return FileResponse(thumb, media_type="image/jpeg")
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"Не удалось создать миниатюру: {exc}")
