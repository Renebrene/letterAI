"""Осмысление писем и цепочек через локальную Ollama."""
import json
import re
import threading
from datetime import datetime

import httpx
from dateutil import parser as dateparser

from . import config, db
from .utils import (
    client_hint, detect_signals, email_signal_text, extract_date_ranges, merge_signals,
    normalize_date, snippet, signal_types_csv,
)

_analyze_lock = threading.Lock()

EMAIL_FALLBACK_MODELS = [
    "qwen3.5:9b", "gemma4:12b", "qwen3-vl:8b", "gemma3n:latest",
    "deepseek-r1:14b", "qwen3-vl:4b-instruct",
]
THREAD_FALLBACK_MODELS = [
    "qwen3.5:9b", "gemma4:12b", "deepseek-r1:14b", "qwen3-vl:8b",
]

CATEGORIES = [
    "план размещения", "согласование", "запуск", "фотоотчёт",
    "счёт/документ", "вопрос", "напоминание", "прочее",
]

EMAIL_SYSTEM = """Ты — старший аналитик рекламного агентства «Альбион» (наружная реклама: OOH/DOOH, видеоэкраны, рекламные конструкции).
Твоя задача — разобрать письмо, выделить клиента, бренд, акцию, сроки и события, а также кратко объяснить суть.
Верни только JSON по заданной схеме, без пояснений.

Правила:
- Клиент — рекламодатель/заказчик (например: Лента, Самокат, Сбер, Окей, Яндекс Маркет, Tenet, Лавка, Озон, МТС, Купер, Ростикс). Не путай с агентством «Альбион».
- Бренд — торговая марка/продукт, если он назван.
- Акция — название кампании/промо/повода (например: «Новый год», «Розыгрыш Редмонд», «Чёрная пятница», «Детская СберКарта»).
- Менеджер — имя менеджера проекта из текста или подписи, если есть.
- Даты — строго YYYY-MM-DD. Если год не указан, используй год даты письма.
- События: старт/окончание размещения, монтаж, демонтаж, дедлайн согласования, встреча, иное.
- Письмо может быть переслано (Fwd/Re): учитывай даты, авторов и текст из цитаты.
- Если письмо из папки «Отправленные» — это наш ответ/исходящее письмо агентства: учитывай, кому и на что мы отвечаем, что подтверждаем или обещаем и что запрашиваем. Главное — наш собственный текст ответа (над цитатой); процитированную переписку не приписывай нам.
- signals — особо важные сигналы проблем и вопросов. Ищи в тексте (в первую очередь в наших ответах из «Отправленные», а также во входящих):
  * missing_layout — «нет макета», «макет не прислали», «макета нет», «без макета»;
  * missing_creative — «нет креатива», «нет крео», «креативы/ролики не прислали»;
  * not_sent — «не прислали», «не получили», «не выслали», «не направили»;
  * launch_question — вопросы и запросы статуса запуска: «когда запуск?», «во сколько запуск?», «запуск согласован?», «запустили?», «в эфире ли ролики?», «подтвердите запуск», «пришлите статус запуска», «подскажите, запустили ли…»;
  * launch_problem — «не запущено», «запуск сорван/задержан», «не вышло в эфир», «не в эфире»;
  * other — иной явный сигнал по макетам, креативам или запуску.
  Для каждого сигнала: type, quote (короткая точная цитата из письма, до 200 символов; для «Отправленные» — только из нашего собственного текста ответа, не из процитированной переписки), comment (краткое пояснение, 1 фраза). Если сигналов нет — пустой список. Не выдумывай цитаты.
- Не выдумывай данные. Если поля нет — пустая строка или пустой список.
- Пиши по-русски, кратко и по делу."""

EMAIL_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "category": {"type": "string", "enum": CATEGORIES},
        "client": {"type": "string"},
        "brand": {"type": "string"},
        "campaign": {"type": "string"},
        "manager": {"type": "string"},
        "planned_start": {"type": "string"},
        "planned_end": {"type": "string"},
        "events": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "date": {"type": "string"},
                    "type": {
                        "type": "string",
                        "enum": ["start", "end", "montage", "demontage",
                                 "approval", "deadline", "meeting", "other"],
                    },
                    "description": {"type": "string"},
                },
                "required": ["title", "date", "type"],
            },
        },
        "key_points": {"type": "array", "items": {"type": "string"}},
        "action": {"type": "string"},
        "signals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {
                        "type": "string",
                        "enum": ["missing_layout", "missing_creative", "not_sent",
                                 "launch_question", "launch_problem", "other"],
                    },
                    "quote": {"type": "string"},
                    "comment": {"type": "string"},
                },
                "required": ["type", "quote", "comment"],
            },
        },
        "confidence": {"type": "number"},
    },
    "required": [
        "summary", "category", "client", "brand", "campaign", "manager",
        "planned_start", "planned_end", "events", "key_points", "action",
        "signals", "confidence",
    ],
}

THREAD_SYSTEM = """Ты — старший аналитик рекламного агентства «Альбион».
Тебе дают цепочку писем по одной теме (от старых к новым). Проанализируй переписку и верни только JSON по схеме.
Правила:
- summary: 3–5 предложений — о чём переписка, что обсуждали и к чему пришли.
- timeline: ключевые события переписки с датами (YYYY-MM-DD, если дата известна).
- decisions: что согласовали/решили.
- open_questions: что осталось неясным или ждёт ответа.
- next_actions: что нужно сделать дальше.
- key_dates: важные даты (старт, окончание, монтаж, дедлайны) с пояснением.
- replies_analysis: если в цепочке есть письма из папки «Отправленные» (наши ответы и исходящие), отдельно разбери их: что и кому ответили, какие материалы запросили или подтвердили, что обещали и какие сроки назвали. Оценивай собственный текст наших ответов, а не процитированную в них переписку. Если наших писем нет — пустая строка.
- signals: особо важные сигналы по всей цепочке, в первую очередь из наших ответов (Отправленные); в наших письмах бери только собственный текст ответа, а не цитату:
  * missing_layout — «нет макета», «макет не прислали», «макета нет»;
  * missing_creative — «нет креатива», «нет крео», «ролики/креативы не прислали»;
  * not_sent — «не прислали», «не получили», «не выслали»;
  * launch_question — вопросы и запросы статуса запуска: «когда запуск?», «запуск согласован?», «запустили?», «в эфире ли ролики?», «подтвердите запуск», «пришлите статус запуска»;
  * launch_problem — «не запущено», «запуск сорван/задержан», «не вышло в эфир»;
  * other — иной сигнал по макетам/креативам/запуску.
  Для каждого: type, quote (короткая точная цитата из письма), comment (1 фраза). Если сигналов нет — пустой список.
- Не выдумывай. Если данных нет — пустой список. Пиши по-русски, кратко."""

THREAD_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "timeline": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "date": {"type": "string"},
                    "event": {"type": "string"},
                },
                "required": ["date", "event"],
            },
        },
        "decisions": {"type": "array", "items": {"type": "string"}},
        "open_questions": {"type": "array", "items": {"type": "string"}},
        "next_actions": {"type": "array", "items": {"type": "string"}},
        "key_dates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "date": {"type": "string"},
                    "what": {"type": "string"},
                },
                "required": ["date", "what"],
            },
        },
        "replies_analysis": {"type": "string"},
        "signals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {
                        "type": "string",
                        "enum": ["missing_layout", "missing_creative", "not_sent",
                                 "launch_question", "launch_problem", "other"],
                    },
                    "quote": {"type": "string"},
                    "comment": {"type": "string"},
                },
                "required": ["type", "quote", "comment"],
            },
        },
    },
    "required": ["summary", "timeline", "decisions", "open_questions",
                 "next_actions", "key_dates", "replies_analysis", "signals"],
}


def ollama_models(timeout: float = 3.0) -> list[str]:
    try:
        response = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=timeout)
        response.raise_for_status()
        return [m.get("name", "") for m in response.json().get("models", []) if m.get("name")]
    except Exception:
        return []


def pick_model(preferred: str, fallbacks: list[str], available: list[str] | None = None) -> str:
    models = available if available is not None else ollama_models()
    if not models:
        return preferred
    if preferred in models:
        return preferred
    for candidate in fallbacks:
        if candidate in models:
            return candidate
    # иногда имя приходит с другим тегом — ищем по базовому имени
    base = preferred.split(":")[0]
    for model in models:
        if model.split(":")[0] == base:
            return model
    return models[0]


def _clean(value) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() in {"null", "none", "—", "-"}:
        return ""
    return text


def _extract_json(text: str) -> dict:
    if not text:
        raise ValueError("Пустой ответ модели")
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("В ответе модели нет JSON")
    return json.loads(text[start:end + 1])


def ollama_chat(model: str, system: str, user: str, schema: dict | None = None,
                timeout: float = 300.0, num_ctx: int = 16384,
                think: bool | None = False, num_predict: int = 3000) -> str:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "options": {
            "temperature": 0.1,
            "num_ctx": num_ctx,
            "num_predict": num_predict,
        },
    }
    # Для «думающих» моделей (qwen3.5, deepseek-r1) по умолчанию отключаем
    # длинные рассуждения: нужен короткий JSON, а не CoT на несколько минут.
    if think is not None:
        payload["think"] = bool(think)
    if schema is not None:
        payload["format"] = schema
    else:
        payload["format"] = "json"
    response = httpx.post(f"{config.OLLAMA_URL}/api/chat", json=payload, timeout=timeout)
    response.raise_for_status()
    data = response.json()
    message = data.get("message") or {}
    return message.get("content") or message.get("thinking") or ""


def _email_dt(email: dict) -> datetime | None:
    try:
        return dateparser.isoparse(email.get("date_iso"))
    except Exception:
        return None


def _build_email_prompt(email: dict, text_limit: int = 12000) -> str:
    attachments = email.get("attachments") or []
    links = email.get("links") or []
    att_names = ", ".join(a.get("filename", "") for a in attachments[:30]) or "нет"
    link_urls = "\n".join(f"- {l.get('url', '')}" for l in links[:20]) or "- нет"
    body = (email.get("body_text") or "")[:text_limit]
    direction = "Отправленные (наше исходящее письмо/ответ)" if email.get("is_sent") else "входящее"
    pre_signals = email.get("signals") or []
    signal_lines = "\n".join(
        f"- {s.get('type')}: «{s.get('quote') or ''}»" for s in pre_signals[:8]
    ) or "нет"
    return f"""Дата письма: {email.get('date_display') or email.get('date_iso') or ''}
Папка: {email.get('folder') or ''} — {direction}
От: {email.get('from_name') or ''} <{email.get('from_email') or ''}>
Кому: {email.get('to_addrs') or ''}
Тема: {email.get('subject') or ''}

Вложения ({len(attachments)}): {att_names}
Ссылки ({len(links)}):
{link_urls}

Сигналы, найденные автоматически (проверь и дополни своими, с точными цитатами):
{signal_lines}

Текст письма:
{body}
"""


def _normalize_events(raw_events, email_dt: datetime | None, start: str | None,
                      end: str | None) -> list[dict]:
    events: list[dict] = []
    seen: set[tuple] = set()
    for item in raw_events or []:
        if not isinstance(item, dict):
            continue
        event_date = normalize_date(item.get("date"), email_dt)
        title = _clean(item.get("title"))
        if not event_date or not title:
            continue
        event_type = _clean(item.get("type")) or "other"
        key = (event_date, title.lower(), event_type)
        if key in seen:
            continue
        seen.add(key)
        events.append({
            "title": title[:300],
            "date": event_date,
            "type": event_type[:40],
            "description": _clean(item.get("description"))[:1000],
        })
    if not events:
        if start:
            events.append({"title": "Старт размещения", "date": start,
                           "type": "start", "description": ""})
        if end:
            events.append({"title": "Окончание размещения", "date": end,
                           "type": "end", "description": ""})
    else:
        dates = [e["date"] for e in events]
        if start and not any(e["type"] == "start" and e["date"] == start for e in events):
            events.append({"title": "Старт размещения", "date": start,
                           "type": "start", "description": ""})
        if end and not any(e["type"] == "end" and e["date"] == end for e in events):
            events.append({"title": "Окончание размещения", "date": end,
                           "type": "end", "description": ""})
    events.sort(key=lambda e: (e["date"], e["type"], e["title"]))
    return events


def _normalize_email_result(raw: dict, email: dict) -> dict:
    dt = _email_dt(email)
    summary = _clean(raw.get("summary")) or email.get("snippet") or ""
    category = _clean(raw.get("category"))
    if category not in CATEGORIES:
        category = "прочее"
    client = _clean(raw.get("client")) or client_hint(email.get("subject"), email.get("body_text"))
    brand = _clean(raw.get("brand"))
    campaign = _clean(raw.get("campaign"))
    manager = _clean(raw.get("manager"))
    start = normalize_date(raw.get("planned_start"), dt)
    end = normalize_date(raw.get("planned_end"), dt)
    if start and end and start > end:
        start, end = end, start

    text_for_dates = f"{email.get('subject') or ''}\n{(email.get('body_text') or '')[:8000]}"
    if not start and not end:
        ranges = extract_date_ranges(text_for_dates, dt)
        if ranges:
            start, end = ranges[0]

    events = _normalize_events(raw.get("events"), dt, start, end)
    if not start:
        starts = [e["date"] for e in events if e.get("type") == "start"]
        if starts:
            start = min(starts)
    if not end:
        ends = [e["date"] for e in events if e.get("type") == "end"]
        if ends:
            end = max(ends)
    if not start and not end and events:
        start = min(e["date"] for e in events)

    key_points = []
    for item in raw.get("key_points") or []:
        value = _clean(item)
        if value and value not in key_points:
            key_points.append(value[:500])
    try:
        confidence = float(raw.get("confidence"))
    except (TypeError, ValueError):
        confidence = 0.5
    confidence = max(0.0, min(1.0, confidence))

    heuristic = detect_signals(
        email_signal_text(email.get("subject"), email.get("body_text"), email.get("is_sent"))
    )
    signals = merge_signals(raw.get("signals"), heuristic)

    return {
        "summary": summary[:4000],
        "category": category,
        "client": client[:200],
        "brand": brand[:200],
        "campaign": campaign[:300],
        "manager": manager[:200],
        "planned_start": start,
        "planned_end": end,
        "events": events,
        "key_points": key_points[:8],
        "action": _clean(raw.get("action"))[:1000],
        "signals": signals,
        "signal_types": signal_types_csv(signals),
        "confidence": confidence,
    }


def heuristic_email(email: dict) -> dict:
    dt = _email_dt(email)
    text = f"{email.get('subject') or ''}\n{(email.get('body_text') or '')[:8000]}"
    ranges = extract_date_ranges(text, dt)
    start, end = ranges[0] if ranges else (None, None)
    summary = email.get("snippet") or snippet(email.get("body_text") or "", 320)
    lower = text.lower()
    category = "прочее"
    if any(word in lower for word in ("разбивк", "план размещ", "запуск", "размещен")):
        category = "план размещения"
    elif any(word in lower for word in ("согласова", "макет")):
        category = "согласование"
    elif any(word in lower for word in ("фотоотч", "фотографии", "фото")):
        category = "фотоотчёт"
    elif any(word in lower for word in ("счёт", "счет", "договор", "платеж")):
        category = "счёт/документ"
    return _normalize_email_result({
        "summary": summary,
        "category": category,
        "client": client_hint(email.get("subject"), email.get("body_text")),
        "brand": "",
        "campaign": "",
        "manager": "",
        "planned_start": start or "",
        "planned_end": end or "",
        "events": [],
        "key_points": [],
        "action": "",
        "confidence": 0.2,
    }, email)


def _call_email_llm(email: dict, model: str) -> dict:
    attempts = [
        (EMAIL_SCHEMA, 12000),
        (None, 5000),
        (None, 2500),
    ]
    last_error: Exception | None = None
    for schema, limit in attempts:
        try:
            content = ollama_chat(
                model, EMAIL_SYSTEM, _build_email_prompt(email, limit),
                schema=schema, timeout=300.0, num_ctx=16384,
            )
            return _extract_json(content)
        except Exception as exc:
            last_error = exc
    raise RuntimeError(f"Ollama не смогла разобрать письмо: {last_error}")


def analyze_email(email_id: int, model: str | None = None) -> dict:
    email = db.get_email(email_id)
    if not email:
        raise ValueError("Письмо не найдено")
    with _analyze_lock:
        db.set_analysis_status(email_id, "running")
        chosen = pick_model(model or config.MODEL_EMAIL, EMAIL_FALLBACK_MODELS)
        try:
            raw = _call_email_llm(email, chosen)
            result = _normalize_email_result(raw, email)
            db.save_analysis(email_id, result)
            return result
        except Exception as exc:
            fallback = heuristic_email(email)
            db.save_analysis(email_id, fallback)
            db.set_analysis_status(email_id, "error", str(exc)[:500])
            raise


def _build_thread_prompt(messages: list[dict]) -> str:
    parts = [f"Тема: {messages[-1].get('subject') or messages[0].get('subject') or ''}",
             f"Писем в цепочке: {len(messages)}", ""]
    total = 0
    for index, msg in enumerate(messages, 1):
        body = (msg.get("body_text") or "").strip()
        remaining = max(0, 24000 - total)
        limit = min(3000, remaining) if remaining > 500 else 0
        body = body[:limit]
        total += len(body)
        atts = [a.get("filename", "") for a in (msg.get("attachments") or [])][:15]
        links = [l.get("url", "") for l in (msg.get("links") or [])][:10]
        direction = "НАШ ОТВЕТ (Отправленные)" if msg.get("is_sent") else "входящее"
        parts.append(
            f"--- Письмо {index} ---\n"
            f"Дата: {msg.get('date_display') or msg.get('date_iso')}\n"
            f"Папка: {msg.get('folder') or ''} · {direction}\n"
            f"От: {msg.get('from_name') or ''} <{msg.get('from_email') or ''}>\n"
            f"Кому: {msg.get('to_addrs') or ''}\n"
            f"Тема: {msg.get('subject') or ''}\n"
            f"Вложения: {', '.join(atts) or 'нет'}\n"
            f"Ссылки: {', '.join(links) or 'нет'}\n"
            f"Текст:\n{body}\n"
        )
        if total >= 24000:
            parts.append("... (остальные письма цепочки опущены из-за ограничения контекста)")
            break
    return "\n".join(parts)


def _normalize_thread_result(raw: dict, messages: list[dict] | None = None) -> dict:
    def as_list(value) -> list:
        return value if isinstance(value, list) else []

    timeline = []
    for item in as_list(raw.get("timeline")):
        if isinstance(item, dict):
            event = _clean(item.get("event"))
            if event:
                timeline.append({"date": _clean(item.get("date")), "event": event[:1000]})
    key_dates = []
    for item in as_list(raw.get("key_dates")):
        if isinstance(item, dict):
            what = _clean(item.get("what"))
            if what:
                key_dates.append({"date": _clean(item.get("date")), "what": what[:500]})
    messages = messages or []
    has_sent = any(msg.get("is_sent") for msg in messages)
    heuristic_signals = []
    for msg in messages:
        heuristic_signals.extend(detect_signals(
            email_signal_text(msg.get("subject"), (msg.get("body_text") or "")[:12000], msg.get("is_sent"))
        ))
    signals = merge_signals(raw.get("signals"), heuristic_signals)
    return {
        "summary": _clean(raw.get("summary"))[:6000],
        "timeline": timeline[:30],
        "decisions": [_clean(x)[:1000] for x in as_list(raw.get("decisions")) if _clean(x)][:20],
        "open_questions": [_clean(x)[:1000] for x in as_list(raw.get("open_questions")) if _clean(x)][:20],
        "next_actions": [_clean(x)[:1000] for x in as_list(raw.get("next_actions")) if _clean(x)][:20],
        "key_dates": key_dates[:20],
        "replies_analysis": _clean(raw.get("replies_analysis"))[:4000] if has_sent else "",
        "signals": signals,
    }


def analyze_thread(thread_key: str, model: str | None = None) -> dict:
    messages = db.get_thread_messages(thread_key)
    if not messages:
        raise ValueError("Цепочка не найдена")
    full_messages = []
    for item in messages:
        full = db.get_email(item["id"])
        if full:
            full_messages.append(full)
    with _analyze_lock:
        chosen = pick_model(model or config.MODEL_THREAD, THREAD_FALLBACK_MODELS)
        prompt = _build_thread_prompt(full_messages)
        last_error: Exception | None = None
        for schema, limit_ctx in ((THREAD_SCHEMA, 16384), (None, 16384), (None, 32768), (None, 8192)):
            try:
                content = ollama_chat(
                    chosen, THREAD_SYSTEM, prompt,
                    schema=schema, timeout=600.0, num_ctx=limit_ctx,
                )
                raw = _extract_json(content)
                result = _normalize_thread_result(raw, full_messages)
                result["model"] = chosen
                db.save_thread_summary(thread_key, result, chosen)
                return result
            except Exception as exc:
                last_error = exc
        raise RuntimeError(f"Ollama не смогла проанализировать цепочку: {last_error}")
