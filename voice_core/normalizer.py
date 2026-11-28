"""Russian telecom & SPb address text normalizer before ElevenLabs TTS."""
from __future__ import annotations

import re

from dialog.prompts import BANNED_MODEL_CODES_RE

SPB_TOPONYM_STRESS: dict[str, str] = {
    "Комендантский": "Коменда\u0301нтский",
    "Комендантскому": "Коменда\u0301нтскому",
    "Комендантском": "Коменда\u0301нтском",
    "Парашютная": "Парашю\u0301тная",
    "Говорова": "Го\u0301ворова",
    "Ветеранов": "Ветера\u0301нов",
    "Просвещения": "Просвеще\u0301ния",
    "Савушкина": "Са\u0301вушкина",
    "Дыбенко": "Дыбе\u0301нко",
    "Коллонтай": "Коллонта\u0301й",
    "Бухарестская": "Бухаре\u0301стская",
    "Лиговский": "Лиго\u0301вский",
    "Стачек": "Ста\u0301чек",
    "Менделеева": "Менделе\u0301ева",
    "Мурино": "Му\u0301рино",
    "Кудрово": "Ку\u0301дрово",
    "Шушары": "Шуша\u0301ры",
    "Парголово": "Па\u0301рголово",
    "Янино": "Я\u0301нино",
    "Колпино": "Ко\u0301лпино",
    "Всеволожск": "Все\u0301воложск",
    "Гатчина": "Га\u0301тчина",
    "Петергоф": "Петерго\u0301ф",
    "Сестрорецк": "Сестроре\u0301цк",
}

_TOPO_RE = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in sorted(SPB_TOPONYM_STRESS, key=len, reverse=True)) + r")\b",
    flags=re.I,
)
_STRESS_LOOKUP = {k.casefold(): (k[0].isupper(), v) for k, v in SPB_TOPONYM_STRESS.items()}


def _replace_toponym_stress(match: re.Match) -> str:
    word = match[1]
    proper, stressed = _STRESS_LOOKUP[word.casefold()]
    if proper:
        return stressed
    return stressed[0].upper() + stressed[1:] if word[0].isupper() else stressed.lower()


def _rub_unit(n: int) -> str:
    n100 = n % 100
    n10 = n % 10
    if 11 <= n100 <= 14:
        return "рублей"
    if n10 == 1:
        return "рубль"
    if 2 <= n10 <= 4:
        return "рубля"
    return "рублей"


def normalize_for_tts(
    text: str,
    *,
    add_stress: bool = True,
    toponyms_only: bool = True,
) -> str:
    """Clean markdown/model codes and expand Russian telecom units & addresses for natural TTS."""
    out = " ".join(str(text or "").split())
    if not out:
        return ""

    out = re.sub(r"[*_`#]+", "", out)
    out = BANNED_MODEL_CODES_RE.sub("", out)

    out = re.sub(r"\bSkyNet\b", "СкайНэт", out, flags=re.I)
    out = re.sub(r"\bWi[\s-]*Fi\b", "Вай-Фай", out, flags=re.I)
    out = re.sub(r"\bGPON\b", "джи-пон", out, flags=re.I)
    out = re.sub(r"\bPON\b", "пон", out, flags=re.I)
    out = re.sub(r"\bSmart\s*TV\b", "Смарт ТВ", out, flags=re.I)
    out = re.sub(r"\bIP\b", "ай-пи", out)

    out = re.sub(r"\bМбит/с(?:ек)?\b", "мегабит в секунду", out, flags=re.I)
    out = re.sub(r"\bГбит/с(?:ек)?\b", "гигабит в секунду", out, flags=re.I)
    out = re.sub(r"(\d+)\s*₽\s*/\s*мес\.?", lambda m: f"{m[1]} {_rub_unit(int(m[1]))} в месяц", out)
    out = re.sub(r"(\d+)\s*(?:₽|руб\.?(?![а-яёa-z]))", lambda m: f"{m[1]} {_rub_unit(int(m[1]))}", out, flags=re.I)
    out = re.sub(r"\b(\d+)\s*дн\.?", r"\1 дней", out)
    out = re.sub(r"\b(\d+)\s*мес\.?", r"\1 месяцев", out)

    out = re.sub(r"\bул\.\s*", "улица ", out, flags=re.I)
    out = re.sub(r"\bпр(?:-к?т)?\.\s*", "проспект ", out, flags=re.I)
    out = re.sub(r"\bб-р\.?\s*", "бульвар ", out, flags=re.I)
    out = re.sub(r"\bд\.\s*(\d+)", r"дом \1", out, flags=re.I)
    out = re.sub(r"\b(?:корп\.?|к\.?)\s*(\d+[а-я]?)\b", r"корпус \1", out, flags=re.I)
    out = re.sub(r"\b(?:стр\.?|с\.?)\s*(\d+[а-я]?)\b", r"строение \1", out, flags=re.I)
    out = re.sub(r"\bэт\.\s*(\d+)", r"этаж \1", out, flags=re.I)
    out = re.sub(r"\bкв\.\s*(\d+)", r"квартира \1", out, flags=re.I)

    out = re.sub(r"\b([ТT])[- ](\d{2,4})\b", r"Т \2", out)
    out = re.sub(r"\bSKY-(\d{4})-(\d{4})\b", lambda m: f"эс-кей-вай {m[1]} {m[2]}", out)
    out = re.sub(r"\bCHK-(\d{4})-(\d{4})\b", lambda m: f"си-эйч-кей {m[1]} {m[2]}", out)

    if add_stress and toponyms_only:
        out = _TOPO_RE.sub(_replace_toponym_stress, out)

    return " ".join(out.split())
