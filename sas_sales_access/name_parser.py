"""Розбір імені контакту з CSV Brain на Прізвище / Ім'я / По батькові.

Правила (погоджено з власником бази):
- Компанія (ТОВ, ПП, ФОП, ДП, ...) не розкладається: ціле ім'я лишається в полі «Ім'я».
- Примітки в дужках, дати, суми, джерела (ОЛХ, OLX, Сайт, ФБ) і «боржник» видаляються.
- Частина до або після «_» / « - » (місто, локація) відкидається, якщо інша частина — людина або компанія.
  Повна назва залишається в картці клієнта, тож нічого не губиться.
- Людина з 2 слів: Прізвище Ім'я. З 3 слів: Прізвище Ім'я По батькові (по суфіксу -ович/-івна тощо).
- Усе, що не розпізнано впевнено (латиниця, ініціали, 4+ слова, одне слово з цифрами), лишається
  цілим у полі «Ім'я» і позначається як «перевірити». Список таких імен віддаємо власнику.
"""

import re

from .brain_import import clean_name, is_company

NOTE_PARENS = re.compile(r"\([^()]*\)")
SOURCE_TAGS = re.compile(
    r"(?<![\wА-Яа-яІіЇїЄєҐґ])(ОЛХ|OLX|Сайт|ФБ\s+ТР|ФБ|ТР|Пром|Лід|дубль)(?![\wА-Яа-яІіЇїЄєҐґ])",
    re.IGNORECASE,
)
DATE_RE = re.compile(r"\b\d{1,2}\.\d{1,2}(\.\d{2,4})?\b")
AMOUNT_RE = re.compile(r"[-–]?\s*\d+\s*(%|грн\.?|р\.?|рок\w*)", re.IGNORECASE)
NOTE_WORDS = re.compile(r"боржник\w*|колишн\w*|колег\w*", re.IGNORECASE)
PUNCT_TAIL = re.compile(r"^[\s\-–—.,;:*!?&`\"'«»]+|[\s\-–—.,;:*!?&`\"'«»]+$")
PATRONYMIC = re.compile(r"(ович|евич|йович|івич|ліч|іч|ич|овна|евна|ївна|івна|ична|ічна)$", re.IGNORECASE)
# Ознаки компанії (крім ТОВ/ПП/... з brain_import.is_company): організаційні форми і галузеві слова.
COMPANY_STEMS = re.compile(
    r"(ТзОВ|ЛТД|ЗАТ|ПМП|ПНВП|СА|КТ|ДЛГ|ДП|лісгосп|ліс|лісов|господар|підприєм|фабрик|колон|"
    r"агро|комунальн|експрес|компан|фірм|товарист|ТОО|ЧАО|ТОВ|ПАТ|ПРАТ)",
    re.IGNORECASE,
)
SOLO_PERSON_MARK = re.compile(r"\s+(ФОП|СПД)$", re.IGNORECASE)
INITIAL = re.compile(r"^[А-ЯІЇЄҐ]\.?$")
SURNAME_END = re.compile(r"(енко|ський|цький|ук|юк|ів|ова|ева|ко|ін|ян|иць|ець|ук)$", re.IGNORECASE)
CYR_WORD = re.compile(r"^[А-ЯІЇЄҐа-яіїєґ][А-ЯІЇЄҐа-яіїєґ'’-]+$")
HAS_DIGIT = re.compile(r"\d")
HAS_LAT = re.compile(r"[A-Za-z]")


def _normalize(raw):
    s = (raw or "").replace("\n", " ")
    s = s.replace("“", '"').replace("”", '"').replace("„", '"').replace("«", '"').replace("»", '"')
    s = s.replace("’", "'")
    s = clean_name(s)
    return s


def _drop_noise(s):
    s = NOTE_PARENS.sub(" ", s)
    s = SOURCE_TAGS.sub(" ", s)
    s = NOTE_WORDS.sub(" ", s)
    s = DATE_RE.sub(" ", s)
    s = AMOUNT_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return PUNCT_TAIL.sub("", s).strip()


def _pick_part(s):
    """Розділяє локацію і людину/компанію по «_» або « - ».

    Повертає (основна частина, решта — локація). Решта йде в колонку «Примітка», а не відкидається.
    """
    parts = [p.strip() for p in re.split(r"\s*_\s*|\s+[-–]\s+", s) if p.strip()]
    if len(parts) < 2:
        return s, ""
    companies = [p for p in parts if is_company(p)]
    if companies:
        chosen = companies[-1]
    else:
        persons = [p for p in parts if CYR_WORD.match(p.split()[0] if p.split() else "")]
        # Останній фрагмент зазвичай людина: «Локація _ Ім'я».
        chosen = persons[-1] if persons else parts[-1]
    rest = " ".join(p for p in parts if p != chosen)
    return chosen, rest


def _split_person(tokens):
    """Слова -> (last, first, middle) або None, якщо не впевнено.

    Ініціали (А, А.) йдуть у ім'я / по батькові як є.
    """
    if len(tokens) == 1 and not INITIAL.match(tokens[0]):
        return "", tokens[0], ""
    if len(tokens) == 2:
        a, b = tokens
        if INITIAL.match(b) and not INITIAL.match(a):
            return a, b, ""
        if SURNAME_END.search(b) and not SURNAME_END.search(a):
            a, b = b, a
        return a, b, ""
    if len(tokens) == 3 and PATRONYMIC.search(tokens[2]):
        return tokens[0], tokens[1], tokens[2]
    if len(tokens) == 3 and INITIAL.match(tokens[1]) and INITIAL.match(tokens[2]):
        return tokens[0], tokens[1], tokens[2]
    return None


def parse_name(raw):
    """Повертає dict: kind (company|person|check), last, first, middle, locality (для колонки «Примітка»)."""
    s = _drop_noise(_normalize(raw))
    s, rest = _pick_part(s)
    locality = _drop_noise(rest)
    s = re.sub(r"\s+", " ", _drop_noise(s)).strip()

    if not s:
        return {"kind": "check", "last": "", "first": raw or "", "middle": "", "locality": "", "source": raw}

    s, solo = SOLO_PERSON_MARK.sub("", s), bool(SOLO_PERSON_MARK.search(s))

    if not solo and (is_company(s) or COMPANY_STEMS.search(s)):
        return {"kind": "company", "last": "", "first": s, "middle": "", "locality": locality, "source": raw}

    if HAS_LAT.search(s) or HAS_DIGIT.search(s) or "." in s:
        return {"kind": "check", "last": "", "first": s, "middle": "", "locality": locality, "source": raw}

    tokens = s.split(" ")
    split = _split_person(tokens)
    if split is None or not all(CYR_WORD.match(t) or INITIAL.match(t) for t in tokens if t):
        return {"kind": "check", "last": "", "first": s, "middle": "", "locality": locality, "source": raw}
    last, first, middle = split
    return {
        "kind": "person",
        "last": last,
        "first": first.rstrip("."),
        "middle": middle.rstrip("."),
        "locality": locality,
        "source": raw,
    }


def analyze(path, out_path):
    """Службове: розбирає всі імена з CSV і пише список «перевірити» у out_path."""
    import csv
    from collections import Counter

    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    counts = Counter()
    with open(out_path, "w", encoding="utf-8") as out:
        for r in rows:
            res = parse_name(r.get("ПІБ") or "")
            counts[res["kind"]] += 1
            if res["kind"] == "check":
                out.write(f"{r.get('ID')}\t{r.get('ПІБ')}\t->\t{res['first']}\n")
    return dict(counts)


GROUP_TOV = "ТОВ"
GROUP_FOP = "ФОП"
GROUP_FO = "ФО"
CUSTOMER_GROUPS = [GROUP_TOV, GROUP_FOP, GROUP_FO]
FOP_MARK = re.compile(r"(?<![\wА-Яа-яІіЇїЄєҐґ])(ФОП|СПД|ФЛП|ФОП-)(?![\wА-Яа-яІіЇїЄєҐґ])", re.IGNORECASE)


def customer_group_for(raw):
    """Група клієнта: ТОВ — юридична особа, ФОП — підприємець, ФО — фізична особа."""
    s = _normalize(raw)
    if FOP_MARK.search(s):
        return GROUP_FOP
    if parse_name(raw)["kind"] == "company":
        return GROUP_TOV
    return GROUP_FO
