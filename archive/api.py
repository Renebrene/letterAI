"""HTTP-интерфейс модуля «Архив»: статус загрузки и управление."""
from fastapi import APIRouter, HTTPException

from . import analyze, sync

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


# ---------- локальный анализ (rule-based, без LLM) ----------

@router.get("/analysis/status")
def analysis_status():
    return analyze.get_status()


@router.post("/analysis/start")
def analysis_start(force: bool = False):
    return analyze.start(force=force)


@router.get("/analysis/report")
def analysis_report():
    return analyze.report()


@router.get("/analysis/items")
def analysis_items(category: str = "", min_importance: int = 0, q: str = "", work_domain: str = "", limit: int = 100):
    return {"items": analyze.items(category=category, min_importance=min_importance, q=q, work_domain=work_domain, limit=limit)}


@router.post("/analysis/extract-accounts")
def analysis_extract_accounts():
    """Строит реестр аккаунтов/регистраций из размеченных писем."""
    return analyze.extract_accounts()


@router.get("/analysis/accounts")
def analysis_accounts(q: str = "", limit: int = 500):
    return {"items": analyze.accounts(q=q, limit=limit), "summary": analyze.accounts_summary()}


@router.post("/analysis/extract-contracts")
def analysis_extract_contracts():
    return analyze.extract_contracts()


@router.get("/analysis/contracts")
def analysis_contracts(q: str = "", kind: str = "", limit: int = 500):
    return {"items": analyze.contracts(q=q, kind=kind, limit=limit), "summary": analyze.contracts_summary()}


@router.post("/analysis/work-profile")
def analysis_work_profile_build():
    return analyze.build_work_profile()


@router.get("/analysis/work-profile")
def analysis_work_profile():
    return analyze.get_work_profile()
