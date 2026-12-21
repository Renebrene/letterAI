"""Общие утилиты для read-only доступа к почте Mail.ru (bk.ru).

Только чтение: письма не помечаются прочитанными (imap_tools по умолчанию
использует BODY.PEEK), ничего не удаляется и не перемещается.
"""
from pathlib import Path

HOST = "imap.mail.ru"
PORT = 993
USER = "fatianov@bk.ru"

# Файл с паролем приложения (не основной пароль!). Держим вне git.
PASSWORD_FILE = Path("/home/alexice/projects/letterAI/env/parol.txt")


def get_password() -> str:
    return PASSWORD_FILE.read_text(encoding="utf-8").strip()


def connect():
    from imap_tools import MailBox

    return MailBox(HOST, port=PORT).login(USER, get_password())
