"""Вспомогательные функции: HTML, ссылки, даты, имена файлов."""
import json
import re
from datetime import date, datetime, timedelta
from email.utils import parseaddr
from html import unescape
from pathlib import Path

from dateutil import parser as dateparser
from lxml import html as lxml_html

URL_RE = re.compile(r"https?://[^\s<>\"'()\[\]{}]+", re.I)
SUBJECT_PREFIX_RE = re.compile(
    r"^\s*(?:(?:re|fw|fwd|aw|sv|пересл|ответ)\s*:\s*)+", re.I
)

RU_MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5,
    "июня": 6, "июля": 7, "августа": 8, "сентября": 9, "октября": 10,
    "ноября": 11, "декабря": 12,
    "январь": 1, "февраль": 2, "март": 3, "апрель": 4, "май": 5,
    "июнь": 6, "июль": 7, "август": 8, "сентябрь": 9, "октябрь": 10,
    "ноябрь": 11, "декабрь": 12,
}

KNOWN_CLIENTS = [
    "Яндекс Маркет", "Яндекс Еда", "Озон Фреш", "СберМаркет", "ВкусВилл",
    "Лента", "Самокат", "Сбер", "Окей", "Tenet", "Лавка", "Озон", "Ozon",
    "МТС", "Балтика", "Купер", "Ростикс", "Максидом", "ОФИСМАГ", "Магнит",
    "Пятёрочка", "Пятерочка", "Перекрёсток", "Перекресток", "Ашан", "Метро",
    "Дикси", "Fix Price", "Wildberries", "Авито", "Тинькофф", "Альфа-Банк",
    "ВТБ", "Росбанк", "Райффайзен", "Додо Пицца", "Burger King", "KFC",
    "Вкусно и точка", "Шоколадница", "Кофемания", "Альбион", "Редмонд",
    "Летуаль", "Скайлайн", "Гранд", "Биг Хит", "Три Сыра", "Перец Гриль",
]

ATTACHMENT_KINDS = {
    "table": {".xls", ".xlsx", ".csv", ".ods"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"},
    "video": {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".mpeg", ".mpg"},
    "pdf": {".pdf"},
    "doc": {".doc", ".docx", ".rtf", ".odt", ".txt"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz"},
}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def json_loads(value, default):
    if not value:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


def parse_addr(value: str) -> tuple[str, str]:
    name, email = parseaddr(value or "")
    return (name or "").strip(), (email or "").strip().lower()


def html_to_text(html: str | None) -> str:
    if not html:
        return ""
    try:
        doc = lxml_html.fromstring(html)
        for node in doc.xpath("//br"):
            node.tail = "\n" + (node.tail or "")
        for node in doc.xpath("//p|//div|//tr|//li|//h1|//h2|//h3"):
            node.tail = "\n" + (node.tail or "")
        text = doc.text_content()
    except Exception:
        text = re.sub(r"<[^>]+>", " ", html)
    text = unescape(text)
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def snippet(text: str | None, limit: int = 320) -> str:
    value = re.sub(r"\s+", " ", (text or "")).strip()
    if len(value) <= limit:
        return value
    cut = value[:limit].rsplit(" ", 1)[0]
    return cut + "…"


def normalize_subject(subject: str | None) -> str:
    value = SUBJECT_PREFIX_RE.sub("", subject or "")
    value = re.sub(r"\s+", " ", value).strip()
    return value


def thread_key(subject: str | None, message_id: str | None = None) -> str:
    value = normalize_subject(subject).lower()
    value = re.sub(r"\s+", " ", value).strip()
    if value:
        return value[:240]
    if message_id:
        return f"msg:{message_id.strip()[:240]}"
    return "no-subject"


def clean_url(url: str) -> str:
    value = unescape((url or "").strip())
    value = value.rstrip(".,;:!?»\"'")
    return value


TECHNICAL_LINK_HOSTS = {
    "www.w3.org", "w3.org", "schemas.microsoft.com",
    "schemas.openxmlformats.org", "schemas.xmlsoap.org", "purl.org",
    "ns.adobe.com", "xmlns.com",
}


def is_real_link(url: str) -> bool:
    """Отсекает XML-неймспейсы и обрывки вроде «https://rore» без домена."""
    from urllib.parse import urlsplit

    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if not host or host in TECHNICAL_LINK_HOSTS:
        return False
    if "." not in host and host != "localhost" and not host.replace(".", "").isdigit():
        return False
    return True


def extract_links(text: str | None, html: str | None) -> list[str]:
    found: set[str] = set()
    for match in URL_RE.findall(text or ""):
        url = clean_url(match)
        if is_real_link(url):
            found.add(url)
    if html:
        try:
            doc = lxml_html.fromstring(html)
            for href in doc.xpath("//a/@href"):
                if isinstance(href, str) and href.lower().startswith(("http://", "https://")):
                    url = clean_url(href)
                    if is_real_link(url):
                        found.add(url)
        except Exception:
            pass
        for match in URL_RE.findall(html):
            url = clean_url(match)
            if is_real_link(url):
                found.add(url)
    return sorted(found)[:100]


# Начало чужой цитаты в ответе/пересылке (Mail.ru, Outlook, стандартные разделители).
_QUOTE_HEADER_RES = [
    re.compile(
        r"^\s*-{2,}\s*(?:исходное сообщение|original message|пересылаемое сообщение|"
        r"перенаправленное сообщение|переадресованное сообщение|forwarded message|"
        r"begin forwarded message)\s*-{2,}\s*$",
        re.I,
    ),
    re.compile(
        r"^\s*(?:[А-ЯЁа-яё]+,?\s+)?\d{1,2}\s+[а-яё]+\s+\d{4},?\s+\d{1,2}:\d{2}(?::\d{2})?"
        r"(?:\s*[+-]\d{2}:?\d{2})?\s+от\s+.+:\s*$",
        re.I,
    ),
    re.compile(
        r"^\s*\d{2}\.\d{2}\.\d{4}\s+\d{1,2}:\d{2},?\s+.*\b(?:пишет|написал[а]?|wrote)\s*:\s*$",
        re.I,
    ),
    re.compile(r"^\s*[^<>]{2,80}\s+(?:пишет|написал[а]?)\s*:\s*$", re.I),
    re.compile(r"^\s*(?:On|В)\s+.+\bwrote:\s*$", re.I),
]


def own_reply_text(text: str | None) -> str:
    """Только собственный текст ответа/пересылки — без процитированной переписки."""
    if not text:
        return ""
    kept: list[str] = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(">"):
            break
        if any(rx.match(line) for rx in _QUOTE_HEADER_RES):
            break
        kept.append(line)
    return "\n".join(kept).strip()


_FORWARD_SUBJECT_RE = re.compile(r"(?:^|\s)(?:fwd?|fw|пересл\w*)(?:\[\d+\])?\s*:", re.I)
_FORWARD_BODY_RE = re.compile(
    r"^\s*-{2,}\s*(?:пересылаемое|перенаправленное|переадресованное|forwarded|"
    r"begin forwarded)\s*(?:сообщение|message)?\s*-{2,}\s*$",
    re.I | re.M,
)


def email_signal_text(subject: str | None, body_text: str | None, is_sent) -> str:
    """Текст для поиска сигналов.

    У «Отправленные» — только наш ответ без цитаты.
    У входящих пересылок (Fwd) — весь текст, у обычных писем — свой текст над цитатой.
    """
    if is_sent:
        return own_reply_text(body_text)
    text = body_text or ""
    if _FORWARD_SUBJECT_RE.search(subject or "") or _FORWARD_BODY_RE.search(text):
        return f"{subject or ''}\n{text}"
    return f"{subject or ''}\n{own_reply_text(text)}"


SIGNAL_LABELS = {
    "missing_layout": "нет макета",
    "missing_creative": "нет креатива",
    "not_sent": "не прислали",
    "launch_question": "вопрос о запуске",
    "launch_problem": "проблема запуска",
    "other": "сигнал",
}

# Шаблоны ищут проблемы с макетами/креативами и вопросы о запуске.
# Порядок важен: более specific типы идут первыми.
_SIGNAL_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("missing_layout", re.compile(
        r"(?:нет|не\s+было)\s+(?:(?:ещё|еще|пока|ни\s+одного|готового|финального|нового|согласованного|нужного|актуального)\s+){0,3}макет\w*"
        r"|макет\w*\s+(?:(?:ещё|еще|пока|так\s+и)\s+){0,2}(?:не\s+прислал\w*|не\s+пришл\w*|не\s+получил\w*|не\s+выслал\w*|не\s+поступил\w*|не\s+согласован\w*|не\s+приклеил\w*|отсутств\w*|нет\b|не\s+было\b)"
        r"|(?:не\s+прислал\w*|не\s+пришл\w*|не\s+получил\w*|не\s+выслал\w*|не\s+было|не\s+видим|не\s+вижу|не\s+хватает|отсутств\w*)\s+(?:[\w«»\"'()-]+\s+){0,2}макет\w*"
        r"|(?:не\s+нашл\w*|не\s+найду|не\s+могу\s+найти)[^.!?,;\n]{0,40}макет\w*"
        r"|макет\w*[^.!?,;\n]{0,40}(?:не\s+нашл\w*|не\s+найду|не\s+могу\s+найти|не\s+вижу)"
        r"|без\s+макет\w*",
        re.I,
    )),
    ("missing_creative", re.compile(
        r"(?:нет|не\s+было)\s+(?:(?:ещё|еще|пока|ни\s+одного|готового|финального|нового|согласованного|нужного|актуального)\s+){0,3}(?:креатив\w*|крео\b|ролик\w*|видео\w*)"
        r"|(?:креатив\w*|крео\b|ролик\w*|видео\w*)\s+(?:(?:ещё|еще|пока|так\s+и)\s+){0,2}(?:не\s+прислал\w*|не\s+пришл\w*|не\s+получил\w*|не\s+выслал\w*|не\s+поступил\w*|отсутств\w*|нет\b|не\s+было\b)"
        r"|(?:креатив\w*|крео\b|ролик\w*|видео\w*)(?:[^.!?,;\n]|\.(?=\d)){0,60}(?:пока\s+)?(?:нет\b|не\s+было\b)"
        r"|(?:не\s+прислал\w*|не\s+пришл\w*|не\s+получил\w*|не\s+выслал\w*|не\s+было|не\s+видим|не\s+вижу|не\s+хватает|отсутств\w*)\s+(?:[\w«»\"'()-]+\s+){0,2}(?:креатив\w*|крео\b|ролик\w*|видео\w*)",
        re.I,
    )),
    ("launch_question", re.compile(
        r"(?:когда|во\s+сколько)\s+(?:же\s+|уже\s+)?(?:будет\s+|состоится\s+|планируется\s+|намечен\s+)?(?:запуск\w*|выход\w*\s+в\s+эфир|в\s+эфир)"
        r"|что\s+с\s+(?:запуск\w*|эфир\w*)"
        r"|(?:запуск\w*|запуст\w*|запущ\w*|эфир\w*)[^.!?\n]{0,80}\?"
        r"|\?[^.!?\n]{0,60}(?:запуск\w*|запуст\w*|запущ\w*|эфир\w*)"
        r"|(?:подскажите|уточните|сообщите|напишите|подтвердите|согласуйте|прокомментируйте)[^.!?\n]{0,100}(?:запуск\w*|запустил\w*|запуска\w*|в\s+эфир\w*|в\s+эфире)"
        r"|(?:подтвердите|подтвердить|согласуйте|согласовать)\s+(?:[\w«»\"'()-]+\s+){0,4}(?:запуск\w*|в\s+эфир\w*)"
        r"|(?:будет\s+ли|был\s+ли|уже\s+ли|состоялся\s+ли|запустили\s+ли|запущен\s+ли|вышл\w*\s+ли)[^.!?\n]{0,80}(?:запуск\w*|в\s+эфир\w*|в\s+эфире|ролик\w*)"
        r"|статус\w*\s+(?:[\w-]+\s+){0,3}(?:запуск\w*|эфир\w*)"
        r"|(?:прислать|предоставить|дать|направить)\s+(?:[\w-]+\s+){0,4}(?:по\s+факту|о|об)\s+(?:запуск\w*|размещени\w*)"
        r"|подтверждени\w*\s+запуск\w*"
        r"|в\s+эфире[^.!?\n]{0,80}\?",
        re.I,
    )),
    ("launch_problem", re.compile(
        r"(?:ещё|еще|так\s+и)?\s*не\s+запущ\w*"
        r"|(?:ещё|еще|так\s+и)?\s*не\s+запустил\w*"
        r"|запуск\w*\s+(?:не\s+(?:состоял\w*|согласован\w*|подтвержден\w*|произошел\w*|будет|вышел\w*)|сорван\w*|задержива\w*|просрочен\w*|отложен\w*|невозможен\w*)"
        r"|не\s+вышл\w*\s+в\s+эфир"
        r"|не\s+в\s+эфире"
        r"|сорван\w*\s+запуск\w*"
        r"|запуск\w*\s+провален\w*",
        re.I,
    )),
    ("not_sent", re.compile(
        r"(?:так\s+и\s+)?не\s+(?:прислал\w*|выслал\w*|направил\w*|получил\w*|поступил\w*)",
        re.I,
    )),
]


def _signal_quote(text: str, start: int, end: int) -> str:
    left = max(0, start - 70)
    right = min(len(text), end + 90)
    quote = re.sub(r"\s+", " ", text[left:right]).strip()
    quote = re.sub(r"^(?:>\s*)+", "", quote)
    if left > 0:
        quote = "…" + quote
    if right < len(text):
        quote = quote + "…"
    return quote[:220]


def detect_signals(text: str | None, limit: int = 10) -> list[dict]:
    """Эвристически находит сигналы о макетах/креативах и вопросах запуска."""
    if not text:
        return []
    clean = (text or "").replace("ё", "е").replace("Ё", "Е")
    low = clean.lower()
    found: list[dict] = []
    per_type: dict[str, int] = {}
    occupied: dict[str, list[tuple[int, int]]] = {}
    for stype, rx in _SIGNAL_PATTERNS:
        if per_type.get(stype, 0) >= 3:
            continue
        for match in rx.finditer(low):
            start, end = match.span()
            if any(start < e and end > s for s, e in occupied.get(stype, [])):
                continue
            quote = _signal_quote(clean, start, end)
            if not quote:
                continue
            occupied.setdefault(stype, []).append((start, end))
            per_type[stype] = per_type.get(stype, 0) + 1
            found.append({"_pos": start, "type": stype, "quote": quote, "comment": ""})
            if per_type[stype] >= 3:
                break
    found.sort(key=lambda item: item["_pos"])
    result = []
    for item in found[:limit]:
        result.append({"type": item["type"], "quote": item["quote"], "comment": item["comment"]})
    return result


def normalize_signal_type(value) -> str:
    stype = str(value or "").strip().lower()
    aliases = {
        "missing_material": "missing_layout", "no_layout": "missing_layout",
        "no_creative": "missing_creative", "missing_video": "missing_creative",
        "not_received": "not_sent", "not_send": "not_sent",
        "launch_question": "launch_question", "launch_questions": "launch_question",
        "question": "launch_question", "launch_problem": "launch_problem",
        "launch_issue": "launch_problem",
    }
    stype = aliases.get(stype, stype)
    return stype if stype in SIGNAL_LABELS else "other"


def merge_signals(*groups, limit: int = 12) -> list[dict]:
    """Объединяет сигналы от LLM и эвристики, убирая дубли."""
    merged: list[dict] = []
    counts: dict[str, int] = {}
    for group in groups:
        for item in group or []:
            if not isinstance(item, dict):
                continue
            stype = normalize_signal_type(item.get("type"))
            quote = re.sub(r"\s+", " ", str(item.get("quote") or "")).strip()[:400]
            comment = re.sub(r"\s+", " ", str(item.get("comment") or "")).strip()[:600]
            if not quote and not comment:
                continue
            if counts.get(stype, 0) >= 4:
                continue
            qlow = quote.lower()
            duplicate = False
            for existing in merged:
                if existing["type"] != stype:
                    continue
                elow = existing["quote"].lower()
                if qlow and elow and (qlow in elow or elow in qlow):
                    duplicate = True
                    if not existing.get("comment") and comment:
                        existing["comment"] = comment
                    break
                if qlow and elow and qlow[:50] == elow[:50]:
                    duplicate = True
                    break
            if duplicate:
                continue
            merged.append({"type": stype, "quote": quote, "comment": comment})
            counts[stype] = counts.get(stype, 0) + 1
            if len(merged) >= limit:
                return merged
    return merged


def signal_types_csv(signals: list[dict] | None) -> str:
    types: list[str] = []
    for item in signals or []:
        if isinstance(item, dict):
            stype = normalize_signal_type(item.get("type"))
            if stype not in types:
                types.append(stype)
    return ",".join(types)


def signal_labels(signals: list[dict] | None) -> str:
    labels: list[str] = []
    for item in signals or []:
        if isinstance(item, dict):
            label = SIGNAL_LABELS.get(normalize_signal_type(item.get("type")), "")
            if label and label not in labels:
                labels.append(label)
    return ", ".join(labels)


def _year_from(value: str | None, default: int) -> int:
    if value and value.isdigit():
        year = int(value)
        return year + 2000 if year < 100 else year
    return default


def normalize_date(value, email_dt: datetime | None = None) -> str | None:
    """Приводит дату к ISO YYYY-MM-DD. Понимает ISO, ДД.ММ.ГГГГ, «1 сентября»."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    raw = str(value).strip()
    if not raw or raw.lower() in {"null", "none", "-", "—", "нет"}:
        return None
    default_dt = email_dt or datetime.now()
    default_year = default_dt.year

    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", raw)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
        except ValueError:
            return None

    match = re.match(r"^(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?$", raw)
    if match:
        day, month = int(match.group(1)), int(match.group(2))
        year = _year_from(match.group(3), default_year)
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return None

    match = re.match(
        r"^(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|"
        r"сентября|октября|ноября|декабря)(?:\s+(\d{4}))?$",
        raw.lower(),
    )
    if match:
        day = int(match.group(1))
        month = RU_MONTHS[match.group(2)]
        year = _year_from(match.group(3), default_year)
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return None

    try:
        parsed = dateparser.parse(raw, dayfirst=True, default=default_dt)
        if parsed:
            return parsed.date().isoformat()
    except Exception:
        pass
    return None


DATE_TOKEN = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?)"
RANGE_RE = re.compile(
    rf"(?:с\s+)?({DATE_TOKEN})\s*(?:по|до|[-–—])\s*({DATE_TOKEN})", re.I
)
RU_RANGE_RE = re.compile(
    r"(?:с\s+)?(\d{1,2})\s*(?:по|до|[-–—])\s*(\d{1,2})\s+"
    r"(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)"
    r"(?:\s+(\d{4}))?",
    re.I,
)


def extract_date_ranges(text: str | None, email_dt: datetime | None = None) -> list[tuple[str, str]]:
    """Ищет диапазоны дат в тексте. Возвращает [(start_iso, end_iso), ...]."""
    if not text:
        return []
    value = (text or "").replace("–", "-").replace("—", "-")
    ranges: list[tuple[str, str]] = []
    for match in RANGE_RE.finditer(value):
        start = normalize_date(match.group(1), email_dt)
        end = normalize_date(match.group(2), email_dt)
        if start and end and start <= end:
            ranges.append((start, end))
    for match in RU_RANGE_RE.finditer(value):
        day1, day2, month_name, year_raw = match.groups()
        month = RU_MONTHS[month_name.lower()]
        year = _year_from(year_raw, (email_dt or datetime.now()).year)
        try:
            start = date(year, month, int(day1)).isoformat()
            end = date(year, month, int(day2)).isoformat()
            if start <= end:
                ranges.append((start, end))
        except ValueError:
            pass
    # уникальные, сохраняя порядок
    seen: set[tuple[str, str]] = set()
    result: list[tuple[str, str]] = []
    for item in ranges:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result[:6]


def client_hint(subject: str | None, text: str | None = None) -> str:
    haystack = f"{normalize_subject(subject)} \n {(text or '')[:4000]}".lower()
    for name in KNOWN_CLIENTS:
        if name.lower() in haystack:
            return name
    return ""


# ---------------------------------------------------------------------------
# Релевантность писем для анализа и выжимок
#
# Проверяем (анализируем и показываем в выжимках) только:
#   * входящие от домена albion.su;
#   * с других доменов — только рекламные по теме;
#   * отправленные — только связанные с полученными (та же цепочка
#     thread_key или ссылка на входящее письмо по Message-ID / Refs).
# Письма, поставленные в очередь вручную (кнопка «Переанализировать»,
# маркер analysis_error='manual_queue'), пропускаются всегда.
# ---------------------------------------------------------------------------

AGENCY_DOMAIN = "albion.su"
_AD_AGENCY_DOMAINS = {
    "masterad.ru", "sa.media", "sbermarketing.ru", "whiteboxdigital.ru",
    "rore.group", "mediadirectiongroup.ru",
}
# Чеки и туристический спам — никогда не рекламные, даже при словах «подарок/скидка».
_NON_AD_DOMAINS = {"ofd.yandex.ru", "travel.yandex.ru"}
_AD_KEYWORD_RE = re.compile(
    r"реклам\w*|макет\w*|креатив\w*|крео\b|ролик\w*|баннер\w*|экран\w*"
    r"|наружн\w*|размещ\w*|монтаж\w*|эфир\w*|разбивк\w*|кампани\w*"
    r"|медиаплан\w*|охват\w*|билборд\w*|скроллер\w*|ситиборд\w*|изображени\w*"
    r"|статика|статик\w*|фотоотч\w*|ooh|dooh"
    r"|(?<![а-яёa-z])оон(?![а-яёa-z])",
    re.I,
)
_MESSAGE_ID_RE = re.compile(r"<([^<>@\s]+@[^<>\s]+)>")


def sender_domain(from_email: str | None) -> str:
    _name, email = parse_addr(from_email or "")
    if "@" not in email:
        email = (from_email or "").strip().lower().strip("<>")
    if "@" not in email:
        return ""
    return email.rsplit("@", 1)[-1].strip().strip(">.").lower()


def _domain_in(domain: str, suffixes) -> bool:
    return any(domain == s or domain.endswith("." + s) for s in suffixes)


def normalize_message_id(value: str | None) -> str:
    raw = (value or "").strip().strip("<>").lower()
    return raw


def message_id_tokens(refs: str | None) -> set[str]:
    if not refs:
        return set()
    tokens = {m.lower() for m in _MESSAGE_ID_RE.findall(refs)}
    bare = normalize_message_id(refs)
    if bare and "@" in bare and " " not in bare:
        tokens.add(bare)
    return tokens


def is_ad_related(row: dict) -> bool:
    """Рекламная ли это тема для письма с внешнего (не albion.su) домена."""
    domain = sender_domain(row.get("from_email"))
    if not domain or _domain_in(domain, _NON_AD_DOMAINS):
        return False
    if _domain_in(domain, _AD_AGENCY_DOMAINS):
        return True
    if _AD_KEYWORD_RE.search(row.get("subject") or ""):
        return True
    body = row.get("body_text") or ""
    return bool(body and _AD_KEYWORD_RE.search(body[:8000]))


def is_relevant_email(
    row: dict,
    incoming_thread_keys: set[str] | None = None,
    incoming_message_ids: set[str] | None = None,
) -> bool:
    """Нужно ли письмо анализировать и показывать в выжимках."""
    if (row.get("analysis_error") or "") == "manual_queue":
        return True
    if row.get("is_sent"):
        thread_key = (row.get("thread_key") or "").strip()
        if thread_key and incoming_thread_keys and thread_key in incoming_thread_keys:
            return True
        if incoming_message_ids:
            if normalize_message_id(row.get("in_reply_to")) in incoming_message_ids:
                return True
            if message_id_tokens(row.get("refs")) & incoming_message_ids:
                return True
        return False
    domain = sender_domain(row.get("from_email"))
    if domain == AGENCY_DOMAIN or domain.endswith("." + AGENCY_DOMAIN):
        return True
    return is_ad_related(row)


def safe_filename(filename: str, fallback: str = "attachment") -> str:
    name = Path((filename or "").replace("\\", "/")).name
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not name:
        name = fallback
    if len(name) > 180:
        stem, suffix = Path(name).stem[:150], Path(name).suffix[:20]
        name = stem + suffix
    return name


def attachment_kind(filename: str, content_type: str | None = None) -> str:
    suffix = Path(filename or "").suffix.lower()
    for kind, suffixes in ATTACHMENT_KINDS.items():
        if suffix in suffixes:
            return kind
    ctype = (content_type or "").lower()
    if ctype.startswith("image/"):
        return "image"
    if ctype.startswith("video/"):
        return "video"
    if ctype == "application/pdf":
        return "pdf"
    if "word" in ctype:
        return "doc"
    if "sheet" in ctype or "excel" in ctype:
        return "table"
    if "zip" in ctype or "compressed" in ctype:
        return "archive"
    return "other"


def fmt_size(size: int | None) -> str:
    value = float(size or 0)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if value < 1024 or unit == "ГБ":
            return f"{value:.0f} {unit}" if unit == "Б" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} ГБ"


def short_domain(url: str) -> str:
    match = re.match(r"https?://([^/]+)", url or "", re.I)
    return (match.group(1) if match else "").lower().removeprefix("www.")


# ---------------------------------------------------------------------------
# Умный поиск: операторы, фразы, даты, основы слов
# ---------------------------------------------------------------------------

SMART_FIELD_ALIASES = {
    "от": "from", "from": "from",
    "кому": "to", "to": "to",
    "тема": "subject", "subject": "subject",
    "бренд": "brand", "brand": "brand",
    "клиент": "client", "client": "client",
    "менеджер": "manager", "manager": "manager",
    "категория": "category", "category": "category",
    "папка": "folder", "folder": "folder",
    "сигнал": "signal", "signal": "signal",
    "файл": "attachment", "вложение": "attachment", "attachment": "attachment",
    "дата": "date", "date": "date",
    "с": "since", "since": "since",
    "до": "until", "until": "until",
}

_SMART_TOKEN_RE = re.compile(r'(\w+):("[^"]*"|\S+)|"([^"]*)"|(\S+)')


def parse_smart_query(query: str | None) -> dict:
    """Разбирает поисковый запрос: поле:значение, "фраза", слова."""
    fields: dict[str, list[str]] = {}
    terms: list[str] = []
    phrases: list[str] = []
    for match in _SMART_TOKEN_RE.finditer(query or ""):
        if match.group(1):
            name = SMART_FIELD_ALIASES.get(match.group(1).lower())
            value = (match.group(2) or "").strip().strip('"')
            if name and value:
                fields.setdefault(name, []).append(value)
            elif value:
                terms.extend([match.group(1), value])
        elif match.group(3) is not None:
            phrase = re.sub(r"\s+", " ", match.group(3)).strip()
            if phrase:
                phrases.append(phrase)
        else:
            word = match.group(4).strip()
            if word:
                terms.append(word)
    return {"fields": fields, "terms": terms, "phrases": phrases}


_RU_SUFFIXES = (
    "иями", "ями", "ами", "ией", "иях", "ах", "ях", "ов", "ев", "ий", "ый", "ой",
    "ая", "ое", "ые", "ие", "ию", "ью", "ям", "ем", "ом", "ы", "и", "а", "е", "о",
    "у", "ю", "я", "ь", "й",
)


def stem_term(term: str | None) -> str:
    """Грубая основа слова для поиска: «макеты» -> «макет», «письма» -> «письм»."""
    low = (term or "").strip().lower()
    if len(low) <= 4:
        return low
    for suffix in _RU_SUFFIXES:
        if low.endswith(suffix) and len(low) - len(suffix) >= 4:
            return low[: -len(suffix)]
    return low


def parse_date_filter(value: str | None, ref: datetime | None = None) -> tuple[str, str]:
    """Дата из поиска: «17.12», «2026-12-17», «01.12-31.12», «декабрь» -> (с, по)."""
    raw = (value or "").strip()
    if not raw:
        return "", ""
    ranges = extract_date_ranges(raw, ref)
    if ranges:
        return ranges[0]
    single = normalize_date(raw, ref)
    if single:
        return single, single
    low = raw.lower().replace("ё", "е")
    for name, month in RU_MONTHS.items():
        stem = name[:5]
        if low.startswith(stem) or stem.startswith(low[:5]):
            year_match = re.search(r"(20\d{2})", raw)
            year = int(year_match.group(1)) if year_match else (ref or datetime.now()).year
            try:
                start = date(year, month, 1)
            except ValueError:
                return "", ""
            next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
            return start.isoformat(), (next_month - timedelta(days=1)).isoformat()
    return "", ""


def match_signal_types(value: str | None) -> list[str]:
    """«запуск» / «не прислали» / launch_question -> список типов сигналов."""
    raw = (value or "").strip().lower()
    if not raw:
        return []
    result: list[str] = []
    for stype, label in SIGNAL_LABELS.items():
        if raw == stype.lower() or raw in label.lower() or label.lower().startswith(raw):
            result.append(stype)
    return result
