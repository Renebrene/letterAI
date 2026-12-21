"""Пошаговый разбор писем из папки (для построения алгоритма вручную).

  --list [--only-plan]   список писем папки (при --only-plan — только с данными плана)
  --index N              открыть письмо №N: тема, тело, таблицы, вложения, ссылки

Read-only, письма не помечаются прочитанными.
"""
import argparse
import re
import sys

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
from imap_common import connect  # noqa: E402
import plan_parser  # noqa: E402

URL_RE = re.compile(r"https?://[^\s\"'<>()\[\]{}]+")


def fingerprint(m):
    atts = [a.filename or "" for a in m.attachments]
    html = m.html or ""
    rows = plan_parser.parse_inline_tables(html, client_hint="")
    links = sorted(set(URL_RE.findall((m.text or "") + html)))
    return atts, rows, links


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", required=True)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--only-plan", action="store_true")
    ap.add_argument("--index", type=int, default=None)
    args = ap.parse_args()

    with connect() as mb:
        mb.folder.set(args.folder, readonly=True)
        msgs = list(mb.fetch("ALL", mark_seen=False))
        print(f"# папка {args.folder}: {len(msgs)} писем")

        if args.list or args.index is None:
            for i, m in enumerate(msgs):
                atts, rows, links = fingerprint(m)
                xls = [a for a in atts if a.lower().endswith((".xls", ".xlsx"))]
                if args.only_plan and not rows and not xls:
                    continue
                tag = f"tbl={len(rows):<3}" if rows else "       "
                print(f"{i:>3} | {m.date_str[:16]:16} | {m.from_[:24]:24} | "
                      f"{(m.subject or '')[:42]:42} | {tag} xls={xls} att={len(atts)} lnk={len(links)}")
            return

        m = msgs[args.index]
        atts, rows, links = fingerprint(m)
        print(f"ИНДЕКС {args.index} | uid={m.uid}")
        print(f"От: {m.from_}\nКому: {m.to}\nДата: {m.date_str}\nТема: {m.subject}")
        print(f"\nВложения ({len(atts)}): {[(a, len(m.attachments[j].payload or b'')) for j, a in enumerate(atts)]}")
        print(f"\nСсылки ({len(links)}):")
        for l in links[:15]:
            print("   ", l)
        print(f"\nТаблица «адрес↔креатив» извлечено строк: {len(rows)}")
        for r in rows[:8]:
            print("   ", r)
        print("\nТЕЛО (первые 1500 симв.):")
        print((m.text or "")[:1500])


if __name__ == "__main__":
    main()
