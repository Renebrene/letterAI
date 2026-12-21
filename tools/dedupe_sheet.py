"""Чистка и дедупликация таблицы плана прямо в Google Sheet.

- чистит «Клиент» (снимает префиксы RE:/Fwd:/Fwd[n]:/… многократно, обрезает по //);
- схлопывает строки по ключу Клиент+Адрес+Сторона+Дата старта;
- при слиянии заполняет пустые поля из дублей, ссылки объединяет;
- перезаписывает лист и перевешивает правила подсветки.
"""
import datetime as dt
import re
import sys

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
import gsheet  # noqa: E402

PREFIX_RE = re.compile(r"^\s*(re|fwd|fw|пересл|ответ|aw|sv|vs)\s*(\[\d+\])?\s*:\s*",
                       flags=re.I)


def clean_client(c: str) -> str:
    c = (c or "").strip()
    while True:                                  # многократно снять префиксы
        nc = PREFIX_RE.sub("", c)
        if nc == c:
            break
        c = nc.strip()
    c = re.split(r"\s*//\s*", c)[0]              # «Самокат // Запуск // …» → Самокат
    c = re.split(r"\s*\|\s*", c)[0]
    return c.strip(" -–—,")


def date_key(s: str):
    s = (s or "").strip()
    m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})", s)
    if m:
        d, mo, y = map(int, m.groups())
        try:
            return dt.date(y, mo, d).toordinal()
        except ValueError:
            pass
    return 10**9  # пустые/непарсимые — в конец


def main():
    sh = gsheet.open_sheet()
    ws = sh.sheet1
    vals = ws.get_all_values()
    header, data = vals[0], vals[1:]

    groups, order = {}, []
    for r in data:
        r = (list(r) + [""] * 10)[:10]
        r[1] = clean_client(r[1])
        key = (r[1].lower(), r[2].lower(), r[3].lower(), r[6])
        if key not in groups:
            groups[key] = r
            order.append(key)
        else:
            g = groups[key]
            for i in range(10):                  # заполнить пустые поля
                if not g[i] and r[i]:
                    g[i] = r[i]
            if r[8] and r[8] not in g[8]:        # ссылки — объединить
                g[8] = ", ".join(x for x in [g[8], r[8]] if x)

    rows = [groups[k] for k in order]
    rows.sort(key=lambda r: (date_key(r[6]), r[1].lower(), r[2].lower()))

    ws.clear()
    ws.update([gsheet.HEADERS], "A1")
    ws.format("A1:J1", {"textFormat": {"bold": True}})
    ws.freeze(rows=1)
    if rows:
        ws.append_rows(rows, value_input_option="USER_ENTERED")
    gsheet.apply_date_colors(sh)

    print(f"было строк: {len(data)} → стало: {len(rows)} (убрано дублей: {len(data)-len(rows)})")
    print("примеры клиентов:", sorted({r[1] for r in rows})[:15])


if __name__ == "__main__":
    main()
