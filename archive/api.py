"""HTTP-интерфейс модуля «Архив»: статус загрузки и управление."""
from fastapi import APIRouter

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


@router.post("/stop")
def stop_sync():
    """Остановка загрузки: обработанные пачки не потеряются."""
    return sync.stop()
