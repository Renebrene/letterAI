"""Разбор файла плана размещений «Экраны <месяц>.xls(xlsx)» → строки нашего плана.

Колонки вывода: Клиент | Адрес конструкции | Сторона | Хроно ролика |
Креатив | Дата старта | Статус | Ссылка на файл/облако | Доп. информация
"""
import io
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
import gsheet  # noqa: E402


def _find_header(df: pd.DataFrame) -> int:
    for i in range(min(10, len(df))):
        vals = [str(x).strip().lower() for x in df.iloc[i].tolist()]
        if any("рекламный материал" in v for v in vals):
            return i
    raise ValueError("Не найдена строка заголовков (Рекламный материал)")


def _client(material: str) -> str:
    s = re.sub(r"\bохват\b", "", str(material), flags=re.I)
    s = re.sub(r"\b\d+\s*сек\b", "", s, flags=re.I)
    s = re.sub(r"\b\d+\s*/\s*\d+\b", "", s)
    return s.strip(" -–—,").strip()


def _addr_side_chrono(place: str) -> tuple[str, str, str]:
    parts = [p.strip() for p in str(place).split(",")]
    addr = parts[0] if parts else ""
    side = parts[1] if len(parts) > 1 and len(parts[1]) <= 2 else ""
    m = re.search(r"(\d+)\s*сек", str(place), flags=re.I)
    chrono = f"{m.group(1)} сек" if m else ""
    return addr, side, chrono


PERIOD_RE = re.compile(r"(\d{1,2}\.\d{1,2})\s*[-–—]\s*(\d{1,2}\.\d{1,2})")
PAREN_PERIOD_RE = re.compile(
    r"\((\d{1,2}\.\d{1,2}\.\d{2,4})\s*[-–—]\s*(\d{1,2}\.\d{1,2}\.\d{2,4})\)")
FROMBY_RE = re.compile(
    r"с\s*(\d{1,2}\.\d{1,2})\s*по\s*(\d{1,2}\.\d{1,2})", flags=re.I)
WAVE_RE = re.compile(r"(\d{1,2})\s*[-–—]\s*(\d{1,2})\s+(авг|мая|июн|июл|сен|окт|ноя|дек|янв|мар|апр)\w*", flags=re.I)
MONTHS = {"янв": 1, "фев": 2, "мар": 3, "апр": 4, "мая": 5, "июн": 6,
          "июл": 7, "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12}


def parse_wave(path: str, client_hint: str = "", year: int = 2026) -> list[list[str]]:
    """Разбивка-«волна» (Яндекс Маркет): заголовки глубоко в листе, креативы
    в колонках с периодами вида «Kitfort 1-7 авг», у каждой конструкции
    единицы во всех креативных колонках (ротация), фото-ссылка на строку.

    Каждый креатив — отдельная строка со своими датами.
    """
    xl = pd.ExcelFile(path)
    df = xl.parse(xl.sheet_names[0], header=None)

    # строка заголовков: та, где есть «адрес» и «сторона»
    hdr = None
    for i in range(len(df)):
        vals = [str(x).strip().lower() for x in df.iloc[i].tolist()]
        if any(v == "адрес" for v in vals) and any("сторона" in v for v in vals):
            hdr = i
            break
    if hdr is None:
        return []

    header = [str(x).strip() for x in df.iloc[hdr].tolist()]
    low = [h.lower() for h in header]

    def col(name):
        for j, h in enumerate(low):
            if h == name:
                return j
        for j, h in enumerate(low):
            if name in h:
                return j
        return None

    a_i, s_i, f_i = col("адрес"), col("сторона"), col("фото")
    # креативные колонки: заголовок с периодом «N-M <месяц>»
    creat = []
    for j, h in enumerate(header):
        m = WAVE_RE.search(h)
        if m and j != a_i:
            d1, d2 = int(m.group(1)), int(m.group(2))
            mo = MONTHS[m.group(3).lower()]
            start = f"{d1:02d}.{mo:02d}.{year}"
            end = f"{d2:02d}.{mo:02d}.{year}"
            name = WAVE_RE.sub("", h).strip(" ,;-–—")
            creat.append((j, name, start, end))
    if a_i is None or not creat:
        return []

    rows = []
    for _, row in df.iloc[hdr + 1:].iterrows():
        addr = str(row.iloc[a_i]).strip() if a_i < len(row) else ""
        if not addr or addr.lower() == "nan":
            continue
        side = str(row.iloc[s_i]).strip() if s_i is not None and s_i < len(row) else ""
        side = "" if side.lower() == "nan" else side
        link = str(row.iloc[f_i]).strip() if f_i is not None and f_i < len(row) else ""
        link = "" if link.lower() == "nan" else link
        for j, name, start, end in creat:
            cell = str(row.iloc[j]).strip() if j < len(row) else ""
            if cell.lower() in ("", "nan", "0") or not cell.startswith("1"):
                continue
            rows.append(["", client_hint, addr, side, "", name, start, end, link, ""])
    return rows


def parse_photo(path: str, client_hint: str = "", year: int = 2026) -> list[list[str]]:
    """Разбивка с фото-ссылками: креатив в колонке с периодом в заголовке
    (в т. ч. «с X по Y»), у каждой конструкции своя ссылка (колонка «Фото»).

    Возвращает строки 10-колоночной схемы; ссылка — в свою строку.
    """
    xl = pd.ExcelFile(path)
    df = xl.parse(xl.sheet_names[0], header=None)
    header = [str(x).strip().lower() for x in df.iloc[0].tolist()]

    def col(*keys):
        for k in keys:
            for j, h in enumerate(header):
                if h == k:
                    return j
        for k in keys:
            for j, h in enumerate(header):
                if k in h:
                    return j
        return None

    a_i = col("адрес")
    s_i = col("сторона", "cторона", "торона")   # ловит «Cторона» с латинской C
    f_i = col("фото")
    # креативная колонка: период в заголовке («с 05.08 по 18.08» или «05.08-18.08»)
    c_i, hdr_m = None, None
    for j, h in enumerate(header):
        m = FROMBY_RE.search(h) or PERIOD_RE.search(h)
        if m:
            c_i, hdr_m = j, m
            break
    if a_i is None or c_i is None:
        return []

    start, end = "", ""
    if hdr_m:
        d1, m1 = hdr_m.group(1).split(".")
        d2, m2 = hdr_m.group(2).split(".")
        start = f"{int(d1):02d}.{int(m1):02d}.{year}"
        end = f"{int(d2):02d}.{int(m2):02d}.{year}"

    rows = []
    for _, row in df.iloc[1:].iterrows():
        addr = str(row.iloc[a_i]).strip() if a_i < len(row) else ""
        if not addr or addr.lower() == "nan":
            continue
        side = str(row.iloc[s_i]).strip() if s_i is not None and s_i < len(row) else ""
        side = "" if side.lower() == "nan" else side
        creative = str(row.iloc[c_i]).strip() if c_i < len(row) else ""
        if not creative or creative.lower() == "nan":
            continue
        link = str(row.iloc[f_i]).strip() if f_i is not None and f_i < len(row) else ""
        link = "" if link.lower() == "nan" else link
        rows.append(["", client_hint, addr, side, "", creative, start, end, link, ""])
    return rows


def parse_flat(path: str, client_hint: str = "", year: int = 2026) -> list[list[str]]:
    """Плоская разбивка: одна конструкция = одна строка листа; адрес и сторона
    в колонках, креатив в колонке, период в скобках в тексте креатива или в
    заголовке колонки.

    Возвращает строки 10-колоночной схемы. «Доп. информация» не заполняется.
    """
    xl = pd.ExcelFile(path)
    df = xl.parse(xl.sheet_names[0], header=None)
    header = [str(x).strip().lower() for x in df.iloc[0].tolist()]

    def col(*keys):
        # сначала точное имя, затем подстрока (иначе «Ролик» схватит «Ролик, сек.»)
        for k in keys:
            for j, h in enumerate(header):
                if h == k:
                    return j
        for k in keys:
            for j, h in enumerate(header):
                if k in h:
                    return j
        return None

    a_i = col("адрес")
    s_i = col("сторона")
    # креатив: приоритет — колонка, чей заголовок сам является периодом
    # («30.07-05.08»), иначе колонка «Ролик» (не «Ролик, сек.»)
    c_i, hdr_period = None, ""
    for j, h in enumerate(header):
        if PERIOD_RE.fullmatch(h):
            c_i, hdr_period = j, h
            break
    if c_i is None:
        for j, h in enumerate(header):
            if h == "ролик" or (h.startswith("ролик") and "сек" not in h):
                c_i = j
                break
    if a_i is None or c_i is None:
        return []

    rows = []
    for _, row in df.iloc[1:].iterrows():
        addr = str(row.iloc[a_i]).strip() if a_i < len(row) else ""
        if not addr or addr.lower() == "nan":
            continue
        side = str(row.iloc[s_i]).strip() if s_i is not None and s_i < len(row) else ""
        side = "" if side.lower() == "nan" else side
        creative = str(row.iloc[c_i]).strip() if c_i < len(row) else ""
        if not creative or creative.lower() == "nan":
            continue
        m = PAREN_PERIOD_RE.search(creative)
        start, end = "", ""
        if m:                                   # период со годом в тексте креатива
            start, end = m.group(1), m.group(2)
            creative = (creative[:m.start()] + creative[m.end():]).strip(" ;,/·")
        elif hdr_period:                        # период в заголовке колонки
            d1, m1 = hdr_period.split("-")[0].strip().split(".")
            d2, m2 = hdr_period.split("-")[-1].strip().split(".")
            start = f"{int(d1):02d}.{int(m1):02d}.{year}"
            end = f"{int(d2):02d}.{int(m2):02d}.{year}"
        creative = re.sub(r"\s+", " ", creative)
        rows.append(["", client_hint, addr, side, "", creative, start, end, "", ""])
    return rows


def parse_matrix(path: str, client_hint: str = "", year: int = 2026) -> list[list[str]]:
    """Матричная разбивка: креативы в заголовках колонок (название + период +
    канал), связь «конструкция ↔ креатив» — единицы в сетке.

    Возвращает строки 10-колоночной схемы: [дата пост. (пусто), Клиент, Адрес,
    Сторона, Хроно, Креатив, Дата старта, Дата окончания, Ссылка, Доп.(пусто)].
    «Доп. информация» не заполняется по решению пользователя.
    """
    xl = pd.ExcelFile(path)
    df = xl.parse(xl.sheet_names[0], header=None)

    # 1) строка заголовков: та, где есть «адрес»
    hdr = None
    for i in range(min(15, len(df))):
        vals = [str(x).strip().lower() for x in df.iloc[i].tolist()]
        if any("адрес" in v for v in vals):
            hdr = i
            break
    if hdr is None:
        return []

    header = [str(x).strip() for x in df.iloc[hdr].tolist()]
    low = [h.lower() for h in header]

    def col(*keys):
        for j, h in enumerate(low):
            if any(k in h for k in keys):
                return j
        return None

    a_i = col("адрес")
    s_i = col("сторона") or col("торона")
    # креативные колонки — справа от колонки «Сторона», с периодом в заголовке
    creat_cols = [(j, header[j]) for j in range((s_i or a_i) + 1, len(header))
                  if PERIOD_RE.search(header[j])]

    rows = []
    for _, row in df.iloc[hdr + 1:].iterrows():
        addr = str(row.iloc[a_i]).strip() if a_i is not None else ""
        if not addr or addr.lower() == "nan":
            continue
        side = str(row.iloc[s_i]).strip() if s_i is not None else ""
        side = "" if side.lower() == "nan" else side
        for j, title in creat_cols:
            cell = str(row.iloc[j]).strip() if j < len(row) else ""
            if cell.lower() in ("", "nan", "0") or not cell.startswith("1"):
                continue
            m = PERIOD_RE.search(title)
            start, end = "", ""
            if m:
                d1, m1 = m.group(1).split(".")
                d2, m2 = m.group(2).split(".")
                start = f"{int(d1):02d}.{int(m1):02d}.{year}"
                end = f"{int(d2):02d}.{int(m2):02d}.{year}"
            # креатив — заголовок без периода и канала (OOH/DOOH)
            creative = PERIOD_RE.sub("", title)
            creative = re.sub(r"\b(OOH|DOOH)\b", "", creative)
            creative = re.sub(r"\s+", " ", creative).strip(" -–—")
            rows.append(["", client_hint, addr, side, "", creative,
                         start, end, "", ""])
    return rows


def parse_plan(path: str) -> list[list[str]]:
    xl = pd.ExcelFile(path)
    df = xl.parse(xl.sheet_names[0], header=None)
    h = _find_header(df)
    head = [str(x).strip() for x in df.iloc[h].tolist()]
    col = {name.lower(): i for i, name in enumerate(head)}

    def get(row, key):
        for k, i in col.items():
            if key in k:
                return str(row.iloc[i]).strip()
        return ""

    rows = []
    for _, row in df.iloc[h + 1:].iterrows():
        material = get(row, "рекламный материал")
        if not material or material.lower() == "nan":
            continue
        place = get(row, "рекламное место")
        addr, side, chrono = _addr_side_chrono(place)
        city = get(row, "город")
        manager = get(row, "менеджер")
        start = get(row, "дата начала")
        end = get(row, "дата окончания")
        amount = get(row, "стоимость")
        end_val = end if end and end.lower() != "nan" else ""
        extra = " · ".join(x for x in [
            city, f"менеджер: {manager}" if manager else "",
            f"{amount} ₽" if amount and amount.lower() != "nan" else "",
        ] if x)
        rows.append([
            _client(material), addr, side, chrono, material, start,
            end_val, "", extra,
        ])
    return rows


def parse_inline_tables(html: str, client_hint: str = "") -> list[list[str]]:
    """Извлекает строки «адрес ↔ креатив» из HTML-таблиц в теле письма.

    Заголовок ищется как в колонках DataFrame, так и внутри его строк
    (частый случай — заголовок в теле таблицы из-за объединённых ячеек).
    """
    rows: list[list[str]] = []
    if not html:
        return rows
    try:
        dfs = pd.read_html(io.StringIO(html))
    except Exception:
        return rows

    for df in dfs:
        # единая матрица: строка-заголовок (если это имена колонок) + данные
        matrix = [[str(c) for c in df.columns]] + df.astype(object).values.tolist()
        matrix = [[("" if x is None else str(x)).strip() for x in row] for row in matrix]

        hdr_i = None
        for i, row in enumerate(matrix):
            if any("адрес" in c.lower() for c in row):
                hdr_i = i
                break
        if hdr_i is None:
            continue
        header = [c.lower() for c in matrix[hdr_i]]

        def col(*keys):
            for j, h in enumerate(header):
                if any(k in h for k in keys):
                    return j
            return None

        a_i = col("адрес")
        s_i = col("торона")            # ловит и «Сторона», и «Cторона»
        c_i = col("хроно")
        cr_i = col("креатив", "рекламный материал", "название")
        d_i = col("дата начала")
        e_i = col("дата окончания")
        g_i = col("город", "населенный")

        for row in matrix[hdr_i + 1:]:
            addr = row[a_i] if a_i is not None and a_i < len(row) else ""
            if not addr or addr.lower() == "nan":
                continue
            def g(idx):
                return row[idx] if idx is not None and idx < len(row) else ""
            chrono = g(c_i)
            if chrono.isdigit():
                chrono += " сек"
            rows.append([client_hint, addr, g(s_i), chrono, g(cr_i), g(d_i),
                         g(e_i), "", g(g_i)])
    return rows


if __name__ == "__main__":
    p = sys.argv[1] if len(sys.argv) > 1 else "agent_uploads/Экраны июль.xls"
    rows = parse_plan(p)
    print(f"Разобрано строк: {len(rows)}")
    for r in rows[:3]:
        print("  ", r)
    if "--write" in sys.argv:
        sh = gsheet.open_sheet()
        gsheet.ensure_headers(sh)
        sh.sheet1.append_rows(rows, value_input_option="USER_ENTERED")
        print(f"Записано в таблицу: {len(rows)} строк → {sh.url}")
