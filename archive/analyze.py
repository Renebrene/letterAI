"""Локальное rule-based изучение архива (без LLM и без сети).

Проход по уже скачанным письмам: категория, черновая важность 0–10, флаги,
извлечённые сущности (суммы, номера, даты, ссылки подтверждения). Результат —
отдельные таблицы в archive.db, чтобы не трогать основной webapp.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime

from . import config, db
from webapp import events

_lock = threading.Lock()
_thread: threading.Thread | None = None
_status_lock = threading.Lock()
_status: dict = {
    "running": False,
    "phase": "idle",
    "processed": 0,
    "total": 0,
    "message": "",
    "started_at": None,
    "finished_at": None,
    "error": None,
}

# ---------- правила ----------

NOISE_SENDERS = (
    "noreply@", "no-reply@", "donotreply@", "mailer@", "digest@", "notifications@",
    "news@", "promo@", "marketing@", "info@send", "beeline.ru", "schoolofmotion.com",
    "audiohero.com", "bandcamp.com", "zenonline.ru", "radioairplay",
)

# Границы для кириллицы: \b в Python не работает с юникодом так, как надо.
def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


def _has(text: str, rx: re.Pattern) -> bool:
    return bool(rx.search(text or ""))


# Слово с кириллическими границами
def _cw(word: str) -> str:
    return r"(?<![а-яёa-z0-9])" + word + r"(?![а-яёa-z0-9])"


RX_REG = _rx(r"подтвердите|подтверждени[ея]\s+(?:адреса|e-?mail|почты|регистрац)|"
             r"активац|зарегистрир|регистрац[ияи]\s+(?:аккаунт|уч[её]тн|на сайте|серийн)|"
             r"добро пожаловать|welcome|confirm\b|verify\b|activate\b|sign.?up|"
             r"код\s+доступа|ваш\s+логин|восстановлени[ея]\s+пароля|сброс\s+пароля|"
             r"создайте\s+пароль|уч[её]тн[а-я]*\s+запис")
RX_REG_STRONG = _rx(r"регистрац|активац|подтверждени[ея]\s+адреса|verify\s+your|confirm\s+your|"
                    r"welcome\s+to|добро пожаловать|код\s+активации|серийного\s+номера")
RX_PASSWORD = _rx(_cw(r"парол[ьяеюи]") + r"|" + _cw(r"логин") + r"|password\b|passwd\b")
RX_FINANCE = _rx(r"сч[её]т(?:[аеу]|ом|-фактур)?\b|оплат[аеуыи]|плат[её]ж|квитанц|чек\b|"
                 r"стоимост|итого\b|инвойс|invoice\b|выписк|поступлени|списан|перевод\b|"
                 r"\b(?:руб(?:л(?:ей|я|ь))?\.?|₽)\b")
RX_CONTRACT = _rx(_cw(r"договор") + r"|" + _cw(r"акт[аеуов]*") + r"|" + _cw(r"смет[аыуе]") + r"|"
                  r"претензи|исковое|доверенност|согласовани[ея]|подписан")
RX_GOV = _rx(r"госуслуг|налоговая|\bфнс\b|\bгибдд\b|\bпфр\b|соцфонд|росреестр|"
             r"\bпристав|\bштраф\b|судебн|госпошлин|налогов(?:ое|ый)\s+уведомлен")
RX_TRAVEL = _rx(r"\bбилет[аыов]*\b|\bрейс\b|\bбронь\b|\bбронирован|\bотел[ьяе]\b|"
                r"гостиниц|страхов(?:ой|ка|ание|ого)\s+полис|\bполис\b|авиабилет|\bcheck[- ]in\b")
RX_DELIVERY = _rx(r"доставк|посылк|отслеживан|трек-?номер|\bсдэк\b|\bcdek\b|самовывоз|"
                  r"заказ\s*(?:№|#|N)\s*[\w-]+")
RX_SECURITY = _rx(r"подозрительн\w*\s+вход|новый\s+вход|взлом|заблокирован|"
                  r"безопасност[ьи]\s+аккаунт|двухфакторн|2fa\b|смен[аыеу]\s+парол")
RX_WORK = _rx(r"макет|разбивк|визитк|ролик|тираж|печат[ьи]|баннер|креатив|"
              r"согласован|размещени[ея]|монтаж|эфирн|смет[аыу]")
RX_URGENT = _rx(r"\bсрочно\b|внимани[ея]\b|просроч|долг\b|последн\w*\s+день|"
                r"требуетс[яи]\b|необходимо\s+(?:оплатить|подписать|предоставить)")
RX_DOC = _rx(r"паспорт|снилс|справк[аиуе]|\bсертификат\b|выписк[аи]\s+из")
RX_PERSONAL = _rx(_cw(r"привет") + r"|здравствуй|как\s+дела|поздравляю|день\s+рождени|"
                  r"семь[яиею]|мама\b|папа\b")
RX_LINK = re.compile(r"https?://[^\s\"'<>)]{8,}", re.I)
RX_CONFIRM_LINK = re.compile(
    r"https?://[^\s\"'<>)]*(?:confirm|activate|verify|token|registration|signup)[^\s\"'<>)]*",
    re.I,
)
RX_CARDISH = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
RX_ORDER = re.compile(r"(?:заказ|сч[её]т|договор|полис|акт)\s*[№#N]?\s*([A-ZА-Я0-9][A-ZА-Я0-9/-]{2,30})", re.I)
RX_DATE = re.compile(r"(?<!\d)(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})(?!\d)")
RX_AMOUNT = re.compile(r"(\d[\d\s]{1,12}(?:[.,]\d{2})?)\s*(руб(?:л(?:ей|я|ь))?\.?|₽|р\.)", re.I)
RX_PROMO = _rx(r"акци[яиюей]|скидк|промокод|распродаж|выигра|разыгрыва|\bприз\b|бонус|"
               r"подписк|дайджест|рассылк|вебинар|кэшбэк|cashback|\bсейл\b|black\s+friday|"
               r"last\s+chance|% ?off|новостн|курс(?:ы)?\s+по")
RX_RECEIPT = _rx(r"\bчек\b|кассовый|фискальн|ofd")
# служебные локальные части адресов: письма от сервисов, а не от человека
ROLE_LOCAL = re.compile(
    r"^(no-?reply|noreply|donotreply|support|info|digest|news|promo|marketing|mailer|"
    r"notifications?|notification|account|security|verify|hello|team|service|robot|"
    r"bounce|postmaster|admin|devnull|webmaster|echeck|sales|office)\d*$", re.I)
GOV_DOMAINS = ("gosuslugi.ru", "nalog.ru", "fns.ru", "rosreestr.ru", "mos.ru",
               "sfr.gov.ru", "pfr.gov.ru", "mvd.ru", "sudrf.ru")
BANK_DOMAINS = ("sberbank.ru", "tinkoff.ru", "vtb.ru", "psbank.ru", "alfabank.ru",
                "gazprombank.ru", "raiffeisen.ru", "ingos.ru", "vtbins.ru",
                "ofd.yandex.ru", "1-ofd.ru", "yamoney.ru", "roscollekt")
OWNER_DOMAINS = ("albion.su", "bk.ru", "albion-tour.ru")
WORK_DOMAINS = ("albion.su", "albion-tour.ru", "donpac.ru")
SPAM_DOMAINS = ("beeline.ru", "schoolofmotion.com", "audiohero.com", "bandcamp.com",
                "zenonline.ru", "radioairplay", "spasibosb.ru")


def _luhn_valid(number: str) -> bool:
    digits = [int(ch) for ch in number if ch.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _card_like(text: str) -> bool:
    """Похоже ли на номер карты: длина 13–19 цифр и проходит проверку Луна."""
    return any(_luhn_valid(m.group(0)) for m in RX_CARDISH.finditer(text[:20000]))


def _set(**kw) -> None:
    with _status_lock:
        _status.update(kw)
    with _status_lock:
        payload = dict(_status)
    events.publish({"type": "archive_analysis", "status": payload})


def get_status() -> dict:
    with _status_lock:
        out = dict(_status)
    try:
        init_db()
        with db.get_conn() as conn:
            row = conn.execute("SELECT COUNT(*) n FROM message_analysis").fetchone()
            out["analyzed"] = row["n"] if row else 0
            row2 = conn.execute("SELECT COUNT(*) n FROM messages").fetchone()
            out["messages_total"] = row2["n"] if row2 else 0
    except Exception as exc:
        out["error"] = str(exc)
    return out


def init_db() -> None:
    with db.get_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS message_analysis (
          message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
          category TEXT NOT NULL DEFAULT 'other',
          importance INTEGER NOT NULL DEFAULT 0,
          flags TEXT NOT NULL DEFAULT '{}',
          reason TEXT NOT NULL DEFAULT '',
          entities TEXT NOT NULL DEFAULT '{}',
          analyzed_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_ma_category ON message_analysis(category);
        CREATE INDEX IF NOT EXISTS idx_ma_importance ON message_analysis(importance);

        CREATE TABLE IF NOT EXISTS archive_accounts (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          service TEXT NOT NULL DEFAULT '',
          domain TEXT NOT NULL DEFAULT '',
          email_used TEXT NOT NULL DEFAULT '',
          subject TEXT NOT NULL DEFAULT '',
          event_date TEXT NOT NULL DEFAULT '',
          kind TEXT NOT NULL DEFAULT '',
          confirm_link TEXT NOT NULL DEFAULT '',
          message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
          evidence TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_aa_domain ON archive_accounts(domain);
        CREATE INDEX IF NOT EXISTS idx_aa_msg ON archive_accounts(message_id);

        CREATE TABLE IF NOT EXISTS archive_contracts (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          kind TEXT NOT NULL DEFAULT '',
          counterparty TEXT NOT NULL DEFAULT '',
          domain TEXT NOT NULL DEFAULT '',
          subject TEXT NOT NULL DEFAULT '',
          event_date TEXT NOT NULL DEFAULT '',
          amount TEXT NOT NULL DEFAULT '',
          ref TEXT NOT NULL DEFAULT '',
          message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
          evidence TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_ac_domain ON archive_contracts(domain);
        CREATE INDEX IF NOT EXISTS idx_ac_msg ON archive_contracts(message_id);
        """)
        conn.commit()


def _text_for_match(subject: str, body: str, limit: int = 12000) -> str:
    # тема весомее, тело обрезаем чтобы regex не вяз на гигантах
    return (subject or "") + "\n" + (body or "")[:limit]


def _classify(row: dict) -> dict:
    subject = row["subject"] or ""
    body = row["body_text"] or ""
    text = _text_for_match(subject, body)
    from_email = (row["from_email"] or "").lower()
    folder = row["folder"] or ""
    fclass = row["folder_class"] or ""
    domain = from_email.split("@")[-1] if "@" in from_email else ""
    has_att = int(row["has_attachments"] or 0)
    unsub = int(row["list_unsubscribe"] or 0)
    is_sent = int(row["is_sent"] or 0)

    flags = {
        "registration": False,
        "password": False,
        "finance": False,
        "contract": False,
        "government": False,
        "travel": False,
        "delivery": False,
        "security": False,
        "work": False,
        "work_domain": False,
        "personal": False,
        "urgent": False,
        "document": False,
        "newsletter": bool(unsub) or any(s in from_email for s in NOISE_SENDERS),
        "has_attachments": bool(has_att),
        "sensitive": False,
    }
    reasons = []
    score = 0

    local = from_email.split("@")[0] if "@" in from_email else ""
    role_sender = bool(ROLE_LOCAL.match(local))
    owner_domain = any(domain == d or domain.endswith("." + d) for d in OWNER_DOMAINS)
    work_domain = any(domain == d or domain.endswith("." + d) for d in WORK_DOMAINS)
    gov_domain = any(domain == d or domain.endswith("." + d) for d in GOV_DOMAINS)
    bank_domain = any(domain == d or domain.endswith("." + d) for d in BANK_DOMAINS)
    promo = (bool(unsub) or _has(subject, RX_PROMO)
             or any(domain == d or d in domain for d in SPAM_DOMAINS))
    confirm_link = bool(RX_CONFIRM_LINK.search(text[:8000]))
    if work_domain:
        flags["work_domain"] = True

    reg_strong = _has(subject, RX_REG_STRONG) or confirm_link
    if (reg_strong and not owner_domain and not promo
            and (role_sender or _has(text[:4000], RX_REG))):
        flags["registration"] = True
        score += 5
        reasons.append("регистрация/подтверждение")
    if _has(text, RX_PASSWORD) and (not owner_domain or _has(subject, RX_PASSWORD) or confirm_link):
        flags["password"] = True
        flags["sensitive"] = True
        score += 3
        reasons.append("пароль/логин")
    if _has(text, RX_SECURITY) and not promo and (not owner_domain or _has(subject, RX_SECURITY)):
        flags["security"] = True
        flags["sensitive"] = True
        score += 6
        reasons.append("безопасность")
    if bank_domain or _has(text, RX_FINANCE) or _has(subject, RX_FINANCE):
        flags["finance"] = True
        score += 2
        reasons.append("оплата/счёт")
    if _has(text, RX_CONTRACT) or _has(subject, RX_CONTRACT):
        flags["contract"] = True
        score += 3
        reasons.append("договор/акт/смета")
    if gov_domain or (_has(subject, RX_GOV) and not promo):
        flags["government"] = True
        score += 5
        reasons.append("госуслуги/налоги/суды")
    if _has(text, RX_TRAVEL) or _has(subject, RX_TRAVEL):
        flags["travel"] = True
        score += 2
        reasons.append("поездка/полис/билет")
    if _has(text, RX_DELIVERY) or _has(subject, RX_DELIVERY):
        flags["delivery"] = True
        score += 1
        reasons.append("доставка/заказ")
    if _has(text, RX_DOC) or _has(subject, RX_DOC):
        flags["document"] = True
        if has_att:
            flags["sensitive"] = True
        score += 2
        reasons.append("документы/справка")
    if _has(text, RX_WORK) or _has(subject, RX_WORK):
        flags["work"] = True
        score += 1
        reasons.append("рабочая переписка")
    if _has(text, RX_PERSONAL):
        flags["personal"] = True
        score += 1
        reasons.append("личное")
    if _has(text, RX_URGENT) or _has(subject, RX_URGENT):
        flags["urgent"] = True
        score += 2
        reasons.append("срочно/действие")

    # сигналы по папке/отправителю
    if fclass == "spam":
        score -= 4
        reasons.append("папка: спам")
    elif fclass == "trash":
        score -= 2
        reasons.append("папка: корзина")
    elif fclass == "drafts":
        score -= 1
    if folder in ("INBOX/Марченко", "INBOX/Золотарев", "INBOX/разное"):
        score += 2
        reasons.append(f"папка: {folder}")
    if folder == "Trip":
        score += 2
        reasons.append("папка: поездки")
    if domain in ("gosuslugi.ru", "nalog.ru", "fns.ru"):
        score += 4
    if domain in ("ingos.ru", "vtb.ru", "sberbank.ru", "tinkoff.ru", "alfabank.ru"):
        score += 2
    if is_sent and flags["contract"]:
        score += 1
    if has_att and (flags["contract"] or flags["finance"] or flags["document"] or flags["government"]):
        score += 1
        reasons.append("есть вложения")

    # платёжные данные: только если номер проходит проверку Луна и есть финансовый контекст
    if flags["finance"] and _card_like(text):
        flags["sensitive"] = True
        reasons.append("возможны платёжные данные")

    # --- категория: приоритет осмысленных сигналов над упоминаниями в шапках/футерах ---
    # Рабочие домены (albion.su / albion-tour.ru / donpac.ru) — всегда "work",
    # чтобы не попадали в поездки/финансы/рассылки и др. папки.
    is_reply_like = bool(re.match(r"\s*(re|fw|fwd|ответ|пересл)\b", subject or "", re.I)) or bool((row.get("in_reply_to") or "").strip())
    work_reply = owner_domain and (is_sent or is_reply_like) and (flags["work"] or work_domain or "альбион" in (subject or "").lower())
    if work_domain:
        category = "work"
        reasons.append("рабочий домен")
    elif work_reply:
        category = "work"
        reasons.append("ответ/рабочая переписка")
    elif flags["security"] and not promo:
        category = "security"
    elif flags["registration"]:
        category = "registration"
    elif flags["government"]:
        category = "government"
    elif flags["contract"]:
        category = "contract"
    elif flags["finance"]:
        category = "finance"
    elif promo and not owner_domain:
        category = "newsletter"
    elif flags["travel"] and not (flags["work"] and owner_domain):
        category = "travel"
    elif flags["delivery"]:
        category = "delivery"
    elif flags["personal"] and not owner_domain and not role_sender:
        category = "personal"
    elif flags["work"] or owner_domain:
        category = "work"
    elif flags["personal"]:
        category = "personal"
    else:
        category = "other"

    # --- важность: потолки по категории, чтобы сумма флагов не насыщала 10 ---
    caps = {
        "newsletter": 2, "other": 3, "work": 5, "delivery": 4, "travel": 5,
        "finance": 4, "personal": 6, "contract": 7, "registration": 8,
        "government": 9 if gov_domain else 7, "security": 10,
    }
    importance = max(0, min(caps.get(category, 6), score))
    if category == "security" and (flags["password"] or _has(subject, RX_SECURITY)):
        importance = max(importance, 7)
    if category == "registration":
        importance = max(importance, 5)
    if flags["urgent"] and category not in ("newsletter", "other"):
        importance = min(10, importance + 1)
    if fclass == "spam":
        importance = min(importance, 2)

    # сущности (коротко)
    amounts = list(dict.fromkeys(m.group(0).strip() for m in RX_AMOUNT.finditer(text[:8000])))[:5]
    orders = list(dict.fromkeys(m.group(0).strip() for m in RX_ORDER.finditer(subject + "\n" + text[:4000])))[:5]
    dates = list(dict.fromkeys(m.group(1) for m in RX_DATE.finditer(subject + "\n" + text[:3000])))[:8]
    confirm_links = list(dict.fromkeys(m.group(0) for m in RX_CONFIRM_LINK.finditer(text[:8000])))[:3]
    entities = {
        "domain": domain,
        "amounts": amounts,
        "refs": orders,
        "dates": dates,
        "confirm_links": confirm_links,
    }

    return {
        "category": category,
        "importance": importance,
        "flags": flags,
        "reason": "; ".join(dict.fromkeys(reasons))[:500],
        "entities": entities,
    }


def _run() -> None:
    try:
        init_db()
        with db.get_conn() as conn:
            total = conn.execute(
                "SELECT COUNT(*) n FROM messages m "
                "LEFT JOIN message_analysis a ON a.message_id=m.id WHERE a.message_id IS NULL"
            ).fetchone()["n"]
        _set(running=True, phase="analyze", total=total, processed=0,
             message="Анализ писем...", started_at=datetime.now().isoformat(timespec="seconds"),
             finished_at=None, error=None)
        processed = 0
        last_id = 0
        batch = 500
        while True:
            with db.get_conn() as conn:
                rows = conn.execute(
                    """
                    SELECT m.id, m.folder, m.subject, m.body_text, m.from_email, m.from_name,
                           m.has_attachments, m.list_unsubscribe, m.is_sent, m.date_iso, m.in_reply_to,
                           f.folder_class
                    FROM messages m
                    LEFT JOIN folders f ON f.name = m.folder
                    LEFT JOIN message_analysis a ON a.message_id = m.id
                    WHERE a.message_id IS NULL AND m.id > ?
                    ORDER BY m.id
                    LIMIT ?
                    """, (last_id, batch)
                ).fetchall()
            if not rows:
                break
            rows = [dict(r) for r in rows]
            out = []
            for row in rows:
                res = _classify(row)
                out.append((
                    row["id"], res["category"], res["importance"],
                    json.dumps(res["flags"], ensure_ascii=False),
                    res["reason"],
                    json.dumps(res["entities"], ensure_ascii=False),
                ))
                last_id = row["id"]
            with db.get_conn() as conn:
                conn.executemany(
                    """INSERT OR REPLACE INTO message_analysis
                       (message_id, category, importance, flags, reason, entities, analyzed_at)
                       VALUES (?, ?, ?, ?, ?, ?, datetime('now'))""",
                    out,
                )
                conn.commit()
            processed += len(out)
            _set(processed=processed, message=f"Проанализировано {processed}/{total}")
        _set(running=False, phase="done", processed=processed,
             message=f"Готово: проанализировано {processed} писем",
             finished_at=datetime.now().isoformat(timespec="seconds"))
    except Exception as exc:
        _set(running=False, phase="error", error=str(exc),
             message=f"Ошибка анализа: {exc}",
             finished_at=datetime.now().isoformat(timespec="seconds"))


def start(force: bool = False) -> dict:
    global _thread
    init_db()
    with _lock:
        if _thread and _thread.is_alive():
            return {"ok": False, "message": "Анализ уже идёт"}
        if force:
            with db.get_conn() as conn:
                conn.execute("DELETE FROM message_analysis")
                conn.commit()
        _thread = threading.Thread(target=_run, name="archive-analyze", daemon=True)
        _thread.start()
    return {"ok": True, "message": "Анализ запущен"}


def report() -> dict:
    init_db()
    with db.get_conn() as conn:
        cats = [dict(r) for r in conn.execute(
            "SELECT category, COUNT(*) n, ROUND(AVG(importance),2) avg_imp "
            "FROM message_analysis GROUP BY category ORDER BY n DESC").fetchall()]
        important = [dict(r) for r in conn.execute(
            """SELECT m.id,m.folder,m.date_iso,m.from_email,m.from_name,m.subject,
                      a.category,a.importance,a.reason,a.flags
               FROM message_analysis a JOIN messages m ON m.id=a.message_id
               WHERE a.importance>=7 ORDER BY a.importance DESC, m.date_iso DESC LIMIT 50""").fetchall()]
        regs = [dict(r) for r in conn.execute(
            """SELECT m.id,m.folder,m.date_iso,m.from_email,m.subject,a.reason,a.entities,a.importance
               FROM message_analysis a JOIN messages m ON m.id=a.message_id
               WHERE json_extract(a.flags,'$.registration')=1
               ORDER BY m.date_iso DESC LIMIT 100""").fetchall()]
        sensitive = [dict(r) for r in conn.execute(
            """SELECT m.id,m.folder,m.date_iso,m.from_email,m.subject,a.category,a.reason,a.importance
               FROM message_analysis a JOIN messages m ON m.id=a.message_id
               WHERE json_extract(a.flags,'$.sensitive')=1
               ORDER BY a.importance DESC, m.date_iso DESC LIMIT 100""").fetchall()]
        top_people = [dict(r) for r in conn.execute(
            """SELECT lower(m.from_email) email, MAX(m.from_name) name,
                      COUNT(*) n, MAX(m.date_iso) last_date,
                      SUM(CASE WHEN a.importance>=6 THEN 1 ELSE 0 END) important_n
               FROM messages m LEFT JOIN message_analysis a ON a.message_id=m.id
               WHERE m.from_email!='' AND m.from_email NOT LIKE '%fatianov@bk.ru'
               GROUP BY lower(m.from_email) ORDER BY important_n DESC, n DESC LIMIT 30""").fetchall()]
        years = [dict(r) for r in conn.execute(
            """SELECT substr(m.date_iso,1,4) y, COUNT(*) n,
                      SUM(CASE WHEN a.importance>=7 THEN 1 ELSE 0 END) important_n
               FROM messages m LEFT JOIN message_analysis a ON a.message_id=m.id
               WHERE m.date_iso>='2000' GROUP BY y ORDER BY y""").fetchall()]
        total = conn.execute("SELECT COUNT(*) n FROM message_analysis").fetchone()["n"]
    # decode json fields
    for r in important:
        r["flags"] = _j(r.get("flags"))
    for r in regs:
        r["entities"] = _j(r.get("entities"))
    return {
        "total_analyzed": total,
        "categories": cats,
        "important": important,
        "registrations": regs,
        "sensitive": sensitive,
        "top_people": top_people,
        "years": years,
    }


def items(category: str = "", min_importance: int = 0, q: str = "", work_domain: str = "", limit: int = 100) -> list[dict]:
    init_db()
    where = ["1=1"]
    params = []
    if category:
        where.append("a.category=?")
        params.append(category)
    if min_importance:
        where.append("a.importance>=?")
        params.append(int(min_importance))
    if work_domain:
        # фильтр рабочих доменов (albion.su / albion-tour.ru / donpac.ru)
        where.append("(lower(m.from_email) LIKE '%@albion.su' OR lower(m.from_email) LIKE '%@albion-tour.ru' OR lower(m.from_email) LIKE '%@donpac.ru')")
    if q:
        like = f"%{q}%"
        where.append("(m.subject LIKE ? OR m.from_email LIKE ? OR m.body_text LIKE ? OR a.reason LIKE ?)")
        params.extend([like, like, like, like])
    sql = f"""
      SELECT m.id,m.folder,m.date_iso,m.from_email,m.from_name,m.subject,m.snippet,
             a.category,a.importance,a.reason,a.flags
      FROM message_analysis a JOIN messages m ON m.id=a.message_id
      WHERE {' AND '.join(where)}
      ORDER BY a.importance DESC, m.date_iso DESC
      LIMIT ?
    """
    params.append(max(1, min(int(limit or 100), 500)))
    with db.get_conn() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    for r in rows:
        r["flags"] = _j(r.get("flags"))
    return rows


def _j(value):
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value) if value else {}
    except Exception:
        return {}

SERVICE_BY_DOMAIN = {
    "gosuslugi.ru": "Госуслуги", "mail.ru": "Mail.ru", "bk.ru": "Mail.ru (bk.ru)",
    "inbox.ru": "Mail.ru (inbox.ru)", "list.ru": "Mail.ru (list.ru)",
    "yandex.ru": "Яндекс", "ya.ru": "Яндекс", "google.com": "Google", "gmail.com": "Google",
    "apple.com": "Apple", "icloud.com": "Apple iCloud", "avito.ru": "Авито", "ozon.ru": "Ozon",
    "wildberries.ru": "Wildberries", "sberbank.ru": "Сбербанк", "tinkoff.ru": "Т-Банк",
    "vtb.ru": "ВТБ", "ingos.ru": "Ингосстрах", "github.com": "GitHub", "vk.com": "ВКонтакте",
    "ok.ru": "Одноклассники", "telegram.org": "Telegram", "booking.com": "Booking.com",
    "drweb.com": "Dr.Web", "mos.ru": "mos.ru", "nalog.ru": "ФНС",
}


def _service_name(domain: str, from_email: str, subject: str) -> str:
    d = (domain or "").lower()
    for k, v in SERVICE_BY_DOMAIN.items():
        if d == k or d.endswith("." + k):
            return v
    return d or (from_email.split("@")[-1] if "@" in (from_email or "") else "unknown")


def _account_kind(subject: str, text: str) -> str:
    s = ((subject or "") + " " + (text or "")[:800]).lower()
    if "восстанов" in s or "сброс" in s or "reset password" in s:
        return "восстановление доступа"
    if "подтвержд" in s or "confirm" in s or "verify" in s or "активац" in s:
        return "подтверждение/активация"
    if "регистрац" in s or "welcome" in s or "добро пожаловать" in s or "создан" in s:
        return "регистрация"
    if "парол" in s or "password" in s or "логин" in s:
        return "доступ/пароль"
    return "аккаунт"


def extract_accounts(limit: int = 200000) -> dict:
    # Строит реестр аккаунтов/регистраций из уже размеченных писем.
    init_db()
    with db.get_conn() as conn:
        conn.execute("DELETE FROM archive_accounts")
        rows = conn.execute('''
            SELECT m.id, m.date_iso, m.from_email, m.from_name, m.subject, m.body_text,
                   m.to_addrs, a.category, a.flags, a.entities, a.reason
            FROM message_analysis a
            JOIN messages m ON m.id = a.message_id
            WHERE a.category IN ('registration','security')
               OR json_extract(a.flags,'$.registration')=1
               OR json_extract(a.flags,'$.password')=1
            ORDER BY m.date_iso DESC
            LIMIT ?
        ''', (limit,)).fetchall()
        inserted = 0
        promo_rx = re.compile(r"скидк|акци[яи]|распродаж|промокод|кэшбэк|cashback|розыгрыш|выигра|подборк|итоги года|новост|дайджест|вебинар|курс(?:ы)?\s+по|план обучения", re.I)
        for row in rows:
            r = dict(row)
            flags = _j(r.get("flags"))
            entities = _j(r.get("entities"))
            domain = (entities.get("domain") or (r.get("from_email") or "").split("@")[-1] or "").lower()
            subject = r.get("subject") or ""
            body = r.get("body_text") or ""
            links = entities.get("confirm_links") or []
            link = links[0] if links else ""
            kind = _account_kind(subject, body)
            cat = r.get("category") or ""
            is_work = any(domain == d or domain.endswith('.'+d) for d in WORK_DOMAINS)
            if is_work:
                continue
            is_reg = bool(flags.get("registration")) or bool(link)
            is_pwd = bool(flags.get("password"))
            is_sec = cat == "security"
            # отсекаем промо/новости, которые случайно попали по слабым флагам
            if (not is_reg and not is_pwd and not is_sec):
                continue
            if promo_rx.search(subject) and not (is_pwd or link or "подтвержд" in subject.lower() or "verify" in subject.lower() or "confirm" in subject.lower()):
                continue
            email_used = ""
            to_addrs = (r.get("to_addrs") or "").lower()
            for cand in re.findall(r'[\w.+-]+@[\w.-]+\.\w+', to_addrs):
                if cand.endswith(("bk.ru","mail.ru","inbox.ru","list.ru","gmail.com","yandex.ru","ya.ru")):
                    email_used = cand
                    break
            if not email_used:
                m = re.search(r'[\w.+-]+@[\w.-]+\.\w+', to_addrs)
                if m: email_used = m.group(0)
            service = _service_name(domain, r.get("from_email") or "", subject)
            evidence = (r.get("reason") or "")[:300]
            conn.execute(
                '''INSERT INTO archive_accounts
                   (service, domain, email_used, subject, event_date, kind, confirm_link, message_id, evidence)
                   VALUES (?,?,?,?,?,?,?,?,?)''',
                (service, domain, email_used, subject[:300], (r.get("date_iso") or "")[:19], kind, link[:500], r["id"], evidence)
            )
            inserted += 1
        conn.commit()
    return {"ok": True, "accounts": inserted}


def accounts(limit: int = 500, q: str = "") -> list[dict]:
    init_db()
    where = ["1=1"]
    params = []
    if q:
        like = f"%{q}%"
        where.append("(service LIKE ? OR domain LIKE ? OR email_used LIKE ? OR subject LIKE ? OR kind LIKE ?)")
        params.extend([like, like, like, like, like])
    params.append(max(1, min(int(limit or 500), 2000)))
    with db.get_conn() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS archive_accounts (id INTEGER PRIMARY KEY AUTOINCREMENT, service TEXT NOT NULL DEFAULT '', domain TEXT NOT NULL DEFAULT '', email_used TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', event_date TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '', confirm_link TEXT NOT NULL DEFAULT '', message_id INTEGER, evidence TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT (datetime('now')))")
        rows = conn.execute(
            f'''SELECT id, service, domain, email_used, subject, event_date, kind, confirm_link, message_id, evidence
                FROM archive_accounts WHERE {' AND '.join(where)}
                ORDER BY event_date DESC, id DESC LIMIT ?''',
            params
        ).fetchall()
    return [dict(r) for r in rows]


def accounts_summary() -> dict:
    init_db()
    with db.get_conn() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS archive_accounts (id INTEGER PRIMARY KEY AUTOINCREMENT, service TEXT NOT NULL DEFAULT '', domain TEXT NOT NULL DEFAULT '', email_used TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', event_date TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '', confirm_link TEXT NOT NULL DEFAULT '', message_id INTEGER, evidence TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT (datetime('now')))")
        total = conn.execute("SELECT COUNT(*) n FROM archive_accounts").fetchone()["n"]
        by_domain = [dict(r) for r in conn.execute(
            "SELECT service, domain, COUNT(*) n, MAX(event_date) last_date FROM archive_accounts GROUP BY domain ORDER BY n DESC, last_date DESC LIMIT 100").fetchall()]
        by_kind = [dict(r) for r in conn.execute(
            "SELECT kind, COUNT(*) n FROM archive_accounts GROUP BY kind ORDER BY n DESC").fetchall()]
    return {"total": total, "by_domain": by_domain, "by_kind": by_kind}

def extract_contracts(limit: int = 200000) -> dict:
    init_db()
    with db.get_conn() as conn:
        conn.execute("DELETE FROM archive_contracts")
        rows = conn.execute("""
            SELECT m.id, m.date_iso, m.from_email, m.from_name, m.subject, m.body_text,
                   a.category, a.flags, a.entities, a.reason
            FROM message_analysis a
            JOIN messages m ON m.id = a.message_id
            WHERE a.category IN ('contract','finance','travel')
               OR json_extract(a.flags,'$.contract')=1
               OR json_extract(a.flags,'$.finance')=1
            ORDER BY a.importance DESC, m.date_iso DESC
            LIMIT ?
        """, (limit,)).fetchall()
        owner_domains = ("bk.ru","albion.su","albion-tour.ru")
        travel_domains = ("booking.com","airbnb.com","ostrovok.ru","aviasales.ru","aeroflot.ru","rzd.ru","tutu.ru","ingos.ru","vtbins.ru","sogaz.ru","alfastrah.ru")
        inserted = 0
        for row in rows:
            r = dict(row)
            flags = _j(r.get("flags"))
            entities = _j(r.get("entities"))
            domain = (entities.get("domain") or (r.get("from_email") or "").split("@")[-1] or "").lower()
            subject = r.get("subject") or ""
            amounts = entities.get("amounts") or []
            refs = entities.get("refs") or []
            amount = amounts[0] if amounts else ""
            ref = refs[0] if refs else ""
            cat = r.get("category") or ""
            is_owner = any(domain == d or domain.endswith('.'+d) for d in owner_domains)
            is_work = any(domain == d or domain.endswith('.'+d) for d in WORK_DOMAINS)
            is_travel_domain = any(domain == d or domain.endswith('.'+d) for d in travel_domains)
            # Рабочие письма (albion.su и др.) не должны попадать в поездки/договоры/оплаты.
            if is_work:
                continue
            strong_contract = bool(flags.get("contract")) and (bool(ref) or bool(amount) or bool(re.search(r'договор|акт|счет|счёт|смет|накладн|оферт', subject, re.I)))
            strong_finance = bool(flags.get("finance")) and (bool(amount) or bool(ref) or bool(re.search(r'счет|счёт|оплат|платеж|платёж|чек|квитанц|invoice', subject, re.I)))
            strong_travel = bool(flags.get("travel")) and (is_travel_domain or bool(re.search(r'билет|брон|полис|страхов|отел|hotel|booking|check-?in', subject, re.I)))
            if not (strong_contract or strong_finance or strong_travel):
                continue
            # внутренние переписки без явных реквизитов не тащим
            if is_owner and not (amount or ref):
                continue
            if cat == "travel" or flags.get("travel"):
                kind = "поездка/полис"
            elif cat == "contract" or flags.get("contract") or strong_contract:
                kind = "договор/акт/смета"
            else:
                kind = "оплата/счёт"
            counterparty = (r.get("from_name") or "").strip() or domain
            evidence = (r.get("reason") or "")[:300]
            conn.execute(
                """INSERT INTO archive_contracts
                   (kind, counterparty, domain, subject, event_date, amount, ref, message_id, evidence)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (kind, counterparty[:120], domain, subject[:300], (r.get("date_iso") or "")[:19], str(amount)[:80], str(ref)[:120], r["id"], evidence)
            )
            inserted += 1
        conn.commit()
    return {"ok": True, "contracts": inserted}


def contracts(limit: int = 500, q: str = "", kind: str = "") -> list[dict]:
    init_db()
    where = ["1=1"]
    params = []
    if kind:
        where.append("kind=?"); params.append(kind)
    if q:
        like = f"%{q}%"
        where.append("(subject LIKE ? OR counterparty LIKE ? OR domain LIKE ? OR amount LIKE ? OR ref LIKE ? OR evidence LIKE ?)")
        params.extend([like, like, like, like, like, like])
    params.append(max(1, min(int(limit or 500), 2000)))
    with db.get_conn() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS archive_contracts (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL DEFAULT '', counterparty TEXT NOT NULL DEFAULT '', domain TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', event_date TEXT NOT NULL DEFAULT '', amount TEXT NOT NULL DEFAULT '', ref TEXT NOT NULL DEFAULT '', message_id INTEGER, evidence TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT (datetime('now')))")
        rows = conn.execute(
            f"""SELECT id, kind, counterparty, domain, subject, event_date, amount, ref, message_id, evidence
                FROM archive_contracts WHERE {' AND '.join(where)}
                ORDER BY event_date DESC, id DESC LIMIT ?""",
            params
        ).fetchall()
    return [dict(r) for r in rows]


def contracts_summary() -> dict:
    init_db()
    with db.get_conn() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS archive_contracts (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL DEFAULT '', counterparty TEXT NOT NULL DEFAULT '', domain TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', event_date TEXT NOT NULL DEFAULT '', amount TEXT NOT NULL DEFAULT '', ref TEXT NOT NULL DEFAULT '', message_id INTEGER, evidence TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT (datetime('now')))")
        total = conn.execute("SELECT COUNT(*) n FROM archive_contracts").fetchone()["n"]
        by_kind = [dict(r) for r in conn.execute("SELECT kind, COUNT(*) n FROM archive_contracts GROUP BY kind ORDER BY n DESC").fetchall()]
        top = [dict(r) for r in conn.execute("SELECT counterparty, domain, COUNT(*) n, MAX(event_date) last_date FROM archive_contracts GROUP BY domain ORDER BY n DESC LIMIT 50").fetchall()]
    return {"total": total, "by_kind": by_kind, "top_domains": top}

def build_work_profile() -> dict:
    """Строит профиль рабочих писем по доменам albion.su / albion-tour.ru / donpac.ru."""
    init_db()
    with db.get_conn() as conn:
        rows = conn.execute("""
            SELECT m.from_email, m.from_name, m.subject, m.body_text, m.has_attachments,
                   m.folder, a.category, a.flags, a.importance, a.entities
            FROM messages m
            LEFT JOIN message_analysis a ON a.message_id = m.id
            WHERE lower(m.from_email) LIKE '%@albion.su'
               OR lower(m.from_email) LIKE '%@albion-tour.ru'
               OR lower(m.from_email) LIKE '%@donpac.ru'
        """).fetchall()
        total = len(rows)
        by_sender = {}
        by_category = {}
        words = {}
        att = 0
        examples = []
        for row in rows:
            r = dict(row)
            email = (r.get("from_email") or "").lower()
            by_sender[email] = by_sender.get(email, 0) + 1
            cat = r.get("category") or "unknown"
            by_category[cat] = by_category.get(cat, 0) + 1
            if r.get("has_attachments"):
                att += 1
            subj = (r.get("subject") or "")
            for w in re.findall(r"[а-яёa-z]{4,}", subj.lower()):
                if w in ("письмо","это","если","или","при","для","как","что","все","вам","нас","про","его","еще","ещё","уже","под","над","без"):
                    continue
                words[w] = words.get(w, 0) + 1
            if len(examples) < 20:
                examples.append({"from": email, "subject": subj[:120], "category": cat})
        top_words = sorted(words.items(), key=lambda x: x[1], reverse=True)[:40]
        profile = {
            "domains": list(WORK_DOMAINS),
            "total_messages": total,
            "with_attachments": att,
            "attachment_rate": round(att / total, 4) if total else 0,
            "top_senders": sorted(by_sender.items(), key=lambda x: x[1], reverse=True)[:30],
            "categories": sorted(by_category.items(), key=lambda x: x[1], reverse=True),
            "top_subject_words": top_words,
            "examples": examples,
            "rules": [
                "from_email domain in albion.su / albion-tour.ru / donpac.ru => work_domain=true",
                "category defaults to work unless stronger signal (security/registration/finance) applies",
                "частые темы: макеты, разбивки, согласования, ролики, визитки, печать, размещение, монтаж",
            ],
        }
        conn.execute(
            "INSERT INTO sync_state(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("work_profile_json", json.dumps(profile, ensure_ascii=False)),
        )
        conn.commit()
    return profile


def get_work_profile() -> dict:
    init_db()
    raw = db.state_get("work_profile_json")
    if not raw:
        return build_work_profile()
    try:
        return json.loads(raw)
    except Exception:
        return build_work_profile()

