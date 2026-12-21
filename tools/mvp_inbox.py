"""MVP: взять свежие входящие от *@albion.su и отдать их на суммаризацию.

Read-only: письма не помечаются прочитанными. Результат — JSONL со списком
писем (from, subject, date, text, links, attachments), готовый для summarize.
"""
import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
from imap_common import connect  # noqa: E402

URL_RE = re.compile(r"https?://[^\s\"'<>()\[\]{}]+")
DEFAULT_DOMAINS = ("@albion.su",)   # можно добавить "@albion-tour.ru"


def email_of(s: str) -> str:
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", s or "")
    return m.group(0).lower() if m else ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default=None, help="IMAP-дата, напр. 01-Oct-2026")
    ap.add_argument("--limit", type=int, default=40, help="макс. писем (свежие)")
    ap.add_argument("--domains", nargs="*", default=list(DEFAULT_DOMAINS))
    ap.add_argument("--out", default="/home/alexice/projects/letterAI/data/new_inbound.jsonl")
    args = ap.parse_args()

    criteria = f'(SINCE {args.since})' if args.since else "ALL"
    out = Path(args.out)
    kept = 0
    with connect() as mb, out.open("w", encoding="utf-8") as fh:
        mb.folder.set("INBOX", readonly=True)
        for msg in mb.fetch(criteria, mark_seen=False, limit=args.limit, reverse=True):
            em = email_of(msg.from_)
            if not any(em.endswith(d) for d in args.domains):
                continue
            rec = {
                "uid": msg.uid, "date": msg.date_str, "from": em,
                "subject": msg.subject, "text": msg.text or "",
                "links": sorted(set(URL_RE.findall((msg.text or "") + (msg.html or "")))),
                "attachments": [{"filename": a.filename, "content_type": a.content_type,
                                 "size": len(a.payload) if a.payload else 0}
                                for a in msg.attachments],
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            kept += 1
    print(f"Отобрано {kept} писем от {args.domains} → {out}")


if __name__ == "__main__":
    main()
