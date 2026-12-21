"""Проверка доступности ссылок без скачивания содержимого."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import httpx

from . import db
from .utils import now_iso

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36 letterAI-link-check"
    ),
    "Accept": "*/*",
}


def _classify(code: int | None, final_url: str | None) -> str:
    low = (final_url or "").lower()
    if code in (401, 403):
        return "auth"
    if code is not None and 200 <= code < 400:
        if any(marker in low for marker in (
            "passport.", "/login", "signin", "auth.", "oauth",
            "accounts.google.com", "account.yandex", "sso.",
        )):
            return "auth"
        return "ok"
    if code in (404, 410):
        return "broken"
    return "error"


def check_url(url: str, timeout: float = 12.0) -> dict:
    """HEAD, при отказе — GET без чтения тела. Ссылки не сохраняются."""
    code: int | None = None
    final_url: str | None = None
    error: str | None = None
    with httpx.Client(follow_redirects=True, timeout=timeout, headers=HEADERS) as client:
        try:
            response = client.head(url)
            code, final_url = response.status_code, str(response.url)
            if code in (400, 403, 405, 501) or code >= 500:
                with client.stream("GET", url) as response2:
                    code, final_url = response2.status_code, str(response2.url)
        except Exception as first_error:
            try:
                with client.stream("GET", url) as response2:
                    code, final_url = response2.status_code, str(response2.url)
            except Exception as exc:
                code = None
                final_url = None
                error = f"{type(first_error).__name__}: {first_error}; GET: {type(exc).__name__}: {exc}"
    status = _classify(code, final_url) if code is not None else "error"
    return {
        "status": status,
        "http_code": code,
        "final_url": final_url,
        "error": (error or "")[:500] or None,
    }


def _cache_fresh(checked_at: str | None, days: int = 7) -> bool:
    if not checked_at:
        return False
    try:
        value = datetime.fromisoformat(checked_at)
    except ValueError:
        return False
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return datetime.now().astimezone() - value < timedelta(days=days)


def check_link_row(link: dict) -> dict:
    url = link["url"]
    cached = db.get_url_cache(url)
    if cached and _cache_fresh(cached.get("checked_at")):
        result = {
            "status": cached.get("status"),
            "http_code": cached.get("http_code"),
            "final_url": cached.get("final_url"),
            "error": cached.get("error"),
        }
    else:
        result = check_url(url)
        db.save_url_check(url, result)
    db.apply_link_check(url, result)
    return result


def process_pending(limit: int = 16, workers: int = 8) -> int:
    links = db.get_unchecked_links(limit)
    if not links:
        return 0

    def run(link: dict) -> None:
        try:
            check_link_row(link)
        except Exception as exc:
            try:
                db.apply_link_check(link["url"], {
                    "status": "error", "http_code": None,
                    "final_url": None, "error": str(exc)[:500],
                })
            except Exception as db_exc:
                print(f"[links] не удалось сохранить ошибку: {db_exc}", flush=True)

    # Сетевые проверки идут параллельно; запись в SQLite короткая (WAL).
    with ThreadPoolExecutor(max_workers=min(workers, len(links))) as pool:
        list(pool.map(run, links))
    return len(links)


if __name__ == "__main__":
    url = "https://disk.yandex.ru"
    print(now_iso(), url)
    print(check_url(url))
