"""Отправка сообщения в MAX через Bot API.

Нужны:
  MAX_BOT_TOKEN  — токен бота (business.max.ru → Чат-боты → Настройки)
  получатель     — user_id (бот должен быть запущен пользователем)
                   либо chat_id (бот добавлен в чат)

Особенности MAX API:
  - домен platform-api2.max.ru (не platform-api)
  - авторизация заголовком: Authorization: <token>
  - метод POST /messages?user_id=... или ?chat_id=...  (JSON {"text": "..."})
  - лимит: не более 2 сообщений/сек в один диалог
  - сертификат Минцифры должен быть в списке доверенных (иначе TLS-ошибка)
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE = "https://platform-api2.max.ru"


def send(text: str, *, user_id: str | None = None, chat_id: str | None = None,
         token: str | None = None) -> dict:
    token = token or os.environ.get("MAX_BOT_TOKEN", "")
    if not token:
        raise SystemExit("Нет MAX_BOT_TOKEN ( переменная окружения или аргумент )")
    if not (user_id or chat_id):
        raise SystemExit("Нужен user_id или chat_id получателя")
    q = f"user_id={user_id}" if user_id else f"chat_id={chat_id}"
    req = urllib.request.Request(
        f"{BASE}/messages?{q}",
        data=json.dumps({"text": text}).encode("utf-8"),
        headers={"Authorization": token, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"error": e.code, "body": e.read().decode("utf-8", "replace")}
    except urllib.error.URLError as e:
        return {"error": "network", "body": str(e)}


if __name__ == "__main__":
    # Использование: MAX_BOT_TOKEN=... python send_to_max.py "<user_id|chat_id>" "текст"
    if len(sys.argv) < 3:
        print(__doc__)
        raise SystemExit(1)
    target, text = sys.argv[1], sys.argv[2]
    key = "chat_id" if target.startswith("c") else "user_id"
    print(json.dumps(send(text, **{key: target}), ensure_ascii=False, indent=2))
