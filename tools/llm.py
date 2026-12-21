"""Локальное «осмысление» писем через Ollama.

По умолчанию — qwen3:8b (быстро, хороший русский, JSON-режим).
Модель можно переопределить через env LLM_MODEL.
Альтернатива — любой OpenAI-совместимый API (см. chat_api).
"""
import json
import os

import httpx

OLLAMA = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
MODEL = os.environ.get("LLM_MODEL", "qwen3:8b")

SYSTEM = (
    "Ты — ассистент рекламного агентства «Альбион» (наружная реклама, OOH/DOOH: "
    "экраны и конструкции). Тебе приходит письмо. Верни СТРОГО JSON без пояснений:\n"
    "{\n"
    '  "category": "разбивка|согласование_макета|запуск|фотоотчёт|счёт_документ|вопрос|прочее",\n'
    '  "client": "клиент или проект (МТС, Самокат, Яндекс, Лента и т.п.) или пустая строка",\n'
    '  "summary": "суть письма в 1-2 предложениях по-русски",\n'
    '  "action": "что нужно сделать (одно короткое действие)",\n'
    '  "has_placement_plan": true/false  // есть ли таблица размещений (адрес↔креатив)\n'
    "}"
)


def chat(messages: list[dict], model: str = MODEL, fmt: str | None = "json",
         timeout: float = 300.0, options: dict | None = None) -> str:
    payload = {"model": model, "messages": messages, "stream": False}
    if fmt:
        payload["format"] = fmt
    payload["options"] = options or {"temperature": 0.1, "num_ctx": 8192}
    r = httpx.post(f"{OLLAMA}/api/chat", json=payload, timeout=timeout)
    r.raise_for_status()
    return r.json()["message"]["content"]


def understand_email(subject: str, sender: str, text: str,
                     attachments: list[str] | None = None,
                     links: list[str] | None = None) -> dict:
    """Устойчивое осмысление: при переполнении контекста усекаем и повторяем,
    при полном отказе возвращаем {} — конвейер не должен падать."""
    for limit in (3000, 1200, 500):
        body = {
            "from": sender, "subject": subject,
            "attachments": (attachments or [])[:20],
            "links": (links or [])[:10],
            "text": (text or "")[:limit],
        }
        try:
            content = chat([
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(body, ensure_ascii=False)},
            ])
            return json.loads(content)
        except (httpx.HTTPError, json.JSONDecodeError, KeyError):
            continue
    return {}


if __name__ == "__main__":
    demo = understand_email(
        "Самокат // Запуск // Альбион // Октябрь",
        "albion2@albion.su",
        "Коллеги, направляю разбивку на октябрь. Запуск с 01.10, монтажи с 28.09.",
        ["image001.png"], ["https://disk.yandex.ru/i/xxxx"])
    print(json.dumps(demo, ensure_ascii=False, indent=2))
