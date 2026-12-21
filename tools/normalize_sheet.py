"""Нормализация клиентов (регистр/написание) и заполнение пробелов в таблице.

- приводит «Клиент» к наиболее частому написанию (Озон/озон → одно);
- для строк с пустыми Стороной/Хроно/Креативом/Датами подтягивает значения
  из других строк с тем же Клиент+Адрес.
"""
import sys
from collections import Counter, defaultdict

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
import gsheet  # noqa: E402

FILL_IDX = [3, 4, 5, 6, 7]   # Сторона, Хроно, Креатив, Дата старта, Дата окончания


def main():
    sh = gsheet.open_sheet()
    ws = sh.sheet1
    vals = ws.get_all_values()
    data = [(list(r) + [""] * 10)[:10] for r in vals[1:]]

    # 1) канонизация клиента по наиболее частому написанию
    variants = defaultdict(Counter)
    for r in data:
        if r[1]:
            variants[r[1].lower()][r[1]] += 1
    canon = {k: v.most_common(1)[0][0] for k, v in variants.items()}
    n_renamed = sum(1 for r in data if r[1] and canon.get(r[1].lower()) != r[1])
    for r in data:
        if r[1]:
            r[1] = canon[r[1].lower()]

    # 2) заполнение пробелов из строк с тем же Клиент+Адрес
    bykey = defaultdict(list)
    for r in data:
        bykey[(r[1].lower(), r[2].lower())].append(r)
    n_filled = 0
    for grp in bykey.values():
        for i in FILL_IDX:
            vals_i = [r[i] for r in grp if r[i]]
            if not vals_i:
                continue
            best = Counter(vals_i).most_common(1)[0][0]
            for r in grp:
                if not r[i]:
                    r[i] = best
                    n_filled += 1

    ws.clear()
    ws.update([gsheet.HEADERS], "A1")
    ws.format("A1:J1", {"textFormat": {"bold": True}})
    ws.freeze(rows=1)
    ws.append_rows(data, value_input_option="USER_ENTERED")
    gsheet.apply_date_colors(sh)

    print(f"строк: {len(data)} | переименовано клиентов: {n_renamed} | заполнено ячеек: {n_filled}")
    print("пустых сторон:", sum(1 for r in data if not r[3]),
          "| пустых дат старта:", sum(1 for r in data if not r[6]))
    print("клиентов:", len({r[1] for r in data if r[1]}))


if __name__ == "__main__":
    main()
