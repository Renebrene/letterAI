"""Скачивает вложения конкретного письма (по UID) в локальную папку.

Использует адресную выборку UID FETCH (быстро, не перебирает весь ящик).
Письмо не помечается прочитанным (BODY.PEEK).
"""
import argparse
import email
import sys
from email import policy
from pathlib import Path

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
from imap_common import connect  # noqa: E402


def fetch_raw(mb, uid: int) -> bytes | None:
    typ, data = mb.client.uid("FETCH", str(uid), "(BODY.PEEK[])")
    for part in data or []:
        if isinstance(part, tuple):
            return part[1]
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", default="INBOX")
    ap.add_argument("--uid", required=True, type=int)
    ap.add_argument("--out", default="/home/alexice/projects/letterAI/agent_uploads")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    with connect() as mb:
        mb.folder.set(args.folder, readonly=True)
        raw = fetch_raw(mb, args.uid)
        if not raw:
            print("Письмо не найдено"); return
        msg = email.message_from_bytes(raw, policy=policy.default)
        print(f"Письмо: {msg.get('From')} | {msg.get('Subject')} | {msg.get('Date')}")
        n = 0
        for part in msg.walk():
            fn = part.get_filename()
            if not fn:
                continue
            payload = part.get_payload(decode=True) or b""
            safe = fn.replace("/", "_")
            p = out / safe
            p.write_bytes(payload)
            print(f"  сохранено: {p} ({len(payload)} байт, {part.get_content_type()})")
            n += 1
        if not n:
            print("  вложений нет")


if __name__ == "__main__":
    main()
