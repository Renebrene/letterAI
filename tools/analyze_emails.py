"""Анализ локального датасета писем: отправители, ссылки, вложения, темы."""
import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

JSONL = Path("/home/alexice/projects/letterAI/data/emails_2026-07_2026-08.jsonl")

CLOUD = {
    "drive.google.com": "Google Drive", "docs.google.com": "Google Docs",
    "disk.yandex.ru": "Яндекс.Диск", "yadi.sk": "Яндекс.Диск",
    "cloud.mail.ru": "Mail.ru Облако", "dropbox.com": "Dropbox",
    "1drv.ms": "OneDrive", "onedrive.live.com": "OneDrive",
    "mega.nz": "MEGA", "fex.net": "FEX", "dropmefiles.com": "DropMeFiles",
    "transfiles.ru": "TransFiles", "files.mail.ru": "Mail.ru Файлы",
    "icloud.com": "iCloud", "getpcloud.com": "pCloud", "pcloud.com": "pCloud",
}


def email_of(s: str) -> str:
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", s or "")
    return m.group(0).lower() if m else (s or "").strip().lower()


def norm_subject(s: str) -> str:
    s = re.sub(r"^(re|fwd|fw|пересл|ответ)\s*:\s*", "", s or "", flags=re.I)
    s = re.sub(r"\d+", "#", s)
    return s.strip().lower()[:80]


def main() -> None:
    rows = [json.loads(l) for l in JSONL.open(encoding="utf-8")]
    print(f"Писем: {len(rows)}")
    dates = sorted(r["date"] for r in rows)
    print(f"Диапазон: {dates[0]} .. {dates[-1]}\n")

    with_att = [r for r in rows if r["attachments"]]
    with_lnk = [r for r in rows if r["links"]]
    print(f"С вложениями: {len(with_att)}  |  Со ссылками: {len(with_lnk)}\n")

    print("=== ТОП-25 ОТПРАВИТЕЛЕЙ ===")
    for em, c in Counter(email_of(r["from"]) for r in rows).most_common(25):
        print(f"{c:>4}  {em}")

    print("\n=== ДОМЕНЫ ССЫЛОК (топ-25) ===")
    dom = Counter()
    for r in rows:
        for u in r["links"]:
            try:
                dom[urlparse(u).netloc.lower()] += 1
            except Exception:
                pass
    for d, c in dom.most_common(25):
        tag = f"  <-- {CLOUD[d]}" if d in CLOUD else ""
        print(f"{c:>4}  {d}{tag}")

    print("\n=== ТИПЫ ВЛОЖЕНИЙ ===")
    exts = Counter()
    for r in rows:
        for a in r["attachments"]:
            fn = (a["filename"] or "").lower()
            ext = fn.rsplit(".", 1)[-1] if "." in fn else a["content_type"]
            exts[ext] += 1
    for e, c in exts.most_common(20):
        print(f"{c:>4}  .{e}")

    print("\n=== ТОП-30 ШАБЛОНОВ ТЕМ ===")
    for s, c in Counter(norm_subject(r["subject"]) for r in rows).most_common(30):
        print(f"{c:>4}  {s}")

    print("\n=== 5 ПРИМЕРОВ ПИСЕМ ===")
    picks = with_att[:2] + with_lnk[:2] + rows[:1]
    seen = set()
    for r in picks:
        if r["uid"] in seen:
            continue
        seen.add(r["uid"])
        print("-" * 70)
        print(f"[{r['folder']}] {r['date']}\nFrom: {r['from']}\nSubj: {r['subject']}")
        if r["attachments"]:
            print("ATT:", [(a['filename'], a['size']) for a in r["attachments"]])
        if r["links"]:
            print("LINKS:", r["links"][:5])
        print("TEXT:", (r["text"] or "")[:700].replace("\n", " "))


if __name__ == "__main__":
    main()
