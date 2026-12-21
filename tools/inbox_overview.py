"""Read-only обзор папки INBOX: объём, отправители, доля @albion.su."""
import re
import sys
from collections import Counter

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
from imap_common import connect  # noqa: E402

SAMPLE = 300  # сколько последних писем смотрим (заголовки)


def email_of(s: str) -> str:
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", s or "")
    return m.group(0).lower() if m else (s or "").strip().lower()


with connect() as mb:
    for folder in ["INBOX", "INBOX/От Меня"]:
        try:
            mb.folder.set(folder)
            n = len(list(mb.uids()))
            print(f"\n===== {folder}: {n} писем =====")
            senders, subs_alb, subs_ext = Counter(), [], []
            for i, msg in enumerate(mb.fetch("ALL", headers_only=True,
                                             mark_seen=False, limit=SAMPLE, reverse=True)):
                em = email_of(msg.from_)
                senders[em] += 1
                if em.endswith("@albion.su"):
                    if len(subs_alb) < 12:
                        subs_alb.append(msg.subject)
                elif len(subs_ext) < 12:
                    subs_ext.append((em, msg.subject))
            print("ТОП-20 отправителей:")
            for em, c in senders.most_common(20):
                print(f"  {c:>4}  {em}")
            alb = sum(c for em, c in senders.items() if em.endswith("@albion.su"))
            print(f"\nИз просмотренных {sum(senders.values())}: @albion.su = {alb}, прочие = {sum(senders.values()) - alb}")
            print("\nПримеры тем @albion.su:")
            for s in subs_alb:
                print("   -", s)
            print("\nПримеры внешних (отправитель | тема):")
            for em, s in subs_ext:
                print(f"   - {em} | {s}")
        except Exception as e:
            print(f"{folder}: ERROR {e}")
