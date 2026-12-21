"""Оркестратор: почта → осмысление + извлечение «адрес ↔ креатив» → Google Sheet.

Режимы выбора писем:
  --root "экраны"     обработать папку и все её подпапки (архив по месяцам);
  (по умолчанию)      INBOX, только отправители @albion.su.

Для каждого письма: если найден план (xls-файл или HTML-таблица в теле) — пишем
строки «адрес ↔ креатив»; иначе письмо ПРОПУСКАЕМ. Локальная модель (llm.py)
вызывается только для плановых писем. Из облаков ничего не скачиваем — только
фиксируем ссылки. Почта не изменяется (read-only). Сбой одного письма не рушит
прогон.
"""
import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
from imap_common import connect  # noqa: E402
import gsheet  # noqa: E402
import llm  # noqa: E402
import plan_parser  # noqa: E402

URL_RE = re.compile(r"https?://[^\s\"'<>()\[\]{}]+")
CLOUD_HINTS = ("disk.yandex", "disk.360.yandex", "cloud.mail", "drive.google",
               "docs.google", "dropbox", "1drv.ms", "mega.nz")
UPLOADS = Path("/home/alexice/projects/letterAI/agent_uploads")


def email_of(s):
    m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", s or "")
    return m.group(0).lower() if m else ""


def client_hint(subject):
    s = re.sub(r"^(re|fwd|fw|пересл|ответ)\s*:\s*", "", subject or "", flags=re.I)
    return re.split(r"[\/_|]|//", s)[0].strip()[:40]


def folder_targets(mb, root):
    names = [f.name for f in mb.folder.list()]
    return [n for n in names if n == root or n.startswith(root + "/")]


def parse_xls_plan(payload, filename):
    suffix = ".xlsx" if filename.lower().endswith("xlsx") else ".xls"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(payload)
        tmp = f.name
    try:
        return plan_parser.parse_plan(tmp)
    except Exception:
        return []


def process(msg, ws, mb, counters):
    """Обрабатывает одно письмо. Возвращает метку результата."""
    em = email_of(msg.from_)
    html = msg.html or ""
    text = msg.text or ""
    atts, xls_rows = [], []
    for a in msg.attachments:
        fn = a.filename or ""
        payload = a.payload or b""
        atts.append(fn)
        if fn.lower().endswith((".xls", ".xlsx")):
            UPLOADS.mkdir(exist_ok=True)
            (UPLOADS / fn.replace("/", "_")).write_bytes(payload)
            xls_rows += parse_xls_plan(payload, fn)

    links = sorted(set(URL_RE.findall(text + html)))
    cloud = [l for l in links if any(h in l for h in CLOUD_HINTS)]
    email_dt = msg.date.strftime("%d.%m.%Y %H:%M") if msg.date else ""
    hint = client_hint(msg.subject)

    plan_rows = plan_parser.parse_inline_tables(html, client_hint=hint) or xls_rows
    if not plan_rows:                       # неплановые — пропускаем
        counters["skip"] += 1
        return f"[пропуск] {em:18} | {(msg.subject or '')[:42]}"

    und = llm.understand_email(msg.subject, msg.from_, text, atts, links)
    client = (und.get("client") or "").strip() or hint
    for row in plan_rows:
        if not row[0]:
            row[0] = client
    if cloud:
        plan_rows[0][7] = ", ".join(cloud[:3])
    ws.append_rows([[email_dt] + r for r in plan_rows],
                   value_input_option="USER_ENTERED")
    counters["plan"] += 1
    return f"[план {len(plan_rows):<3}] {em:18} | {(msg.subject or '')[:42]}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=None, help="папка с подпапками, напр. экраны")
    ap.add_argument("--folders", default=None, help="явный список папок через запятую")
    ap.add_argument("--domains", nargs="*", default=None,
                    help="фильтр отправителей (по умолчанию для INBOX: @albion.su)")
    ap.add_argument("--limit", type=int, default=0, help="макс. писем на папку (0 = все)")
    ap.add_argument("--max", type=int, default=0, help="общий лимит обрабатываемых писем")
    ap.add_argument("--exclude", nargs="*", default=[], help="папки-исключения")
    ap.add_argument("--clear", action="store_true", help="очистить лист перед заполнением")
    ap.add_argument("--state-file", default=None,
                    help="файл учёта обработанных UID (чтобы не дублировать)")
    args = ap.parse_args()

    state_path = Path(args.state_file) if args.state_file else None
    seen: set = set()
    if state_path and state_path.exists():
        try:
            seen = set(json.loads(state_path.read_text()))
        except Exception:
            seen = set()

    def save_state():
        if state_path:
            state_path.write_text(json.dumps(sorted(seen)))

    sh = gsheet.open_sheet()
    ws = sh.sheet1
    if args.clear:
        ws.clear()
        ws.update([gsheet.HEADERS], "A1")
        ws.format("A1:J1", {"textFormat": {"bold": True}})
        ws.freeze(rows=1)
    gsheet.ensure_headers(sh)
    gsheet.apply_date_colors(sh)

    counters = {"mail": 0, "plan": 0, "skip": 0}
    t0 = time.time()
    with connect() as mb:
        if args.folders:
            folders = [f.strip() for f in args.folders.split(",") if f.strip()]
        elif args.root:
            folders = [f for f in folder_targets(mb, args.root) if f not in args.exclude]
        else:
            folders = ["INBOX"]
        domains = args.domains if args.domains is not None else (
            [] if args.root or args.folders else ["@albion.su"])

        stop = False
        for folder in folders:
            mb.folder.set(folder, readonly=True)
            print(f"\n### {folder} ({len(list(mb.uids()))} писем)", flush=True)
            for msg in mb.fetch("ALL", mark_seen=False, limit=(args.limit or None),
                                reverse=True):
                if domains and not any(email_of(msg.from_).endswith(d) for d in domains):
                    continue
                if state_path and str(msg.uid) in seen:      # уже обработано ранее
                    continue
                if args.max and counters["mail"] >= args.max:
                    stop = True
                    break
                counters["mail"] += 1
                try:
                    mark = process(msg, ws, mb, counters)
                except Exception as e:                     # один сбой — не рушим прогон
                    mark = f"[ОШИБКА] {email_of(msg.from_):18} | {type(e).__name__}: {e}"
                if state_path:
                    seen.add(str(msg.uid))
                    if counters["mail"] % 20 == 0:
                        save_state()
                print(f"{counters['mail']:>4}. {mark}", flush=True)
            if stop:
                break

    save_state()
    c = counters
    print(f"\nГОТОВО: писем={c['mail']}, плановых={c['plan']}, пропущено={c['skip']}, "
          f"время={time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
