"""HTTP-интерфейс модуля «Архив»: статус загрузки и управление."""
from fastapi import APIRouter, HTTPException

from . import sync

router = APIRouter(prefix="/api/archive", tags=["archive"])


@router.get("/status")
def status():
    """Текущий статус загрузки, папки и итоговые счётчики."""
    return sync.get_status()


@router.post("/sync")
def start_sync():
    """Запуск/возобновление полной загрузки (чекпоиды сохраняются)."""
    return sync.start(force=True)


@router.get("/messages")
def messages(folder: str = "", q: str = "", limit: int = 30):
    """Последние скачанные письма: предпросмотр содержимого архива."""
    from . import db
    return {"items": db.recent_messages(folder=folder, q=q, limit=limit)}


@router.get("/message/{message_id}")
def message(message_id: int):
    """Полное письмо из архива: текст, адреса, вложения, путь к сырью."""
    from . import db
    data = db.message_detail(message_id)
    if not data:
        raise HTTPException(status_code=404, detail="Письмо не найдено")
    return data


@router.post("/backfill")
def backfill():
    """Докачка крупных писем целиком (с вложениями) по кнопке."""
    return sync.backfill_start()


@router.post("/stop")
def stop_sync():
    """Остановка загрузки: обработанные пачки не потеряются."""
    return sync.stop()
