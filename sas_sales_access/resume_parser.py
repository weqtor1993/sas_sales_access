"""Розбір колонки «Резюме» персональної таблиці менеджера (TZ-06 §4.3, рішення 2026-12-18).

Чиста логіка без frappe і без gspread — тестується окремо (tests/test_resume_parser.py).

Комірка — записи, по одному на рядок, найновіші зверху. Типові випадки з таблиць менеджерів:
- «дд.мм.рррр текст», «дд.мм.рр текст», «дд.мм.ррртекст», «09.082023 нб»;
- «дд.мм текст» — рік не вказано (більшість записів): рік виводиться з послідовності;
- рядки без дати («нб», «все ок») — текст як є, без дати; позицію зберігаємо (sheet_order);
- опечатки в роках: «3024» → 2024; рік поза діапазоном не береться;
- «склеєні» хвости: «25.04.242шт», «07.03.203Лобзік» — дата без року, текст без зайвих цифр не губиться;
- не-дати: «4.27х35» (місяць 27), «4.85.50» — текст як є.
"""

import re
from dataclasses import dataclass
from datetime import date

MIN_YEAR = 2000
TRUNCATION_PREFIX = "…"

_HEAD = re.compile(r"^(\d{1,2})[./](\d{1,2})")
_SEP = re.compile(r"^[\s\-–—.:,/]+")
_SEP_BEFORE_YEAR = re.compile(r"^[./]")
_YEAR4 = re.compile(r"^(\d{4})")
_YEAR2 = re.compile(r"^(\d{2})(?!\d)")


@dataclass
class ResumeRecord:
    sheet_order: int  # позиція рядка в комірці, від 1 (1 = верх); 0 = ручний запис (не з комірки)
    entry_date: date | None
    text: str
    sort_date: date | None  # для сортування; для рядків без дати — дата сусіда
    year_source: str  # "explicit" | "inferred" | "none" (дата відсутня або не вдалось вивести)


def _valid(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _split_line(line, today):
    """Розбір одного рядка.

    Повертає dict:
      kind: "explicit" (дата з роком) | "yearless" (дата без року) | "none" (дати немає)
      date (explicit), dm=(d, m) (yearless), text, fixed (чи виправлено опечатку року)
    """
    s = line.strip()
    m = _HEAD.match(s)
    if not m:
        return {"kind": "none", "text": s, "fixed": False}
    d, mo = int(m.group(1)), int(m.group(2))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return {"kind": "none", "text": s, "fixed": False}  # 4.27х35 — не дата
    rest = s[m.end():]
    body = _SEP_BEFORE_YEAR.sub("", rest, count=1)  # «.24» → «24»; «. 10шт» не чіпаємо
    year, fixed = None, False
    m4 = _YEAR4.match(body)
    if m4:
        y = int(m4.group(1))
        if y > today.year and str(y)[0] == "3":
            y = int("2" + str(y)[1:])  # 3024 → 2024
            fixed = True
        if MIN_YEAR <= y <= today.year:
            year = y
            body = body[4:]
    else:
        m2 = _YEAR2.match(body)
        if m2 and MIN_YEAR <= 2000 + int(m2.group(1)) <= today.year:
            year = 2000 + int(m2.group(1))
            body = body[2:]
    text = _SEP.sub("", body).strip()
    if year is not None:
        dt = _valid(year, mo, d)
        if dt is None:
            return {"kind": "none", "text": s, "fixed": False}  # 31.02.2024 — текстом
        return {"kind": "explicit", "date": dt, "text": text, "fixed": fixed}
    return {"kind": "yearless", "dm": (d, mo), "text": text, "line": s, "fixed": False}


def _nearest_older(dm, prev):
    """Найближча дата (d, m) не новіша за prev."""
    d, mo = dm
    for y in (prev.year, prev.year - 1):
        c = _valid(y, mo, d)
        if c and c <= prev:
            return c
    return None


def _nearest_newer(dm, nxt, today):
    """Найближча дата (d, m) не старіша за nxt і не пізніша за сьогодні."""
    d, mo = dm
    for y in (nxt.year, nxt.year + 1):
        c = _valid(y, mo, d)
        if c and c >= nxt and c <= today:
            return c
    return None


def _infer_years(items, today):
    """Виводить рік для дат без року. items — у порядку зверху вниз (новіші зверху)."""
    anchor = next((i for i, it in enumerate(items) if it["kind"] == "explicit"), None)
    if anchor is None:
        prev, start = today, 0
    else:
        prev = items[anchor]["date"]
        start = anchor + 1
        nxt = prev
        # Рядки вище якоря — новіші: проходимо знизу вгору.
        for it in reversed(items[:anchor]):
            if it["kind"] == "explicit" and it["date"] >= nxt:
                nxt = it["date"]
            elif it["kind"] == "yearless":
                c = _nearest_newer(it["dm"], nxt, today)
                if c:
                    it.update(kind="inferred", date=c)
                    nxt = c
    # Рядки нижче якоря (і весь список, якщо якоря немає) — старіші: зверху вниз.
    for it in items[start:]:
        if it["kind"] == "explicit":
            if it["date"] <= prev:
                prev = it["date"]
        elif it["kind"] == "yearless":
            c = _nearest_older(it["dm"], prev)
            if c:
                it.update(kind="inferred", date=c)
                prev = c


def _direction(items):
    """True — комірка йде найстаріші зверху (переважна більшість датованих пар зростає)."""
    dates = [it["date"] for it in items if it["kind"] == "explicit"]
    asc = sum(1 for a, b in zip(dates, dates[1:]) if a < b)
    desc = sum(1 for a, b in zip(dates, dates[1:]) if a > b)
    # Одна пара дат — недостатньо, щоб вважати комірку зворотною (типово — найновіші зверху).
    return asc >= 2 and asc > 3 * desc


def parse_resume_cell(cell, today=None):
    """Комірка «Резюме» → (records, stats).

    records — list[ResumeRecord] у порядку комірки (sheet_order = індекс);
    stats — лічильники для звіту імпорту.
    """
    today = today or date.today()
    stats = {
        "lines": 0, "explicit": 0, "year_inferred": 0, "year_unresolved": 0,
        "no_date": 0, "year_fixed": 0, "empty_text": 0, "truncation_skipped": 0,
        "order_warnings": 0,
    }
    items = []
    for raw in str(cell or "").split("\n"):
        s = raw.strip()
        if not s:
            continue
        if s.startswith(TRUNCATION_PREFIX):
            stats["truncation_skipped"] += 1  # помітка обрізки експорту — не запис
            continue
        it = _split_line(s, today)
        stats["lines"] += 1
        if it["fixed"]:
            stats["year_fixed"] += 1
        items.append(it)

    oldest_first = _direction(items)
    seq = list(reversed(items)) if oldest_first else items  # інференс завжди зверху вниз від найновішого
    _infer_years(seq, today)

    # Остаточні дати: explicit / inferred; yearless без дати → текст цілком.
    for it in items:
        if it["kind"] == "yearless":
            stats["year_unresolved"] += 1
            it.update(kind="none", text=it["line"])
        elif it["kind"] == "inferred":
            stats["year_inferred"] += 1
        elif it["kind"] == "explicit":
            stats["explicit"] += 1
        else:
            stats["no_date"] += 1

    dated = [(i, it["date"]) for i, it in enumerate(items) if "date" in it and it["kind"] in ("explicit", "inferred")]
    # Порядок: скільки місць, де датована розмова стоїть «не на своєму» місці.
    for (_, a), (_, b) in zip(dated, dated[1:]):
        if (a < b) != oldest_first and a != b:
            stats["order_warnings"] += 1

    records = []
    for i, it in enumerate(items):
        has_date = it["kind"] in ("explicit", "inferred")
        entry_date = it["date"] if has_date else None
        text = it.get("text", "")
        if not text.strip():
            stats["empty_text"] += 1
            continue
        if has_date:
            sort_date = entry_date
        else:
            # Сусід вище (новіший), інакше нижче.
            above = next((dt for j, dt in reversed(dated) if j < i), None)
            below = next((dt for j, dt in dated if j > i), None)
            sort_date = above or below
        records.append(
            ResumeRecord(
                sheet_order=i + 1,  # 0 у БД — ручний запис (Frappe ставить 0 за замовчуванням для Int)
                entry_date=entry_date,
                text=text,
                sort_date=sort_date,
                year_source="explicit" if it["kind"] == "explicit" else ("inferred" if has_date else "none"),
            )
        )
    return records, stats


def format_resume_line(entry_date, text):
    """Запис → рядок комірки: «дд.мм.рррр - текст» або лише текст (без дати)."""
    text = " ".join(str(text or "").split())
    if entry_date:
        return f"{entry_date.strftime('%d.%m.%Y')} - {text}"
    return text
