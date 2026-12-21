"""Доступ к Google-таблице «План размещений» через service account."""
import glob
import json

import gspread

SHEET_ID = "1ilyDmPJe92hMXShgbzz4J5CMT1R7CY28rSLDbuoabGw"

HEADERS = ["Дата и время поступления", "Клиент", "Адрес конструкции",
           "Сторона", "Хроно ролика", "Креатив", "Дата старта",
           "Дата окончания", "Ссылка на файл/облако", "Доп. информация"]


def _sa_file() -> str:
    for f in glob.glob("/home/alexice/projects/letterAI/env/*.json"):
        if json.load(open(f)).get("type") == "service_account":
            return f
    raise SystemExit("service_account JSON не найден в env/")


def client() -> gspread.Client:
    return gspread.service_account(filename=_sa_file())


def open_sheet():
    return client().open_by_key(SHEET_ID)


def ensure_headers(sh) -> None:
    ws = sh.sheet1
    if ws.row_values(1) != HEADERS:
        ws.update([HEADERS], "A1")
        ws.format("A1:J1", {"textFormat": {"bold": True}})
        ws.freeze(rows=1)


def append_row(sh, row: list, ws=None) -> None:
    (ws or sh.sheet1).append_row(row, value_input_option="USER_ENTERED")


# --- подсветка дат относительно сегодня ---
# Формулы без запятых: в локали ru_RU разделитель аргументов «;», поэтому
# AND(...) с запятой API отвергает — используем арифметику булевых значений.
# col — индекс столбца с нуля: G=6 «Дата старта», H=7 «Дата окончания»
# (0-й столбец A — «Дата и время поступления»).
DATE_RULES = [
    ("start:прошло", 6, '=($G2<TODAY())*($G2<>"")',
     {"red": 0.957, "green": 0.800, "blue": 0.800}),          # красный
    ("start:сегодня/завтра", 6, '=($G2>=TODAY())*($G2<=TODAY()+1)*($G2<>"")',
     {"red": 1.0, "green": 0.949, "blue": 0.800}),            # жёлтый
    ("start:2-5", 6, '=($G2>=TODAY()+2)*($G2<=TODAY()+5)*($G2<>"")',
     {"red": 0.851, "green": 0.918, "blue": 0.827}),          # зелёный
    ("end:прошло", 7, '=($H2<TODAY())*($H2<>"")',
     {"red": 0.800, "green": 0.890, "blue": 0.960}),          # голубой
]
LAST_ROW = 2000  # правила покрывают строки 2..2000 (новые строки — автоматически)


def apply_date_colors(sh) -> None:
    """Живые правила подсветки «Дата старта» (F) и «Дата окончания» (G)."""
    gid = sh.sheet1.id
    meta = sh.fetch_sheet_metadata()
    sheet = next(s for s in meta["sheets"] if s["properties"]["sheetId"] == gid)
    existing = len(sheet.get("conditionalFormats", []))
    if existing:  # идемпотентность: снести старые правила
        sh.batch_update({"requests": [
            {"deleteConditionalFormatRule": {"sheetId": gid, "index": i}}
            for i in range(existing - 1, -1, -1)]})
    sh.batch_update({"requests": [
        {"addConditionalFormatRule": {"index": 0, "rule": {
            "ranges": [{"sheetId": gid, "startRowIndex": 1, "endRowIndex": LAST_ROW,
                        "startColumnIndex": col, "endColumnIndex": col + 1}],
            "booleanRule": {"condition": {"type": "CUSTOM_FORMULA",
                                          "values": [{"userEnteredValue": formula}]},
                            "format": {"backgroundColor": color}}}}}
        for _, col, formula, color in DATE_RULES]})


apply_start_date_colors = apply_date_colors  # обратная совместимость


if __name__ == "__main__":
    sh = open_sheet()
    print("Таблица:", sh.title, "| ID:", sh.id)
    print("Лист:", sh.sheet1.title)
    ensure_headers(sh)
    print("Заголовки:", sh.sheet1.row_values(1))
