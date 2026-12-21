"""Dry-run сортировки: идём по INBOX, берём письма @albion.su и смотрим,
что из них извлекается (разбивка в теле / файл-план / фото / ссылки / прочее).

Ничего не пишет в таблицу и не меняет почту (read-only).
"""
import argparse
import email
import re
import sys
import tempfile
from collections import Counter
from email import policy
from pathlib import Path

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
from imap_common import connect  # noqa: E402
import plan_parser  # noqa: E402

URL_RE = re.compile(r"https?://[^\s\"'<>()\[\]{}]+")
IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")


def email_of(s):
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", s or "")
    return m.group(0).lower() if m else ""


def client_hint(subject):
    s = re.sub(r"^(re|fwd|fw|пересл|ответ)\s*:\s*", "", subject or "", flags=re.I)
    return re.split(r"[\/_|]|//", s)[0].strip()[:40]


def parse_xls_plan(payload: bytes, filename: str):
    suffix = ".xlsx" if filename.lower().endswith("xlsx") else ".xls"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(payload)
        tmp = f.name
    try:
        return plan_parser.parse_plan(tmp)
    except Exception:
        return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=150)
    args = ap.parse_args()

    types = Counter()
    with connect() as mb:
        mb.folder.set("INBOX", readonly=True)
        for msg in mb.fetch("ALL", mark_seen=False, limit=args.limit, reverse=True):
            em = email_of(msg.from_)
            if not em.endswith("@albion.su"):
                continue
            raw = mb.client.uid("FETCH", str(msg.uid), "(BODY.PEEK[])")[1]
            blob = [p[1] for p in raw if isinstance(p, tuple)][0]
            full = email.message_from_bytes(blob, policy=policy.default)

            html = text = ""
            atts, xls_rows = [], []
            for part in full.walk():
                ct = part.get_content_type()
                fn = part.get_filename()
                if ct == "text/html" and not html:
                    html = part.get_content()
                elif ct == "text/plain" and not text:
                    text = part.get_content()
                elif fn:
                    payload = part.get_payload(decode=True) or b""
                    atts.append(fn)
                    if fn.lower().endswith((".xls", ".xlsx")):
                        xls_rows += parse_xls_plan(payload, fn)

            hint = client_hint(msg.subject)
            inline_rows = plan_parser.parse_inline_tables(html, client_hint=hint)
            links = sorted(set(URL_RE.findall((text or "") + (html or ""))))

            if inline_rows:
                kind = "разбивка-в-теле"
                nrows = len(inline_rows)
            elif xls_rows:
                kind = "план-файл(xls)"
                nrows = len(xls_rows)
            elif any(a.lower().endswith((".xls", ".xlsx")) for a in atts):
                kind = "xls-без-плана"
                nrows = 0
            elif atts and all(a.lower().endswith(IMG_EXT) for a in atts):
                kind = "фото"
                nrows = 0
            elif links:
                kind = "ссылки/облако"
                nrows = 0
            else:
                kind = "прочее"
                nrows = 0
            types[kind] += 1

            print(f"[{kind:16}] строк={nrows:<4} прилож={atts} ссылок={len(links)} "
                  f"| {em} | {(msg.subject or '')[:55]}")

    print("\nИТОГ по типам:", dict(types))


if __name__ == "__main__":
    main()
