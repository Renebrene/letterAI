"""Фоновые процессы: синхронизация почты, анализ писем, проверка ссылок."""
import shutil
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import analyzer, config, db, imap_sync, linkcheck, events


class Workers:
    def __init__(self):
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._sync_thread: threading.Thread | None = None
        self._sync_trigger_lock = threading.Lock()

    # ---------- синхронизация ----------
    def _should_sync(self) -> bool:
        if imap_sync._sync_lock.locked():
            return False
        last = db.sync_state_get("last_sync_finished")
        if not last:
            return True
        try:
            finished = datetime.fromisoformat(last)
            if finished.tzinfo is None:
                finished = finished.replace(tzinfo=datetime.now().astimezone().tzinfo)
        except ValueError:
            return True
        status = db.sync_state_get("last_sync_status")
        interval = timedelta(minutes=config.SYNC_INTERVAL_MIN)
        if status == "error":
            interval = timedelta(minutes=min(5, config.SYNC_INTERVAL_MIN))
        return datetime.now().astimezone() - finished >= interval

    def trigger_sync(self, folders: list[str] | None = None, limit: int = 0) -> bool:
        with self._sync_trigger_lock:
            if imap_sync._sync_lock.locked():
                return False
            if self._sync_thread and self._sync_thread.is_alive():
                return False
            target = self._run_sync
            self._sync_thread = threading.Thread(
                target=target, kwargs={"folders": folders, "limit": limit},
                name="imap-sync", daemon=True,
            )
            self._sync_thread.start()
            return True

    def _run_sync(self, folders: list[str] | None = None, limit: int = 0) -> None:
        try:
            result = imap_sync.sync_all(folders=folders, limit=limit)
            print(f"[sync] {result.get('message')}", flush=True)
        except Exception as exc:
            print(f"[sync] необработанная ошибка: {type(exc).__name__}: {exc}", flush=True)
            return
        try:
            events.publish({
                "type": "sync",
                "status": imap_sync.get_status(),
                "created": int(result.get("created") or 0),
            })
            if result.get("created"):
                events.publish({"type": "new_emails", "count": int(result["created"])})
        except Exception as exc:
            print(f"[events] {type(exc).__name__}: {exc}", flush=True)
        try:
            rel = db.backfill_relevance()
            if rel["skipped"] or rel["restored"]:
                print(
                    f"[relevance] пропущено нерелевантных: {rel['skipped']}, "
                    f"восстановлено в очередь: {rel['restored']}",
                    flush=True,
                )
        except Exception as exc:
            print(f"[relevance] {type(exc).__name__}: {exc}", flush=True)

    def _sync_loop(self) -> None:
        self._stop.wait(2.0)
        while not self._stop.is_set():
            try:
                if self._should_sync():
                    if self.trigger_sync():
                        print("[sync] запущена фоновая синхронизация", flush=True)
            except Exception as exc:
                print(f"[sync-loop] {type(exc).__name__}: {exc}", flush=True)
            self._stop.wait(20.0)

    # ---------- анализ писем ----------
    def _analyzer_loop(self) -> None:
        self._stop.wait(3.0)
        while not self._stop.is_set():
            try:
                if not analyzer.ollama_models(timeout=2.0):
                    self._stop.wait(30.0)
                    continue
                pending = db.get_pending_email()
                if pending:
                    analyzer.analyze_email(pending["id"])
                    events.publish({"type": "analysis", "email_id": pending["id"]})
                    self._stop.wait(0.3)
                    continue
            except Exception as exc:
                print(f"[analyzer] письмо не разобрано: {type(exc).__name__}: {exc}", flush=True)
            self._stop.wait(3.0)

    # ---------- проверка ссылок ----------
    def _link_loop(self) -> None:
        self._stop.wait(2.0)
        while not self._stop.is_set():
            processed = 0
            try:
                processed = linkcheck.process_pending(limit=16, workers=8)
            except Exception as exc:
                print(f"[links] {type(exc).__name__}: {exc}", flush=True)
            self._stop.wait(1.0 if processed else 5.0)

    # ---------- ночной бэкап ----------
    def _seconds_until_backup(self) -> float:
        now = datetime.now()
        target = now.replace(hour=config.BACKUP_HOUR, minute=0, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return max(1.0, (target - now).total_seconds())

    def _run_backup(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        db_dir = config.BACKUP_DIR / "db"
        dest = db.backup_database(db_dir / f"letterai-{stamp}.db")
        cutoff = time.time() - config.BACKUP_RETENTION_DAYS * 86400
        pruned = 0
        for old in db_dir.glob("letterai-*.db"):
            try:
                if old.name != Path(dest).name and old.stat().st_mtime < cutoff:
                    old.unlink()
                    pruned += 1
            except OSError:
                pass
        copied = 0
        copied_bytes = 0
        source_root = config.ATTACHMENTS_DIR
        mirror_root = config.BACKUP_DIR / "attachments"
        if source_root.exists():
            for path in source_root.rglob("*"):
                if not path.is_file():
                    continue
                target = mirror_root / path.relative_to(source_root)
                try:
                    stat = path.stat()
                    if target.exists():
                        target_stat = target.stat()
                        if (target_stat.st_size == stat.st_size
                                and abs(target_stat.st_mtime - stat.st_mtime) < 2):
                            continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)
                    copied += 1
                    copied_bytes += stat.st_size
                except OSError as exc:
                    print(f"[backup] пропуск {path}: {exc}", flush=True)
        db.sync_state_set("last_backup_at", datetime.now().isoformat(timespec="seconds"))
        db.sync_state_set("last_backup_dest", dest)
        print(
            f"[backup] БД: {dest}; вложений скопировано: {copied} "
            f"({copied_bytes / 1048576:.1f} МБ), удалено старых снимков: {pruned}",
            flush=True,
        )

    def _backup_loop(self) -> None:
        while not self._stop.is_set():
            if self._stop.wait(self._seconds_until_backup()):
                break
            try:
                self._run_backup()
            except Exception as exc:
                print(f"[backup] {type(exc).__name__}: {exc}", flush=True)
                try:
                    db.sync_state_set("last_backup_status", f"error: {exc}")
                except Exception:
                    pass

    # ---------- жизненный цикл ----------
    def start(self) -> None:
        self._stop.clear()
        specs = [
            (self._sync_loop, "sync-scheduler"),
            (self._analyzer_loop, "analyzer"),
            (self._link_loop, "link-checker"),
            (self._backup_loop, "nightly-backup"),
        ]
        for target, name in specs:
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=3.0)


workers = Workers()
