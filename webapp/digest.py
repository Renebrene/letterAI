"""Выжимки за день и краткая история по бренду.

Модуль работает без LLM: извлекает макеты/вложения, ссылки на материалы,
даты и бренды детерминированно, а поля анализа LLM (client/brand/campaign/
planned_start/planned_end/summary/signals) использует как приоритетные,
если они уже заполнены фоновым анализатором.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from . import db
from .utils import (
    RU_MONTHS,
    SIGNAL_LABELS,
    attachment_kind,
    extract_date_ranges,
    is_relevant_email,
    json_loads,
    normalize_message_id,
    normalize_signal_type,
    normalize_subject,
    own_reply_text,
    parse_addr,
    sender_domain,
    snippet,
)

# ---------------------------------------------------------------------------
# Бренды
# ---------------------------------------------------------------------------

def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


# Порядок важен: более специфичные бренды идут раньше общих.
BRAND_DEFS: list[tuple[str, list[re.Pattern]]] = [
    ("Яндекс Маркет", [_rx(r"яндекс\s*маркет\w*"), _rx(r"yandex\s*market\w*")]),
    ("Яндекс Пэй", [_rx(r"яндекс\s*п[эе]й\w*"), _rx(r"yandex\s*pay\w*")]),
    ("Яндекс", [_rx(r"яндекс\w*"), _rx(r"yandex\w*")]),
    ("Озон", [_rx(r"озон\w*"), _rx(r"ozon\w*")]),
    ("ОФИСМАГ", [_rx(r"офисмаг\w*"), _rx(r"office\s*mag\w*")]),
    ("ВИТ", [_rx(r"(?<![a-zа-яё])вит(?![a-zа-яё])")]),
    ("ОКЕЙ", [_rx(r"(?<![a-zа-яё])оке[йи](?![a-zа-яё])"), _rx(r"o['’`]?\s*key")]),
    ("Лента", [_rx(r"лент[а-яё]*")]),
    ("Лавка", [_rx(r"лавк[а-яё]*")]),
    ("МТС", [_rx(r"(?<![a-zа-яё])мтс(?![a-zа-яё])"), _rx(r"(?<![a-z])mts(?![a-z])")]),
    ("Tenet", [_rx(r"tenet\w*"), _rx(r"тенет\w*")]),
    ("Ростикс", [_rx(r"рост[ие]кс\w*")]),
    ("Автоиндустрия", [_rx(r"автоиндустри\w*")]),
    ("Jeland", [_rx(r"jeland\w*"), _rx(r"д?желанд\w*")]),
    ("Скайлайн", [_rx(r"скай\s*лайн\w*")]),
    ("Сбер", [_rx(r"сбер(?!маркетинг)\w*"), _rx(r"sber(?!marketing)\w*")]),
    ("Самокат", [_rx(r"самокат\w*")]),
    ("Пятёрочка", [_rx(r"пятерочк\w*")]),
    ("Биг Хит", [_rx(r"биг\s*хит\w*"), _rx(r"бигхит\w*")]),
    ("ВкусВилл", [_rx(r"вкусвилл\w*"), _rx(r"вкус\s*вилл\w*")]),
    ("Магнит", [_rx(r"магнит\w*")]),
    ("Haval", [_rx(r"haval\w*"), _rx(r"хавал\w*")]),
    ("Changan", [_rx(r"changan\w*"), _rx(r"чанган\w*")]),
    ("Wey", [_rx(r"(?<![a-z])wey(?![a-z])")]),
    ("Гарант Лед", [_rx(r"гарант\s*лед\w*"), _rx(r"лед\s*гарант\w*"), _rx(r"garant\s*led\w*")]),
    ("Газпромбанк", [_rx(r"газпромбанк\w*"), _rx(r"(?<![a-zа-яё])гпб(?![a-zа-яё])")]),
    ("Россельхозбанк", [_rx(r"россельхозбанк\w*"), _rx(r"(?<![a-zа-яё])рсхб(?![a-zа-яё])")]),
    ("Альфа-Банк", [_rx(r"альфа[\s-]*банк\w*")]),
    ("Т-Банк", [_rx(r"(?<![a-zа-яё])т[\s-]*банк\w*")]),
    ("Тинькофф", [_rx(r"тинькофф\w*"), _rx(r"tinkoff\w*")]),
    ("ВТБ", [_rx(r"(?<![a-zа-яё])втб(?![a-zа-яё])")]),
    ("Авито", [_rx(r"авито\w*"), _rx(r"avito\w*")]),
    ("Wildberries", [_rx(r"wildberries\w*"), _rx(r"вайлдберриз\w*")]),
    ("Fix Price", [_rx(r"fix\s*price\w*"), _rx(r"фикс\s*прайс\w*")]),
    ("Ашан", [_rx(r"ашан\w*"), _rx(r"auchan\w*")]),
    ("Перекрёсток", [_rx(r"перекресток\w*")]),
    ("Дикси", [_rx(r"дикси\w*")]),
    ("Максидом", [_rx(r"максидом\w*")]),
    ("Домклик", [_rx(r"домклик\w*"), _rx(r"domclick\w*")]),
    ("Редмонд", [_rx(r"редмонд\w*")]),
    ("Летуаль", [_rx(r"летуаль\w*")]),
    ("Счастливый взгляд", [_rx(r"счастлив\w*\s+взгляд\w*")]),
    # Proximity идёт после ВИТ: в темах «ВИТ/Вкусы мира... Замена проксимити»
    # брендом должен остаться ВИТ.
    ("Proximity", [_rx(r"proximity\w*"), _rx(r"проксимити\w*")]),
]

CANONICAL_BRANDS = [name for name, _ in BRAND_DEFS]
BRAND_BY_FOLD = {name.casefold(): name for name in CANONICAL_BRANDS}

_AGENCY_OR_GENERIC = re.compile(
    r"^(?:альбион|albion|master\s*ad|masterad|sa\s*media(?:\s*\(.*\))?|"
    r"сбермаркетинг|presnenskaya|пао|ооо|оао|зао|ао|ип|управление|"
    r"министерство|департамент|администрация|отдел|группа|компания|"
    r"клиент|менеджер|без бренда|бренд|none|null|-|—)\b.*$",
    re.I,
)
_LEGAL_PREFIX_RE = re.compile(
    r"^\s*(?:ООО|ОАО|ЗАО|АО|ПАО|ИП|ТОО)\s*[«\"']?\s*", re.I
)
_PERSON_LIKE_RE = re.compile(r"^[А-ЯЁA-Z][а-яёa-z]+\s+[А-ЯЁA-Z][а-яёa-z]+$")


def _norm_brand_text(text: str | None) -> str:
    value = (text or "").replace("ё", "е").replace("Ё", "Е")
    value = re.sub(r"яндек[сc]", "яндекс", value, flags=re.I)
    return re.sub(r"\s+", " ", value).strip().lower()


def match_brand(text: str | None) -> str:
    """Ищет канонический бренд в строке (тема, значение LLM)."""
    if not text:
        return ""
    low = _norm_brand_text(text)
    if not low:
        return ""
    # Для ОКЕЙ допускаем апостроф/пробел, но не слово «океан».
    for name, patterns in BRAND_DEFS:
        for rx in patterns:
            if rx.search(low):
                return name
    return ""


def _clean_llm_brand(value: str | None) -> str:
    raw = re.sub(r"\s+", " ", str(value or "")).strip().strip("«»\"'")
    if not raw:
        return ""
    matched = match_brand(raw)
    if matched:
        return matched
    low = raw.lower()
    if len(low) < 2 or _AGENCY_OR_GENERIC.match(low):
        return ""
    # Произвольные названия от LLM принимаем только как короткие однословные,
    # чтобы не плодить бренды из ФИО и должностей.
    if len(raw) > 28 or " " in raw:
        return ""
    if _PERSON_LIKE_RE.match(raw) or re.search(r"\d", raw):
        return ""
    return raw[:1].upper() + raw[1:]


def infer_brand(row: dict[str, Any]) -> str:
    """Канонический бренд письма: тема -> LLM brand/client -> эвристика LLM."""
    subject = row.get("subject") or ""
    found = match_brand(subject)
    if found:
        return found
    llm_brand = row.get("brand") or ""
    llm_client = row.get("client") or ""
    for value in (llm_brand, llm_client):
        found = match_brand(value)
        if found:
            return found
    for value in (llm_brand, llm_client):
        cleaned = _clean_llm_brand(value)
        if cleaned:
            return cleaned
    return ""


# ---------------------------------------------------------------------------
# Даты
# ---------------------------------------------------------------------------

MONTH_NAMES = [
    "", "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
]
_MONTH_STEMS = [
    ("январ", 1), ("феврал", 2), ("март", 3), ("апрел", 4), ("ма", 5),
    ("июн", 6), ("июл", 7), ("август", 8), ("сентябр", 9), ("октябр", 10),
    ("ноябр", 11), ("декабр", 12),
]
_MONTH_FIND_RE = re.compile(
    r"(январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-яё]*",
    re.I,
)
_RU_GENITIVE_MONTHS = [
    (re.compile(r"(январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-яё]*", re.I), m)
    for m in range(1, 13)
]
_RU_DATE_WORD_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|"
    r"сентября|октября|ноября|декабря)(?:\s+(\d{4}))?",
    re.I,
)
_SINGLE_DATE_RE = re.compile(
    r"(?<![\d.])(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?(?![\d.])"
)
_SHORT_RANGE_RE = re.compile(
    r"(?<![\d.])(\d{1,2})\s*[-–—]\s*(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?(?![\d.])"
)


def _email_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed
    except ValueError:
        return None


def _year_from(raw: str | None, default: int) -> int:
    if raw and str(raw).isdigit():
        year = int(raw)
        return year + 2000 if year < 100 else year
    return default


def _month_from_stem(text: str) -> int:
    low = _norm_brand_text(text)
    for stem, month in _MONTH_STEMS:
        if low.startswith(stem):
            return month
    return 0


def _month_name(month: int) -> str:
    return MONTH_NAMES[month] if 1 <= month <= 12 else ""


def _closest_year(month: int, ref: datetime | None) -> int:
    """Год для месяца без явного года: ближайший к дате письма (в пределах ~6 мес.)."""
    ref_dt = ref or datetime.now()
    best_year = ref_dt.year
    best_diff = 9999
    for year in (ref_dt.year - 1, ref_dt.year, ref_dt.year + 1):
        try:
            anchor = date(year, month, 15)
        except ValueError:
            continue
        diff = abs((anchor - ref_dt.date()).days)
        if diff < best_diff:
            best_diff, best_year = diff, year
    return best_year


def _closest_date(day: int, month: int, ref: datetime | None, max_days: int = 60) -> str:
    ref_dt = ref or datetime.now()
    best: tuple[int, str] | None = None
    for year in (ref_dt.year - 1, ref_dt.year, ref_dt.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        diff = abs((candidate - ref_dt.date()).days)
        if best is None or diff < best[0]:
            best = (diff, candidate.isoformat())
    if best and best[0] <= max_days:
        return best[1]
    return ""


def _ymd(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        return date.fromisoformat(raw[:10]).isoformat()
    except ValueError:
        return ""


def format_date_ru(value: str | None) -> str:
    iso = _ymd(value)
    if not iso:
        return ""
    dt = date.fromisoformat(iso)
    return f"{dt.day:02d}.{dt.month:02d}.{dt.year}"


def format_span_ru(start: str, end: str | None = None, *, full: bool = False) -> str:
    s = _ymd(start)
    e = _ymd(end) if end else s
    if not s:
        return ""
    s_dt = date.fromisoformat(s)
    e_dt = date.fromisoformat(e) if e and e >= s else s_dt
    if s_dt == e_dt:
        return f"{s_dt.day:02d}.{s_dt.month:02d}.{s_dt.year}"
    if full:
        return (
            f"{s_dt.day:02d}.{s_dt.month:02d}.{s_dt.year} – "
            f"{e_dt.day:02d}.{e_dt.month:02d}.{e_dt.year}"
        )
    if s_dt.year == e_dt.year:
        return (
            f"{s_dt.day:02d}.{s_dt.month:02d}–"
            f"{e_dt.day:02d}.{e_dt.month:02d}.{e_dt.year}"
        )
    return (
        f"{s_dt.day:02d}.{s_dt.month:02d}.{s_dt.year}–"
        f"{e_dt.day:02d}.{e_dt.month:02d}.{e_dt.year}"
    )


def _extract_ranges(text: str | None, email_dt: datetime | None) -> list[tuple[str, str]]:
    if not text:
        return []
    value = text.replace("–", "-").replace("—", "-")
    # «23.11.26.-31.12.26» — убираем точку перед тире, чтобы сработал RANGE_RE.
    value = re.sub(r"(\d{1,2}\.\d{1,2}\.\d{2,4})\.(?=\s*-)", r"\1", value)
    ranges: list[tuple[str, str]] = []
    for item in extract_date_ranges(value, email_dt):
        if item not in ranges:
            ranges.append(item)
    # Короткая запись «16-31.12» / «16-31.12.26».
    for match in _SHORT_RANGE_RE.finditer(value):
        d1, d2, month_raw, year_raw = match.groups()
        month = int(month_raw)
        if not (1 <= month <= 12):
            continue
        year = (
            _year_from(year_raw, _closest_year(month, email_dt))
            if year_raw
            else _closest_year(month, email_dt)
        )
        try:
            start = date(year, month, int(d1)).isoformat()
            end = date(year, month, int(d2)).isoformat()
        except ValueError:
            continue
        if start <= end and (start, end) not in ranges:
            ranges.append((start, end))
    return ranges[:8]


def _single_dates_from_subject(subject: str | None, email_dt: datetime | None) -> list[tuple[str, str]]:
    """Одиночные даты из темы: [(iso, iso)] (start=end)."""
    if not subject:
        return []
    text = subject.replace("–", "-").replace("—", "-")
    found: list[str] = []
    for match in _SINGLE_DATE_RE.finditer(text):
        day, month = int(match.group(1)), int(match.group(2))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            continue
        if match.group(3):
            year = _year_from(match.group(3), (email_dt or datetime.now()).year)
            try:
                iso = date(year, month, day).isoformat()
            except ValueError:
                continue
        else:
            iso = _closest_date(day, month, email_dt)
        if iso and iso not in found:
            found.append(iso)
    for match in _RU_DATE_WORD_RE.finditer(text):
        day = int(match.group(1))
        month = RU_MONTHS.get(match.group(2).lower(), 0)
        if not month:
            continue
        if match.group(3):
            try:
                iso = date(int(match.group(3)), month, day).isoformat()
            except ValueError:
                continue
        else:
            iso = _closest_date(day, month, email_dt)
        if iso and iso not in found:
            found.append(iso)
    return [(iso, iso) for iso in found]


def _month_period_from_subject(subject: str | None, email_dt: datetime | None) -> tuple[str, str, str] | None:
    """Период вида «декабрь 2026» / «сентябрь–октябрь 2026» из темы."""
    if not subject:
        return None
    text = _norm_brand_text(subject)
    found: list[tuple[int, int, int | None]] = []
    for match in _MONTH_FIND_RE.finditer(text):
        month = _month_from_stem(match.group(0))
        if not month:
            continue
        tail = text[match.end():match.end() + 14]
        explicit_year = None
        year_match = re.match(r"\s*(?:['’]\s*)?(?:г\.?\s*)?(\d{2,4})(?!\d)", tail)
        if year_match:
            raw_year = year_match.group(1)
            year = int(raw_year)
            if len(raw_year) == 2:
                year += 2000
            if 2000 <= year <= 2099:
                explicit_year = year
        if explicit_year is None:
            head = text[max(0, match.start() - 10):match.start()]
            year_before = re.search(r"(\d{4})\s*(?:г\.?\s*)?$", head)
            if year_before and 2000 <= int(year_before.group(1)) <= 2099:
                explicit_year = int(year_before.group(1))
        found.append((month, match.start(), explicit_year))
    if not found:
        return None
    months: list[tuple[int, int]] = []
    for month, _, explicit_year in found:
        year = explicit_year if explicit_year is not None else _closest_year(month, email_dt)
        if (month, year) not in months:
            months.append((month, year))
    # убираем возможные дубли вроде «декабрь ... декабрь 2026» с разным годом
    if len({m for m, _ in months}) < len(months):
        seen_m: dict[int, tuple[int, int]] = {}
        for m, y in months:
            seen_m.setdefault(m, (m, y))
        months = list(seen_m.values())
    try:
        starts = [date(y, m, 1) for m, y in months]
    except ValueError:
        return None
    start = min(starts)
    end_month = max(months, key=lambda my: (my[1], my[0]))
    end_dt = date(end_month[1], end_month[0], 1)
    # последний день месяца
    next_month = (end_dt.replace(day=28) + timedelta(days=4)).replace(day=1)
    end = next_month - timedelta(days=1)
    if len(months) == 1:
        m, y = months[0]
        label = f"{_month_name(m)} {y}"
    else:
        m1, y1 = start.month, start.year
        m2, y2 = end_month
        if y1 == y2:
            label = f"{_month_name(m1)}–{_month_name(m2)} {y2}"
        else:
            label = f"{_month_name(m1)} {y1} – {_month_name(m2)} {y2}"
    return start.isoformat(), end.isoformat(), label


def build_date_ranges(
    email_dt: datetime | None,
    subject: str | None,
    text_for_ranges: str | None,
    planned_start: str | None = None,
    planned_end: str | None = None,
    events: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Собирает подписанные диапазоны/даты письма для выжимки."""
    chips: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(start: str, end: str, source: str, label: str | None = None, kind: str = "range") -> None:
        s, e = _ymd(start), _ymd(end) or _ymd(start)
        if not s or not e or e < s:
            return
        key = (s, e)
        if key in seen:
            return
        seen.add(key)
        chips.append({
            "start": s,
            "end": e,
            "label": label or format_span_ru(s, e),
            "source": source,
            "kind": "point" if s == e else kind,
        })

    # 1. План из LLM — самый приоритетный.
    ps, pe = _ymd(planned_start), _ymd(planned_end)
    if ps or pe:
        s, e = (ps or pe), (pe or ps)
        if s and e and e >= s:
            add(s, e, "план")

    # 2. Явные диапазоны в теме и тексте.
    subject_text = normalize_subject(subject)
    for s, e in _extract_ranges(subject_text, email_dt):
        add(s, e, "тема")
    for s, e in _extract_ranges(text_for_ranges, email_dt):
        if len(chips) >= 4:
            break
        add(s, e, "письмо")

    # 3. Одиночные даты в теме (если не покрыты диапазоном).
    def covered_by_range(iso: str) -> bool:
        return any(ch["kind"] != "point" and ch["start"] <= iso <= ch["end"] for ch in chips)

    for s, _ in _single_dates_from_subject(subject_text, email_dt):
        if covered_by_range(s):
            continue
        add(s, s, "тема", kind="point")
        if len(chips) >= 4:
            break

    # 4. Месяц/период из темы — только если ничего точнее не нашли.
    if not chips:
        month_period = _month_period_from_subject(subject_text, email_dt)
        if month_period:
            add(month_period[0], month_period[1], "месяц", label=month_period[2])

    # 5. События из LLM — крайний вариант.
    if not chips:
        for event in events or []:
            event_date = _ymd(event.get("event_date"))
            if event_date:
                title = re.sub(r"\s+", " ", str(event.get("title") or "")).strip()
                add(event_date, event_date, "событие", label=(
                    f"{format_span_ru(event_date, event_date)}"
                    + (f" — {snippet(title, 40)}" if title else "")
                ), kind="point")
            if len(chips) >= 2:
                break
    return chips[:4]


def date_text(chips: list[dict[str, Any]], with_source: bool = False) -> str:
    parts: list[str] = []
    for chip in chips or []:
        text = chip.get("label") or format_span_ru(chip.get("start", ""), chip.get("end"))
        if with_source and chip.get("source"):
            text += f" ({chip['source']})"
        if text and text not in parts:
            parts.append(text)
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# Вложения, ссылки, сигналы, текст
# ---------------------------------------------------------------------------

KIND_LABELS = {
    "image": "изображение / баннер",
    "video": "видеоролик",
    "table": "таблица / разбивка",
    "pdf": "PDF-макет",
    "doc": "документ",
    "archive": "архив с макетами",
    "other": "файл",
}

MATERIAL_HOSTS = {
    "disk.yandex.ru", "disk.360.yandex.ru", "docs.yandex.ru", "yadi.sk",
    "drive.google.com", "docs.google.com", "cloud.mail.ru",
    "dropbox.com", "www.dropbox.com", "1drv.ms", "mega.nz", "we.tl",
}
_MATERIAL_HOST_SUFFIXES = (
    "bitrix.sbermarketing.ru", "rorebox.rore.group", "mc.mediadirectiongroup.ru",
)


def _is_material_link(url: str) -> bool:
    try:
        parsed = urlsplit(url or "")
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    if host in MATERIAL_HOSTS:
        return True
    matched_suffix = next(
        (suffix for suffix in _MATERIAL_HOST_SUFFIXES if host == suffix or host.endswith("." + suffix)),
        "",
    )
    if not matched_suffix:
        return False
    path = parsed.path or ""
    if matched_suffix == "mc.mediadirectiongroup.ru":
        return "/upload" in path or bool(re.search(r"\.[a-z0-9]{2,5}$", path, re.I))
    return len(path) > 1


def _signals_for_row(row: dict[str, Any]) -> list[dict[str, Any]]:
    raw = row.get("signals")
    signals = json_loads(raw, []) if not isinstance(raw, list) else raw
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in signals or []:
        if not isinstance(item, dict):
            continue
        stype = normalize_signal_type(item.get("type"))
        quote = re.sub(r"\s+", " ", str(item.get("quote") or "")).strip()
        quote = re.sub(r"^[\s.…]+", "", quote)
        # Обрезанные хвосты шапок вида «У: … <albion2@albion.su> Текст…»
        header_tail = re.match(r"^.{0,80}?@[\w.+-]+>\s*", quote)
        if header_tail:
            quote = quote[header_tail.end():]
        quote = re.sub(
            r"^(?:ОТ|КОМУ|ТЕМА|ДАТА|From|To|Subject|[А-ЯЁA-Z])\s*:\s*", "", quote, flags=re.I
        )[:260]
        comment = re.sub(r"\s+", " ", str(item.get("comment") or "")).strip()[:260]
        key = (stype, quote.lower())
        if key in seen:
            continue
        seen.add(key)
        result.append({
            "type": stype,
            "label": SIGNAL_LABELS.get(stype, stype),
            "quote": quote,
            "comment": comment,
        })
        if len(result) >= 4:
            break
    if not result:
        for stype_raw in str(row.get("signal_types") or "").split(","):
            stype_raw = stype_raw.strip()
            if not stype_raw:
                continue
            stype = normalize_signal_type(stype_raw)
            if any(item["type"] == stype for item in result):
                continue
            result.append({
                "type": stype,
                "label": SIGNAL_LABELS.get(stype, stype),
                "quote": "",
                "comment": "",
            })
            if len(result) >= 4:
                break
    return result


_HEADER_LINE_RE = re.compile(
    r"^\s*(?:тема|дата|от|кому|копия|скрытая копия|from|to|cc|bcc|sent|date|subject|"
    r"отправлено|получатель)\s*:",
    re.I,
)
_SEPARATOR_LINE_RE = re.compile(r"^\s*[-_=]{4,}.*[-_=]*\s*$")
_QUOTE_END_RE = re.compile(r"(?:wrote|пишет|написал[а]?)\s*:\s*$", re.I)


def body_preview(row: dict[str, Any], limit: int = 360) -> str:
    """Короткий осмысленный текст письма без шапки пересылки и цитаты."""
    text = row.get("body_text") or ""
    if row.get("is_sent"):
        own = own_reply_text(text)
        if own:
            return snippet(own, limit)
    lines: list[str] = []
    started = False
    header_mode = False
    after_header_blank = False
    total = 0
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            if header_mode and not after_header_blank:
                after_header_blank = True
            continue
        if not started:
            if raw_line.lstrip().startswith(">"):
                break
            if _SEPARATOR_LINE_RE.match(stripped):
                if header_mode and after_header_blank:
                    break
                continue
            if _QUOTE_END_RE.search(stripped):
                break
            is_header_line = bool(_HEADER_LINE_RE.match(stripped))
            if is_header_line:
                header_mode = True
                after_header_blank = False
                continue
            if header_mode:
                if after_header_blank:
                    # Шапка пересылки закончилась — начался текст письма.
                    header_mode = False
                    started = True
                else:
                    # Значение заголовка (включая перенесённые строки).
                    continue
            else:
                started = True
        else:
            if raw_line.lstrip().startswith(">"):
                break
            if _SEPARATOR_LINE_RE.match(stripped):
                break
            if _QUOTE_END_RE.search(stripped):
                break
        lines.append(stripped)
        total += len(stripped)
        if total >= limit + 160:
            break
    preview = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if ":root{" in preview:
        preview = preview.split(":root{", 1)[0].strip()
    if not preview:
        preview = re.sub(r"\s+", " ", text).strip()
    return snippet(preview, limit)


# ---------------------------------------------------------------------------
# Кампании
# ---------------------------------------------------------------------------

_GENERIC_CAMPAIGN_VALUES = {
    "", "-", "—", "none", "null", "бренд кампания", "brand campaign",
    "рекламная кампания", "кампания", "без кампании", "разбивка", "согласование",
}
_GENERIC_WORDS = {
    "разбивка", "основа", "согласование", "запуск", "крео", "креатив", "креативы",
    "макет", "макеты", "макетов", "ролик", "ролики", "роликов", "видео", "статика",
    "статус", "замена", "просмотр", "проверка", "согласовано", "фотоотчет", "фотоотчёт",
    "фо", "ап", "рк", "лрк", "фрк", "ooh", "dooh", "оон", "оон+", "охват", "наружная",
    "реклама", "кампания", "внутренняя", "внешняя", "провайдеры", "providers",
    "подрядчики", "регионы", "материалы", "файлы", "ссылки", "план", "правки", "итоги",
    "отчет", "отчёт", "счет", "счёт", "оплата", "договор", "заявка", "бриф", "запрос",
    "ответ", "напоминание", "подтверждение", "перенос", "смена", "сюжета", "один", "день",
    "на", "для", "и", "в", "с", "по", "от", "до", "новый", "новая", "новогодняя",
    "акцию", "акция", "акции", "акций", "эфир", "эфире",
    "альбион", "albion", "masterad", "master", "ad", "sa", "media", "group", "presnenskaya",
    "роре", "rore", "ролика", "ролике", "макета", "макете", "креатива", "статус",
    "предварительный", "предварительно", "монтажа", "монтаж", "монтировали",
    "смонтировали", "смонтирован", "скрины", "скрин", "скриншоты", "кг",
}
_RANGE_NOISE_RE = re.compile(
    r"(?:с\s+)?(?:\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?|\d{4}-\d{2}-\d{2})"
    r"(?:\s*(?:по|до|[-–—])\s*(?:\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?|\d{4}-\d{2}-\d{2}))?",
    re.I,
)
_MONTH_NOISE_RE = re.compile(
    r"(?<![а-яёa-z])(?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-яё]*"
    r"(?:\s*['’]?\d{2,4})?(?:\s*[-–]\s*(?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-яё]*(?:\s*['’]?\d{2,4})?)?",
    re.I,
)
# «Кампании» от LLM вида «статус монтажа акция с 26.11 по 02.12» или с ценами — мусор, отклоняем.
_JUNK_CAMPAIGN_RE = re.compile(
    r"статус\s+монтаж|предварительн\w*\s+статус|смонтировал|монтаж\w*\s+(?:прош|пройден)"
    r"|скрины|фотоотч|нет\s+информации|статус\s+размещения",
    re.I,
)
_PRICE_RE = re.compile(r"\d+[.,]\d+\s*%|\d+\s*(?:руб\.?|₽|р\.)", re.I)


def _clean_campaign_segment(segment: str) -> str:
    value = segment.replace("ё", "е").replace("Ё", "Е")
    value = _MONTH_NOISE_RE.sub(" ", value)
    value = _RANGE_NOISE_RE.sub(" ", value)
    for _name, patterns in BRAND_DEFS:
        for rx in patterns:
            value = rx.sub(" ", value)
    value = re.sub(r"\([^)]*\)", " ", value)
    tokens = re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", value)
    kept = [
        t for t in tokens
        if t.lower() not in _GENERIC_WORDS
        and not re.fullmatch(r"\d+(?:[а-яa-z]{1,3})?", t, re.I)
    ]
    cleaned = " ".join(kept).strip(" -–—/|_")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if len(cleaned) < 3:
        return ""
    return cleaned[:70]


def derive_campaign(subject: str | None, llm_campaign: str | None = None) -> str:
    llm = re.sub(r"\s+", " ", str(llm_campaign or "")).strip()
    if (
        llm
        and len(llm) <= 70
        and llm.casefold() not in _GENERIC_CAMPAIGN_VALUES
        and llm.casefold() not in _GENERIC_WORDS
        and not _RANGE_NOISE_RE.search(llm)
        and not _PRICE_RE.search(llm)
        and not _JUNK_CAMPAIGN_RE.search(llm)
        and len(re.findall(r"\d+", llm)) < 3
    ):
        return llm
    value = normalize_subject(subject)
    if not value:
        return ""
    segments = [s for s in re.split(r"\s*(?://|/|\||_)\s*", value) if s.strip()]
    # Свободная тема без разделителей (например, «ОКЕЙ - СТАТИКУ СМОНТИРОВАЛИ…»)
    # почти всегда даёт мусорную «кампанию», поэтому её не разбираем.
    if len(segments) < 2:
        return ""
    subject_norm = re.sub(r"[^a-zа-яё0-9]+", " ", value.lower()).strip()
    candidates: list[tuple[int, str]] = []
    for idx, segment in enumerate(segments):
        cleaned = _clean_campaign_segment(segment)
        if not cleaned:
            continue
        # Если из темы без разделителей «осталась» вся тема целиком — это не кампания.
        if cleaned.casefold() == subject_norm:
            continue
        words = cleaned.split()
        score = len(words) * 5 + min(len(cleaned), 30) - idx
        candidates.append((score, cleaned))
    if not candidates:
        return ""
    candidates.sort(key=lambda item: -item[0])
    return candidates[0][1][:70]


# ---------------------------------------------------------------------------
# Сборка элементов и дней
# ---------------------------------------------------------------------------

def _ph(ids: list[int]) -> str:
    return ",".join("?" for _ in ids)


def _load_extras(conn, ids: list[int]) -> tuple[dict[int, list[dict]], dict[int, list[dict]], dict[int, list[dict]]]:
    attachments: dict[int, list[dict]] = defaultdict(list)
    links: dict[int, list[dict]] = defaultdict(list)
    events: dict[int, list[dict]] = defaultdict(list)
    if not ids:
        return attachments, links, events
    placeholders = _ph(ids)
    for row in conn.execute(
        f"""SELECT id, email_id, filename, content_type, size, path, is_inline, kind
            FROM attachments
            WHERE COALESCE(is_inline, 0)=0 AND email_id IN ({placeholders})
            ORDER BY email_id ASC, id ASC""",
        ids,
    ):
        att = dict(row)
        kind = att.get("kind") or attachment_kind(att.get("filename") or "", att.get("content_type"))
        if kind not in KIND_LABELS:
            kind = attachment_kind(att.get("filename") or "", att.get("content_type"))
        has_file = bool(att.get("path"))
        att_id = att["id"]
        attachments[att["email_id"]].append({
            "id": att_id,
            "email_id": att["email_id"],
            "filename": att.get("filename") or "файл",
            "kind": kind,
            "kind_label": KIND_LABELS.get(kind, "файл"),
            "size": int(att.get("size") or 0),
            "has_file": has_file,
            "url": f"/api/attachments/{att_id}" if has_file else "",
            "thumb_url": f"/api/attachments/{att_id}/thumb" if has_file and kind == "image" else "",
        })
    for row in conn.execute(
        f"""SELECT id, email_id, url, domain, description, status, http_code
            FROM links WHERE email_id IN ({placeholders}) ORDER BY id ASC""",
        ids,
    ):
        link = dict(row)
        if not _is_material_link(link.get("url") or ""):
            continue
        bucket = links[link["email_id"]]
        if any(existing["url"] == link["url"] for existing in bucket) or len(bucket) >= 5:
            continue
        host = link.get("domain") or (urlsplit(link.get("url") or "").hostname or "")
        bucket.append({
            "id": link["id"],
            "url": link["url"],
            "domain": host,
            "status": link.get("status") or "unchecked",
            "title": link.get("description") or host,
        })
    for row in conn.execute(
        f"""SELECT id, email_id, title, event_date, event_type, description
            FROM events WHERE email_id IN ({placeholders}) ORDER BY event_date ASC, id ASC""",
        ids,
    ):
        event = dict(row)
        events[event["email_id"]].append({
            "id": event["id"],
            "title": event.get("title") or "Событие",
            "event_date": event.get("event_date") or "",
            "event_type": event.get("event_type") or "other",
        })
    return attachments, links, events


def _brand_group_label(brand: str) -> str:
    return brand or "Без бренда"


def _build_item(
    row: dict[str, Any],
    attachments: list[dict[str, Any]],
    links: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    email_dt = _email_dt(row.get("date_iso"))
    brand = infer_brand(row)
    campaign = derive_campaign(row.get("subject"), row.get("campaign"))
    is_sent = bool(row.get("is_sent"))
    body_text = row.get("body_text") or ""
    if is_sent:
        text_for_ranges = own_reply_text(body_text)
    else:
        text_for_ranges = body_text
    # В пересылках исходная тема часто лежит и в теле — добавим её к теме письма.
    ranges = build_date_ranges(
        email_dt,
        row.get("subject"),
        text_for_ranges,
        planned_start=row.get("planned_start"),
        planned_end=row.get("planned_end"),
        events=events,
    )
    summary = re.sub(r"\s+", " ", str(row.get("summary") or "")).strip()
    preview = body_preview(row)
    if summary and preview and preview.lower() in summary.lower():
        preview = ""
    subject_clean = normalize_subject(row.get("subject"))
    return {
        "id": row["id"],
        "date_iso": row.get("date_iso") or "",
        "day": (row.get("date_iso") or "")[:10],
        "time": (row.get("date_iso") or "")[11:16],
        "subject": row.get("subject") or "(без темы)",
        "subject_clean": subject_clean or "(без темы)",
        "from_name": row.get("from_name") or "",
        "from_email": row.get("from_email") or "",
        "folder": row.get("folder") or "",
        "is_sent": is_sent,
        "direction": "sent" if is_sent else "in",
        "brand": brand,
        "campaign": campaign,
        "analyzed": row.get("analysis_status") == "done",
        "summary": summary,
        "preview": preview,
        "attachments": attachments,
        "files": attachments,
        "links": links,
        "date_ranges": ranges,
        "date_text": date_text(ranges, with_source=True),
        "date_labels": date_text(ranges),
        "signals": _signals_for_row(row),
        "events": events,
        "thread_key": row.get("thread_key") or "",
    }


def _build_items(conn, rows: list[Any]) -> list[dict[str, Any]]:
    ids = [row["id"] for row in rows]
    attachments, links, events = _load_extras(conn, ids)
    items: list[dict[str, Any]] = []
    for row in rows:
        item = _build_item(
            dict(row),
            attachments.get(row["id"], []),
            links.get(row["id"], []),
            events.get(row["id"], []),
        )
        items.append(item)
    items.sort(key=lambda item: (item.get("date_iso") or "", item["id"]))
    return items


def _plural_ru(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not (12 <= n % 100 <= 14):
        return few
    return many


def _fmt_day_human(day_iso: str) -> str:
    return format_span_ru(day_iso)


def _link_sets_from_rows(rows) -> tuple[set[str], set[str]]:
    """thread_key и Message-ID входящих писем — для связи отправленных с полученными."""
    thread_keys: set[str] = set()
    message_ids: set[str] = set()
    for raw in rows:
        row = raw if isinstance(raw, dict) else dict(raw)
        if row.get("is_sent"):
            continue
        tk = (row.get("thread_key") or "").strip()
        if tk:
            thread_keys.add(tk)
        mid = normalize_message_id(row.get("message_id"))
        if mid:
            message_ids.add(mid)
    return thread_keys, message_ids


def _global_link_sets(conn) -> tuple[set[str], set[str]]:
    return _link_sets_from_rows(
        conn.execute("SELECT thread_key, message_id, is_sent FROM emails WHERE is_sent=0")
    )


def _filter_relevant(rows, thread_keys: set[str], message_ids: set[str]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for raw in rows:
        row = raw if isinstance(raw, dict) else dict(raw)
        if is_relevant_email(row, thread_keys, message_ids):
            result.append(row)
    return result


def get_days() -> dict[str, Any]:
    with db.get_conn() as conn:
        rows = [
            dict(row)
            for row in conn.execute(
                """SELECT id, substr(date_iso,1,10) AS d, is_sent, signal_types,
                          from_email, subject, body_text, thread_key,
                          in_reply_to, refs, message_id, analysis_error
                   FROM emails
                   WHERE date_iso IS NOT NULL AND length(date_iso) >= 10
                   ORDER BY d ASC, id ASC"""
            )
        ]
        thread_keys, message_ids = _link_sets_from_rows(rows)
        relevant = _filter_relevant(rows, thread_keys, message_ids)
        relevant_ids = {row["id"] for row in relevant}
        days_map: dict[str, dict[str, Any]] = {}
        for row in relevant:
            day = row["d"]
            entry = days_map.setdefault(day, {
                "date": day, "total": 0, "incoming": 0, "sent": 0,
                "files": 0, "signals": 0,
            })
            entry["total"] += 1
            entry["sent" if row["is_sent"] else "incoming"] += 1
            if (row.get("signal_types") or "").strip():
                entry["signals"] += 1
        for row in conn.execute(
            """SELECT e.id AS email_id, substr(e.date_iso,1,10) AS d
               FROM attachments a JOIN emails e ON e.id = a.email_id
               WHERE COALESCE(a.is_inline,0)=0 AND e.date_iso IS NOT NULL"""
        ):
            if row["email_id"] in relevant_ids and row["d"] in days_map:
                days_map[row["d"]]["files"] += 1
        days = [days_map[key] for key in sorted(days_map)]
    return {
        "days": days,
        "date_min": days[0]["date"] if days else "",
        "date_max": days[-1]["date"] if days else "",
        "total_days": len(days),
    }


def _file_counter(items: list[dict[str, Any]]) -> Counter:
    counter: Counter = Counter()
    for item in items:
        for att in item.get("attachments") or []:
            counter[att.get("filename") or "файл"] += 1
    return counter


def _join_top(counter: Counter, limit: int = 5, with_counts: bool = True) -> str:
    parts = []
    for name, count in counter.most_common(limit):
        parts.append(f"«{name}» ×{count}" if with_counts else str(name))
    return ", ".join(parts)


def _build_day_summary(day: str, items: list[dict[str, Any]], stats: dict[str, Any]) -> str:
    if not items:
        return f"За {format_date_ru(day)} писем не найдено."
    parts = [
        f"За {format_date_ru(day)} — {stats['emails']} "
        f"{_plural_ru(stats['emails'], 'письмо', 'письма', 'писем')} "
        f"({stats['incoming']} входящих, {stats['sent']} наших ответов)."
    ]
    brands = Counter(item["brand"] for item in items if item.get("brand"))
    if brands:
        brand_names = ", ".join(name for name, _ in brands.most_common(6))
        if len(brands) > 6:
            brand_names += f" и ещё {len(brands) - 6}"
        parts.append(f"Бренды: {brand_names}.")
    dates: Counter = Counter()
    for item in items:
        for label in (item.get("date_labels") or "").split(", "):
            if label:
                dates[label] += 1
    if dates:
        parts.append("Даты: " + ", ".join(label for label, _ in dates.most_common(5)) + ".")
    signals = [sig for item in items for sig in (item.get("signals") or [])]
    if signals:
        counts = Counter(sig["label"] for sig in signals)
        parts.append(
            "Сигналы: " + ", ".join(f"{label} — {count}" for label, count in counts.most_common(4)) + "."
        )
    return " ".join(parts)


def build_day(day: str | None = None) -> dict[str, Any]:
    days_info = get_days()
    available = [d["date"] for d in days_info["days"]]
    if not available:
        raise ValueError("В базе пока нет писем")
    if day:
        try:
            day = date.fromisoformat(day).isoformat()
        except ValueError:
            raise ValueError("Неверный формат даты, ожидается ГГГГ-ММ-ДД")
    else:
        day = available[-1]
    prev_date = max((d for d in available if d < day), default="")
    next_date = min((d for d in available if d > day), default="")

    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT * FROM emails
               WHERE substr(date_iso,1,10) = ?
               ORDER BY date_iso ASC, id ASC""",
            (day,),
        ).fetchall()
        thread_keys, message_ids = _global_link_sets(conn)
        rows = _filter_relevant(rows, thread_keys, message_ids)
        items = _build_items(conn, rows)

    groups_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        groups_map[_brand_group_label(item["brand"])].append(item)
    groups: list[dict[str, Any]] = []
    for label, group_items in groups_map.items():
        files_count = sum(len(it.get("attachments") or []) for it in group_items)
        groups.append({
            "brand": "" if label == "Без бренда" else label,
            "label": label,
            "count": len(group_items),
            "files": files_count,
            "campaigns": list(dict.fromkeys(it["campaign"] for it in group_items if it.get("campaign"))),
            "signals": sum(len(it.get("signals") or []) for it in group_items),
            "items": group_items,
        })
    groups.sort(key=lambda g: (g["label"] == "Без бренда", -g["count"], -g["files"], g["label"]))

    files = [att for item in items for att in (item.get("attachments") or [])]
    signals = [sig for item in items for sig in (item.get("signals") or [])]
    stats = {
        "emails": len(items),
        "incoming": sum(1 for it in items if not it["is_sent"]),
        "sent": sum(1 for it in items if it["is_sent"]),
        "with_files": sum(1 for it in items if it.get("attachments")),
        "files": len(files),
        "images": sum(1 for att in files if att["kind"] == "image"),
        "videos": sum(1 for att in files if att["kind"] == "video"),
        "tables": sum(1 for att in files if att["kind"] == "table"),
        "docs": sum(1 for att in files if att["kind"] in ("pdf", "doc")),
        "links": sum(len(it.get("links") or []) for it in items),
        "brands": len({it["brand"] for it in items if it.get("brand")}),
        "without_brand": sum(1 for it in items if not it.get("brand")),
        "signals": len(signals),
        "emails_with_signals": sum(1 for it in items if it.get("signals")),
    }
    return {
        "date": day,
        "label": format_date_ru(day),
        "prev_date": prev_date,
        "next_date": next_date,
        "date_min": days_info["date_min"],
        "date_max": days_info["date_max"],
        "stats": stats,
        "summary_text": _build_day_summary(day, items, stats),
        "groups": groups,
        "items": items,
        "days": days_info["days"],
    }


# ---------------------------------------------------------------------------
# Список брендов и история по бренду
# ---------------------------------------------------------------------------

def _light_rows(conn, from_date: str = "", to_date: str = "") -> list[dict[str, Any]]:
    where: list[str] = ["date_iso IS NOT NULL", "length(date_iso) >= 10"]
    params: list[Any] = []
    if from_date:
        where.append("substr(date_iso,1,10) >= ?")
        params.append(from_date)
    if to_date:
        where.append("substr(date_iso,1,10) <= ?")
        params.append(to_date)
    rows = conn.execute(
        f"""SELECT id, thread_key, subject, client, brand, campaign, date_iso, is_sent,
                   from_email, from_name, body_text, in_reply_to, refs, message_id,
                   analysis_error, signal_types, analysis_status
            FROM emails WHERE {' AND '.join(where)}
            ORDER BY date_iso ASC, id ASC""",
        params,
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["canonical_brand"] = infer_brand(item)
        result.append(item)
    return result


def list_brands() -> list[dict[str, Any]]:
    with db.get_conn() as conn:
        rows = _light_rows(conn)
        file_counts = {
            row["email_id"]: int(row["n"] or 0)
            for row in conn.execute(
                """SELECT email_id, COUNT(*) AS n FROM attachments
                   WHERE COALESCE(is_inline,0)=0 GROUP BY email_id"""
            )
        }
    stats: dict[str, dict[str, Any]] = {}
    thread_keys, message_ids = _link_sets_from_rows(rows)
    for row in rows:
        if not is_relevant_email(row, thread_keys, message_ids):
            continue
        brand = row["canonical_brand"]
        if not brand:
            continue
        entry = stats.setdefault(brand, {
            "name": brand,
            "count": 0,
            "incoming": 0,
            "sent": 0,
            "files": 0,
            "emails_with_files": 0,
            "first_date": row["date_iso"][:10],
            "last_date": row["date_iso"][:10],
        })
        entry["count"] += 1
        entry["sent" if row["is_sent"] else "incoming"] += 1
        files = file_counts.get(row["id"], 0)
        entry["files"] += files
        if files:
            entry["emails_with_files"] += 1
        day = row["date_iso"][:10]
        if day < entry["first_date"]:
            entry["first_date"] = day
        if day > entry["last_date"]:
            entry["last_date"] = day
    items = sorted(stats.values(), key=lambda item: (-item["count"], item["name"]))
    return items


def _resolve_brand(brand_param: str, all_rows: list[dict[str, Any]] | None = None) -> tuple[str, bool]:
    raw = re.sub(r"\s+", " ", str(brand_param or "")).strip()
    if not raw:
        raise ValueError("Не указан бренд")
    if raw.casefold() == "без бренда":
        return "", True
    matched = match_brand(raw)
    if matched:
        return matched, True
    folded = raw.casefold()
    if folded in BRAND_BY_FOLD:
        return BRAND_BY_FOLD[folded], True
    if all_rows:
        for row in all_rows:
            brand = row["canonical_brand"]
            if brand and brand.casefold() == folded:
                return brand, True
    # Произвольное имя бренда, которого нет в словаре и в базе.
    return raw, False


def _aggregate_layouts(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    layouts: dict[str, dict[str, Any]] = {}
    for item in items:
        for att in item.get("attachments") or []:
            key = (att.get("filename") or "файл").strip().casefold()
            entry = layouts.get(key)
            if entry is None:
                entry = {
                    "filename": att.get("filename") or "файл",
                    "kind": att.get("kind") or "other",
                    "kind_label": att.get("kind_label") or KIND_LABELS.get(att.get("kind"), "файл"),
                    "count": 0,
                    "email_ids": [],
                    "first_date": item["day"],
                    "last_date": item["day"],
                    "attachment_id": att.get("id"),
                    "thumb_url": att.get("thumb_url") or "",
                    "url": att.get("url") or "",
                    "campaigns": [],
                    "date_chips": [],
                    "_campaign_counter": Counter(),
                    "_date_counter": Counter(),
                }
                layouts[key] = entry
            entry["count"] += 1
            if item["id"] not in entry["email_ids"]:
                entry["email_ids"].append(item["id"])
            if item["day"] < entry["first_date"]:
                entry["first_date"] = item["day"]
            if item["day"] >= entry["last_date"]:
                entry["last_date"] = item["day"]
                entry["attachment_id"] = att.get("id")
                entry["thumb_url"] = att.get("thumb_url") or entry["thumb_url"]
                entry["url"] = att.get("url") or entry["url"]
                entry["kind"] = att.get("kind") or entry["kind"]
                entry["kind_label"] = att.get("kind_label") or entry["kind_label"]
            if item.get("campaign"):
                entry["_campaign_counter"][item["campaign"]] += 1
            for chip_label in (item.get("date_labels") or "").split(", "):
                if chip_label:
                    entry["_date_counter"][chip_label] += 1
    result: list[dict[str, Any]] = []
    for entry in layouts.values():
        entry["campaigns"] = [name for name, _ in entry["_campaign_counter"].most_common(4)]
        entry["date_chips"] = [label for label, _ in entry["_date_counter"].most_common(4)]
        entry["date_text"] = ", ".join(entry["date_chips"])
        entry["email_count"] = len(entry["email_ids"])
        entry.pop("_campaign_counter", None)
        entry.pop("_date_counter", None)
        result.append(entry)
    result.sort(key=lambda e: (-e["count"], -int((e["last_date"] or "0").replace("-", "")), e["filename"]))
    return result


def _aggregate_campaigns(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    campaigns: dict[str, dict[str, Any]] = {}
    display_names: dict[str, Counter] = {}
    for item in items:
        name = (item.get("campaign") or "").strip()
        if not name:
            continue
        key = name.casefold()
        display_names.setdefault(key, Counter())[name] += 1
        entry = campaigns.setdefault(key, {
            "name": name,
            "count": 0,
            "incoming": 0,
            "sent": 0,
            "first_date": item["day"],
            "last_date": item["day"],
            "files": set(),
            "date_counter": Counter(),
            "signals": 0,
        })
        entry["count"] += 1
        entry["sent" if item["is_sent"] else "incoming"] += 1
        if item["day"] < entry["first_date"]:
            entry["first_date"] = item["day"]
        if item["day"] > entry["last_date"]:
            entry["last_date"] = item["day"]
        for att in item.get("attachments") or []:
            entry["files"].add(att.get("filename") or "файл")
        for chip_label in (item.get("date_labels") or "").split(", "):
            if chip_label:
                entry["date_counter"][chip_label] += 1
        entry["signals"] += len(item.get("signals") or [])
    result: list[dict[str, Any]] = []
    for key, entry in campaigns.items():
        entry["name"] = display_names[key].most_common(1)[0][0]
        files = sorted(entry.pop("files"))
        date_counter = entry.pop("date_counter")
        entry["files"] = files
        entry["file_count"] = len(files)
        entry["dates"] = [label for label, _ in date_counter.most_common(4)]
        entry["date_text"] = ", ".join(entry["dates"])
        entry["period_text"] = format_span_ru(entry["first_date"], entry["last_date"], full=True)
        result.append(entry)
    result.sort(key=lambda e: (-e["count"], e["name"]))
    return result


def _aggregate_signals(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for item in items:
        for signal in item.get("signals") or []:
            stype = signal["type"]
            entry = grouped.setdefault(stype, {
                "type": stype,
                "label": signal.get("label") or SIGNAL_LABELS.get(stype, stype),
                "count": 0,
                "quotes": [],
            })
            entry["count"] += 1
            quote = {
                "quote": signal.get("quote") or "",
                "comment": signal.get("comment") or "",
                "email_id": item["id"],
                "date": item["day"],
                "subject": item.get("subject_clean") or item.get("subject") or "",
            }
            if len(entry["quotes"]) < 5:
                entry["quotes"].append(quote)
    order = {"missing_layout": 0, "missing_creative": 1, "not_sent": 2, "launch_problem": 3, "launch_question": 4, "other": 5}
    return sorted(grouped.values(), key=lambda e: (order.get(e["type"], 9), -e["count"], e["label"]))


def _aggregate_months(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    months: dict[str, dict[str, Any]] = {}
    for item in items:
        key = (item.get("day") or "")[:7]
        if not key:
            continue
        entry = months.setdefault(key, {"month": key, "emails": 0, "files": 0, "sent": 0, "incoming": 0})
        entry["emails"] += 1
        entry["files"] += len(item.get("attachments") or [])
        entry["sent" if item["is_sent"] else "incoming"] += 1
    return [months[key] for key in sorted(months)]


def _build_history_narrative(
    brand: str,
    start: str,
    end: str,
    items: list[dict[str, Any]],
    stats: dict[str, Any],
    campaigns: list[dict[str, Any]],
    layouts: list[dict[str, Any]],
    signals: list[dict[str, Any]],
) -> list[str]:
    brand_label = brand or "Без бренда"
    period = format_span_ru(start, end, full=True)
    if not items:
        return [f"За период {period} писем по бренду «{brand_label}» не найдено."]
    bullets: list[str] = []
    bullets.append(
        f"За период {period} по бренду «{brand_label}» найдено {stats['emails']} "
        f"{_plural_ru(stats['emails'], 'письмо', 'письма', 'писем')} "
        f"({stats['incoming']} входящих, {stats['sent']} наших ответов), "
        f"{stats['active_days']} {_plural_ru(stats['active_days'], 'активный день', 'активных дня', 'активных дней')}, "
        f"{stats['threads']} {_plural_ru(stats['threads'], 'цепочка', 'цепочки', 'цепочек')}. "
        f"Активность: {format_date_ru(stats['first_date'])} — {format_date_ru(stats['last_date'])}."
    )
    if campaigns:
        top = []
        for campaign in campaigns[:5]:
            top.append(
                f"«{campaign['name']}» — {campaign['count']} "
                f"{_plural_ru(campaign['count'], 'письмо', 'письма', 'писем')} "
                f"({format_span_ru(campaign['first_date'], campaign['last_date'])})"
            )
        more = f" и ещё {len(campaigns) - 5}" if len(campaigns) > 5 else ""
        bullets.append(f"Кампании: {'; '.join(top)}{more}.")
    else:
        bullets.append("Кампании в темах писем не выделены.")

    if layouts:
        kinds = Counter()
        for layout in layouts:
            kinds[layout["kind"]] += layout["count"]
        kind_text = ", ".join(
            f"{KIND_LABELS.get(kind, kind)} ×{count}" for kind, count in kinds.most_common(4)
        )
        top_files = ", ".join(f"«{l['filename']}» ×{l['count']}" for l in layouts[:5])
        links_total = sum(len(item.get("links") or []) for item in items)
        links_note = f" Плюс {links_total} {_plural_ru(links_total, 'ссылка на материалы', 'ссылки на материалы', 'ссылок на материалы')}." if links_total else ""
        bullets.append(
            f"Макеты и файлы: {stats['files']} "
            f"{_plural_ru(stats['files'], 'вложение', 'вложения', 'вложений')} "
            f"({kind_text}); чаще всего присылали: {top_files}.{links_note}"
        )
    else:
        links_total = sum(len(item.get("links") or []) for item in items)
        if links_total:
            bullets.append(
                f"Вложений-макетов не было; материалы передавались по ссылкам "
                f"({links_total} {_plural_ru(links_total, 'ссылка', 'ссылки', 'ссылок')})."
            )
        else:
            bullets.append("Вложений-макетов и ссылок на материалы за период не зафиксировано.")

    date_counter: Counter = Counter()
    for item in items:
        for chip_label in (item.get("date_labels") or "").split(", "):
            if chip_label:
                date_counter[chip_label] += 1
    if date_counter:
        bullets.append(
            "Даты размещения/запуска: " + ", ".join(label for label, _ in date_counter.most_common(6)) + "."
        )

    if signals:
        sig_text = ", ".join(
            f"{signal['label']} — {signal['count']}" for signal in signals[:5]
        )
        sample_quote = ""
        for signal in signals:
            for quote in signal.get("quotes") or []:
                if quote.get("quote"):
                    sample_quote = snippet(quote["quote"], 150)
                    break
            if sample_quote:
                break
        tail = f" Например: «{sample_quote}»." if sample_quote else ""
        bullets.append(f"Сигналы: {sig_text}.{tail}")
    else:
        bullets.append("Сигналов «нет макета / не прислали / вопросы запуска» за период не найдено.")
    return bullets


def build_brand_history(
    brand_param: str,
    from_date: str | None = None,
    to_date: str | None = None,
) -> dict[str, Any]:
    from_iso = ""
    to_iso = ""
    if from_date:
        try:
            from_iso = date.fromisoformat(from_date).isoformat()
        except ValueError:
            raise ValueError("Неверная дата начала периода, ожидается ГГГГ-ММ-ДД")
    if to_date:
        try:
            to_iso = date.fromisoformat(to_date).isoformat()
        except ValueError:
            raise ValueError("Неверная дата окончания периода, ожидается ГГГГ-ММ-ДД")

    with db.get_conn() as conn:
        all_rows = _light_rows(conn)
        thread_keys, message_ids = _link_sets_from_rows(all_rows)
        relevant_rows = _filter_relevant(all_rows, thread_keys, message_ids)
        canonical, known = _resolve_brand(brand_param, relevant_rows)
        if not known:
            raise LookupError(f"Бренд «{brand_param}» не найден")
        if relevant_rows:
            min_date = min(row["date_iso"][:10] for row in relevant_rows)
            max_date = max(row["date_iso"][:10] for row in relevant_rows)
        else:
            min_date = max_date = date.today().isoformat()
        start = from_iso or min_date
        end = to_iso or max_date
        if start > end:
            raise ValueError("Дата начала периода больше даты окончания")
        matched_light = [
            row for row in relevant_rows
            if row["canonical_brand"] == canonical
            and start <= row["date_iso"][:10] <= end
        ]
        # Для «Без бренда» canonical == "".
        ids = [row["id"] for row in matched_light]
        rows: list[Any] = []
        if ids:
            placeholders = _ph(ids)
            rows = conn.execute(
                f"SELECT * FROM emails WHERE id IN ({placeholders}) ORDER BY date_iso ASC, id ASC",
                ids,
            ).fetchall()
        items_asc = _build_items(conn, rows)

    # Для истории удобнее новые сверху; агрегаты не зависят от порядка.
    items = list(reversed(items_asc))
    layouts = _aggregate_layouts(items_asc)
    campaigns = _aggregate_campaigns(items_asc)
    signals = _aggregate_signals(items_asc)
    months = _aggregate_months(items_asc)

    files = [att for item in items_asc for att in (item.get("attachments") or [])]
    kinds = Counter(att["kind"] for att in files)
    stats = {
        "emails": len(items_asc),
        "incoming": sum(1 for it in items_asc if not it["is_sent"]),
        "sent": sum(1 for it in items_asc if it["is_sent"]),
        "active_days": len({it["day"] for it in items_asc}),
        "threads": len({it["thread_key"] for it in items_asc if it.get("thread_key")}),
        "files": len(files),
        "unique_files": len(layouts),
        "images": kinds.get("image", 0),
        "videos": kinds.get("video", 0),
        "tables": kinds.get("table", 0),
        "pdf": kinds.get("pdf", 0),
        "docs": kinds.get("doc", 0),
        "archives": kinds.get("archive", 0),
        "creatives": kinds.get("image", 0) + kinds.get("video", 0) + kinds.get("pdf", 0) + kinds.get("archive", 0),
        "links": sum(len(it.get("links") or []) for it in items_asc),
        "campaigns": len(campaigns),
        "signals": sum(len(it.get("signals") or []) for it in items_asc),
        "emails_with_signals": sum(1 for it in items_asc if it.get("signals")),
        "first_date": items_asc[0]["day"] if items_asc else "",
        "last_date": items_asc[-1]["day"] if items_asc else "",
    }
    narrative = _build_history_narrative(
        canonical, start, end, items_asc, stats, campaigns, layouts, signals
    )
    return {
        "brand": canonical,
        "brand_label": canonical or "Без бренда",
        "from": start,
        "to": end,
        "period_label": format_span_ru(start, end, full=True),
        "available": {"date_min": min_date, "date_max": max_date},
        "stats": stats,
        "narrative": narrative,
        "campaigns": campaigns,
        "layouts": layouts,
        "timeline": items,
        "signals": signals,
        "months": months,
    }


# ---------------------------------------------------------------------------
# Адреса: сколько писем от каждого адреса
# ---------------------------------------------------------------------------

def _parse_period(from_date: str | None, to_date: str | None) -> tuple[str, str]:
    from_iso = ""
    to_iso = ""
    if from_date:
        try:
            from_iso = date.fromisoformat(from_date).isoformat()
        except ValueError:
            raise ValueError("Неверная дата начала периода, ожидается ГГГГ-ММ-ДД")
    if to_date:
        try:
            to_iso = date.fromisoformat(to_date).isoformat()
        except ValueError:
            raise ValueError("Неверная дата окончания периода, ожидается ГГГГ-ММ-ДД")
    if from_iso and to_iso and from_iso > to_iso:
        raise ValueError("Дата начала периода больше даты окончания")
    return from_iso, to_iso


def list_senders(
    from_date: str | None = None,
    to_date: str | None = None,
) -> dict[str, Any]:
    from_iso, to_iso = _parse_period(from_date, to_date)
    with db.get_conn() as conn:
        ranges = conn.execute(
            """SELECT MIN(substr(date_iso,1,10)) AS mn, MAX(substr(date_iso,1,10)) AS mx
               FROM emails WHERE date_iso IS NOT NULL AND length(date_iso) >= 10"""
        ).fetchone()
        global_min = (ranges["mn"] if ranges else "") or ""
        global_max = (ranges["mx"] if ranges else "") or ""
        thread_keys, message_ids = _global_link_sets(conn)
        rows = _light_rows(conn, from_iso, to_iso)
        file_counts = {
            row["email_id"]: int(row["n"] or 0)
            for row in conn.execute(
                """SELECT email_id, COUNT(*) AS n FROM attachments
                   WHERE COALESCE(is_inline,0)=0 GROUP BY email_id"""
            )
        }
        link_counts = {
            row["email_id"]: int(row["n"] or 0)
            for row in conn.execute(
                "SELECT email_id, COUNT(*) AS n FROM links GROUP BY email_id"
            )
        }

    senders: dict[str, dict[str, Any]] = {}
    for row in rows:
        name, email = parse_addr(row.get("from_email") or "")
        key = email or (row.get("from_email") or "").strip().lower() or "без адреса"
        entry = senders.setdefault(key, {
            "email": email or key,
            "name": "",
            "domain": sender_domain(row.get("from_email") or email),
            "total": 0,
            "incoming": 0,
            "sent": 0,
            "relevant": 0,
            "analyzed": 0,
            "files": 0,
            "emails_with_files": 0,
            "links": 0,
            "signals": 0,
            "emails_with_signals": 0,
            "first_date": row["date_iso"][:10],
            "last_date": row["date_iso"][:10],
            "_names": Counter(),
        })
        if name:
            entry["_names"][name] += 1
        entry["total"] += 1
        entry["sent" if row["is_sent"] else "incoming"] += 1
        if is_relevant_email(row, thread_keys, message_ids):
            entry["relevant"] += 1
        if row.get("analysis_status") == "done":
            entry["analyzed"] += 1
        files = file_counts.get(row["id"], 0)
        entry["files"] += files
        if files:
            entry["emails_with_files"] += 1
        entry["links"] += link_counts.get(row["id"], 0)
        types = [t for t in str(row.get("signal_types") or "").split(",") if t.strip()]
        if types:
            entry["emails_with_signals"] += 1
            entry["signals"] += len(types)
        day = row["date_iso"][:10]
        if day < entry["first_date"]:
            entry["first_date"] = day
        if day > entry["last_date"]:
            entry["last_date"] = day

    items: list[dict[str, Any]] = []
    domains: dict[str, dict[str, Any]] = {}
    for entry in senders.values():
        names = entry.pop("_names")
        entry["name"] = names.most_common(1)[0][0] if names else ""
        if not entry["domain"]:
            entry["domain"] = sender_domain(entry["email"])
        items.append(entry)
        domain_entry = domains.setdefault(entry["domain"] or "без домена", {
            "domain": entry["domain"] or "без домена",
            "senders": 0,
            "emails": 0,
            "incoming": 0,
            "sent": 0,
            "relevant": 0,
        })
        domain_entry["senders"] += 1
        domain_entry["emails"] += entry["total"]
        domain_entry["incoming"] += entry["incoming"]
        domain_entry["sent"] += entry["sent"]
        domain_entry["relevant"] += entry["relevant"]
    items.sort(key=lambda e: (-e["total"], e["email"]))
    domain_items = sorted(domains.values(), key=lambda d: (-d["emails"], d["domain"]))
    stats = {
        "emails": sum(e["total"] for e in items),
        "incoming": sum(e["incoming"] for e in items),
        "sent": sum(e["sent"] for e in items),
        "relevant": sum(e["relevant"] for e in items),
        "senders": len(items),
        "files": sum(e["files"] for e in items),
        "links": sum(e["links"] for e in items),
        "signals": sum(e["signals"] for e in items),
        "analyzed": sum(e["analyzed"] for e in items),
    }
    return {
        "items": items,
        "domains": domain_items,
        "stats": stats,
        "from": from_iso or global_min,
        "to": to_iso or global_max,
        "period_label": format_span_ru(from_iso or global_min, to_iso or global_max, full=True),
        "available": {"date_min": global_min, "date_max": global_max},
    }


# ---------------------------------------------------------------------------
# Новости: лента событий человеческим языком
# ---------------------------------------------------------------------------

_SIGNAL_NEWS = {
    "launch_question": ("спросил о запуске", "Вопрос о запуске"),
    "launch_problem": ("сообщил о проблеме запуска", "Проблема запуска"),
    "missing_layout": ("ещё не прислал макет", "Нет макета"),
    "missing_creative": ("ещё не прислал креатив", "Нет креатива"),
    "not_sent": ("не прислал материалы", "Не присланы материалы"),
    "other": ("сигнал по макетам/запуску", "Сигнал"),
}


def _news_brand_label(item: dict[str, Any]) -> str:
    brand = (item.get("brand") or "").strip()
    if brand:
        return brand
    if item.get("is_sent"):
        # Отправитель отправленных — мы сами, имя подставлять как бренд нельзя.
        return ""
    domain = sender_domain(item.get("from_email") or "")
    if domain == "albion.su" or domain.endswith(".albion.su"):
        return ""
    return (item.get("from_name") or "").strip() or domain


def _news_from_item(item: dict[str, Any]) -> tuple[dict[str, Any], tuple] | None:
    brand = _news_brand_label(item)
    files = [
        {
            "filename": att.get("filename") or "файл",
            "kind": att.get("kind") or "other",
            "kind_label": att.get("kind_label") or "",
        }
        for att in (item.get("attachments") or [])
    ]
    signals = item.get("signals") or []
    dates = item.get("date_labels") or ""
    dates_part = f" Даты: {dates}." if dates else ""
    base = {
        "email_id": item["id"],
        "date_iso": item.get("date_iso") or "",
        "day": item.get("day") or "",
        "time": item.get("time") or "",
        "brand": item.get("brand") or "",
        "campaign": item.get("campaign") or "",
        "subject": item.get("subject_clean") or item.get("subject") or "",
        "from_name": item.get("from_name") or "",
        "from_email": item.get("from_email") or "",
        "is_sent": bool(item.get("is_sent")),
        "date_labels": dates,
        "files": files,
        "signals": [
            {"type": s.get("type"), "label": s.get("label") or s.get("type") or ""}
            for s in signals
        ],
    }
    file_names = ", ".join(f["filename"] for f in files[:4])
    if item.get("is_sent"):
        if signals:
            sig = signals[0]
            label = sig.get("label") or sig.get("type") or "сигнал"
            headline = (
                f"Вы ответили по бренду «{brand}»: {label.lower()}"
                if brand else f"Вы ответили: {label.lower()}"
            )
            text = sig.get("quote") or sig.get("comment") or item.get("preview") or ""
            return {
                **base,
                "kind": "signal",
                "kind_label": "сигнал",
                "headline": headline,
                "text": snippet(text, 220),
            }, ("sent-signal", sig.get("type"), (sig.get("quote") or "")[:80].lower())
        if files:
            headline = (
                f"Вы отправили файлы бренду «{brand}»" if brand else "Вы отправили файлы"
            )
            return {
                **base,
                "kind": "layout",
                "kind_label": "файлы от нас",
                "headline": headline,
                "text": f"Файлы: {file_names}.{dates_part}",
            }, ("sent-layout", files[0]["filename"].lower(), dates)
        return None

    if files:
        creative_kinds = {"image", "video", "pdf"}
        is_creative = any(f["kind"] in creative_kinds for f in files)
        noun = "макет" if is_creative else "файлы"
        headline = (
            f"Бренд «{brand}» прислал {noun}" if brand else f"Получили {noun}"
        )
        return {
            **base,
            "kind": "layout",
            "kind_label": "макет" if is_creative else "файлы",
            "headline": headline,
            "text": f"Файлы: {file_names}.{dates_part}",
        }, ("layout", brand.lower(), files[0]["filename"].lower(), dates)

    if signals:
        sig = signals[0]
        stype = sig.get("type") or "other"
        brand_phrase, neutral = _SIGNAL_NEWS.get(stype, _SIGNAL_NEWS["other"])
        headline = f"Бренд «{brand}» {brand_phrase}" if brand else neutral
        text = sig.get("quote") or sig.get("comment") or item.get("preview") or ""
        return {
            **base,
            "kind": "signal",
            "kind_label": "сигнал",
            "headline": headline,
            "text": snippet(text, 220),
        }, ("signal", stype, (sig.get("quote") or "")[:80].lower() or brand.lower())

    if dates and (item.get("summary") or item.get("preview")):
        headline = f"{brand}: сроки — {dates}" if brand else f"Сроки: {dates}"
        text = item.get("summary") or item.get("preview") or ""
        return {
            **base,
            "kind": "dates",
            "kind_label": "даты",
            "headline": headline,
            "text": snippet(text, 220),
        }, ("dates", brand.lower(), dates, (item.get("subject_clean") or "")[:60].lower())
    return None


def build_news(
    from_date: str | None = None,
    to_date: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    from_iso, to_iso = _parse_period(from_date, to_date)
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 200
    limit = max(1, min(limit, 500))

    with db.get_conn() as conn:
        ranges = conn.execute(
            """SELECT MIN(substr(date_iso,1,10)) AS mn, MAX(substr(date_iso,1,10)) AS mx
               FROM emails WHERE date_iso IS NOT NULL AND length(date_iso) >= 10"""
        ).fetchone()
        global_min = (ranges["mn"] if ranges else "") or ""
        global_max = (ranges["mx"] if ranges else "") or ""
        thread_keys, message_ids = _global_link_sets(conn)
        where = ["date_iso IS NOT NULL", "length(date_iso) >= 10"]
        params: list[Any] = []
        if from_iso:
            where.append("substr(date_iso,1,10) >= ?")
            params.append(from_iso)
        if to_iso:
            where.append("substr(date_iso,1,10) <= ?")
            params.append(to_iso)
        rows = conn.execute(
            f"SELECT * FROM emails WHERE {' AND '.join(where)} ORDER BY date_iso DESC, id DESC",
            params,
        ).fetchall()
        rows = _filter_relevant(rows, thread_keys, message_ids)
        items = _build_items(conn, rows)

    news: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for item in reversed(items):
        built = _news_from_item(item)
        if not built:
            continue
        news_item, key = built
        if key in seen:
            continue
        seen.add(key)
        news.append(news_item)
    stats = {
        "news": len(news),
        "layouts": sum(1 for n in news if n["kind"] == "layout"),
        "signals": sum(1 for n in news if n["kind"] == "signal"),
        "dates": sum(1 for n in news if n["kind"] == "dates"),
    }
    start = from_iso or global_min
    end = to_iso or global_max
    return {
        "items": news[:limit],
        "total": len(news),
        "truncated": len(news) > limit,
        "stats": stats,
        "from": start,
        "to": end,
        "period_label": format_span_ru(start, end, full=True),
        "available": {"date_min": global_min, "date_max": global_max},
    }
