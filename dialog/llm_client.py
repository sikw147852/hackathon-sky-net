"""OpenAI / xAI Grok compatible turn extractor & reply generator with rich offline NLU fallback."""
from __future__ import annotations

import asyncio
from contextlib import suppress
import importlib.util
import json
import re
import time
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable

import httpx

from contracts.schemas import BuildingStatus, ConsultState, DialogNode, ExtractedTurn, IntentType
from dialog.prompts import (
    EXTRACTOR_SYSTEM_PROMPT,
    NODE_SYSTEM_HINTS,
    REPLY_GENERATOR_SYSTEM_PROMPT,
    build_extractor_system_prompt,
    sanitize_spoken_reply,
)
from geo.spb_resolver import CORE_SPB_STREETS, SUPPORTED_CITIES, extract_corpus_only_update, resolve_spb_address

if TYPE_CHECKING:
    from dialog.engine import MarinaDialogEngine
    from dialog.state import DialogRuntimeContext
    from contracts.schemas import TicketRecord


def _http2_supported() -> bool:
    return importlib.util.find_spec("h2") is not None


_NON_SPLIT_ABBR = frozenset({
    "ул", "д", "к", "корп", "стр", "лит", "кв", "эт", "пр", "пл", "пер",
    "наб", "б-р", "ш", "г", "т", "руб", "р", "мес", "сек", "мин", "ч",
    "в", "о", "п", "с", "др", "см", "т.д", "т.п", "ок",
})


def extract_complete_sentences(buffer: str, *, flush: bool = False) -> tuple[list[str], str]:
    """Split buffered streaming text into complete spoken sentences without breaking abbreviations or decimals."""
    text = str(buffer or "")
    if not text:
        return [], ""

    sentences: list[str] = []
    start = 0
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in ".!?":
            # Skip multi-punctuation runs (e.g. "..." or "?!")
            end = i + 1
            while end < n and text[end] in ".!?":
                end += 1

            # Ignore decimal numbers like 1.5
            if ch == "." and i > 0 and text[i - 1].isdigit() and end < n and text[end].isdigit():
                i = end
                continue

            # Ignore ellipsis ("..." or "..") when still streaming
            if end - i >= 2 and ch == ".":
                i = end
                continue

            # Optional closing quote/paren right after punctuation
            while end < n and text[end] in "\"'»)":
                end += 1

            # Check whitespace after punctuation
            if end < n and not text[end].isspace():
                i = end
                continue

            # Wait for next non-space token while streaming unless flushing
            rest_start = end
            while rest_start < n and text[rest_start].isspace():
                rest_start += 1
            if rest_start >= n and not flush:
                break

            # Inspect preceding token to avoid splitting on abbreviations like "д.", "корп.", "ул."
            prefix = text[start:i].rstrip()
            m_tok = re.search(r"([A-Za-zА-Яа-яЁё0-9./-]+)$", prefix)
            prev_tok = m_tok.group(1).casefold().replace("ё", "е") if m_tok else ""
            if ch == "." and prev_tok in _NON_SPLIT_ABBR:
                i = end
                continue

            candidate = " ".join(text[start:end].split()).strip()
            if candidate:
                # Hold 1-word fragments (e.g. "Хорошо.") until combined with next sentence
                if len(candidate.split()) >= 2 or flush:
                    sentences.append(candidate)
                    start = rest_start
            i = rest_start
            continue
        i += 1

    tail = text[start:]
    if flush:
        rem = " ".join(tail.split()).strip()
        if rem:
            if sentences and len(rem.split()) < 2:
                sentences[-1] = f"{sentences[-1]} {rem}".strip()
            else:
                sentences.append(rem)
        return sentences, ""
    return sentences, tail


def _build_street_hint_re() -> tuple[re.Pattern[str], re.Pattern[str]]:
    street_stems: set[str] = {
        r"улиц\w*", r"ул\.?", r"проспект\w*", r"пр(?:-?к?т)?\.?", r"бульвар\w*", r"б-р\.?",
        r"переул(?:ок|ке|ку)\w*", r"пер\.?", r"шоссе", r"набережн\w*", r"наб\.?",
        r"площад\w*", r"алле\w*", r"лини[яию]\w*", r"проезд\w*", r"дорог[аиу]\w*",
        r"в\.\s*о\.?", r"п\.\s*с\.?", r"снт",
    }
    for entry in CORE_SPB_STREETS:
        for alias in entry.aliases:
            for tok in alias.casefold().replace("ё", "е").split():
                if len(tok) >= 5:
                    street_stems.add(re.escape(tok[: max(5, len(tok) - 2)]) + r"\w*")
    all_stems = set(street_stems)
    for city in SUPPORTED_CITIES:
        base = city.casefold().replace("ё", "е")
        if len(base) >= 5:
            all_stems.add(re.escape(base[: max(4, len(base) - 2)]) + r"\w*")
    street_pat = re.compile(r"\b(?:" + "|".join(sorted(street_stems)) + r")\b", re.I)
    all_pat = re.compile(r"\b(?:" + "|".join(sorted(all_stems)) + r")\b", re.I)
    return street_pat, all_pat


_STREET_TYPE_OR_CORE_RE, _STREET_HINT_RE = _build_street_hint_re()

_ADDRESS_REJECT_RE = re.compile(
    r"\b(?:"
    r"друг(?:ой|ая|ом|ому|ую)\s+(?:адрес\w*|дом\w*|улиц\w*)|"
    r"адрес\s+друг(?:ой|ая|ом)|"
    r"не\s+(?:тот|этот)\s+(?:адрес\w*|дом\w*|улиц\w*|корпус\w*)|"
    r"по\s+другому\s+адресу|"
    r"(?:ошиб\w*|перепутал\w*)\s+(?:с\s+)?(?:адрес\w*|дом\w*|улиц\w*)|"
    r"(?:поменять|сменить|изменить|проверить|проверим)\s+(?:другой\s+)?(?:адрес\w*|дом\w*)|"
    r"(?:давайте|посмотрим|посмотрите)\s+(?:по\s+)?друг\w+\s+(?:адрес\w*|дом\w*)|"
    r"у\s+меня\s+другой\s+адрес"
    r")\b",
    re.I,
)

_ADDRESS_REJECT_FALSE_POS_RE = re.compile(r"\b(?:тариф\w*|провайдер\w*|вариант\w*|врем\w*|день)\b", re.I)

_CONNECTION_CHECK_RE = re.compile(
    r"^\s*(?:алло|ал[её]|вы\s+(?:меня\s+)?слышит\w*|слышно(?:\s+меня)?|меня\s+слышно|вы\s+(?:здесь|тут)|раз[\s-]*раз|проверка\s+связи)"
    r"(?:[\s,!?.—-]+(?:алло|ал[её]|слышно(?:\s+меня)?|меня\s+слышно|вы\s+(?:здесь|тут)|вы\s+(?:меня\s+)?слышит\w*))*\s*[.!?]*\s*$",
    re.I,
)

_EXPLICIT_SUBMIT_RE = re.compile(
    r"\b(?:оформ\w+|передава\w*|передай\w*|оставь(?:те)?|оставить|"
    r"записывай\w*|подключайте|подключаем|давайте\s+оформ\w*)\b",
    re.I,
)

_SOFT_AGREE_RE = re.compile(
    r"\b(?:давайте\s+(?:этот|его|первый|второй|базовый|промо)|бер[её]м|подходит|"
    r"соглас\w*|устраива\w*|да,\s*давайте|хорошо,\s*давайте)\b",
    re.I,
)

_ORDINAL_FLOOR_MAP: dict[str, int] = {
    "перв": 1, "втор": 2, "трет": 3, "четверт": 4, "пят": 5,
    "шест": 6, "седьм": 7, "восьм": 8, "девят": 9, "десят": 10,
    "одиннадцат": 11, "двенадцат": 12, "тринадцат": 13, "четырнадцат": 14,
    "пятнадцат": 15, "шестнадцат": 16, "семнадцат": 17, "восемнадцат": 18,
    "девятнадцат": 19, "двадцат": 20,
}

_SPOKEN_BUDGET_MAP: dict[str, int] = {
    "пятисот": 500, "пятьсот": 500,
    "шестисот": 600, "шестьсот": 600,
    "семисот": 700, "семьсот": 700,
    "восьмисот": 800, "восемьсот": 800,
    "девятисот": 900, "девятьсот": 900,
    "тысячи": 1000, "тысяча": 1000, "тысячу": 1000,
}

_NON_NAME_WORDS = frozenset({
    "здравствуйте", "привет", "хорошо", "давайте", "отлично", "пожалуйста", "спасибо",
    "завтра", "сегодня", "послезавтра", "утром", "днем", "вечером", "выходные", "будни",
    "скайнэт", "скайнет", "санкт", "петербург", "мурино", "кудрово", "шушары", "парголово",
    "улица", "проспект", "бульвар", "квартира", "этаж", "роутер", "интернет", "тариф",
    "понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье",
    "комендантский", "парашютная", "садовая", "невский", "ленинский", "лиговский",
    "понятно", "телефон", "номер", "подходит", "оформляйте", "оформите", "оставьте",
    "передавайте", "заявку", "проверку", "адрес", "понял", "поняла", "конечно", "верно",
    "удобно", "контакты", "секунду", "подождите", "переезжаю", "базовый", "промо",
    "свой", "нужен", "да", "нет", "всё", "все", "мои", "мой", "моя",
})

_VALID_TARIFF_IDS = frozenset({
    "hochu_100", "hochu_400", "hochu_1000",
    "t_100", "t_100_pro", "t_400", "t_1000",
    "country_250", "country_pro_600",
})

_EXPLICIT_TARIFF_PICK_RE = re.compile(
    r"\b(?:давайте|бер[её]м|возьм[её]м|выбира\w*|оставим|оставь\w*|переключ\w*|поставь\w*|оформ\w*|подключ\w*|хотим)\s+"
    r"(?:тогда\s+)?(?:тариф\s+|вариант\s+)?(?:хочу(?:\s+скайн[еэ]т)?\s*(?:1000|400|100)|т[\s-]*\d+|1000|400|100|сотк\w*|четырест\w*|тысяч\w*|гигабит\w*)",
    re.I,
)
_EXPLICIT_TARIFF_CUE_RE = re.compile(
    r"\b(?:100|250|400|500|600|800|1000|сотк\w*|четырест\w*|пятьсот|шестьсот|восемьсот|тысяч\w*|1сяч\w*|гигабит\w*|кантри|т[\s-]*\d+|про|pro|максимальн\w*|самый\s+(?:быстр\w*|деш[её]в\w*))\b",
    re.I,
)


def _is_tariff_comparison_or_doubt_question(raw: str, low: str, state: ConsultState) -> bool:
    """Return True when utterance compares or questions tariffs rather than choosing one."""
    if state.recommendations is None:
        return False
    if _EXPLICIT_TARIFF_PICK_RE.search(low):
        return False
    has_100 = bool(re.search(r"\b(?:100|сотк\w*|ста)\b", low))
    has_400 = bool(re.search(r"\b(?:400|четырест\w*)\b", low))
    has_1000 = bool(re.search(r"\b(?:1000|1\s*000|тысяч\w*|1сяч\w*|гигабит\w*)\b", low))
    if (int(has_100) + int(has_400) + int(has_1000)) >= 2:
        return True
    doubt_or_q = bool(
        re.search(
            r"\b(?:почему\s+именно|хватит\s+ли|не\s+хватит|подойд[её]т\s+ли|чем\s+отлича\w*|в\s+ч[её]м\s+разница|"
            r"не\s+(?:очень\s+)?понима\w*[^.?!]{0,30}разниц\w*|не\s+много\s+ли|немного\s+будет|не\s+перебор|"
            r"зачем\s+(?:мне|нам)\s+стольк\w*|объясни\w*|что\s+(?:это\s+)?(?:значит|такое)|"
            r"поменять\s+скорост\w*|сменить\s+скорост\w*|увеличить\s+скорост\w*|или\s+посмотрим)\b",
            low,
        )
    )
    return bool(doubt_or_q or ("?" in raw and not re.search(r"\b(?:подключ\w*|оформ\w*|давайте)\b", low)))


def is_explicit_submit(user_text: str) -> bool:
    """Return True when caller explicitly commands to submit/create an order or check request."""
    raw = str(user_text or "").strip()
    if not raw or "?" in raw:
        return False
    low = raw.casefold().replace("ё", "е")
    if re.search(
        r"\b(?:не\s+оформля\w*|пока\s+не\s+надо|не\s+сейчас|подумаю|посоветуюсь|сравню|отмените\s+бронь)\b",
        low,
    ):
        return False
    return bool(_EXPLICIT_SUBMIT_RE.search(low))


def _normalize_ru_phone(raw_phone: str) -> str:
    digits = re.sub(r"\D", "", raw_phone)
    if len(digits) == 11 and digits[0] in ("7", "8"):
        return "+7" + digits[1:]
    if len(digits) == 10 and digits[0] == "9":
        return "+7" + digits
    return ""


_WORK_DATE_PLACEHOLDER_RE = re.compile(
    r"\b(?:удобн\w*|любо[йем]\w*|мастер\w*|слот\w*|визит\w*|скоро|позже|попроб\w*|проверк\w*)\b",
    re.I,
)
_WORK_DATE_VALID_RE = re.compile(
    r"\b(?:сегодня|завтра|послезавтра|будн\w*|выходн\w*|"
    r"понедельник\w*|вторник\w*|сред[ауеы]?|четверг\w*|пятниц[ауеы]?|суббот[ауеы]?|воскресень[еяю]?|"
    r"(?:на\s+)?(?:эт\w+|следующ\w+)\s+недел\w*|"
    r"\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{2}(?:\.\d{2,4})?|"
    r"\d{1,2}\s+(?:январ\w*|феврал\w*|март\w*|апрел\w*|ма[яйею]|июн\w*|июл\w*|август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*))\b",
    re.I,
)


def sanitize_work_date(raw: str | None) -> str:
    """Keep only concrete day/date values and reject placeholder strings like 'удобный день мастера'."""
    text = " ".join(str(raw or "").strip().split())
    if not text:
        return ""
    low = text.casefold().replace("ё", "е")
    if _WORK_DATE_VALID_RE.search(low):
        # Extract concise normalized day if wrapped in placeholder fluff
        for canon, pat in (
            ("Послезавтра", r"\bпослезавтра\b"),
            ("Сегодня", r"\bсегодня\b"),
            ("Завтра", r"\bзавтра\b"),
            ("Выходные", r"\bвыходн\w*\b"),
            ("Будни", r"\bбудн\w*\b"),
        ):
            if re.search(pat, low):
                return canon
        if _WORK_DATE_PLACEHOLDER_RE.search(low):
            m = _WORK_DATE_VALID_RE.search(low)
            return m.group(0).strip() if m else ""
        return text
    if _WORK_DATE_PLACEHOLDER_RE.search(low):
        return ""
    return ""


_SPOKEN_CLOCK_HOURS: dict[str, int] = {
    "час": 1,
    "часу": 1,
    "двум": 2,
    "два": 2,
    "трем": 3,
    "три": 3,
    "четырем": 4,
    "четыре": 4,
    "пяти": 5,
    "пять": 5,
    "шести": 6,
    "шесть": 6,
    "семи": 7,
    "семь": 7,
    "восьми": 8,
    "восемь": 8,
    "девяти": 9,
    "десяти": 10,
    "одиннадцати": 11,
    "двенадцати": 12,
}


def _normalize_spoken_hour(hour: int, period: str = "", explicit_clock: bool = False) -> int:
    if 1 <= hour <= 8 and (period in ("дня", "вечера") or (explicit_clock and period != "утра")):
        return hour + 12
    return hour


def _hour_to_canonical_slot(hour: int) -> str:
    if 9 <= hour <= 12:
        return "10:00–13:00"
    if 13 <= hour <= 16:
        return "13:00–17:00"
    if 17 <= hour <= 20:
        return "17:00–21:00"
    return ""


def sanitize_work_time(raw: str | None) -> str:
    """Normalize valid SkyNet installer intervals (10:00–21:00) and reject vague placeholders."""
    text = " ".join(str(raw or "").strip().split())
    if not text:
        return ""
    low = text.casefold().replace("ё", "е")
    if m := re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(?:до|[-–—])\s*(\d{1,2})(?::(\d{2}))?\b", low):
        h1, m1 = int(m.group(1)), m.group(2) or "00"
        h2, m2 = int(m.group(3)), m.group(4) or "00"
        if 8 <= h1 <= 21 and h1 < h2 <= 22:
            return f"{h1:02d}:{m1}–{h2:02d}:{m2}"
    if m := re.search(r"\bпосле\s*(\d{1,2})(?::\d{2})?\b", low):
        h = int(m.group(1))
        if 10 <= h <= 20:
            return f"{h:02d}:00–21:00"
    if re.search(r"\b(?:утром|первая\s+половина|до\s+обеда)\b", low):
        return "10:00–13:00"
    if re.search(r"\b(?:днем|после\s+обеда)\b", low):
        return "13:00–17:00"
    if re.search(r"\b(?:вечером|после\s+работы)\b", low):
        return "17:00–21:00"
    if _WORK_DATE_PLACEHOLDER_RE.search(low) and not re.search(r"\d", low):
        return ""
    if m := re.search(r"\b(?:с|к|в|около)?\s*(\d{1,2})(?::(\d{2}))?(?:\s*час\w*)?(?:\s*(утра|дня|вечера))?\b", low):
        h = _normalize_spoken_hour(
            int(m.group(1)),
            m.group(3) or "",
            explicit_clock=("час" in m.group(0) or bool(m.group(3))),
        )
        slot = _hour_to_canonical_slot(h)
        if slot:
            return slot
    return ""


def heuristic_extract(user_text: str, state: ConsultState) -> ExtractedTurn:
    """Zero-latency offline NLU fallback for deterministic tests and API-less runs."""
    raw = str(user_text or "").strip()
    low = " ".join(raw.casefold().replace("ё", "е").split())
    turn = ExtractedTurn()
    if not low:
        return turn

    # Intent routing on greeting / explicit topic switch
    is_competitor_mention = bool(re.search(r"\b(?:перехожу\s+от|бонус\s+за\s+переход|ростелеком|дом[\s.]*ру|билайн|мтс)\b", low))
    if state.intent == IntentType.UNKNOWN:
        if (not is_competitor_mention) and re.search(
            r"\b(?:не\s+работает|пропал|упал|нет\s+интернета|мигает|обрыв|техподдержк\w*|красный\s+индикатор)\b",
            low,
        ):
            turn.intent = IntentType.TECH_SUPPORT
        elif re.search(r"\b(?:оплат\w*|баланс|обещанн\w*|отложенн\w*\s+плат[её]ж|списали|плат[её]ж)\b", low) and not re.search(
            r"\b(?:подключ\w*|тариф\w*|акци\w*|после\s+акции|сколько\s+будем\s+платить)\b",
            low,
        ):
            turn.intent = IntentType.BILLING
        elif re.search(r"\b(?:офис|юрлиц\w*|юридическ\w*|компани\w*|бизнес)\b", low) and not re.search(
            r"\b(?:работа\w*\s+из\s+дома|для\s+бизнеса\s+не\s+нужен)\b",
            low,
        ):
            turn.intent = IntentType.B2B
        else:
            turn.intent = IntentType.NEW_CONNECTION

    # Connection check ("Алло?", "Слышно?") without overwriting state
    if _CONNECTION_CHECK_RE.match(low):
        turn.connection_check = True
        return turn

    # Explicit address change / rejection without naming a new street yet
    if _ADDRESS_REJECT_RE.search(low) and not _ADDRESS_REJECT_FALSE_POS_RE.search(low):
        turn.address_rejected = True

    # Corpus-only update or full/partial address extraction
    # Strip caller's name/phone before probing street stems so surnames like Новикова/Захаров/Жукова
    # and phone digits (+7999...) are never misparsed as street + house.
    addr_probe_raw = re.sub(
        r"\b(?:меня\s+зовут|зовут)\s+[А-ЯЁ][а-яё]{1,24}(?:\s+[А-ЯЁ][а-яё]{1,24})?",
        " ",
        raw,
    )
    addr_probe_raw = re.sub(r"(\+?7[\d\-\s\(\)]{9,16}|\b8[\d\-\s\(\)]{9,16}|\b9\d{9}\b)", " ", addr_probe_raw)
    addr_probe_low = " ".join(addr_probe_raw.casefold().replace("ё", "е").split())

    corpus_upd = extract_corpus_only_update(addr_probe_raw)
    has_concrete_street_cue = bool(_STREET_TYPE_OR_CORE_RE.search(addr_probe_low))
    has_city_with_house = bool(
        _STREET_HINT_RE.search(addr_probe_low)
        and re.search(r"\b\d{1,4}\b", addr_probe_low)
        and not re.search(r"\b(?:рубл|₽|мегабит|мбит|человек|комнат|месяц|лет|год)\b", addr_probe_low)
    )
    has_street_hint = has_concrete_street_cue or has_city_with_house
    if has_street_hint and (has_concrete_street_cue or not turn.address_rejected):
        cand_addr = " ".join(addr_probe_raw.split())
        if "," in cand_addr:
            addr_parts = [p.strip() for p in cand_addr.split(",") if p.strip()]
            first_hint_idx = next(
                (idx for idx, part in enumerate(addr_parts) if _STREET_HINT_RE.search(part.casefold().replace("ё", "е"))),
                None,
            )
            if first_hint_idx is not None and first_hint_idx > 0:
                trimmed = ", ".join(addr_parts[first_hint_idx:])
                if resolve_spb_address(trimmed).street.strip():
                    cand_addr = trimmed
        turn.raw_address = cand_addr
    elif state.address.street and not state.address.house and re.search(r"\b(?:дом\s*)?\d{1,4}[а-яa-z]?\b", addr_probe_low) and not re.search(
        r"\b(?:этаж|кв|кварт|рубл|₽|мегабит|мбит|человек|комнат|месяц|тариф)\b",
        addr_probe_low,
    ):
        turn.raw_address = f"{state.address.street} {addr_probe_raw.strip()}"
    elif (
        state.address.street
        and re.search(r"\b(?:дом[n№]?|д\.?)\s*(?:№\s*)?\d{1,4}[а-яa-z]?\b", addr_probe_low)
        and not re.search(r"\b(?:этаж|кв|кварт|рубл|₽|мегабит|мбит|человек|комнат|месяц|тариф)\b", addr_probe_low)
    ):
        turn.raw_address = f"{state.address.street}, {addr_probe_raw.strip()}"
    elif corpus_upd and state.address.street and state.address.house:
        turn.corpus_only = corpus_upd

    # Floor & flat extraction (digits + Russian ordinals)
    if m := re.search(r"\b(?:этаж|эт\.?)\s*(\d{1,2})\b|\b(\d{1,2})(?:-?[йм])?\s*(?:этаж[е]?|эт\.?)\b", low):
        fl = int(m.group(1) or m.group(2))
        if 1 <= fl <= 99:
            turn.floor = fl
    else:
        for stem, val in _ORDINAL_FLOOR_MAP.items():
            if re.search(rf"\b{stem}[а-я]*\s+этаж[е]?\b", low):
                turn.floor = val
                break

    if m := re.search(r"\b(?:кв\.?|квартира|квартиру|кв-?ра)\s*(?:№|номер)?\s*(\d{1,4}[а-яa-z]?)\b", low):
        turn.flat = m.group(1)
    elif m := re.search(r"\b(?:в\s+)?(\d{1,4})(?:-[яйе])?\s+квартир[аеу]\b", low):
        turn.flat = m.group(1)

    # Needs: people_count
    if re.search(r"\b(?:живу\s+один|живу\s+одна|для\s+одного|для\s+себя\s+одного|я\s+один|я\s+одна)\b", low):
        turn.people_count = 1
    elif re.search(r"\b(?:вдво[её]м|с\s+муж\w*|с\s+жен\w*|с\s+девушк\w*|с\s+парн\w*|нас\s+двое|(?:2|два)\s+человек\w*)\b", low):
        turn.people_count = 2
    elif re.search(r"\b(?:втро[её]м|нас\s+трое|три\s+человека)\b", low):
        turn.people_count = 3
    elif re.search(r"\b(?:вчетвером|нас\s+четверо|четыре\s+человека)\b", low):
        turn.people_count = 4
    elif re.search(r"\b(?:впятером|нас\s+пятеро|пять\s+человек)\b", low):
        turn.people_count = 5
    elif re.search(r"\b(?:шестеро|шесть\s+человек)\b", low):
        turn.people_count = 6
    elif re.search(r"\b(?:семеро|семь\s+человек)\b", low):
        turn.people_count = 7
    elif re.search(r"\b(?:восьмеро|восемь\s+человек)\b", low):
        turn.people_count = 8
    elif m := re.search(r"\b(\d{1,2})\s*(?:человек\w*|жильц\w*|людей)\b", low):
        turn.people_count = int(m.group(1))
    elif re.search(r"\b(?:больше|более|свыше)\s*(?:8|восьми)\s*(?:устройств\w*|гаджет\w*|девайс\w*)\b", low):
        turn.people_count = 3
    elif m := re.search(r"\b(?:до\s+)?(\d{1,2})\s*(?:устройств\w*|гаджет\w*|девайс\w*)\b", low):
        dev_cnt = int(m.group(1))
        turn.people_count = 3 if dev_cnt > 8 else 1

    # Needs: rooms_count
    if re.search(r"\bоднушк\w*|однокомнатн\w*|студи[яю]\b", low):
        turn.rooms_count = 1
    elif re.search(r"\bдвушк\w*|двухкомнатн\w*\b", low):
        turn.rooms_count = 2
    elif re.search(r"\bтр[её]шк\w*|тр[её]хкомнатн\w*\b", low):
        turn.rooms_count = 3
    elif re.search(r"\bчетыр[её]хкомнатн\w*\b", low):
        turn.rooms_count = 4
    elif m := re.search(r"\b(\d{1,2})\s*(?:комнат\w*|комн)\b", low):
        turn.rooms_count = int(m.group(1))
    elif re.search(r"\b(?:большая\s+квартира|толстые\s+стены|два\s+этажа)\b", low) and state.needs.rooms_count is None:
        turn.rooms_count = 3

    # Needs: work_from_home & simultaneous_calls
    if re.search(r"\b(?:созвон\w*|зум|zoom|teams|миты|встреч\w*\s+по\s+видео|видеосвяз\w*|удаленк\w*|из\s+дома|работа\w*\s+дома|дома\s+работа\w*)\b", low):
        turn.work_from_home = True
        if m := re.search(r"\b(?:(\d)|двое|трое|четверо)\s+(?:человек\s+)?(?:работа\w*|на\s+созвон\w*|одновременно)\b", low):
            word = m.group(0)
            if m.group(1):
                turn.simultaneous_calls = int(m.group(1))
            elif "четверо" in word:
                turn.simultaneous_calls = 4
            elif "трое" in word:
                turn.simultaneous_calls = 3
            else:
                turn.simultaneous_calls = 2
        elif re.search(r"\b(?:одновременн\w*|вдво[её]м|оба|параллельн\w*|несколько\s+созвон)\b", low):
            turn.simultaneous_calls = max(2, turn.people_count or state.needs.people_count or 2)
        elif turn.simultaneous_calls is None:
            turn.simultaneous_calls = 1

    if re.search(r"\b(?:игр\w*|4k|4к|торрент\w*|стрим\w*|тяж[её]лы[ейх]\s+(?:загруз\w*|выгруз\w*)|постоянно\s+скачива\w*|бывают\s+гости|частые\s+гости|плейстейшн|playstation)\b", low):
        turn.gaming_or_4k = True

    # Needs: TV (explicit negation vs positive need)
    if re.search(r"\b(?:без\s+тв|тв\s+не\s+нужн\w*|телевизор\s+не\s+нужн\w*|уберите\s+тв|отключите\s+тв|не\s+смотрю\s+телевизор)\b", low):
        turn.needs_tv = False
    elif re.search(r"\b(?:телевизор\w*|тв|приставк\w*|каналы|смарт\s*тв|smart\s*tv)\b", low):
        turn.needs_tv = True
        if re.search(r"\b(?:смарт|smart)\b", low) and not re.search(r"\bбез\s+смарт\b", low):
            turn.tv_is_smart = True
        elif re.search(r"\b(?:обычн\w*|старый\s+телевизор|без\s+смарт|не\s+смарт)\b", low):
            turn.tv_is_smart = False

    if re.search(r"\b(?:белый\s+(?:ip|айпи)|внешний\s+(?:ip|айпи)|статический\s+(?:ip|айпи)|выделенный\s+(?:ip|айпи)|для\s+камер|домашн\w*\s+сервер)\b", low):
        turn.needs_external_ip = True

    if re.search(
        r"\b(?:после\s+акции|после\s+промо|когда\s+акция\s+законч\w*|сколько\s+будем\s+платить|потом\s+сколько|на\s+[45]-?[йм]\s+месяц)\b",
        low,
    ) or (
        re.search(r"\bпо\s+абонементу\b", low)
        and (
            "?" in raw
            or re.search(r"\b(?:сколько|как|что|расскажите|подробнее|сравн\w*|можно\s+ли)\b", low)
        )
    ):
        turn.asks_post_promo = True

    if m := re.search(r"(?:до|не\s+дороже|бюджет\s*(?:до)?|максимум|уложиться\s+(?:в|до))\s*(\d{3,4})\s*(?:руб\w*|₽)?", low):
        turn.budget_post_promo_max_rub = int(m.group(1))
    else:
        for word, val in _SPOKEN_BUDGET_MAP.items():
            if re.search(rf"(?:до|не\s+дороже|бюджет\s*(?:до)?)\s*{word}\b", low):
                turn.budget_post_promo_max_rub = val
                break

    if m := re.search(r"\bна\s*(\d{1,2})\s*месяц\w*\b", low):
        turn.stay_months = int(m.group(1))
    elif re.search(r"\b(?:на\s+один\s+месяц|попробовать\s+на\s+месяц)\b", low):
        turn.stay_months = 1
    elif re.search(r"\bна\s+полгода\b", low):
        turn.stay_months = 6
    elif re.search(r"\bна\s+год\b", low):
        turn.stay_months = 12
    elif re.search(r"\bна\s+пару\s+месяцев\b", low):
        turn.stay_months = 2
    elif re.search(r"\bна\s+(?:три|3)\s+месяца\b", low):
        turn.stay_months = 3
    elif re.search(r"\bна\s+(?:четыре|4)\s+месяца\b", low):
        turn.stay_months = 4
    elif re.search(r"\bна\s+(?:пять|5)\s+месяцев\b", low):
        turn.stay_months = 5

    # Router capability
    if m := re.search(
        r"\bроутер\w*(?:[,;\s]+(?:ему|ей|нам|уже|около|примерно|лет|года)){0,3}\s*(\d{1,2})\s*(?:лет|года|год)\b"
        r"|\b(\d{1,2})\s*(?:лет|года|год)\s+(?:нашему\s+|моему\s+)?роутер\w*\b",
        low,
    ):
        yrs = int(m.group(1) or m.group(2))
        turn.has_own_router = True
        turn.router_age_years = yrs
        if yrs >= 4:
            turn.router_gigabit = False
    elif re.search(
        r"\b(?:стар\w+|стареньк\w+|слаб\w+|слабеньк\w+|древн\w+)\s+роутер\w*\b"
        r"|\bроутер\w*[^.?!]{0,40}\b(?:стар\w+|стареньк\w+|слаб\w+|слабеньк\w+|древн\w+|100\s*мегабит\w*|не\s+гигабит\w*)\b"
        r"|\bдве\s+антенны\b|\b100\s*мегабит\w*\s+роутер|\bне\s+гигабитный\b",
        low,
    ):
        turn.has_own_router = True
        turn.router_gigabit = False
    elif re.search(
        r"\b(?:роутер\s+нужен|нужен\s+(?:ваш\s+)?роутер|ваш\s+роутер|"
        r"(?:нет|нету)\s+(?:своего\s+)?роутера|роутера\s+(?:нет|нету)|"
        r"у\s+(?:меня|нас)\s+(?:просто\s+)?(?:нет|нету)\s+(?:своего\s+)?роутера|"
        r"возьм[её]м\s+(?:ваш\s+)?роутер|добавьте\s+(?:ваш\s+)?роутер)\b",
        low,
    ) or (
        "роутер" in low
        and re.search(r"\b(?:у\s+(?:меня|нас)\s+(?:просто\s+|его\s+)?(?:нет|нету)|его\s+(?:нет|нету))\b", low)
        and not re.search(r"\b(?:роутер\s+не\s+нужен|свой\s+роутер|роутер\s+есть)\b", low)
    ) or (
        state.recommendations is not None
        and re.fullmatch(r"(?:(?:да|ага|угу|нет)[,\s]+)*(?:нужен\s+)?ваш(?:\s+роутер)?[.!]*", low)
    ):
        turn.has_own_router = False
    elif re.search(
        r"\b(?:свой\s+роутер|роутер\s+(?:уже\s+|у\s+(?:меня|нас)\s+)?есть|есть\s+(?:у\s+(?:меня|нас)\s+)?(?:свой\s+)?роутер|у\s+(?:меня|нас)\s+свой(?:\s+роутер)?)\b",
        low,
    ) or (
        state.recommendations is not None
        and re.fullmatch(r"(?:(?:да|ага|угу|конечно|так|ну)[,\s]+)*(?:мой|свой|у\s+меня\s+свой|роутер\s+свой)(?:\s+роутер)?[.!]*", low)
    ):
        turn.has_own_router = True
        if re.search(r"\b(?:гигабитный|wi-?fi\s*6|новый\s+роутер)\b", low):
            turn.router_gigabit = True

    # Customer explicitly names a tariff (never trigger on street house numbers, router-speed or comparison questions)
    is_router_speed_q = bool(re.search(r"\b(?:роутер\w*[^.?!]{0,25}(?:100|400|1000)|потянет\s+ли[^.?!]{0,25}(?:100|400|1000))\b", low))
    is_speed_comparison_q = _is_tariff_comparison_or_doubt_question(raw, low, state)
    prefer_base = bool(re.search(r"\b(?:т[\s-]*\d+|базов\w*)\b", low)) or bool(
        state.coverage and not state.coverage.promo_eligible
    )
    if not is_router_speed_q and not is_speed_comparison_q:
        if re.search(r"\bт[\s-]*100\s*pro\b|\bт[\s-]*100\s*про\b", low):
            turn.requested_tariff_id = "t_100_pro"
        elif re.search(r"\bкантри\s*pro\b|\bкантри\s*про\b", low):
            turn.requested_tariff_id = "country_pro_600"
        elif re.search(r"\bкантри\b", low):
            turn.requested_tariff_id = "country_250"
        elif re.search(r"\bхочу\s*(?:скайн[еэ]т\s*)?100\b|\bт[\s-]*100\b|\bт[\s-]*250\b|(?:тариф|вариант|самый\s+деш[её]в\w*)\s*(?:на\s*)?100\b|\b100\s*(?:мегабит\w*|мбит\w*)", low) and "1000" not in low:
            turn.requested_tariff_id = "t_100" if prefer_base else "hochu_100"
        elif re.search(r"\bхочу\s*(?:скайн[еэ]т\s*)?400\b|\bт[\s-]*400\b|\bт[\s-]*500\b|(?:тариф|вариант)\s*(?:на\s*)?(?:400|500)\b|\b(?:400|500)\s*(?:мегабит\w*|мбит\w*)", low):
            turn.requested_tariff_id = "t_400" if prefer_base else "hochu_400"
        elif re.search(r"\bхочу\s*(?:скайн[еэ]т\s*)?1000\b|\bт[\s-]*800\b|\bт[\s-]*1000\b|\bгигабитн\w*\s+тариф\b|(?:тариф|вариант)\s*(?:на\s*)?(?:800|1000)\b|\b(?:800|1000)\s*(?:мегабит\w*|мбит\w*)", low):
            turn.requested_tariff_id = "t_1000" if prefer_base else "hochu_1000"

    # Phone number extraction
    if m := re.search(r"(\+?7[\d\-\s\(\)]{9,16}|\b8[\d\-\s\(\)]{9,16}|\b9\d{9}\b)", raw):
        norm_phone = _normalize_ru_phone(m.group(1))
        if norm_phone:
            turn.phone = norm_phone

    # Work time & date slots
    if m := re.search(r"\bс\s*(\d{1,2})(?::00)?\s*(?:до|-|–)\s*(\d{1,2})(?::00)?\b", low):
        h1, h2 = int(m.group(1)), int(m.group(2))
        if 8 <= h1 <= 21 and h1 < h2 <= 23:
            turn.work_time = f"{h1:02d}:00–{h2:02d}:00"
    elif m := re.search(r"\b(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})\b", low):
        turn.work_time = f"{int(m.group(1)):02d}:{m.group(2)}–{int(m.group(3)):02d}:{m.group(4)}"
    elif re.search(r"\b(?:утром|первая\s+половина|до\s+обеда)\b", low):
        turn.work_time = "10:00–13:00"
    elif re.search(r"\b(?:дн[её]м|после\s+обеда)\b", low):
        turn.work_time = "13:00–17:00"
    elif re.search(r"\b(?:вечером|после\s+работы)\b", low):
        turn.work_time = "17:00–21:00"
    elif m := re.search(r"\bпосле\s+(\d{1,2})(?::00)?\b", low):
        h = int(m.group(1))
        if 10 <= h <= 20:
            turn.work_time = f"{h:02d}:00–21:00"
    elif m := re.search(
        r"\b(с|к|в|около)\s*(\d{1,2})(?::(\d{2}))?\s*(?:(час\w*)(?:\s*(утра|дня|вечера))?|(утра|дня|вечера))\b"
        r"|\b(с|к|в|около)\s*(\d{1,2}):(\d{2})\b",
        low,
    ):
        prep = m.group(1) or m.group(7) or "с"
        raw_h = int(m.group(2) or m.group(8))
        period = m.group(5) or m.group(6) or ""
        h = _normalize_spoken_hour(raw_h, period, explicit_clock=True)
        slot = _hour_to_canonical_slot(h)
        if slot:
            turn.work_time = slot
            if h not in (10, 13, 17):
                turn.comment_for_installer = f"прийти {'к' if prep == 'к' else 'с'} {h:02d}:00"
    elif m := re.search(
        r"\b(с|к|в|около)\s*(часу?|двум|два|тр[её]м|три|четыр[её]м|четыре|пяти|пять|шести|шесть|семи|семь|восьми|восемь|девяти|десяти|одиннадцати|двенадцати)\s*(?:час\w*)?(?:\s*(утра|дня|вечера))?\b",
        low,
    ):
        prep = m.group(1)
        tok = m.group(2).replace("ё", "е")
        period = m.group(3) or ""
        raw_h = _SPOKEN_CLOCK_HOURS.get(tok, 0)
        if raw_h:
            h = _normalize_spoken_hour(raw_h, period, explicit_clock=True)
            slot = _hour_to_canonical_slot(h)
            if slot:
                turn.work_time = slot
                if h not in (10, 13, 17):
                    turn.comment_for_installer = f"прийти {'к' if prep == 'к' else 'с'} {h:02d}:00"
    elif (
        re.search(r"\b(?:мастер|время|слот|пораньше|попозже|подъед\w*|приед\w*|получит\w*|график\w*|работа\w*|\d{1,2}:00|\d{1,2}\s*час\w*)\b", low)
        or state.node in (DialogNode.CONFIRM_AND_SLOT, DialogNode.EXIT)
    ) and not re.search(r"\b(?:дом|корп|подъезд|улиц|человек|устройств|комнат|этаж|кв|кварт|рубл|₽|мегабит|мбит|лет|года|год)\b", low):
        if m := re.search(r"\b(?:с|к|в|около)\s*(\d{1,2})(?::(\d{2}))?(?:\s*час\w*)?\b", low):
            h = _normalize_spoken_hour(int(m.group(1)), explicit_clock=True)
            slot = _hour_to_canonical_slot(h)
            if slot:
                turn.work_time = slot
                if h not in (10, 13, 17):
                    turn.comment_for_installer = f"прийти с {h:02d}:00"

    if re.search(r"\bпослезавтра\b", low):
        turn.work_date = "Послезавтра"
    elif re.search(r"\bсегодня\b", low):
        turn.work_date = "Сегодня"
    elif re.search(r"\bзавтра\b", low):
        turn.work_date = "Завтра"
    elif re.search(r"\b(?:выходн\w*|суббот\w*|воскресен\w*)\b", low):
        turn.work_date = "Выходные"
    elif re.search(r"\bбудн\w*\b", low):
        turn.work_date = "Будни"
    elif m := re.search(r"\b(\d{1,2}\.\d{2}(?:\.\d{2,4})?)\b", low):
        turn.work_date = m.group(1)
    elif m := re.search(r"\b(понедельник|вторник|сред[ау]|четверг|пятниц[ау])\b", low):
        turn.work_date = m.group(1).capitalize()

    # Name & surname extraction
    if m := re.search(r"\b(?:меня\s+зовут|зовут)\s+([А-ЯЁ][а-яё]{1,24})(?:\s+([А-ЯЁ][а-яё]{1,24}))?", raw):
        if m.group(1).casefold() not in _NON_NAME_WORDS:
            turn.first_name = m.group(1)
        if m.group(2) and m.group(2).casefold() not in _NON_NAME_WORDS:
            turn.last_name = m.group(2)
    else:
        if m := re.search(r"\bимя\s+([А-ЯЁ][а-яё]{1,24})\b", raw, re.I):
            if m.group(1).casefold() not in _NON_NAME_WORDS:
                turn.first_name = m.group(1).capitalize()
        if m := re.search(r"\bфамилия\s+([А-ЯЁ][а-яё]{1,24})\b", raw, re.I):
            if m.group(1).casefold() not in _NON_NAME_WORDS:
                turn.last_name = m.group(1).capitalize()
        if not turn.first_name and (state.node == DialogNode.CONFIRM_AND_SLOT or turn.phone or turn.flat or turn.floor):
            for m_pair in re.finditer(r"\b([А-ЯЁ][а-яё]{1,20})\s+([А-ЯЁ][а-яё]{2,24})\b", raw):
                w1, w2 = m_pair.group(1), m_pair.group(2)
                if w1.casefold() not in _NON_NAME_WORDS and w2.casefold() not in _NON_NAME_WORDS:
                    turn.first_name = w1
                    turn.last_name = w2
                    break
        if not turn.first_name and (state.node == DialogNode.CONFIRM_AND_SLOT or turn.phone):
            if m_single := re.search(r"\bя\s+([А-ЯЁ][а-яё]{2,20})\b", raw):
                if m_single.group(1).casefold() not in _NON_NAME_WORDS:
                    turn.first_name = m_single.group(1)
            elif m_lead := re.search(
                r"^\s*([А-ЯЁ][а-яё]{2,20})\s*[,.\-]\s*(?:\+?7|8|9|телефон|номер)",
                raw,
            ):
                if m_lead.group(1).casefold() not in _NON_NAME_WORDS:
                    turn.first_name = m_lead.group(1)

    # Installer comment extraction (only explicit caller requests for the installer)
    comment_parts: list[str] = []
    if m := re.search(r"(позвон\w*\s+за\s+[\w\d\s]{2,20}|предупред\w*\s+за\s+[\w\d\s]{2,20})", low):
        comment_parts.append(m.group(1).strip())
    if re.search(r"\bдомофон\s+не\s+работает\b|\bнет\s+домофона\b", low):
        comment_parts.append("домофон не работает")
    if re.search(r"\bаккуратн\w*\s+пролож\w*\b|\bкосметическ\w*\b", low):
        comment_parts.append("аккуратная прокладка кабеля")
    if re.search(r"\bреб[её]нок\s+спит\b|\bспит\s+реб[её]нок\b|\bтихо\s+постуч\w*\b", low):
        comment_parts.append("не звонить в дверь, спит ребёнок")
    elif re.search(r"\b(?:в\s+дверь\s+не\s+звон\w*|не\s+звон\w*\s+в\s+(?:дверь|звонок)|без\s+звонка\s+в\s+дверь)\b", low):
        comment_parts.append("не звонить в дверь")
    elif re.search(r"\b(?:в\s+домофон\s+не\s+звон\w*|не\s+звон\w*\s+в\s+домофон)\b", low):
        comment_parts.append("не звонить в домофон")
    if m := re.search(r"\bкод\s+(?:от\s+)?(?:домофона|подъезда)\s*[:\-]?\s*([#*\dA-Za-zА-Яа-я]{2,12})\b", low):
        comment_parts.append(f"код домофона {m.group(1).strip()}")
    if re.search(r"\bсобак\w*\b", low) and re.search(r"\b(?:лает|зл\w*|предупред\w*|боит\w*|закрыть|придержат\w*)\b", low):
        comment_parts.append("в квартире собака")
    if m := re.search(r"\bкомментарий(?:\s+для\s+монтажника)?\s*[:\-]\s*(.+)$", raw, re.I):
        comment_parts.append(m.group(1).strip())
    if comment_parts:
        merged_comments = ([turn.comment_for_installer] if turn.comment_for_installer else []) + comment_parts
        turn.comment_for_installer = "; ".join(dict.fromkeys(merged_comments))

    # Rejection / hesitation vs explicit/soft confirmation
    if re.search(
        r"\b(?:дорого\w*|не\s+подходит|не\s+устраивает|не\s+(?:очень\s+)?хочу\s+тратить\s+много|тратить\s+много\s+денег|не\s+хочу\s+переплач\w*|побюджетн\w*)\b",
        low,
    ) or (
        not is_explicit_submit(raw)
        and re.search(r"\b(?:давайте\s+дешевле|подешевле|другой\s+тариф)\b", low)
    ):
        turn.reject_offer = True

    if (
        state.coverage is not None
        and state.address.status == BuildingStatus.READY
        and state.recommendations is not None
        and not turn.raw_address
        and not is_explicit_submit(raw)
        and re.search(r"\b(?:думаю,?\s*нет|наверное,?\s*нет|пока\s+нет|не\s+уверен\w*)\b", low)
    ):
        turn.reject_offer = True
        turn.confirm_order = False

    if (
        state.coverage is not None
        and state.address.status in (BuildingStatus.UNKNOWN, BuildingStatus.PLANNED, BuildingStatus.B2B_ONLY)
        and not turn.raw_address
        and re.search(r"\b(?:нет|не\s+надо|не\s+нужно|не\s+оформля\w*|пока\s+нет|отмена)\b", low)
    ):
        turn.reject_offer = True
        turn.confirm_order = False

    is_hesitating = bool(
        re.search(r"\b(?:подумаю|посоветуюсь|сравню|сравнить\s+с|отмените\s+бронь|пока\s+не\s+оформля\w*|посмотрю\s+условия)\b", low)
    )
    needs_clarification = bool(
        re.search(r"\b(?:не\s+(?:очень\s+)?понима\w*|не\s+поня\w*|объясни(?:те|ть)?|другим\s+языком|простым\s+языком)\b", low)
    )
    if "?" not in raw and not turn.reject_offer and not turn.address_rejected and not is_hesitating and not needs_clarification:
        if is_explicit_submit(raw) or _SOFT_AGREE_RE.search(low):
            turn.confirm_order = True
        elif state.node == DialogNode.CONFIRM_AND_SLOT and re.fullmatch(
            r"(?:да|ага|угу|ок|окей|конечно|верно|говори\s+да|давай|давайте)[.!]*",
            low,
        ):
            turn.confirm_order = True

    return turn


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = str(raw_text or "").strip()
    if not text:
        return None
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S | re.I)
    if fence:
        text = fence.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    try:
        obj = json.loads(text)
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def _coerce_bool(val: Any) -> bool | None:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "1", "yes", "да"):
            return True
        if low in ("false", "0", "no", "нет"):
            return False
    return None


def _coerce_int(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, str):
        digits = re.sub(r"[^\d]", "", val)
        if digits:
            return int(digits)
    return None


def _coerce_extracted_payload(payload: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    valid_fields = set(ExtractedTurn.model_fields)
    for k, v in payload.items():
        if k not in valid_fields or v in (None, ""):
            continue
        if k == "intent":
            up = str(v).strip().upper()
            if up in IntentType.__members__:
                out[k] = up
        elif k in ("floor", "people_count", "rooms_count", "simultaneous_calls", "stay_months", "budget_post_promo_max_rub", "router_age_years"):
            iv = _coerce_int(v)
            if iv is not None and iv >= 0:
                if k == "floor" and not (1 <= iv <= 99):
                    continue
                out[k] = iv
        elif k in (
            "address_rejected", "connection_check",
            "work_from_home", "gaming_or_4k", "needs_tv", "tv_is_smart", "needs_external_ip",
            "has_own_router", "router_gigabit", "asks_post_promo", "confirm_order", "reject_offer",
        ):
            bv = _coerce_bool(v)
            if bv is not None:
                out[k] = bv
        elif k == "requested_tariff_id":
            tid = str(v).strip().lower()
            if tid in _VALID_TARIFF_IDS:
                out[k] = tid
        elif k == "phone":
            norm = _normalize_ru_phone(str(v))
            if norm:
                out[k] = norm
        elif k == "work_date":
            s_val = sanitize_work_date(str(v))
            if s_val:
                out[k] = s_val
        elif k == "work_time":
            s_val = sanitize_work_time(str(v))
            if s_val:
                out[k] = s_val
        else:
            if isinstance(v, bool):
                continue
            s_val = str(v).strip()
            if s_val.casefold() in ("true", "false", "null", "none"):
                continue
            out[k] = s_val
    return out


class OpenAICompatibleExtractor:
    """Async OpenAI / xAI Grok JSON extractor & reply generator with HTTP/2 keep-alive and SSE streaming."""

    def __init__(
        self,
        *,
        api_key: str = "",
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-5.4-mini",
        service_tier: str = "priority",
        fallback_api_key: str = "",
        fallback_base_url: str = "",
        fallback_model: str = "",
        timeout: float = 5.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.model = model.strip() or "gpt-5.4-mini"
        self.service_tier = str(service_tier or "").strip()
        self.fallback_api_key = fallback_api_key.strip()
        self.fallback_base_url = fallback_base_url.rstrip("/")
        self.fallback_model = fallback_model.strip()
        self.timeout = timeout
        self.quota_exhausted: bool = False
        self.last_latency_ms: float | None = None
        self.last_service_tier: str | None = None
        self.last_extract_ms: float | None = None
        self.last_extract_ttft_ms: float | None = None
        self.last_reply_ms: float | None = None
        self.last_reply_ttft_ms: float | None = None
        self.extract_call_seq: int = 0
        self.reply_call_seq: int = 0
        self._unsupported_params: dict[tuple[str, str], set[str]] = {}
        self._last_activity_mono: float = 0.0
        self._keepalive_task: asyncio.Task[None] | None = None
        self._client: httpx.AsyncClient | None = None

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key or (self.fallback_api_key and self.fallback_base_url and self.fallback_model))

    def _endpoints(self) -> list[tuple[str, str, str, bool]]:
        endpoints: list[tuple[str, str, str, bool]] = []
        if self.api_key and not self.quota_exhausted:
            endpoints.append((self.base_url, self.api_key, self.model, True))
        if self.fallback_api_key and self.fallback_base_url and self.fallback_model:
            endpoints.append((self.fallback_base_url, self.fallback_api_key, self.fallback_model, False))
        return endpoints

    def _effective_service_tier(self, base_url: str) -> str:
        if not self.service_tier:
            return ""
        if "api.x.ai" in base_url.lower():
            return ""
        return self.service_tier

    @staticmethod
    def _build_completion_payload(
        model: str,
        messages: list[dict[str, str]],
        *,
        json_mode: bool,
        max_tokens: int,
        temperature: float,
        service_tier: str = "",
        stream: bool = False,
        unsupported: set[str] | None = None,
    ) -> dict[str, Any]:
        bad = unsupported or set()
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
        }
        if model.startswith("gpt-5"):
            if "max_completion_tokens" not in bad:
                payload["max_completion_tokens"] = max_tokens
            elif "max_tokens" not in bad:
                payload["max_tokens"] = max_tokens
            if "reasoning_effort" not in bad:
                payload["reasoning_effort"] = "none"
        else:
            if "max_tokens" not in bad:
                payload["max_tokens"] = max_tokens
            elif "max_completion_tokens" not in bad:
                payload["max_completion_tokens"] = max_tokens
            if "temperature" not in bad:
                payload["temperature"] = temperature
        if service_tier and "service_tier" not in bad:
            payload["service_tier"] = service_tier
        if json_mode and "response_format" not in bad:
            payload["response_format"] = {"type": "json_object"}
        if stream:
            payload["stream"] = True
        return payload

    @staticmethod
    def _strip_unsupported_param_on_400(
        payload: dict[str, Any],
        err_text: str,
        unsupported: set[str],
    ) -> bool:
        low = (err_text or "").lower()
        changed = False
        if "max_completion_tokens" in payload and "max_completion_tokens" in low:
            val = payload.pop("max_completion_tokens")
            unsupported.add("max_completion_tokens")
            if "max_tokens" not in unsupported:
                payload["max_tokens"] = val
            changed = True
        elif "max_tokens" in payload and "max_tokens" in low and (
            "max_completion_tokens" in low or "unsupported" in low or "not supported" in low
        ):
            val = payload.pop("max_tokens")
            unsupported.add("max_tokens")
            if "max_completion_tokens" not in unsupported:
                payload["max_completion_tokens"] = val
            changed = True

        if "service_tier" in payload and ("service_tier" in low or ("priority" in low and "tier" in low)):
            payload.pop("service_tier", None)
            unsupported.add("service_tier")
            changed = True
        if "reasoning_effort" in payload and ("reasoning_effort" in low or ("reasoning" in low and "effort" in low)):
            payload.pop("reasoning_effort", None)
            unsupported.add("reasoning_effort")
            changed = True
        if "response_format" in payload and ("response_format" in low or "json_object" in low):
            payload.pop("response_format", None)
            unsupported.add("response_format")
            changed = True
        if "temperature" in payload and "temperature" in low:
            payload.pop("temperature", None)
            unsupported.add("temperature")
            changed = True

        if not changed:
            for param in ("service_tier", "reasoning_effort", "response_format", "temperature"):
                if param in payload:
                    payload.pop(param, None)
                    unsupported.add(param)
                    changed = True
                    break
        return changed

    async def warmup(self) -> None:
        if not self.api_key:
            return
        try:
            client = self._ensure_client()
            key_pair = (self.base_url, self.model)
            unsupported = self._unsupported_params.setdefault(key_pair, set())
            payload = self._build_completion_payload(
                self.model,
                [{"role": "user", "content": "ok"}],
                json_mode=False,
                max_tokens=16,
                temperature=0.0,
                service_tier=self._effective_service_tier(self.base_url),
                unsupported=unsupported,
            )
            for _ in range(4):
                resp = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                    json=payload,
                    timeout=3.5,
                )
                self._last_activity_mono = time.monotonic()
                if resp.status_code == 400 and self._strip_unsupported_param_on_400(payload, resp.text, unsupported):
                    continue
                break
        except Exception:
            pass

    async def ping_keepalive(self) -> bool:
        if not self.api_key:
            return False
        try:
            client = self._ensure_client()
            resp = await client.get(
                f"{self.base_url}/models",
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=3.0,
            )
            self._last_activity_mono = time.monotonic()
            return resp.status_code < 500
        except Exception:
            return False

    def start_keepalive_loop(self, idle_interval_s: float = 60.0) -> asyncio.Task[None] | None:
        if not self.api_key:
            return None
        if self._keepalive_task is not None and not self._keepalive_task.done():
            return self._keepalive_task
        interval = max(1.0, float(idle_interval_s))
        if self._last_activity_mono <= 0.0:
            self._last_activity_mono = time.monotonic()

        async def _loop() -> None:
            try:
                while True:
                    await asyncio.sleep(interval)
                    if (time.monotonic() - self._last_activity_mono) >= interval:
                        await self.ping_keepalive()
            except asyncio.CancelledError:
                return

        self._keepalive_task = asyncio.create_task(_loop())
        return self._keepalive_task

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                http2=_http2_supported(),
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=6, keepalive_expiry=75.0),
                timeout=httpx.Timeout(connect=3.5, read=self.timeout, write=3.5, pool=3.5),
                trust_env=False,
            )
        return self._client

    async def aclose(self) -> None:
        if self._keepalive_task is not None and not self._keepalive_task.done():
            self._keepalive_task.cancel()
            with suppress(BaseException):
                await self._keepalive_task
        self._keepalive_task = None
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _post_chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool,
        max_tokens: int,
        temperature: float,
    ) -> str | None:
        client = self._ensure_client()
        t0 = time.perf_counter()
        for base_url, key, model, is_primary in self._endpoints():
            unsupported = self._unsupported_params.setdefault((base_url, model), set())
            payload = self._build_completion_payload(
                model,
                messages,
                json_mode=json_mode,
                max_tokens=max_tokens,
                temperature=temperature,
                service_tier=self._effective_service_tier(base_url),
                unsupported=unsupported,
            )
            try:
                resp: httpx.Response | None = None
                for _ in range(4):
                    resp = await client.post(
                        f"{base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                        json=payload,
                    )
                    if resp.status_code == 400 and self._strip_unsupported_param_on_400(payload, resp.text, unsupported):
                        continue
                    break
                if resp is None:
                    continue
                if resp.status_code == 429 and is_primary and any(
                    marker in (resp.text or "").lower()
                    for marker in ("insufficient_quota", "no credits remaining", "exceeded your current quota", "billing")
                ):
                    self.quota_exhausted = True
                    continue
                if resp.status_code == 200:
                    self._last_activity_mono = time.monotonic()
                    self.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    data = resp.json()
                    self.last_service_tier = data.get("service_tier")
                    content = data["choices"][0]["message"]["content"]
                    if isinstance(content, str) and content.strip():
                        return content.strip()
            except Exception:
                continue
        return None

    async def _post_chat_completion_stream(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool,
        max_tokens: int,
        temperature: float,
        on_meta: Callable[[float, str | None], None] | None = None,
    ) -> AsyncIterator[str]:
        client = self._ensure_client()
        t0 = time.perf_counter()
        for base_url, key, model, is_primary in self._endpoints():
            unsupported = self._unsupported_params.setdefault((base_url, model), set())
            payload = self._build_completion_payload(
                model,
                messages,
                json_mode=json_mode,
                max_tokens=max_tokens,
                temperature=temperature,
                service_tier=self._effective_service_tier(base_url),
                stream=True,
                unsupported=unsupported,
            )
            got_first = False
            try:
                for _ in range(4):
                    should_retry_400 = False
                    async with client.stream(
                        "POST",
                        f"{base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                        json=payload,
                    ) as resp:
                        if resp.status_code == 400:
                            detail = (await resp.aread()).decode("utf-8", errors="ignore")
                            if self._strip_unsupported_param_on_400(payload, detail, unsupported):
                                should_retry_400 = True
                                continue
                            break
                        if resp.status_code == 429 and is_primary:
                            detail = (await resp.aread()).decode("utf-8", errors="ignore")
                            if any(
                                marker in detail.lower()
                                for marker in ("insufficient_quota", "no credits remaining", "exceeded your current quota", "billing")
                            ):
                                self.quota_exhausted = True
                            break
                        if resp.status_code != 200:
                            break

                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk_obj = json.loads(data_str)
                            except Exception:
                                continue
                            if not isinstance(chunk_obj, dict):
                                continue
                            if "service_tier" in chunk_obj and chunk_obj["service_tier"] is not None:
                                self.last_service_tier = str(chunk_obj["service_tier"])
                            choices = chunk_obj.get("choices") or []
                            if not choices:
                                continue
                            choice0 = choices[0] or {}
                            delta_obj = choice0.get("delta") or choice0.get("message") or {}
                            delta = delta_obj.get("content")
                            if isinstance(delta, str) and delta:
                                if not got_first:
                                    got_first = True
                                    ttft_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                                    if on_meta is not None:
                                        on_meta(ttft_ms, self.last_service_tier)
                                yield delta
                        self._last_activity_mono = time.monotonic()
                        self.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                        if got_first:
                            return
                        break
                    if not should_retry_400:
                        break
            except Exception:
                if got_first:
                    return
                continue

    async def __call__(
        self,
        user_text: str,
        state: ConsultState,
        recent_turns: list[dict[str, str]],
        *,
        catalog_context: dict[str, Any] | None = None,
        last_assistant_reply: str = "",
        avoid_opener: str = "",
        missing_order_fields: list[str] | None = None,
    ) -> ExtractedTurn:
        heur = heuristic_extract(user_text, state)
        if not self.is_configured:
            return heur

        ctx: dict[str, Any] = {
            "node": state.node.value,
            "intent": state.intent.value,
            "address": state.address.model_dump(
                include={"city", "street", "house", "corpus", "floor", "flat", "normalized_label", "verified", "status"}
            ),
            "needs": state.needs.model_dump(exclude_none=True),
            "order_fields": state.order_fields.model_dump(exclude_none=True),
            "conditions_confirmed": state.conditions_confirmed,
            "catalog_context": catalog_context or {},
        }
        if missing_order_fields:
            ctx["missing_order_fields"] = missing_order_fields
        if last_assistant_reply:
            ctx["last_assistant_reply"] = last_assistant_reply
        if avoid_opener:
            ctx["avoid_opener"] = avoid_opener
        messages = [
            {
                "role": "system",
                "content": (
                    f"{build_extractor_system_prompt(state.node)}\n"
                    f"Текущее состояние: {json.dumps(ctx, ensure_ascii=False, separators=(',', ':'))}"
                ),
            },
            *recent_turns[-6:],
            {"role": "user", "content": user_text},
        ]

        t0 = time.perf_counter()
        self.last_extract_ttft_ms = None
        raw_content: str | None = None

        def _on_meta(ttft_ms: float, _tier: str | None) -> None:
            self.last_extract_ttft_ms = ttft_ms

        if type(self)._post_chat_completion is OpenAICompatibleExtractor._post_chat_completion:
            parts: list[str] = []
            async for delta in self._post_chat_completion_stream(
                messages,
                json_mode=True,
                max_tokens=160,
                temperature=0.15,
                on_meta=_on_meta,
            ):
                parts.append(delta)
            joined = "".join(parts).strip()
            raw_content = joined or None
        else:
            raw_content = await self._post_chat_completion(
                messages,
                json_mode=True,
                max_tokens=160,
                temperature=0.15,
            )

        self.last_extract_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        self.extract_call_seq += 1

        if raw_content:
            parsed = _extract_json_object(raw_content)
            if parsed:
                coerced = _coerce_extracted_payload(parsed)
                heur_dict = heur.model_dump(exclude_none=True)
                # Keep heuristic raw_address whenever deterministic resolver finds a real street+house
                heur_raw = str(heur_dict.get("raw_address") or "").strip()
                heur_parsed = resolve_spb_address(heur_raw) if heur_raw else None
                heur_has_full_addr = bool(heur_parsed and heur_parsed.street and heur_parsed.house)
                if not heur_has_full_addr:
                    if coerced.get("address_rejected") or coerced.get("connection_check"):
                        heur_dict.pop("raw_address", None)
                    elif heur_raw and not coerced.get("raw_address") and not (heur_parsed and heur_parsed.street):
                        heur_dict.pop("raw_address", None)

                merged = {**heur_dict, **coerced}
                if heur_has_full_addr and not str(merged.get("raw_address") or "").strip():
                    merged["raw_address"] = heur_raw
                merged_raw = str(merged.get("raw_address") or "").strip()
                merged_parsed = resolve_spb_address(merged_raw) if merged_raw else None
                if (
                    heur_has_full_addr
                    and heur_parsed is not None
                    and merged_parsed is not None
                    and merged_parsed.street
                    and merged_parsed.house
                    and (
                        (heur_parsed.corpus and not merged_parsed.corpus)
                        or (heur_parsed.building and not merged_parsed.building)
                        or (heur_parsed.literal and not merged_parsed.literal)
                    )
                ):
                    merged["raw_address"] = heur_raw
                    merged_raw = heur_raw
                    merged_parsed = heur_parsed
                elif (
                    coerced.get("corpus_only")
                    and merged_parsed is not None
                    and merged_parsed.street
                    and merged_parsed.house
                    and not merged_parsed.corpus
                ):
                    merged["raw_address"] = f"{merged_raw} корпус {coerced['corpus_only']}"
                    merged_raw = merged["raw_address"]
                    merged_parsed = resolve_spb_address(merged_raw)
                if (
                    heur_has_full_addr
                    or (merged_parsed and merged_parsed.street)
                    or not state.address.street
                    or not state.address.house
                ):
                    merged.pop("corpus_only", None)
                elif (
                    state.ticket_id
                    and merged.get("corpus_only")
                    and not re.search(r"\b(?:корпус\w*|корп\.?|переезжа\w*|переехал\w*)\b", user_text.casefold())
                    and (
                        any(merged.get(k) for k in ("work_date", "work_time", "floor", "flat"))
                        or bool(re.search(r"\b(?:час\w*|встрет\w*|удобн\w*)\b", user_text.casefold()))
                    )
                ):
                    merged.pop("corpus_only", None)
                if str(merged.get("raw_address") or "").strip() and coerced.get("address_rejected") and heur_has_full_addr:
                    # User gave the new full address right away — proceed directly with checking it
                    merged["address_rejected"] = False
                is_hesitating_text = bool(
                    re.search(
                        r"\b(?:подумаю|посоветуюсь|сравню|отмените\s+бронь|пока\s+не\s+оформля\w*|пока\s+не\s+надо|не\s+сейчас)\b",
                        user_text.casefold().replace("ё", "е"),
                    )
                )
                if "?" in user_text or is_hesitating_text:
                    merged["confirm_order"] = False
                elif (
                    "confirm_order" not in coerced
                    and is_explicit_submit(user_text)
                    and not merged.get("address_rejected")
                    and not merged.get("reject_offer")
                ):
                    merged["confirm_order"] = True
                if heur.address_rejected and not heur_has_full_addr and not _ADDRESS_REJECT_FALSE_POS_RE.search(user_text.casefold()):
                    merged["address_rejected"] = True
                low_u = user_text.casefold().replace("ё", "е")
                if re.search(r"\b(?:не\s+(?:очень\s+)?понима\w*|не\s+поня\w*|объясни(?:те|ть)?|другим\s+языком|простым\s+языком)\b", low_u):
                    merged["confirm_order"] = False
                if merged.get("requested_tariff_id"):
                    if _is_tariff_comparison_or_doubt_question(user_text, low_u, state) or (
                        not heur.requested_tariff_id and not _EXPLICIT_TARIFF_CUE_RE.search(low_u)
                    ):
                        merged.pop("requested_tariff_id", None)
                if not heur.work_date and not _WORK_DATE_VALID_RE.search(low_u):
                    merged.pop("work_date", None)
                if not heur.work_time and not re.search(
                    r"\b(?:утром|днем|вечером|перв\w+\s+половин\w*|после\s+обеда|после\s+работы|после\s+\d{1,2}|\d{1,2}(?::\d{2})?(?:\s*час\w*)?)\b",
                    low_u,
                ):
                    merged.pop("work_time", None)
                try:
                    return ExtractedTurn.model_validate(merged)
                except Exception:
                    pass
        return heur

    def _build_reply_messages(
        self,
        *,
        user_text: str,
        state: ConsultState,
        recent_turns: list[dict[str, str]],
        grounded_context: dict[str, Any],
        draft_reply: str,
        avoid_opener: str = "",
        last_assistant_reply: str = "",
    ) -> list[dict[str, str]]:
        node_hint = str(grounded_context.get("node_hint_override") or NODE_SYSTEM_HINTS.get(state.node, ""))
        prompt_payload = {
            "node": state.node.value,
            "node_hint": node_hint,
            "avoid_opener": avoid_opener,
            "last_assistant_reply": last_assistant_reply,
            "grounded_context": grounded_context,
            "draft_reply": draft_reply,
        }
        return [
            {
                "role": "system",
                "content": (
                    f"{REPLY_GENERATOR_SYSTEM_PROMPT}\n\n"
                    f"Входные данные для ответа:\n{json.dumps(prompt_payload, ensure_ascii=False, separators=(',', ':'))}"
                ),
            },
            *recent_turns[-6:],
            {"role": "user", "content": user_text},
        ]

    async def generate_reply_stream(
        self,
        *,
        user_text: str,
        state: ConsultState,
        recent_turns: list[dict[str, str]],
        grounded_context: dict[str, Any],
        draft_reply: str,
        avoid_opener: str = "",
        last_assistant_reply: str = "",
    ) -> AsyncIterator[str]:
        """Stream Marina's spoken reply deltas via SSE while recording TTFT and total reply latency."""
        if not self.is_configured:
            if draft_reply:
                yield draft_reply
            return

        messages = self._build_reply_messages(
            user_text=user_text,
            state=state,
            recent_turns=recent_turns,
            grounded_context=grounded_context,
            draft_reply=draft_reply,
            avoid_opener=avoid_opener,
            last_assistant_reply=last_assistant_reply,
        )
        t0 = time.perf_counter()
        self.last_reply_ttft_ms = None
        yielded = False

        def _on_meta(ttft_ms: float, _tier: str | None) -> None:
            self.last_reply_ttft_ms = ttft_ms

        is_consult_qa = grounded_context.get("response_mode") == "consultative_qa"
        reply_max_tokens = 300 if is_consult_qa else 140
        reply_temp = 0.45 if is_consult_qa else 0.35
        try:
            if type(self)._post_chat_completion is OpenAICompatibleExtractor._post_chat_completion:
                async for delta in self._post_chat_completion_stream(
                    messages,
                    json_mode=False,
                    max_tokens=reply_max_tokens,
                    temperature=reply_temp,
                    on_meta=_on_meta,
                ):
                    yielded = True
                    yield delta
            else:
                generated = await self._post_chat_completion(
                    messages,
                    json_mode=False,
                    max_tokens=reply_max_tokens,
                    temperature=reply_temp,
                )
                if generated:
                    yielded = True
                    yield generated
            if not yielded and draft_reply:
                yield draft_reply
        finally:
            self.last_reply_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            self.reply_call_seq += 1

    async def generate_reply(
        self,
        *,
        user_text: str,
        state: ConsultState,
        recent_turns: list[dict[str, str]],
        grounded_context: dict[str, Any],
        draft_reply: str,
        avoid_opener: str = "",
        last_assistant_reply: str = "",
    ) -> str:
        """Author Marina's spoken reply via OpenAI / xAI Grok strictly grounded in verified domain data."""
        if not self.is_configured:
            return draft_reply

        parts: list[str] = []
        async for delta in self.generate_reply_stream(
            user_text=user_text,
            state=state,
            recent_turns=recent_turns,
            grounded_context=grounded_context,
            draft_reply=draft_reply,
            avoid_opener=avoid_opener,
            last_assistant_reply=last_assistant_reply,
        ):
            parts.append(delta)
        generated = "".join(parts).strip()
        if not generated:
            return draft_reply
        stripped = re.sub(r"^```(?:\w+)?\s*|\s*```$", "", generated, flags=re.S).strip()
        return stripped or draft_reply


async def stream_validated_reply_sentences(
    engine: MarinaDialogEngine,
    extractor: OpenAICompatibleExtractor,
    *,
    user_text: str,
    state: ConsultState,
    recent_turns: list[dict[str, str]],
    grounded_context: dict[str, Any],
    draft_reply: str,
    ctx: DialogRuntimeContext | None = None,
    ext: ExtractedTurn | None = None,
    ticket: TicketRecord | None = None,
    avoid_opener: str = "",
    last_assistant_reply: str = "",
    address_reset: bool = False,
    asked_recorded_address: bool = False,
    require_post_promo: bool = False,
    required_action_name: str | None = None,
    is_side_turn: bool = False,
) -> AsyncIterator[str]:
    """Stream validated spoken sentences from SSE LLM output, appending deterministic fallback if route fails."""
    buf = ""
    emitted: list[str] = []

    def _emit_checked(raw_sent: str) -> str | None:
        cleaned = sanitize_spoken_reply(raw_sent, avoid_opener=avoid_opener if not emitted else "")
        if not cleaned:
            return None
        ok_sent, _ = engine._check_grounded_reply(
            cleaned,
            state,
            None,
            ctx=ctx,
            ext=ext,
            address_reset=address_reset,
            asked_recorded_address=asked_recorded_address,
            require_post_promo=False,
            is_side_turn=True,
        )
        if not ok_sent:
            return None
        return cleaned

    async for delta in extractor.generate_reply_stream(
        user_text=user_text,
        state=state,
        recent_turns=recent_turns,
        grounded_context=grounded_context,
        draft_reply=draft_reply,
        avoid_opener=avoid_opener,
        last_assistant_reply=last_assistant_reply,
    ):
        clean_delta = re.sub(r"```(?:\w+)?", "", delta)
        buf += clean_delta
        ready_sents, buf = extract_complete_sentences(buf, flush=False)
        for raw_sent in ready_sents:
            valid = _emit_checked(raw_sent)
            if valid:
                emitted.append(valid)
                yield valid

    tail_sents, _ = extract_complete_sentences(buf, flush=True)
    for raw_sent in tail_sents:
        valid = _emit_checked(raw_sent)
        if valid:
            emitted.append(valid)
            yield valid

    clean_draft = sanitize_spoken_reply(draft_reply, avoid_opener=avoid_opener)
    if not emitted:
        if clean_draft:
            yield clean_draft
        return

    full_emitted = " ".join(emitted).strip()
    ok_full, reason_full = engine._check_grounded_reply(
        full_emitted,
        state,
        ticket,
        ctx=ctx,
        ext=ext,
        address_reset=address_reset,
        asked_recorded_address=asked_recorded_address,
        require_post_promo=require_post_promo,
        fast_path=False,
        required_action_name=required_action_name,
        is_side_turn=is_side_turn,
    )
    if ok_full or reason_full.startswith("over_word_budget:"):
        return

    if clean_draft:
        draft_sents, _ = extract_complete_sentences(clean_draft, flush=True)
        emitted_cf = full_emitted.casefold()
        for ds in reversed(draft_sents):
            if ds.casefold() in emitted_cf:
                continue
            cand = f"{full_emitted} {ds}".strip()
            ok_cand, _ = engine._check_grounded_reply(
                cand,
                state,
                ticket,
                ctx=ctx,
                ext=ext,
                address_reset=address_reset,
                asked_recorded_address=asked_recorded_address,
                require_post_promo=require_post_promo,
                fast_path=False,
                required_action_name=required_action_name,
                is_side_turn=is_side_turn,
            )
            if ok_cand:
                yield ds
                return
        for ds in draft_sents:
            if ds.casefold() not in emitted_cf:
                yield ds
                emitted.append(ds)
                full_emitted = " ".join(emitted).strip()
                emitted_cf = full_emitted.casefold()
                ok_cand, _ = engine._check_grounded_reply(
                    full_emitted,
                    state,
                    ticket,
                    ctx=ctx,
                    ext=ext,
                    address_reset=address_reset,
                    asked_recorded_address=asked_recorded_address,
                    require_post_promo=require_post_promo,
                    fast_path=False,
                    required_action_name=required_action_name,
                    is_side_turn=is_side_turn,
                )
                if ok_cand:
                    return
