"""Приведення адрес доставки до довідників Нової пошти і Укрпошти (TZ-07, T5.3в; рішення власника 2026-12-24).

Чиста логіка без frappe і без gspread — тестується окремо (tests/test_address_match.py).
Читання/запис Google-таблиць — `address_normalize.py`. Опис і інструкція — docs/reference/address-normalize.md.

Що робить:
- населений пункт: чистить префікси («м.», «с.», «смт.»), відділяє вулицю («Тернопіль, Текстильна, 44»),
  зводить російські й помилкові написання («Кривой Рог», «Одесса», «Камянець-Подільський») до назви з довідника,
  перейменовані міста («Червоноград» → «Шептицький»);
- область: виправляє регістр, «обл.», описки, «Франківська» → «Івано-Франківська»; порожню — виводить із міста;
- відділення: розбирає номер, поштомат, «№1: вул. …», маркери (автобус, омікс, Інтайм, адресна, офіс, Укрпошта);
- перевіряє, що відділення з таким номером є в цьому місті (довідник НП) або індекс є в Укрпошті.

Правило безпеки: автоматично міняємо лише впевнені збіги; сумнівні лишаємо як є і ведемо в звіт.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field

try:
	from rapidfuzz import fuzz, process
except ImportError:  # pragma: no cover — rapidfuzz є в образі
	fuzz = process = None

AUTO_SCORE = 90  # нечіткий збіг, який застосовується автоматично
SUGGEST_SCORE = 78  # нижче — «не знайдено», між порогами — пропозиція у звіті

# --- довідкові таблиці -------------------------------------------------------------------------------------------

_SKEL = str.maketrans({
	"ё": "е", "э": "е", "ы": "и", "і": "и", "ї": "и", "є": "е", "ґ": "г", "й": "и", "ъ": "", "ь": "",
	"'": "", "ʼ": "", "’": "", "`": "", "*": "", "´": "", "-": " ", ".": " ", ",": " ", "_": " ",
})


def skel(text):
	"""Ключ порівняння: нижній регістр, російські/українські літери зведені, апострофи прибрано."""
	text = str(text or "").lower().translate(_SKEL)
	text = re.sub(r"[^а-яa-z0-9 ]", " ", text)
	return re.sub(r"\s+", " ", text).strip()


# Російські, спрощені й перейменовані назви → як у довіднику (ключ — skel). Лише те, що нечіткий збіг не бере.
CITY_ALIASES = {
	"киев": "Київ", "киив": "Київ", "киъв": "Київ", "одесса": "Одеса", "днепр": "Дніпро", "дипро": "Дніпро",
	"днипро": "Дніпро", "харьков": "Харків", "львов": "Львів", "львыв": "Львів", "запорожье": "Запоріжжя",
	"винница": "Вінниця", "николаев": "Миколаїв", "чернигов": "Чернігів", "ровно": "Рівне", "рывне": "Рівне",
	"луцк": "Луцьк", "тернополь": "Тернопіль", "хмельницкий": "Хмельницький", "хмельницьк": "Хмельницький",
	"черкассы": "Черкаси", "кривои рог": "Кривий Ріг", "кременчуг": "Кременчук", "белая церковь": "Біла Церква",
	"кировоград": "Кропивницький", "кропивницкий": "Кропивницький", "сумы": "Суми", "ивано франковск": "Івано-Франківськ",
	"мариуполь": "Маріуполь", "мелитополь": "Мелітополь", "бердянск": "Бердянськ", "николаев ": "Миколаїв",
	"каменец подольский": "Кам'янець-Подільський", "камянец подольский": "Кам'янець-Подільський",
	"северодонецк": "Сєвєродонецьк", "краматорск": "Краматорськ", "славянск": "Слов'янськ", "славянськ": "Слов'янськ",
	"запорижжя": "Запоріжжя", "новая каховка": "Нова Каховка", "белгород днестровский": "Білгород-Дністровський",
	"черновцы": "Чернівці", "ужгород": "Ужгород", "житомир": "Житомир", "полтава": "Полтава",
	# перейменування 2016–2024
	"червоноград": "Шептицький", "новоград волинськии": "Звягель", "новоград волонськии": "Звягель",
	"новоград волинськ": "Звягель", "новоград волонськ": "Звягель", "дніпродзержинськ": "Кам'янське",
	"днипродзержинск": "Кам'янське", "днепродзержинск": "Кам'янське", "артемовськ": "Бахмут", "артемовск": "Бахмут",
	"ичичевск": "Чорноморськ", "илличевск": "Чорноморськ", "красноармииськ": "Покровськ", "красноармеиск": "Покровськ",
	"кузнецовськ": "Вараш", "кузнецовск": "Вараш", "ватутине": "Ватутіне", "жовтневе": "Жовтневе",
	"андрушівка": "Андрушівка", "комсомольськ": "Горішні Плавні", "комсомольск": "Горішні Плавні",
	"новомосковськ": "Новомосковськ", "новомосковск": "Новомосковськ",
	"переяслав хмельницький": "Переяслав", "франківськ": "Івано-Франківськ", "володимир волинський": "Володимир", "володимир волинськии": "Володимир", "каменець подільськ": "Кам'янець-Подільський", "переяслав хмельницкий": "Переяслав", "переяславхмельницький": "Переяслав",
}

CITY_ALIASES = {skel(k): v for k, v in CITY_ALIASES.items()}

# Маркери способу доставки в колонці «відділення» (регістр не важливий). Порядок важливий (від конкретного до загального).
CARRIER_MARKERS = [
	(r"\bукр\.?\s*пошт|\bукрпошт|\bуп\b", "Укрпошта"),
	(r"інтайм|интайм|intime|in-time", "Інтайм"),
	(r"делівер|деливер|delivery", "Делівері"),
	(r"\bсат\b|\bsat\b", "САТ"),
	(r"автобус|маршрутк|маршрутка", "Автобус"),
	(r"омікс|омикс", "Омікс"),
	(r"офіс|офис|самовивіз|самовывоз|забирає", "Самовивіз"),
	(r"адресн|кур.?єр|курьер", "Нова пошта"),  # адресна доставка — тип точки, перевізник за замовчуванням НП
]
POINT_ADDRESS = "Адресна"
POINT_BRANCH = "Відділення"
POINT_POSTOMAT = "Поштомат"
POINT_CARGO = "Вантажне"

STREET_RE = re.compile(r"\b(вул|ул|вулиця|улица|просп|пр-т|проспект|бульв|бул|пров|провулок|майдан|пл|площа|шосе)\b\.?", re.I)
CITY_PREFIX_RE = re.compile(r"^\s*(?:м|с|смт|стм|пгт|г|гор|сел|місто|село|селище|с-ще)(?:\.\s*|\s+)(?=\S)", re.I)
OBLAST_NOISE_RE = re.compile(r"\b(област[ьи]|обл\.?|район|р-н|р-он|область)\b\.?", re.I)

# Допоміжні форми областей, яких не бере нечіткий збіг
OBLAST_ALIASES = {
	"закарпаття": "Закарпатська", "франківська": "Івано-Франківська", "иванофранковская": "Івано-Франківська",
	"иванофранківська": "Івано-Франківська", "рівенська": "Рівненська", "ривенська": "Рівненська",
	"днепропетровская": "Дніпропетровська", "одесская": "Одеська",
	"запорожская": "Запорізька", "харьковская": "Харківська", "донецкая": "Донецька", "киевская": "Київська",
	"львовская": "Львівська", "винницкая": "Вінницька", "волынская": "Волинська", "тернопольская": "Тернопільська",
	"хмельницкая": "Хмельницька", "черкасская": "Черкаська", "черниговская": "Чернігівська",
	"николаевская": "Миколаївська", "херсонская": "Херсонська", "луганская": "Луганська", "полтавская": "Полтавська",
	"сумская": "Сумська", "житомирская": "Житомирська", "ровенская": "Рівненська", "кировоградская": "Кіровоградська",
	"закарпатская": "Закарпатська", "черновицкая": "Чернівецька", "ивано франковская": "Івано-Франківська",
	"крым": "Крим", "ак крим": "Крим",
}
OBLAST_ALIASES = {skel(k): v for k, v in OBLAST_ALIASES.items()}


@dataclass
class Place:
	city: str = ""
	oblast: str = ""
	district: str = ""
	source: str = ""  # «НП» | «УП» | ""
	status: str = "перевірити"  # ok | виправлено | перевірити | порожньо
	reasons: list = field(default_factory=list)
	candidates: list = field(default_factory=list)  # [(місто, область, джерело, бал)]
	street: str = ""  # вулиця/будинок, що була в комірці міста
	changed: bool = False
	index: int | None = None  # позиція в Reference.entries
	conf: str = "точно"  # «точно» — застосовується автоматично; «ймовірно» — лише з дозволу
	city_clean: str = ""  # назва з комірки без префіксів «с./м./смт», навіть якщо в довіднику не знайдено


@dataclass
class Dept:
	carrier: str = ""  # з маркера в тексті (порожньо — не визначено, лишаємо «Вибір пошти»)
	point: str = ""  # Відділення / Поштомат / Вантажне / Адресна
	number: str = ""  # номер відділення або індекс Укрпошти
	street: str = ""  # вулиця — лише для адресної доставки
	hint: str = ""  # адреса самого відділення, якщо вписана поруч із номером («1 вул. Центральна»)
	note: str = ""  # решта тексту, яка нікуди не лягла
	verified: str = ""  # «так» | «ні» | ""


# --- довідники ---------------------------------------------------------------------------------------------------

def _split_paren(name):
	"""«Іванівка (Гайсинський р-н)» → («Іванівка», «Гайсинський р-н»)."""
	name = str(name or "").strip()
	m = re.match(r"^(.*?)\s*\((.*)\)\s*$", name)
	if m:
		return m.group(1).strip(), m.group(2).strip()
	return name, ""


class Reference:
	"""Довідники НП (тип, номер, населений пункт, область) і УП (індекс, населений пункт, область, район)."""

	def __init__(self, np_rows, up_rows):
		self.entries = []  # (full_name, base, hint, oblast, source)
		self.numbers = defaultdict(lambda: defaultdict(set))  # (full_name, oblast) -> номер -> {типи}
		self.by_key = defaultdict(list)  # skel(base) -> [index]
		self.by_oblast_keys = defaultdict(set)
		seen = {}
		for row in np_rows:
			if len(row) < 4 or not str(row[2]).strip():
				continue
			kind, number, full, oblast = (str(x).strip() for x in row[:4])
			idx = seen.get((full, oblast, "НП"))
			if idx is None:
				base, hint = _split_paren(full)
				idx = len(self.entries)
				self.entries.append((full, base, hint, oblast, "НП"))
				seen[(full, oblast, "НП")] = idx
				self.by_key[skel(base)].append(idx)
				self.by_oblast_keys[oblast].add(skel(base))
			self.numbers[idx][number].add(kind)
		# Укрпошта: потрібна лише для населених пунктів, яких немає в НП, і для перевірки індексу
		self.up_index = {}  # індекс -> (місто, область, район)
		for row in up_rows:
			if len(row) < 3 or not str(row[1]).strip():
				continue
			index, full, oblast = (str(x).strip() for x in row[:3])
			district = str(row[3]).strip() if len(row) > 3 else ""
			self.up_index[index] = (_split_paren(full)[0], oblast, district)
			key = (full, oblast, "УП")
			if key not in seen:
				base, hint = _split_paren(full)
				idx = len(self.entries)
				self.entries.append((full, base, hint or district, oblast, "УП"))
				seen[key] = idx
				self.by_key[skel(base)].append(idx)
				self.by_oblast_keys[oblast].add(skel(base))
			self.numbers[seen[key]][index].add("Укрпошта")
		self.oblasts = sorted({e[3] for e in self.entries if e[3] and e[3] not in ("Київ",)})
		self._oblast_keys = {skel(o): o for o in self.oblasts}
		self._all_keys = list(self.by_key)
		self.district_oblast = defaultdict(set)
		for e in self.entries:
			if e[4] == "УП" and e[2]:
				self.district_oblast[skel(e[2])].add(e[3])

	def _build_district_names(self):
		self.district_names = {}  # skel(прикметник) → «Баранівський район»
		for e in self.entries:
			hint = str(e[2] or "")
			m = _find_district(hint)
			adj = m.group(1) if m else (hint if _ADJ_END_RE.search(hint.strip()) and " " not in hint.strip() else "")
			if adj and not _OBLAST_ADJ_RE.search(adj):
				self.district_names.setdefault(skel(adj), adj[:1].upper() + adj[1:] + " район")

	def canon_district(self, adj):
		"""«баранівськй» → «Баранівський район» (форма з довідника); невідоме — як написано + «район»."""
		if not hasattr(self, "district_names"):
			self._build_district_names()
		adj = str(adj).strip(" .-")
		key = skel(adj)
		if key in self.district_names:
			return self.district_names[key]
		best = process.extractOne(key, list(self.district_names), scorer=fuzz.ratio, score_cutoff=82) if process and self.district_names else None
		if best:
			return self.district_names[best[0]]
		return adj[:1].upper() + adj[1:] + " район"

	def guess_district(self, text):
		"""Залишок тексту → район, лише якщо він схожий на назву з довідника (без вигадок)."""
		if not hasattr(self, "district_names"):
			self._build_district_names()
		key = skel(text)
		if key in self.district_names:
			return self.district_names[key]
		best = process.extractOne(key, list(self.district_names), scorer=fuzz.ratio, score_cutoff=85) if process and self.district_names and len(key) >= 6 else None
		return self.district_names[best[0]] if best else ""

	def np_count(self, idx):
		"""Кількість відділень (НП) або індексів (УП) у населеному пункті — міра його розміру."""
		return sum(len(v) for v in self.numbers[idx].values())


# --- область ------------------------------------------------------------------------------------------------------

_LET = "А-Яа-яІіЇїЄєҐґ'’ʼ"
# «район», «р-н», а також скорочення, які пишуть менеджери: «рй», «р-й», «рн», «р»
_DISTRICT_RE = re.compile(rf"([{_LET}\-]+)(?:\s*(район\w*|р-н\w*|р-он)|[\s.]+(р-й|рй|рн|р))(?![{_LET}])\.?", re.I)
_ADJ_END_RE = re.compile(r"(ськ|цьк|зьк)(ий|ій|ого|ої|а|и|й)?$", re.I)
_OBLAST_ADJ_RE = re.compile(r"(ська|цька|зька|ської|ської)$", re.I)


def _find_district(text):
	"""Перше слово + «район/рй/р-н…» у тексті → Match (група 1 — прикметник). «Рівенська р» (область) не береться."""
	for m in _DISTRICT_RE.finditer(str(text or "")):
		adj, unit = m.group(1), (m.group(2) or m.group(3)).lower()
		if len(adj) < 4 or _OBLAST_ADJ_RE.search(adj) and unit not in ("район", "р-н"):
			continue
		if unit in ("р", "рн", "рй", "р-й") and not re.search(r"(й|ь|и|ець|ка)$", adj, re.I):
			continue
		return m
	return None




def parse_oblast(ref, raw, strict=False):
	"""Повертає (область | "", район | "", залишок тексту). Район — «Косівський район», «Бориспілький р-н».

	strict=True — лише точний або майже точний збіг усього тексту (для перевірки, чи в комірці міста лежить область).
	"""
	text = str(raw or "").strip()
	if not text or re.fullmatch(r"[\d\s]+", text):
		return "", "", ("" if not text else text)
	district = ""
	m = _find_district(text)
	if m:
		district = ref.canon_district(m.group(1))
		text = (text[:m.start()] + " " + text[m.end():]).strip()
	paren = re.search(r"\(([^)]*)\)", text)
	if paren and not strict:  # «Івано-Франківська (косівський район)», «Львівська(Старосамбірський)», «(Сумская обл.)»
		inner = paren.group(1).strip()
		text = (text[:paren.start()] + " " + text[paren.end():]).strip()
		if inner and not text:
			text = inner
		elif inner and not district:
			dm = _find_district(inner)
			ik = skel(inner)
			if dm:
				district = ref.canon_district(dm.group(1))
			elif ik in ref.district_oblast or _ADJ_END_RE.search(ik):
				district = ref.canon_district(inner)  # «(Косівський)», «(Старосамбірський)»
	cleaned = OBLAST_NOISE_RE.sub(" ", text)
	cleaned = re.sub(r"[,;]+", " ", cleaned).strip()
	key = skel(cleaned)
	if not key:
		if district:
			obs = ref.district_oblast.get(skel(district.replace(" район", "")), set())
			if len(obs) == 1:
				return next(iter(obs)), district, ""
		return "", district, ""
	if key in OBLAST_ALIASES:
		return OBLAST_ALIASES[key], district, ""
	if key in ref._oblast_keys:
		return ref._oblast_keys[key], district, ""
	if strict:
		return "", district, cleaned
	best = process.extractOne(key, list(ref._oblast_keys), scorer=fuzz.ratio, score_cutoff=82) if process else None
	if not best and process and len(key) >= 8:  # «лушагська» → «Луганська»: м'якше, але лише коли збіг явно кращий за решту
		top = process.extract(key, list(ref._oblast_keys), scorer=fuzz.ratio, limit=2, score_cutoff=72)
		if top and (len(top) == 1 or top[0][1] - top[1][1] >= 6):
			best = top[0]
	if best:
		return ref._oblast_keys[best[0]], district, ""
	for k, name in ref._oblast_keys.items():
		if key.startswith(k) or (len(key) >= 6 and k.startswith(key)):
			return name, district, ""
	if len(key) >= 3 and " " not in key:  # «вол», «житомир», «мик» — однозначний початок назви області
		pref = [name for k, name in ref._oblast_keys.items() if k.replace(" ", "").startswith(key)]
		if len(pref) == 1:
			return pref[0], district, ""
	left = []
	found = ""
	for tok in key.split():
		if not found and tok in OBLAST_ALIASES:
			found = OBLAST_ALIASES[tok]
			continue
		b = process.extractOne(tok, list(ref._oblast_keys), scorer=fuzz.ratio, score_cutoff=85) if process else None
		if b and not found:
			found = ref._oblast_keys[b[0]]
			continue
		left.append(tok)
	# «Косівський» без слова «район»: впізнаємо за довідником районів Укрпошти
	if not found:
		for tok in key.split():
			if tok in ref.district_oblast and not district:
				obs = ref.district_oblast[tok]
				district = tok
				if len(obs) == 1:
					found = next(iter(obs))
				left = [t for t in left if t != tok]
	if found and left and not district:  # «камінь каширський волинська» — район без слова «район»
		district = ref.guess_district(" ".join(left))
	if not found and district:  # у комірці лише район («ковельський рй») — область за довідником районів, якщо вона одна
		obs = ref.district_oblast.get(skel(district.replace(" район", "")), set())
		if len(obs) == 1:
			found = next(iter(obs))
	return found, district, ("" if found else cleaned)


# --- населений пункт ----------------------------------------------------------------------------------------------

def clean_city(raw):
	"""«м. Луцьк, вул.Мамсурова 10д» → («Луцьк», «вул.Мамсурова 10д», підказка в дужках)."""
	text = re.sub(r"\s+", " ", str(raw or "").replace("\u00a0", " ")).strip()
	paren = ""
	m = re.search(r"\(([^)]*)\)", text)
	if m:
		paren = m.group(1).strip()
		text = (text[:m.start()] + " " + text[m.end():]).strip()
	street = ""
	if "," in text:
		head, _, rest = text.partition(",")
		text, street = head.strip(), rest.strip(" ,")
	else:
		m = STREET_RE.search(text)
		if m and m.start() > 2:
			text, street = text[:m.start()].strip(), text[m.start():].strip()
	text = CITY_PREFIX_RE.sub("", text).strip(" .,")
	return text, street, paren


def _is_marker_only(text):
	low = str(text).lower()
	return any(re.search(p, low) for p, _ in CARRIER_MARKERS) and len(low) < 25


def _prefer_np(pick):
	"""Однаковий населений пункт є і в НП, і в УП — лишаємо запис НП."""
	seen = {}
	for i, e in pick:
		k = (e[1], e[3], skel(e[2]) if e[4] == "УП" else None)
		if e[4] == "НП" or (e[1], e[3]) not in seen:
			seen.setdefault((e[1], e[3]), []).append((i, e))
	out = []
	for (name, ob), items in seen.items():
		nps = [x for x in items if x[1][4] == "НП"]
		out.extend(nps or items)
	return out


def _same_start(a, b):
	"""Перша літера однакова або це схожі голосні (а/о, е/и): «Ахтирка» ↔ «Охтирка»."""
	x, y = a[:1], b[:1]
	return x == y or (x in "ао" and y in "ао") or (x in "еи" and y in "еи")


def _district_of(ref, hint):
	"""Район із підказки довідника («Київська обл., Обухівський р-н» → «Обухівський район»); лише область → ''."""
	hint = str(hint or "").strip()
	m = _find_district(hint)
	if m:
		return ref.canon_district(m.group(1))
	return ref.canon_district(hint) if hint and " " not in hint and _ADJ_END_RE.search(skel(hint)) and not _OBLAST_ADJ_RE.search(hint) else ""


def _cands(entries, score):
	return [((f"{e[1]} ({e[2]})" if e[2] else e[1]), e[3], e[4], round(score)) for _, e in entries[:6]]


def resolve_place(ref, city_raw, oblast_raw, dept_number=None):
	"""Зіставляє «місто + область» з довідниками. dept_number (рядок) допомагає, коли місто неоднозначне."""
	place = Place()
	orig_city = str(city_raw).strip()
	city_district = ""
	dm = _find_district(city_raw)  # «Заболоття ратнівський р-н» — район у комірці міста
	if dm:
		city_district = ref.canon_district(dm.group(1))
		city_raw = (str(city_raw)[:dm.start()] + " " + str(city_raw)[dm.end():]).strip()
	city_text, street, paren = clean_city(city_raw)
	oblast, district, left = parse_oblast(ref, oblast_raw)
	district = district or city_district
	om = re.match(r"^(.+?)\s+(?:обл\.?|область)\s+(.+)$", city_text, re.I)  # «Львівська область Підбірці»
	if om and not oblast:
		o3, d3, l3 = parse_oblast(ref, om.group(1))
		if o3 and not l3:
			oblast, district, city_text = o3, district or d3, om.group(2).strip()
	if paren and not oblast:
		o2, d2, _ = parse_oblast(ref, paren)
		oblast, district = o2, district or d2
	# місто й область у комірках навпаки (так у частині рядків первинки-2)
	if city_text and not oblast:
		o2, d2, l2 = parse_oblast(ref, city_text, strict=True)
		if not o2 and left and ref.by_key.get(skel(clean_city(left)[0])):  # в комірці області — відоме місто, а область у комірці міста з помилкою
			o2, d2, l2 = parse_oblast(ref, city_text)
		if o2 and not l2:
			city_text, street2, _ = clean_city(left or oblast_raw)
			street = street or street2
			oblast = o2
			place.reasons.append("місто й область у комірках були навпаки")
			left = ""
	# у комірці області лежить місто (наприклад, «Київ», «Хмельницьк»), а комірка міста порожня
	if not city_text:
		if skel(oblast_raw) in ("киив", "киев"):
			city_text, oblast = "Київ", "Київська"
		elif str(oblast_raw).strip() and not parse_oblast(ref, oblast_raw, strict=True)[0]:
			city_text, street2, _ = clean_city(oblast_raw)
			street = street or street2
			oblast, district, left = "", "", ""
			place.reasons.append("місто було в комірці області")
	if left:
		if STREET_RE.search(left) and not street:
			street = left  # «вул. Бориспільська 9» у комірці області — це адреса
		else:
			place.reasons.append(f"в області зайве: «{left}»")
	if paren and not (oblast and skel(paren) and parse_oblast(ref, paren, strict=True)[0]):
		place.reasons.append(f"в дужках було: «{paren}»")
	place.street = street
	place.district = district
	place.city_clean = city_text
	if not city_text and not oblast:
		place.status = "порожньо"
		return place
	if not city_text:
		place.oblast = oblast
		place.reasons.append("місто порожнє")
		return place
	if _is_marker_only(city_text):
		place.oblast = oblast
		place.reasons.append(f"в колонці міста не місто: «{city_text}»")
		return place

	key = skel(city_text)
	alias = CITY_ALIASES.get(key)
	if not alias and len(key) >= 8 and process:
		near = process.extractOne(key, list(CITY_ALIASES), scorer=fuzz.ratio, score_cutoff=92)
		alias = CITY_ALIASES[near[0]] if near else None
	if alias and alias != city_text:
		key = skel(alias)
		place.reasons.append(f"назву «{city_text}» замінено на «{alias}»")

	idxs = list(ref.by_key.get(key, []))
	if not idxs and " " in city_text:  # «Берегомет вижницький» — район без слова «район»
		head, _, last = city_text.rpartition(" ")
		if _ADJ_END_RE.search(skel(last)) and ref.by_key.get(skel(head)):
			district = district or ref.canon_district(last)
			place.district = district
			city_text, key = head.strip(), skel(head)
			place.city_clean = city_text
			idxs = list(ref.by_key[key])
	score = 100
	if not idxs:
		pool = ref.by_oblast_keys[oblast] if oblast else None
		keys = list(pool) if pool else ref._all_keys
		matches = process.extract(key, keys, scorer=fuzz.ratio, limit=4, score_cutoff=(72 if pool else SUGGEST_SCORE)) if process else []
		if not matches:
			place.oblast = oblast
			place.reasons.append(f"«{city_text}» не знайдено в довідниках")
			return place
		score = matches[0][1]
		if pool:  # область відома — шукаємо лише в ній, тому поріг м'якший (результат усе одно «ймовірно»)
			# область відома: це друкарська помилка, береться найближча назва (рішення власника 2026-12-24); «ймовірно» — менеджер уточнить
			top_score = matches[0][1]
			tied = [m for m in matches if top_score - m[1] < 1]  # нічия (Болехів/Болохів) — беремо ту, де більше відділень
			if len(tied) > 1:
				tied.sort(key=lambda m: -max(ref.np_count(i) for i in ref.by_key[m[0]]))
				matches = tied + [m for m in matches if m not in tied]
			close = (top_score >= 72 and (len(matches) == 1 or len(tied) > 1 or top_score - matches[1][1] >= 1)
				and (top_score >= 80 or _same_start(key, matches[0][0])) and (top_score >= 90 or abs(len(key) - len(matches[0][0])) <= 2))
		else:
			close = (matches[0][1] >= 80 and (len(matches) == 1 or matches[0][1] - matches[1][1] >= 5) and _same_start(key, matches[0][0])
				and not any("в області зайве" in r for r in place.reasons))
		if not close:
			for k, s, _ in matches:
				for i in ref.by_key[k]:
					e = ref.entries[i]
					place.candidates.append((e[1], e[3], e[4], round(s)))
			place.oblast = oblast
			place.reasons.append(f"«{city_text}» не знайдено точно")
			return place
		idxs = list(ref.by_key[matches[0][0]])
		place.conf = "ймовірно"
		place.reasons.append(f"назву «{city_text}» виправлено нечітко ({score:.0f} %)")

	pick = [(i, ref.entries[i]) for i in idxs]
	dn = str(dept_number) if dept_number else ""

	if oblast:
		by_ob = [(i, e) for i, e in pick if e[3] == oblast]
		if not by_ob:
			obs = {e[3] for _, e in pick}
			if len(obs) == 1:
				place.reasons.append(f"область «{oblast}» не збігається з довідником → «{next(iter(obs))}»")
				place.conf = "ймовірно"
				by_ob = pick[:1]
			else:
				sizes = sorted(((ref.np_count(i), i) for i, _ in pick), reverse=True)
				if sizes[0][0] >= 3 and sizes[0][0] >= 3 * max(sizes[1][0], 1):  # область вказана помилково — береться явно найбільший однойменний
					best = [(i, e) for i, e in pick if i == sizes[0][1]]
					place.reasons.append(f"область «{oblast}» не збігається з довідником → «{best[0][1][3]}» (найбільший однойменний)")
					place.conf = "ймовірно"
					by_ob = best
				else:
					place.oblast = oblast
					place.candidates = _cands(pick, score)
					place.reasons.append(f"«{city_text}» немає в області «{oblast}»")
					return place
		pick = by_ob
	pick = _prefer_np(pick)
	if not oblast and len({e[3] for _, e in pick}) > 1:
		np_only = [(i, e) for i, e in pick if e[4] == "НП"]
		with_dept = [(i, e) for i, e in pick if dn and dn in ref.numbers[i]]
		if np_only and len({e[3] for _, e in np_only}) == 1:
			pick = np_only
			place.reasons.append("область не вказана — такий населений пункт у НП лише один (решта — села Укрпошти)")
		elif len({e[3] for _, e in with_dept}) == 1 and with_dept:
			pick = with_dept
			place.reasons.append("область визначено за номером відділення")
			place.conf = "ймовірно" if len(dn) <= 3 else place.conf  # малий номер є майже в кожному місті
		else:
			sizes = sorted(((ref.np_count(i), i) for i, _ in pick), reverse=True)
			if sizes[0][0] >= 3 and sizes[0][0] >= 3 * max(sizes[1][0], 1):
				pick = [(i, e) for i, e in pick if i == sizes[0][1]]
				place.reasons.append("область не вказана — взято найбільший населений пункт із такою назвою")
				place.conf = "ймовірно"
			else:
				place.candidates = _cands(pick, score)
				place.reasons.append(f"«{city_text}» є в кількох областях, область не вказана")
				return place

	# усередині області може бути кілька однойменних (різні райони)
	if len(pick) > 1:
		wanted = skel(district)[:6] if district else ""
		sub = [(i, e) for i, e in pick if wanted and wanted in skel(e[2])]
		with_dept = [(i, e) for i, e in pick if dn and dn in ref.numbers[i]]
		plain = [(i, e) for i, e in pick if not e[2]]
		if len(sub) == 1:
			pick = sub
		elif len(with_dept) == 1:
			pick = with_dept
			place.reasons.append("район визначено за номером відділення")
		elif len(plain) == 1:
			pick = plain
			place.conf = "ймовірно"
			place.reasons.append("однойменних кілька — взято основний (без уточнення району)")
		else:  # однойменні села в одній області: беремо найбільше (рішення власника 2026-12-24), менеджер уточнить при оформленні
			best = max(pick, key=lambda x: ref.np_count(x[0]))
			place.candidates = _cands(pick, score)
			place.reasons.append(f"однойменних кілька в області «{best[1][3]}» (різні райони) — взято найбільший, район уточнить менеджер")
			pick = [best]
			place.conf = "ймовірно"
	i, e = pick[0]
	place.city, place.oblast, place.source, place.index = e[1], e[3], e[4], i
	place.district = _district_of(ref, e[2]) or district
	if place.source == "УП":
		place.conf = "ймовірно"
		place.reasons.append("населеного пункту немає в НП, назву взято з Укрпошти")
	same = place.city == orig_city and place.oblast == str(oblast_raw).strip()
	if same and not place.reasons:
		place.status = "ok"
	else:
		place.status = "виправлено" if place.conf == "точно" else "ймовірно"
	return place


# --- відділення ---------------------------------------------------------------------------------------------------

def parse_dept(raw):
	"""Розбір колонки «відділення»: номер, поштомат, маркер перевізника, вулиця."""
	dept = Dept()
	if raw is None:
		return dept
	if isinstance(raw, float) and raw == int(raw):
		raw = int(raw)
	text = re.sub(r"\s+", " ", str(raw).replace("\u00a0", " ")).strip()
	if not text:
		return dept
	if re.fullmatch(r"\d+", text):
		dept.number = text
		return dept
	low = text.lower()
	for pattern, carrier in CARRIER_MARKERS:
		if re.search(pattern, low):
			dept.carrier = carrier
			if pattern.startswith("адресн"):
				dept.point = POINT_ADDRESS
			break
	if re.search(r"пошто?мат|почтомат|поштомат", low):
		dept.point = POINT_POSTOMAT
	m = re.search(r"(?:№\s*|пошто?мат\w*\s*|почтомат\w*\s*|уп\s*|пошта\s*)(\d{4,6})\b", low)
	if m:
		dept.number = m.group(1)
	else:
		m = re.match(r"^№?\s*(\d{1,5})\b\s*[:(\-–]?\s*(.*)$", text)
		if m and not (dept.carrier and dept.carrier != "Нова пошта"):
			dept.number = m.group(1)
			rest = m.group(2).strip(" :()-–")
			if rest:
				dept.hint = rest
	if dept.carrier == "Укрпошта" and not dept.number:
		m = re.search(r"\b(\d{5})\b", text)
		if m:
			dept.number = m.group(1)
	if not dept.street and STREET_RE.search(text) and not dept.number:
		dept.street = re.sub(r"^(?:адресн\w*(?:\s+доставка)?|кур.?єр\w*)\s*[:\-–]?\s*|\s*\(?адресн\w*\)?\s*$", "", text, flags=re.I).strip(" :,-")
		dept.point = dept.point or POINT_ADDRESS
	if not dept.number and not dept.street and not dept.carrier and not dept.point:
		dept.note = text
	elif not dept.number and not dept.street:
		dept.note = text  # маркер без номера: оригінал піде в коментар
	return dept


def verify_dept(ref, place, dept, carrier=""):
	"""Перевіряє, що відділення з таким номером є в місті (НП) або індекс є в Укрпошті; уточнює тип точки."""
	if not dept.number:
		return dept
	is_up = dept.carrier == "Укрпошта" or carrier == "Укрпошта"
	if is_up:
		rec = ref.up_index.get(dept.number)
		dept.verified = "так" if rec else "ні"
		return dept
	idx = getattr(place, "index", None)
	if idx is None or ref.entries[idx][4] != "НП":
		return dept
	kinds = ref.numbers[idx].get(dept.number)
	if not kinds:
		dept.verified = "ні"
		return dept
	dept.verified = "так"
	if not dept.point:
		if "Поштове відділення" in kinds or "Вантажне відділення" in kinds:
			dept.point = POINT_BRANCH  # вантажне і поштове — для клієнта те саме «відділення»
		elif "Поштомат" in kinds:
			dept.point = POINT_POSTOMAT
	return dept
