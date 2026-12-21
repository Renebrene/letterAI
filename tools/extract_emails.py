"""Read-only выгрузка писем из выбранных папок в локальный датасет (JSONL).

Письма НЕ помечаются прочитанными. Вложения не скачиваются — сохраняются
только их метаданные (имя, тип, размер). Тела писем и ссылки сохраняются
полностью для последующего анализа.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
from imap_common import connect  # noqa: E402

FOLDERS = ["экраны/июль", "экраны/август"]
OUT = Path("/home/alexice/projects/letterAI/data")
OUT.mkdir(parents=True, exist_ok=True)
JSONL = OUT / "emails_2026-07_2026-08.jsonl"

URL_RE = re.compile(r"https?://[^\s\"'<>()\[\]{}]+")


def links_from(text: str) -> list[str]:
    return sorted(set(URL_RE.findall(text or "")))


def record(msg, folder: str) -> dict:
    text = msg.text or ""
    html = msg.html or ""
    atts = []
    for a in msg.attachments:
        atts.append({
            "filename": a.filename,
            "content_type": a.content_type,
            "size": len(a.payload) if a.payload else 0,
            "is_inline": getattr(a, "content_disposition", "") == "inline",
        })
    return {
        "folder": folder,
        "uid": msg.uid,
        "date": msg.date_str,
        "from": msg.from_,
        "to": msg.to,
        "subject": msg.subject,
        "text_len": len(text),
        "text": text,
        "links": links_from(text) + links_from(html),
        "attachments": atts,
    }


def main() -> None:
    total = 0
    with connect() as mb, JSONL.open("w", encoding="utf-8") as fh:
        for folder in FOLDERS:
            mb.folder.set(folder)
            n = 0
            for msg in mb.fetch("ALL", mark_seen=False, bulk=True):
                fh.write(json.dumps(record(msg, folder), ensure_ascii=False) + "\n")
                n += 1
                if n % 25 == 0:
                    print(f"  {folder}: {n}", file=sys.stderr, flush=True)
            print(f"{folder}: выгружено {n}", file=sys.stderr, flush=True)
            total += n
    print(f"ВСЕГО: {total} → {JSONL}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
