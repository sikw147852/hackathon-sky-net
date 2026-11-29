"""St. Petersburg and Leningrad Oblast fuzzy phonetic street, house, and corpus resolver."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Iterable

from contracts.schemas import AddressInfo

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "spb_streets_data.json"
_EXTRA_STREETS: list[tuple[str, str]] = []
_EXTRA_STREETS_SEEN: set[tuple[str, str]] = set()


@dataclass(frozen=True)
class StreetEntry:
    canonical: str
    city: str
    lat: float
    lon: float
    aliases: tuple[str, ...] = ()


CORE_SPB_STREETS: tuple[StreetEntry, ...] = (
    StreetEntry("Улица Маршала Говорова", "Санкт-Петербург", 59.8825, 30.2735, ("говорова", "маршала говорова")),
    StreetEntry("Проспект Маршала Жукова", "Санкт-Петербург", 59.8475, 30.2220, ("жукова", "маршала жукова")),
    StreetEntry("Улица Маршала Захарова", "Санкт-Петербург", 59.8580, 30.2030, ("захарова", "маршала захарова")),
    StreetEntry("Улица Маршала Казакова", "Санкт-Петербург", 59.8635, 30.2140, ("казакова", "маршала казакова")),
    StreetEntry("Проспект Маршала Блюхера", "Санкт-Петербург", 59.9810, 30.4050, ("блюхера", "маршала блюхера")),
    StreetEntry("Улица Маршала Новикова", "Санкт-Петербург", 60.0155, 30.2800, ("новикова", "маршала новикова")),
    StreetEntry("Садовая улица", "Санкт-Петербург", 59.9215, 30.3050, ("садовая",)),
    StreetEntry("Невский проспект", "Санкт-Петербург", 59.9325, 30.3550, ("невский",)),
    StreetEntry("Московский проспект", "Санкт-Петербург", 59.8730, 30.3195, ("московский",)),
    StreetEntry("Ленинский проспект", "Санкт-Петербург", 59.8520, 30.2680, ("ленинский",)),
    StreetEntry("Комендантский проспект", "Санкт-Петербург", 60.0150, 30.2510, ("комендантский",)),
    StreetEntry("Парашютная улица", "Санкт-Петербург", 60.0255, 30.2660, ("парашютная",)),
    StreetEntry("Проспект Ветеранов", "Санкт-Петербург", 59.8390, 30.2050, ("ветеранов",)),
    StreetEntry("Проспект Просвещения", "Санкт-Петербург", 60.0490, 30.3620, ("просвещения",)),
    StreetEntry("Гражданский проспект", "Санкт-Петербург", 60.0240, 30.4020, ("гражданский",)),
    StreetEntry("Проспект Энгельса", "Санкт-Петербург", 60.0360, 30.3260, ("энгельса",)),
    StreetEntry("Богатырский проспект", "Санкт-Петербург", 60.0020, 30.2540, ("богатырский",)),
    StreetEntry("Приморский проспект", "Санкт-Петербург", 59.9855, 30.2320, ("приморский",)),
    StreetEntry("Проспект Большевиков", "Санкт-Петербург", 59.9140, 30.4710, ("большевиков",)),
    StreetEntry("Проспект Славы", "Санкт-Петербург", 59.8620, 30.3880, ("славы",)),
    StreetEntry("Проспект Стачек", "Санкт-Петербург", 59.8740, 30.2570, ("стачек",)),
    StreetEntry("Проспект Науки", "Санкт-Петербург", 60.0145, 30.4020, ("науки",)),
    StreetEntry("Лиговский проспект", "Санкт-Петербург", 59.9185, 30.3550, ("лиговский",)),
    StreetEntry("Улица Савушкина", "Санкт-Петербург", 59.9875, 30.2440, ("савушкина",)),
    StreetEntry("Улица Дыбенко", "Санкт-Петербург", 59.9070, 30.4780, ("дыбенко",)),
    StreetEntry("Улица Коллонтай", "Санкт-Петербург", 59.9185, 30.4640, ("коллонтай",)),
    StreetEntry("Бухарестская улица", "Санкт-Петербург", 59.8650, 30.3840, ("бухарестская",)),
    StreetEntry("Европейский проспект", "Кудрово", 59.9030, 30.5140, ("европейский",)),
    StreetEntry("Пражская улица", "Кудрово", 59.9015, 30.5175, ("пражская",)),
    StreetEntry("Бульвар Менделеева", "Мурино", 60.0525, 30.4355, ("менделеева",)),
    StreetEntry("Воронцовский бульвар", "Мурино", 60.0590, 30.4270, ("воронцовский",)),
    StreetEntry("Шувалова улица", "Мурино", 60.0565, 30.4320, ("шувалова",)),
    StreetEntry("Первомайская улица", "Шушары", 59.8080, 30.3820, ("первомайская",)),
    StreetEntry("Вишерская улица", "Шушары", 59.8060, 30.3760, ("вишерская",)),
    StreetEntry("Заречная улица", "Парголово", 60.0755, 30.3350, ("заречная",)),
    StreetEntry("Голландская улица", "Янино-1", 59.9465, 30.5670, ("голландская",)),
)

SUPPORTED_CITIES = frozenset({
    "санкт-петербург", "кудрово", "мурино", "шушары", "парголово",
    "бугры", "янино", "янино-1", "новогорелово", "пушкин", "колпино",
    "всеволожск", "петергоф", "гатчина", "сестрорецк", "кронштадт",
    "ломоносов", "сертолово", "девяткино", "новое девяткино",
    "красное село", "металлострой", "понтонный", "стрельна", "павловск",
    "выборг", "славянка", "горелово", "левашово", "песочный", "лисий нос",
    "белоостров", "сосновый бор", "тосно", "никольское", "отрадное",
    "коммунар", "шлиссельбург", "кировск", "рощино", "зеленогорск",
})

_SUBURB_PREFIX_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(?:пос\.?\s*|поселок\s+|посёлок\s+|г\.?\s*)?янин[оа](?:[\s,\-]+(?:1|один|перв\w*))?", "Янино-1"),
    (r"(?:пос\.?\s*|дер\.?\s*)?ново[ео]\s+девяткин[оа]?", "Новое Девяткино"),
    (r"(?:пос\.?\s*|дер\.?\s*)?девяткин[оа]?", "Девяткино"),
    (r"(?:г\.?\s*|дер\.?\s*)?кудров[оа]?", "Кудрово"),
    (r"(?:в\s+)?(?:г\.?\s*|пос\.?\s*|поселок\s+|дер\.?\s*)?мурин[оае](?![а-яё])", "Мурино"),
    (r"(?:г\.?\s*|пос\.?\s*)?шушар[ыа]?", "Шушары"),
    (r"(?:пос\.?\s*)?парголов[оа]?", "Парголово"),
    (r"(?:пос\.?\s*)?новогорелов[оа]?", "Новогорелово"),
    (r"(?:г\.?\s*)?сертолов[оа]?", "Сертолово"),
    (r"(?:г\.?\s*)?колпин[оа]?", "Колпино"),
    (r"(?:г\.?\s*)?пушкин[еа]?", "Пушкин"),
    (r"(?:г\.?\s*)?всеволожск[еа]?", "Всеволожск"),
    (r"(?:г\.?\s*)?петергоф[еа]?", "Петергоф"),
    (r"(?:г\.?\s*)?гатчин[ае]", "Гатчина"),
    (r"(?:г\.?\s*)?сестрорецк[еа]?", "Сестрорецк"),
    (r"(?:г\.?\s*)?кронштадт[еа]?", "Кронштадт"),
    (r"(?:г\.?\s*)?ломоносов[еа]?", "Ломоносов"),
    (r"(?:г\.?\s*)?красн(?:ом|ое|ого)\s+сел[оеа]", "Красное Село"),
    (r"(?:пос\.?\s*)?металлостро[йяе]", "Металлострой"),
    (r"(?:пос\.?\s*)?стрельн[аеу]", "Стрельна"),
    (r"(?:г\.?\s*)?павловск[еа]?", "Павловск"),
    (r"(?:г\.?\s*)?выборг[еа]?", "Выборг"),
    (r"(?:г\.?\s*)?зеленор?горск[еа]?", "Зеленогорск"),
    (r"(?:пос\.?\s*)?бугр[ыа]?", "Бугры"),
    (r"(?:г\.?\s*)?(?:санкт[\s\-]*петербург[еа]?|питер[еа]?|спб)", "Санкт-Петербург"),
)

_STREET_STOPWORDS = frozenset({
    "улица", "улице", "улицу", "ул", "проспект", "проспекте", "проспекту", "пр", "пр-кт", "пр-т",
    "шоссе", "переулок", "переулке", "пер", "набережная", "набережной", "набережную", "наб",
    "бульвар", "бульваре", "б-р", "площадь", "площади", "пл", "линия", "линии", "линию",
    "дорога", "дороге", "дорогу", "аллея",
    "на", "у", "в", "во", "к", "ко", "по", "возле", "около", "рядом", "от", "до",
    "дом", "доме", "д",
})

_NUM_HUNDREDS = {
    "сто": 100, "двести": 200, "триста": 300, "четыреста": 400,
    "пятьсот": 500, "шестьсот": 600, "семьсот": 700, "восемьсот": 800, "девятьсот": 900,
}
_NUM_TENS = {
    "двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50,
    "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80, "девяносто": 90,
}
_NUM_UNITS = {
    "один": 1, "одна": 1, "одного": 1, "одному": 1,
    "два": 2, "две": 2, "двух": 2,
    "три": 3, "трех": 3, "четыре": 4, "пять": 5,
    "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10,
    "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14,
    "пятнадцать": 15, "шестнадцать": 16, "семнадцать": 17, "восемнадцать": 18, "девятнадцать": 19,
}
_ORDINAL_SMALL = {
    "первый": 1, "первого": 1, "первом": 1, "первую": 1, "первое": 1,
    "второй": 2, "второго": 2, "втором": 2, "вторую": 2, "второе": 2,
    "третий": 3, "третьего": 3, "третьем": 3, "третью": 3,
    "четвертый": 4, "четвертого": 4, "пятый": 5, "пятого": 5,
    "шестой": 6, "шестого": 6, "седьмой": 7, "седьмого": 7,
    "восьмой": 8, "восьмого": 8, "девятый": 9, "девятого": 9,
    "десятый": 10, "десятого": 10,
}

def _build_street_ordinal_words() -> dict[str, int]:
    hard_stems = (
        ("перв", 1), ("четверт", 4), ("пят", 5), ("девят", 9), ("десят", 10),
        ("одиннадцат", 11), ("двенадцат", 12), ("тринадцат", 13), ("четырнадцат", 14),
        ("пятнадцат", 15), ("шестнадцат", 16), ("семнадцат", 17), ("восемнадцат", 18),
        ("девятнадцат", 19), ("двадцат", 20),
    )
    hard_endings = ("ый", "ого", "ому", "ым", "ом", "ая", "ой", "ую", "ою", "ое")
    end_stressed_stems = (("втор", 2), ("шест", 6), ("седьм", 7), ("восьм", 8))
    end_stressed_endings = ("ой", "ого", "ому", "ым", "ом", "ая", "ую", "ою", "ое")
    soft_3 = (
        "третий", "третьего", "третьему", "третьим", "третьем",
        "третья", "третьей", "третью", "третьею", "третье",
    )
    words: dict[str, int] = {}
    for stem, num in hard_stems:
        for end in hard_endings:
            words[stem + end] = num
    for stem, num in end_stressed_stems:
        for end in end_stressed_endings:
            words[stem + end] = num
    for form in soft_3:
        words[form] = 3
    return words


_STREET_ORDINAL_WORDS: dict[str, int] = _build_street_ordinal_words()
_ORDINAL_NUMERIC_RE = re.compile(
    r"\b(\d+)(?:-(?:ьего|ьему|ьем|ьим|ьей|ье|ью|ая|яя|оя|ое|ее|ого|его|ому|ему|ий|ый|ой|ей|ом|ем|ым|им|ую|юю|го|му|й|я|е|ю|м)|"
    r"(?:ьего|ьему|ьем|ьим|ьей|ье|ью|ая|яя|оя|ое|ее|ого|его|ому|ему|ий|ый|ой|ей|ом|ем|ым|им|ую|юю|го|й|я|е))\b"
)
_NON_STREET_ORDINAL_PREV = frozenset({
    "корпус", "корпуса", "корпусе", "корп", "к",
    "дом", "дома", "доме", "д",
    "строение", "стр", "этаж", "эт", "подъезд", "парадная", "кв", "квартира",
})
_NON_STREET_ORDINAL_NEXT = frozenset({
    "корпус", "корпуса", "корпусе", "корп",
    "подъезд", "подъезда", "подъезде",
    "этаж", "этажа", "этаже",
    "парадная", "парадной", "квартира",
})


def normalize_street_ordinals(text: str) -> str:
    """Normalize street ordinal words (1..20) and numeric ordinal suffixes (2-й, 1-я, 3-е) to digits."""
    low = str(text or "").casefold().replace("ё", "е")
    low = _ORDINAL_NUMERIC_RE.sub(r"\1", low)
    chunks = re.findall(r"[а-яa-z0-9-]+|[^а-яa-z0-9-]+", low)
    word_indices = [i for i, c in enumerate(chunks) if re.fullmatch(r"[а-яa-z0-9-]+", c)]
    if len(word_indices) >= 2:
        for pos, idx in enumerate(word_indices):
            tok = chunks[idx]
            if tok not in _STREET_ORDINAL_WORDS:
                continue
            prev_tok = chunks[word_indices[pos - 1]] if pos > 0 else ""
            next_tok = chunks[word_indices[pos + 1]] if pos + 1 < len(word_indices) else ""
            if prev_tok in _NON_STREET_ORDINAL_PREV or next_tok in _NON_STREET_ORDINAL_NEXT:
                continue
            chunks[idx] = str(_STREET_ORDINAL_WORDS[tok])
    return "".join(chunks)

_ALL_NUM_WORDS = "|".join(
    sorted((*_NUM_HUNDREDS, *_NUM_TENS, *_NUM_UNITS, *_ORDINAL_SMALL), key=len, reverse=True)
)
_CORPUS_WORD_RE = re.compile(
    rf"\b(?:(?P<kw>корпус[ае]?|корп\.?|к\.?)\s+(?P<num>\d+[а-яa-z]?|{_ALL_NUM_WORDS})"
    rf"(?!\s*(?::\d{{2}}\b|час\w*|дня\b|утра\b|вечера\b|ночи\b|мину\w*|числ\w*|обед\w*|половине\b))|"
    rf"(?P<ord>{'|'.join(sorted(_ORDINAL_SMALL, key=len, reverse=True))})\s+корпус[ае]?)\b",
    re.I,
)
_SPOKEN_HOUSE_RE = re.compile(
    rf"\b(?:дом[ае]?|д\.?)\s+(?P<num>(?:{_ALL_NUM_WORDS})(?:\s+(?:{_ALL_NUM_WORDS})){{0,2}})\b",
    re.I,
)
_SPOKEN_TAIL_NUM_RE = re.compile(
    rf"^(?P<head>.+?\S)\s+(?P<num>(?:{_ALL_NUM_WORDS})(?:\s+(?:{_ALL_NUM_WORDS})){{0,2}})\s*[.,!?]*$",
    re.I,
)

_LATIN_DIGRAPHS = (
    ("shch", "щ"), ("sch", "щ"), ("sh", "ш"), ("ch", "ч"), ("zh", "ж"),
    ("kh", "х"), ("ts", "ц"), ("ya", "я"), ("yu", "ю"), ("yo", "е"), ("ll", "л"),
)
_LATIN_SINGLE = str.maketrans(
    "abvgdezijklmnoprstufhcywqx",
    "абвгдезийклмнопрстуфхцивкх",
)


def _stem_ru_street_token(tok: str) -> str:
    if len(tok) < 6:
        return tok
    if tok.endswith(("ском", "цком")):
        return tok[:-2] + "ий"
    if tok.endswith(("ской", "цкой", "скую", "цкую")):
        return tok[:-2] + "ая"
    if tok.endswith(("ой", "ей", "ую", "юю")):
        return tok[:-2] + ("яя" if tok[-2:] in ("ей", "юю") else "ая")
    if tok.endswith(("ом", "ем")):
        return tok[:-2] + "ий"
    return tok


def translit_to_ru(text: str) -> str:
    low = text.casefold().replace("ё", "е")
    for src, dst in _LATIN_DIGRAPHS:
        low = low.replace(src, dst)
    return low.translate(_LATIN_SINGLE)


def phonetic_key(text: str) -> str:
    ru = translit_to_ru(text)
    ru = normalize_street_ordinals(ru)
    ru = re.sub(r"\bвасильевск\w*\s+остров\w*", "востров", ru)
    ru = re.sub(r"\bв\.\s*о\.?(?![а-я0-9])", "востров", ru)
    ru = re.sub(r"\bпетроградск\w*\s+сторон\w*", "псторона", ru)
    ru = re.sub(r"\bп\.\s*с\.?(?![а-я0-9])", "псторона", ru)
    ru = re.sub(r"[^а-я0-9\s]", " ", ru)
    tokens = [_stem_ru_street_token(t) for t in ru.split() if t not in _STREET_STOPWORDS]
    tokens = [t for t in tokens if t.isdigit()] + [t for t in tokens if not t.isdigit()]
    joined = " ".join(tokens)
    folded = (
        joined.replace("о", "а")
        .replace("и", "е")
        .replace("я", "е")
        .replace("б", "п")
        .replace("в", "ф")
        .replace("г", "к")
        .replace("д", "т")
        .replace("ж", "ш")
        .replace("з", "с")
    )
    return re.sub(r"(.)\1+", r"\1", folded)


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[-1]


def _similarity(a: str, b: str, *, min_score: float = 0.0) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    max_len = max(len(a), len(b))
    if min_score > 0.0 and (1.0 - abs(len(a) - len(b)) / max_len) <= min_score:
        return 0.0
    return max(0.0, 1.0 - _levenshtein(a, b) / max_len)


def _spoken_words_to_int(phrase: str) -> int | None:
    norm = phrase.casefold().replace("ё", "е").strip()
    if norm in _ORDINAL_SMALL:
        return _ORDINAL_SMALL[norm]
    total = 0
    matched = False
    for tok in norm.split():
        if tok in _NUM_HUNDREDS:
            total += _NUM_HUNDREDS[tok]
            matched = True
        elif tok in _NUM_TENS:
            total += _NUM_TENS[tok]
            matched = True
        elif tok in _NUM_UNITS:
            total += _NUM_UNITS[tok]
            matched = True
        elif tok in _ORDINAL_SMALL:
            total += _ORDINAL_SMALL[tok]
            matched = True
        else:
            return None
    return total if matched and 1 <= total <= 999 else None


def extract_corpus_only_update(raw: str) -> str | None:
    """Extract corpus value from short mid-call updates like 'Переезжаю во второй!' or 'корпус 2'."""
    norm = " ".join(str(raw or "").casefold().replace("ё", "е").split())
    if not norm:
        return None
    # Strip explicit clock expressions before matching "к <час>" as a corpus
    clock_scrubbed = re.sub(r"\b\d{1,2}:\d{2}\b", " ", norm)
    clock_scrubbed = re.sub(
        r"\b(?:с|к|в|около)\s+(?:\d{1,2}|час\w*|дву\w*|тр[её]\w*|четыр\w*|пят\w*|шест\w*|сем\w*|восьм\w*|девят\w*|десят\w*|одиннадцат\w*|двенадцат\w*)"
        r"\s*(?:час\w*|утра|дня|вечера|ночи)\b",
        " ",
        clock_scrubbed,
    )
    is_schedule_ctx = bool(
        re.search(
            r"\b(?:встрет\w*|удобн\w*|мастер\w*|приед\w*|подъед\w*|понедельник|вторник|сред[аеу]|четверг|"
            r"пятниц\w*|суббот\w*|воскресен\w*|завтра|сегодня|послезавтра|выходн\w*|будн\w*|час\w*|утра|дня|вечера|ночи)\b|:\d{2}",
            norm,
        )
    )
    if m := _CORPUS_WORD_RE.search(clock_scrubbed):
        kw = (m.groupdict().get("kw") or "").strip().casefold()
        if kw == "к" and is_schedule_ctx:
            return None
        token = (m.group("num") or m.group("ord") or "").strip()
        if re.fullmatch(r"\d+[а-яa-z]?", token):
            return token
        val = _spoken_words_to_int(token)
        if val is not None:
            return str(val)
    # Strip floor, flat, phone numbers, and measurements so 'этаж 5' or 'квартира 42' never mimics corpus_only
    scrubbed = re.sub(r"(\+?7[\d\-\s\(\)]{9,16}|\b8[\d\-\s\(\)]{9,16}|\b9\d{9}\b)", " ", norm)
    scrubbed = re.sub(r"\b(?:этаж\w*|эт\.?)\s*\d+\b|\b\d+(?:-?[йм])?\s*(?:этаж\w*|эт\.?)\b", " ", scrubbed)
    scrubbed = re.sub(r"\b(?:кв\.?|кварт\w*|кв-?ра)\s*(?:№|номер)?\s*\d+[а-яa-z]?\b", " ", scrubbed)
    scrubbed = re.sub(r"\b\d+\s*(?:лет|года?|руб\w*|₽|мегабит\w*|мбит\w*|дней|дня|день|мес\w*|человек\w*|комнат\w*|точек)\b", " ", scrubbed)
    scrubbed = " ".join(scrubbed.split())
    ord_alt = "|".join(sorted(_ORDINAL_SMALL, key=len, reverse=True))
    has_move_cue = bool(re.search(r"\b(?:переезжа\w*|переехал\w*|теперь|лучше|другой)\b", scrubbed))
    has_short_dir_cue = bool(re.match(rf"^(?:нет\s*,?\s*)?(?:на|во|в)\s+(?:{ord_alt}|\d{{1,2}})\b", scrubbed))
    if has_move_cue or has_short_dir_cue:
        if m := re.search(rf"\b({ord_alt}|\d{{1,2}})\b", scrubbed):
            tok = m.group(1)
            if tok.isdigit():
                return tok
            val = _spoken_words_to_int(tok)
            if val is not None:
                return str(val)
    return None


def _normalize_spoken_numbers_in_address(cleaned: str) -> str:
    def _repl_corpus(m: re.Match) -> str:
        raw_val = (m.group("num") or m.group("ord") or "").strip()
        if re.fullmatch(r"\d+[а-яa-z]?", raw_val, re.I):
            return f"корпус {raw_val}"
        val = _spoken_words_to_int(raw_val)
        return f"корпус {val}" if val is not None else m.group(0)

    out = _CORPUS_WORD_RE.sub(_repl_corpus, cleaned)

    def _repl_house(m: re.Match) -> str:
        val = _spoken_words_to_int(m.group("num"))
        return f"дом {val}" if val is not None else m.group(0)

    out = _SPOKEN_HOUSE_RE.sub(_repl_house, out)
    return out


_CONVERSATIONAL_LEAD_RE = re.compile(
    r"^(?:здравствуйте|добрый\s+(?:день|вечер|утро)|привет|подскажите(?:\s+пожалуйста)?|пожалуйста|"
    r"хотим|хочу|мне|нам|нужен|нужно|подключить|подключите|проверьте|интернет|тариф|давайте|"
    r"(?:мы|я)?\s*(?:переехал[аи]?|переезжаем|жив[её]м|живу)|"
    r"по\s+адресу|адрес|на)\b[\s,!.:;-]*",
    re.I,
)


def extract_address_parts(raw: str) -> dict[str, str]:
    """Extract city, street text, house, corpus, building, literal, floor, flat from Russian speech."""
    cleaned = " ".join(str(raw or "").replace("дробь", "/").split())
    cleaned = cleaned.replace("ё", "е").replace("Ё", "Е")
    cleaned = re.sub(r"\bдом[n№]\s*", "дом ", cleaned, flags=re.I)
    cleaned = re.sub(r"\b(?:дом|д\.?)\s*№\s*", "дом ", cleaned, flags=re.I)

    for _ in range(10):
        nxt = _CONVERSATIONAL_LEAD_RE.sub("", cleaned).strip(" ,.-!?")
        if nxt == cleaned:
            break
        cleaned = nxt

    floor = ""
    flat = ""
    if m := re.search(r"\b(?:этаж|эт\.?)\s*(\d{1,2})\b|\b(\d{1,2})\s*(?:этаж|эт\.?)\b", cleaned, re.I):
        floor = m.group(1) or m.group(2) or ""
        cleaned = (cleaned[: m.start()] + " " + cleaned[m.end():]).strip()
    if m := re.search(r"\b(?:кв\.?|квартира|квартиру)\s*(\d{1,4}[а-яa-z]?)\b", cleaned, re.I):
        flat = m.group(1).casefold()
        cleaned = (cleaned[: m.start()] + " " + cleaned[m.end():]).strip()

    city = ""
    for pat, canonical_city in _SUBURB_PREFIX_PATTERNS:
        m = re.match(rf"^{pat}\b[\s,.-]*", cleaned, re.I)
        if m:
            city = canonical_city
            cleaned = cleaned[m.end():].strip()
            break
    if not city:
        for c in sorted(SUPPORTED_CITIES, key=len, reverse=True):
            m = re.match(rf"^(?:г\.?\s*)?{re.escape(c)}\b[\s,]*", cleaned, re.I)
            if m:
                city = c.title() if c != "санкт-петербург" else "Санкт-Петербург"
                cleaned = cleaned[m.end():].strip()
                break

    cleaned = _normalize_spoken_numbers_in_address(cleaned)
    cleaned = re.sub(
        r"(?:,|\s)+(?:(?:в|со|во|на|у)\s+)?(?:(?:\d+[-\w]*|перв\w+|втор\w+|трет\w+|четв\w+|пят\w+|последн\w+)\s+)?"
        r"(?:подъезд\w*|парадн\w*|домофон\w*|двор\w*|вход\w*)(?:\s+.*)?$",
        "",
        cleaned,
        flags=re.I,
    ).strip(" ,.-")

    corpus = building = literal = ""
    if m := re.search(
        r"\b(?:корпус|корп\.?|к\.?)\s*(\d+[а-яa-z]?)(?!\s*(?::\d{2}\b|час\w*|дня\b|утра\b|вечера\b|ночи\b|мину\w*))\b",
        cleaned,
        re.I,
    ):
        corpus = m[1].casefold()
        cleaned = (cleaned[: m.start()] + " " + cleaned[m.end():]).strip()
    if m := re.search(r"\b(?:строение|стр\.?|с\.?)\s*(\d+[а-яa-z]?)\b", cleaned, re.I):
        building = m[1].casefold()
        cleaned = (cleaned[: m.start()] + " " + cleaned[m.end():]).strip()
    if m := re.search(r"\b(?:литера|лит\.?|л\.?)\s*([а-яa-z])\b", cleaned, re.I):
        literal = m[1].upper()
        cleaned = (cleaned[: m.start()] + " " + cleaned[m.end():]).strip()

    cleaned = re.sub(r"(?:\s*,\s*)+", ", ", cleaned)
    cleaned = " ".join(cleaned.split()).strip(" ,.-")

    cleaned = re.sub(
        r"(?:\s*[.,;!]+\s*|\s+)(?:мы|нас|оба|работа\w*|жив[её]м|живу|созвон\w*|нужен|хочу|хотим|тариф|бюджет|подключ\w*)\b.*$",
        "",
        cleaned,
        flags=re.I,
    ).strip(" ,.-")

    if not re.search(r"(?<!\S)\d+(?![-\w])", cleaned):
        if m := _SPOKEN_TAIL_NUM_RE.match(cleaned):
            val = _spoken_words_to_int(m.group("num"))
            if val is not None:
                cleaned = f"{m.group('head')} {val}".strip()

    house = ""
    if m := re.match(
        r"^(?:дом|д\.?)\s+([1-9]\d{0,3}[а-яa-z]?(?:\s*/\s*[1-9]\d{0,3}[а-яa-z]?)?)\b[\s,;.-]+(?:(?:по|на|у)\s+)?(.{3,})$",
        cleaned,
        re.I,
    ):
        house = re.sub(r"\s+", "", m[1]).casefold()
        cleaned = m[2].strip(" ,.-")
    elif m := re.search(
        r"(?:\bд(?:ом)?\.?\s*)?([1-9]\d{0,3}[а-яa-z]?(?:\s*/\s*[1-9]\d{0,3}[а-яa-z]?)?)\s*[.,!?]*$",
        cleaned,
        re.I,
    ):
        house = re.sub(r"\s+", "", m[1]).casefold()
        cleaned = cleaned[: m.start()].strip(" ,.-")
    elif m := re.search(
        r"\s+(?:\bд(?:ом)?\.?\s*)?([1-9]\d{0,3}[а-яa-z]?(?:\s*/\s*[1-9]\d{0,3}[а-яa-z]?)?)\s*[.,;!]\s*[а-яё].+$",
        cleaned,
        re.I,
    ):
        house = re.sub(r"\s+", "", m[1]).casefold()
        cleaned = cleaned[: m.start()].strip(" ,.-")

    return {
        "city": city,
        "street_raw": cleaned.strip(" ,.-"),
        "house": house,
        "corpus": corpus,
        "building": building,
        "literal": literal,
        "floor": floor,
        "flat": flat,
    }


def _char_bigrams(text: str) -> frozenset[str]:
    compact = text.replace(" ", "")
    if len(compact) < 2:
        return frozenset({compact}) if compact else frozenset()
    return frozenset(compact[i : i + 2] for i in range(len(compact) - 1))


def register_extra_streets(streets: Iterable[tuple[str, str]]) -> int:
    """Register additional (canonical_street, city) entries from external registries into the fuzzy resolver."""
    added = 0
    for canonical, city in streets:
        clean_street = " ".join(str(canonical or "").strip().split())
        clean_city = " ".join(str(city or "Санкт-Петербург").strip().split()) or "Санкт-Петербург"
        if not clean_street:
            continue
        key = (clean_street.casefold().replace("ё", "е"), clean_city.casefold())
        if key not in _EXTRA_STREETS_SEEN:
            _EXTRA_STREETS_SEEN.add(key)
            _EXTRA_STREETS.append((clean_street, clean_city))
            added += 1
    if added > 0:
        _loaded_streets.cache_clear()
    return added


@lru_cache(maxsize=1)
def _loaded_streets():
    merged: list[StreetEntry] = list(CORE_SPB_STREETS)
    seen = {(e.canonical.casefold().replace("ё", "е"), e.city.casefold()) for e in CORE_SPB_STREETS}
    if _DATA_PATH.is_file():
        try:
            payload = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
            rows = [r for r in payload.get("streets", []) if isinstance(r, list) and len(r) >= 4]
            rows.sort(key=lambda r: 0 if str(r[1]).casefold() == "санкт-петербург" else 1)
            for row in rows:
                canonical, city, lat, lon = str(row[0]), str(row[1]), float(row[2]), float(row[3])
                key = (canonical.casefold().replace("ё", "е"), city.casefold())
                if key in seen:
                    continue
                seen.add(key)
                merged.append(StreetEntry(canonical, city, lat, lon))
        except (OSError, ValueError):
            pass

    for canonical, city in sorted(
        _EXTRA_STREETS,
        key=lambda pair: 0 if pair[1].casefold() == "санкт-петербург" else 1,
    ):
        key = (canonical.casefold().replace("ё", "е"), city.casefold())
        if key in seen:
            continue
        seen.add(key)
        merged.append(StreetEntry(canonical, city, 59.93, 30.33))

    indexed = []
    for entry in merged:
        variants = []
        for cand in (entry.canonical, *entry.aliases):
            pk = phonetic_key(cand)
            toks = tuple(t for t in pk.split() if len(t) >= 2 or t.isdigit())
            variants.append((pk, toks, _char_bigrams(pk)))
        indexed.append((entry, tuple(variants)))
    return tuple(indexed)


def format_address_label(
    *,
    city: str,
    street: str,
    house: str = "",
    corpus: str = "",
    building: str = "",
    literal: str = "",
) -> str:
    parts = [street] if street else []
    if city and city != "Санкт-Петербург":
        parts.insert(0, city)
    if house:
        parts.append(f"д. {house}")
    if corpus:
        parts.append(f"корп. {corpus}")
    if building:
        parts.append(f"стр. {building}")
    if literal:
        parts.append(f"лит. {literal}")
    return ", ".join(parts)


def resolve_spb_address(raw: str, *, min_score: float = 0.62) -> AddressInfo:
    """Resolve noisy Russian address string into normalized AddressInfo for SPb and suburbs."""
    parts = extract_address_parts(raw)
    city_hint = parts["city"]
    street_raw = parts["street_raw"]
    query_key = phonetic_key(street_raw)
    query_tokens = [t for t in query_key.split() if len(t) >= 2 or t.isdigit()]
    query_nums = tuple(t for t in query_tokens if t.isdigit())
    query_bigrams = _char_bigrams(query_key)

    best_entry: StreetEntry | None = None
    best_score = 0.0

    if query_key:
        for entry, variants in _loaded_streets():
            city_bonus = 0.05 if (city_hint and entry.city.casefold() == city_hint.casefold()) else 0.0
            if city_hint and entry.city.casefold() != city_hint.casefold():
                city_penalty = 0.08
            else:
                city_penalty = 0.0

            entry_best = 0.0
            for var_key, var_toks, var_bg in variants:
                if query_key == var_key:
                    entry_best = 1.0
                    break
                if query_bigrams and var_bg:
                    overlap = len(query_bigrams & var_bg) / max(1, min(len(query_bigrams), len(var_bg)))
                    if overlap < 0.35:
                        continue
                full_sim = _similarity(query_key, var_key, min_score=max(0.45, entry_best))
                tok_sim = 0.0
                if query_tokens and var_toks:
                    tok_scores = [
                        max(_similarity(qt, vt) for vt in var_toks)
                        for qt in query_tokens
                    ]
                    tok_sim = sum(tok_scores) / len(tok_scores)
                    if len(query_tokens) == 1 and len(var_toks) > 1 and tok_scores[0] >= 0.88:
                        tok_sim = max(tok_sim, tok_scores[0] * 0.96)
                cand_score = max(full_sim, tok_sim)
                var_nums = tuple(t for t in var_toks if t.isdigit())
                if query_nums and var_nums and query_nums != var_nums:
                    cand_score = max(0.0, cand_score - 0.35)
                elif query_nums and not var_nums:
                    cand_score = max(0.0, cand_score - 0.20)
                entry_best = max(entry_best, cand_score)

            score = max(0.0, min(1.0, entry_best + city_bonus - city_penalty))
            if score > best_score:
                best_score = score
                best_entry = entry

    resolved_street = best_entry.canonical if (best_entry and best_score >= min_score) else street_raw
    resolved_city = (
        city_hint
        or (best_entry.city if (best_entry and best_score >= min_score) else "Санкт-Петербург")
    )
    floor_int = int(parts["floor"]) if parts["floor"].isdigit() else None
    label = format_address_label(
        city=resolved_city,
        street=resolved_street,
        house=parts["house"],
        corpus=parts["corpus"],
        building=parts["building"],
        literal=parts["literal"],
    )
    return AddressInfo(
        city=resolved_city,
        street=resolved_street,
        house=parts["house"],
        corpus=parts["corpus"],
        building=parts["building"],
        literal=parts["literal"],
        floor=floor_int,
        flat=parts["flat"],
        raw_input=str(raw or "").strip(),
        normalized_label=label,
        verified=False,
    )
