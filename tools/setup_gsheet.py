"""Создаёт Google-таблицу «План размещений» и пишет строку заголовков.

Использует service account из env/*.json. Возвращает client_email (SA),
ID и URL таблицы — чтобы затем выдать доступ пользователю.
"""
import glob
import json
import sys

import gspread

SA_FILE = [f for f in glob.glob("/home/alexice/projects/letterAI/env/*.json")
           if json.load(open(f)).get("type") == "service_account"][0]

HEADERS = ["Клиент", "Адрес конструкции", "Сторона", "Хроно ролика",
           "Креатив", "Дата старта", "Статус",
           "Ссылка на файл/облако", "Доп. информация"]

print("SA-файл:", SA_FILE)
gc = gspread.service_account(filename=SA_FILE)
print("Client email (SA):", json.load(open(SA_FILE))["client_email"])

try:
    sh = gc.create("План размещений — letterAI")
except Exception as e:
    print("ОШИБКА создания таблицы:", repr(e))
    sys.exit(1)

ws = sh.sheet1
ws.update_title("План")
ws.update([HEADERS], "A1")
ws.freeze(rows=1)
ws.format("A1:I1", {"textFormat": {"bold": True}})

print("Spreadsheet ID :", sh.id)
print("URL            :", sh.url)
print("Лист           :", ws.title, "| заголовки:", HEADERS)
