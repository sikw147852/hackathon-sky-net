"""Russian telecom & SPb address text normalizer, number-to-words & 6-rule prosody formatter for ElevenLabs."""
from __future__ import annotations

import re

from dialog.prompts import BANNED_MODEL_CODES_RE

SPB_TOPONYM_STRESS: dict[str, str] = {
    # Core SPb streets, districts & inflections
    "Комендантский": "Коменда\u0301нтский",
    "Комендантского": "Коменда\u0301нтского",
    "Комендантскому": "Коменда\u0301нтскому",
    "Комендантском": "Коменда\u0301нтском",
    "Комендантская": "Коменда\u0301нтская",
    "Комендантской": "Коменда\u0301нтской",
    "Парашютная": "Парашю\u0301тная",
    "Парашютной": "Парашю\u0301тной",
    "Парашютную": "Парашю\u0301тную",
    "Говорова": "Го\u0301ворова",
    "Жукова": "Жу\u0301кова",
    "Захарова": "Заха\u0301рова",
    "Казакова": "Казако\u0301ва",
    "Блюхера": "Блю\u0301хера",
    "Новикова": "Но\u0301викова",
    "Маршала": "Ма\u0301ршала",
    "Садовая": "Садо\u0301вая",
    "Садовой": "Садо\u0301вой",
    "Садовую": "Садо\u0301вую",
    "Невский": "Не\u0301вский",
    "Невского": "Не\u0301вского",
    "Невскому": "Не\u0301вскому",
    "Невском": "Не\u0301вском",
    "Ветеранов": "Ветера\u0301нов",
    "Просвещения": "Просвеще\u0301ния",
    "Гражданский": "Гражда\u0301нский",
    "Гражданского": "Гражда\u0301нского",
    "Гражданском": "Гражда\u0301нском",
    "Богатырский": "Богаты\u0301рский",
    "Богатырского": "Богаты\u0301рского",
    "Богатырском": "Богаты\u0301рском",
    "Приморский": "Примо\u0301рский",
    "Приморского": "Примо\u0301рского",
    "Приморском": "Примо\u0301рском",
    "Большевиков": "Большевико\u0301в",
    "Московский": "Моско\u0301вский",
    "Московского": "Моско\u0301вского",
    "Московском": "Моско\u0301вском",
    "Ленинский": "Ле\u0301нинский",
    "Ленинского": "Ле\u0301нинского",
    "Ленинском": "Ле\u0301нинском",
    "Савушкина": "Са\u0301вушкина",
    "Дыбенко": "Дыбе\u0301нко",
    "Коллонтай": "Коллонта\u0301й",
    "Бухарестская": "Бухаре\u0301стская",
    "Бухарестской": "Бухаре\u0301стской",
    "Бухарестскую": "Бухаре\u0301стскую",
    "Лиговский": "Лиго\u0301вский",
    "Лиговского": "Лиго\u0301вского",
    "Лиговском": "Лиго\u0301вском",
    "Стачек": "Ста\u0301чек",
    "Славы": "Сла\u0301вы",
    "Типанова": "Типа\u0301нова",
    "Софийская": "Софи\u0301йская",
    "Софийской": "Софи\u0301йской",
    "Пулковское": "Пу\u0301лковское",
    "Пулковском": "Пу\u0301лковском",
    "Науки": "Нау\u0301ки",
    "Энгельса": "Э\u0301нгельса",
    "Менделеева": "Менделе\u0301ева",
    "Воронцовский": "Воронцо\u0301вский",
    "Воронцовского": "Воронцо\u0301вского",
    "Воронцовском": "Воронцо\u0301вском",
    "Шувалова": "Шува\u0301лова",
    "Европейский": "Европе\u0301йский",
    "Европейского": "Европе\u0301йского",
    "Европейском": "Европе\u0301йском",
    "Пражская": "Пра\u0301жская",
    "Пражской": "Пра\u0301жской",
    "Пражскую": "Пра\u0301жскую",
    "Первомайская": "Первома\u0301йская",
    "Первомайской": "Первома\u0301йской",
    "Первомайскую": "Первома\u0301йскую",
    "Вишерская": "Ви\u0301шерская",
    "Вишерской": "Ви\u0301шерской",
    "Вишерскую": "Ви\u0301шерскую",
    "Заречная": "Заре\u0301чная",
    "Заречной": "Заре\u0301чной",
    "Заречную": "Заре\u0301чную",
    "Голландская": "Голла\u0301ндская",
    "Голландской": "Голла\u0301ндской",
    "Голландскую": "Голла\u0301ндскую",
    "Преображенский": "Преображе\u0301нский",
    "Преображенском": "Преображе\u0301нском",
    "Фонтанки": "Фонта\u0301нки",
    "Грибоедова": "Грибое\u0301дова",
    "Восстания": "Восста\u0301ния",
    "Васильевского": "Васи\u0301льевского",
    "Петроградской": "Петрогра\u0301дской",
    "Выборгский": "Вы\u0301боргский",
    "Выборгского": "Вы\u0301боргского",
    "Выборгском": "Вы\u0301боргском",
    "Пионерская": "Пионе\u0301рская",
    "Озерки": "Озерки\u0301",
    "Автово": "А\u0301втово",
    "Купчино": "Ку\u0301пчино",
    "Рыбацкое": "Рыба\u0301цкое",
    "Обухово": "Обу\u0301хово",
    "Удельная": "Уде\u0301льная",
    "Лесная": "Лесна\u0301я",
    "Ладожская": "Ла\u0301дожская",
    "Беговая": "Бегова\u0301я",
    "Санкт-Петербург": "Санкт-Петербу\u0301рг",
    "Санкт-Петербурге": "Санкт-Петербу\u0301рге",
    "Санкт-Петербурга": "Санкт-Петербу\u0301рга",
    "Ленобласти": "Лено\u0301бласти",
    "Ленинградской": "Ленингра\u0301дской",
    # Suburbs
    "Мурино": "Му\u0301рино",
    "Мурине": "Му\u0301рине",
    "Кудрово": "Ку\u0301дрово",
    "Девяткино": "Девя\u0301ткино",
    "Девяткине": "Девя\u0301ткине",
    "Шушары": "Шуша\u0301ры",
    "Шушарах": "Шуша\u0301рах",
    "Парголово": "Па\u0301рголово",
    "Бугры": "Бугры\u0301",
    "Буграх": "Бугра\u0301х",
    "Янино": "Я\u0301нино",
    "Новогорелово": "Новогоре\u0301лово",
    "Сертолово": "Се\u0301ртолово",
    "Колпино": "Ко\u0301лпино",
    "Пушкин": "Пу\u0301шкин",
    "Пушкине": "Пу\u0301шкине",
    "Всеволожск": "Все\u0301воложск",
    "Всеволожске": "Все\u0301воложске",
    "Гатчина": "Га\u0301тчина",
    "Гатчине": "Га\u0301тчине",
    "Петергоф": "Петерго\u0301ф",
    "Петергофе": "Петерго\u0301фе",
    "Сестрорецк": "Сестроре\u0301цк",
    "Сестрорецке": "Сестроре\u0301цке",
    "Кронштадт": "Кроншта\u0301дт",
    "Кронштадте": "Кроншта\u0301дте",
    "Ломоносов": "Ломоно\u0301сов",
    "Ломоносове": "Ломоно\u0301сове",
}

# Russian numerals & telecom consultant vocabulary with stress marks (U+0301, never on 'ё')
VOICE6_STRESS: dict[str, str] = {
    # Numerals (nom & gen)
    "двести": "две\u0301сти",
    "двухсот": "двухсо\u0301т",
    "триста": "три\u0301ста",
    "трёхсот": "трёхсо\u0301т",
    "четыреста": "четы\u0301реста",
    "четырёхсот": "четырёхсо\u0301т",
    "пятьсот": "пятьсо\u0301т",
    "пятисот": "пятисо\u0301т",
    "шестьсот": "шестьсо\u0301т",
    "шестисот": "шестисо\u0301т",
    "семьсот": "семьсо\u0301т",
    "семисот": "семисо\u0301т",
    "восемьсот": "восемьсо\u0301т",
    "восьмисот": "восьмисо\u0301т",
    "девятьсот": "девятьсо\u0301т",
    "девятисот": "девятисо\u0301т",
    "тысяча": "ты\u0301сяча",
    "тысячи": "ты\u0301сячи",
    "тысячу": "ты\u0301сячу",
    "тысяч": "ты\u0301сяч",
    "одиннадцать": "оди\u0301ннадцать",
    "одиннадцати": "оди\u0301ннадцати",
    "двенадцать": "двена\u0301дцать",
    "двенадцати": "двена\u0301дцати",
    "тринадцать": "трина\u0301дцать",
    "тринадцати": "трина\u0301дцати",
    "четырнадцать": "четы\u0301рнадцать",
    "четырнадцати": "четы\u0301рнадцати",
    "пятнадцать": "пятна\u0301дцать",
    "пятнадцати": "пятна\u0301дцати",
    "шестнадцать": "шестна\u0301дцать",
    "шестнадцати": "шестна\u0301дцати",
    "семнадцать": "семна\u0301дцать",
    "семнадцати": "семна\u0301дцати",
    "восемнадцать": "восемна\u0301дцать",
    "восемнадцати": "восемна\u0301дцати",
    "девятнадцать": "девятна\u0301дцать",
    "девятнадцати": "девятна\u0301дцати",
    "двадцать": "два\u0301дцать",
    "двадцати": "двадцати\u0301",
    "тридцать": "три\u0301дцать",
    "тридцати": "тридцати\u0301",
    "сорок": "со\u0301рок",
    "сорока": "сорока\u0301",
    "пятьдесят": "пятьдеся\u0301т",
    "пятидесяти": "пяти\u0301десяти",
    "шестьдесят": "шестьдеся\u0301т",
    "шестидесяти": "шести\u0301десяти",
    "семьдесят": "се\u0301мьдесят",
    "семидесяти": "семи\u0301десяти",
    "восемьдесят": "во\u0301семьдесят",
    "восьмидесяти": "восьми\u0301десяти",
    "девяносто": "девяно\u0301сто",
    "девяноста": "девяно\u0301ста",
    # Telecom & SkyNet consultant vocabulary
    "мегабит": "мегаби\u0301т",
    "мегабита": "мегаби\u0301та",
    "мегабитов": "мегаби\u0301тов",
    "гигабит": "гигаби\u0301т",
    "гигабитный": "гигаби\u0301тный",
    "гигабитная": "гигаби\u0301тная",
    "СкайНэт": "СкайНэ\u0301т",
    "Скайнэт": "Скайнэ\u0301т",
    "абонемент": "абонеме\u0301нт",
    "абонемента": "абонеме\u0301нта",
    "абонементу": "абонеме\u0301нту",
    "абонементе": "абонеме\u0301нте",
    "абонементы": "абонеме\u0301нты",
    "абонементов": "абонеме\u0301нтов",
    "абонементам": "абонеме\u0301нтам",
    "абонементами": "абонеме\u0301нтами",
    "акция": "а\u0301кция",
    "акции": "а\u0301кции",
    "акцию": "а\u0301кцию",
    "акционных": "акцио\u0301нных",
    "помесячно": "поме\u0301сячно",
    "помесячной": "поме\u0301сячной",
    "помесячную": "поме\u0301сячную",
    "подключение": "подключе\u0301ние",
    "подключении": "подключе\u0301нии",
    "подключения": "подключе\u0301ния",
    "подключить": "подключи\u0301ть",
    "подключаем": "подключа\u0301ем",
    "подключат": "подключа\u0301т",
    "тариф": "тари\u0301ф",
    "тарифа": "тари\u0301фа",
    "тарифы": "тари\u0301фы",
    "тарифов": "тари\u0301фов",
    "тарифах": "тари\u0301фах",
    "тарифу": "тари\u0301фу",
    "интернет": "интерне\u0301т",
    "интернета": "интерне\u0301та",
    "интернетом": "интерне\u0301том",
    "мастер": "ма\u0301стер",
    "мастера": "ма\u0301стера",
    "мастеру": "ма\u0301стеру",
    "роутер": "ро\u0301утер",
    "роутера": "ро\u0301утера",
    "роутеру": "ро\u0301утеру",
    "роутеры": "ро\u0301утеры",
    "роутеров": "ро\u0301утеров",
    "созвоны": "созво\u0301ны",
    "созвонов": "созво\u0301нов",
    "видеосозвоны": "видеосозво\u0301ны",
    "видеозвонки": "видеозвонки\u0301",
    "подвисаний": "подвиса\u0301ний",
    "подвисания": "подвиса\u0301ния",
    "монтажник": "монта\u0301жник",
    "монтажника": "монта\u0301жника",
    "пополнение": "пополне\u0301ние",
    "пополнения": "пополне\u0301ния",
    "наличные": "нали\u0301чные",
    "наличных": "нали\u0301чных",
    "напоминанием": "напомина\u0301нием",
    "техническую": "техни\u0301ческую",
    "технической": "техни\u0301ческой",
    "возможность": "возмо\u0301жность",
    "возможности": "возмо\u0301жности",
    "специалист": "специали\u0301ст",
    "специалисты": "специали\u0301сты",
    "специалисту": "специали\u0301сту",
    "приставка": "приста\u0301вка",
    "приставки": "приста\u0301вки",
    "оптоволокну": "оптоволокну\u0301",
    "оптоволокно": "оптоволокно\u0301",
    "терминал": "термина\u0301л",
    "заявка": "зая\u0301вка",
    "заявки": "зая\u0301вки",
    "заявку": "зая\u0301вку",
    "оформляю": "оформля\u0301ю",
    "оформляем": "оформля\u0301ем",
    "оформлена": "офо\u0301рмлена",
    "оформила": "офо\u0301рмила",
    "оформить": "офо\u0301рмить",
    "пересчитаю": "пересчита\u0301ю",
    "секундочку": "секу\u0301ндочку",
    "минутку": "мину\u0301тку",
    "дешевле": "деше\u0301вле",
    "дороже": "доро\u0301же",
    "договор": "догово\u0301р",
    "договора": "догово\u0301ра",
    "договору": "догово\u0301ру",
    "договоре": "догово\u0301ре",
    "звонить": "звони\u0301ть",
    "звонит": "звони\u0301т",
    "позвонить": "позвони\u0301ть",
    "позвонит": "позвони\u0301т",
    "позвоним": "позвони\u0301м",
    "перезвоните": "перезвони\u0301те",
    "квартира": "кварти\u0301ра",
    "квартиры": "кварти\u0301ры",
    "квартире": "кварти\u0301ре",
    "квартиру": "кварти\u0301ру",
    "проспект": "проспе\u0301кт",
    "проспекте": "проспе\u0301кте",
    "проспекту": "проспе\u0301кту",
    "бульвар": "бульва\u0301р",
    "бульваре": "бульва\u0301ре",
    "корпус": "ко\u0301рпус",
    "строение": "строе\u0301ние",
    "оборудование": "обору\u0301дование",
    "оборудования": "обору\u0301дования",
    "кинотеатр": "кинотеа\u0301тр",
    "паспорт": "па\u0301спорт",
    "понадобится": "пона\u0301добится",
    "понадобятся": "пона\u0301добятся",
    "кабинет": "кабине\u0301т",
    "кабинете": "кабине\u0301те",
    "кабинета": "кабине\u0301та",
    "пожалуйста": "пожа\u0301луйста",
    "рублей": "рубле\u0301й",
    "рубля": "рубля\u0301",
    "поняла": "поняла\u0301",
    "удобно": "удо\u0301бно",
    "удобнее": "удо\u0301бнее",
    "договорились": "договори\u0301лись",
    "бесплатно": "беспла\u0301тно",
    "скорость": "ско\u0301рость",
    "скорости": "ско\u0301рости",
    "проверим": "прове\u0301рим",
    "проверю": "прове\u0301рю",
    "проверку": "прове\u0301рку",
    "проверить": "прове\u0301рить",
    "назовите": "назови\u0301те",
    "уточните": "уточни\u0301те",
    "включены": "включены\u0301",
    "автопродление": "автопродле\u0301ние",
    "управляющей": "управля\u0301ющей",
    "компании": "компа\u0301нии",
    "передала": "передала\u0301",
    "записала": "записа\u0301ла",
    "сняла": "сняла\u0301",
    "урежет": "уре\u0301жет",
}

CONTROL_SKYNET_UTTERANCES: tuple[str, ...] = (
    "По ул. Комендантский д. 17 к. 1 подойдёт тариф Хочу СкайНэт 400 Мбит/с за 575 ₽/мес.",
    "На Парашютной ул. д. 18 к. 2 пока нет сведений, оформим запрос на проверку?",
    "В Мурино, б-р Менделеева д. 24 к. 3 дом сейчас готовится к подключению.",
    "В Кудрово, Европейский пр. д. 8 доступны скорости до 1000 Мбит/с.",
    "После акции тариф Т-400 / Т-500 стоит 1 700 ₽/мес помесячно или от 850 ₽/мес по абонементу.",
    "Четыреста, пятьсот или восемьсот мегабит, а также тысяча мегабит в секунду без подвисаний.",
    "Для обычного телевизора есть приставка (TVIP S-705), а мастер приедет с 10 до 12 или к 18 часам.",
    "Если подключить Cudy WR3000 или Eltex NTU-1L, по Wi-Fi 4K пойдёт без проблем.",
    "Секундочку, проверю ваш дом по базе...",
    "Заявка SKY-2026-1042 оформлена: накануне придёт СМС, а пополнение ЛК возможно только безналично.",
)


def _compile_word_map(mapping: dict[str, str]) -> tuple[re.Pattern[str], dict[str, tuple[bool, bool, str]]]:
    pattern = re.compile(
        r"(?<![А-Яа-яЁёA-Za-z])("
        + "|".join(re.escape(w) for w in sorted(mapping, key=len, reverse=True))
        + r")(?![А-Яа-яЁёA-Za-z\u0301])",
        flags=re.I,
    )
    lookup = {
        k.casefold(): (k[0].isupper(), any(c.isupper() for c in k[1:]), v)
        for k, v in mapping.items()
    }
    return pattern, lookup


_TOPO_RE, _TOPO_LOOKUP = _compile_word_map(SPB_TOPONYM_STRESS)
_VOICE6_RE, _VOICE6_LOOKUP = _compile_word_map(VOICE6_STRESS)


def _apply_stress_match(match: re.Match, lookup: dict[str, tuple[bool, bool, str]]) -> str:
    word = match[1]
    proper, mixed_case, stressed = lookup[word.casefold()]
    if proper or mixed_case:
        return stressed
    return stressed[0].upper() + stressed[1:] if word[0].isupper() else stressed.lower()


_SMALL_NOM = (
    "ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять",
    "десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать",
    "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать",
)
_TENS_NOM = (
    "", "", "двадцать", "тридцать", "сорок",
    "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто",
)
_HUNDS_NOM = (
    "", "сто", "двести", "триста", "четыреста",
    "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот",
)

_SMALL_GEN = (
    "ноля", "одного", "двух", "трёх", "четырёх", "пяти", "шести", "семи", "восьми", "девяти",
    "десяти", "одиннадцати", "двенадцати", "тринадцати", "четырнадцати", "пятнадцати",
    "шестнадцати", "семнадцати", "восемнадцати", "девятнадцати",
)
_TENS_GEN = (
    "", "", "двадцати", "тридцати", "сорока",
    "пятидесяти", "шестидесяти", "семидесяти", "восьмидесяти", "девяноста",
)
_HUNDS_GEN = (
    "", "ста", "двухсот", "трёхсот", "четырёхсот",
    "пятисот", "шестисот", "семисот", "восьмисот", "девятисот",
)


def _triplet_to_ru(n: int, *, case: str = "nom", feminine: bool = False) -> str:
    if n == 0:
        return ""
    small = _SMALL_GEN if case == "gen" else _SMALL_NOM
    tens = _TENS_GEN if case == "gen" else _TENS_NOM
    hunds = _HUNDS_GEN if case == "gen" else _HUNDS_NOM

    parts: list[str] = []
    if n >= 100:
        parts.append(hunds[n // 100])
        n %= 100
    if n >= 20:
        parts.append(tens[n // 10])
        n %= 10
    if n > 0:
        if feminine and n == 1:
            parts.append("одной" if case == "gen" else "одна")
        elif feminine and n == 2 and case == "nom":
            parts.append("две")
        else:
            parts.append(small[n])
    return " ".join(p for p in parts if p)


def int_to_ru_words(n: int, *, case: str = "nom", feminine: bool = False) -> str:
    """Convert integer 0..999_999 to Russian cardinal words in nominative/accusative or genitive."""
    if n < 0 or n > 999_999:
        return str(n)
    if n == 0:
        return "ноля" if case == "gen" else "ноль"

    thousands, rem = divmod(n, 1000)
    parts: list[str] = []
    if thousands > 0:
        if case == "gen":
            if thousands == 1:
                parts.append("тысячи")
            else:
                t_words = _triplet_to_ru(thousands, case="gen", feminine=True)
                t_unit = "тысячи" if (thousands % 10 == 1 and thousands % 100 != 11) else "тысяч"
                parts.append(f"{t_words} {t_unit}")
        else:
            if thousands == 1:
                parts.append("тысяча")
            else:
                t_words = _triplet_to_ru(thousands, case="nom", feminine=True)
                t100 = thousands % 100
                t10 = thousands % 10
                if 11 <= t100 <= 14 or t10 not in (1, 2, 3, 4):
                    t_unit = "тысяч"
                elif t10 == 1:
                    t_unit = "тысяча"
                else:
                    t_unit = "тысячи"
                parts.append(f"{t_words} {t_unit}")
    if rem > 0:
        parts.append(_triplet_to_ru(rem, case=case, feminine=feminine))
    return " ".join(p for p in parts if p)


def _int_to_ru_words(n: int) -> str:
    return int_to_ru_words(n, case="nom")


def _int_to_ru_dat(n: int) -> str:
    """Convert 0..59 to Russian dative for clock prepositions like 'к 18 часам'."""
    if n == 1:
        return "одному"
    if n == 2:
        return "двум"
    if n == 3:
        return "трём"
    if n == 4:
        return "четырём"
    return int_to_ru_words(n, case="gen")


def _unit_form(n: int, forms: tuple[str, str, str, str, str], *, case: str = "nom") -> str:
    nom_one, nom_few, nom_many, gen_one, gen_many = forms
    n100 = abs(n) % 100
    n10 = abs(n) % 10
    if case == "gen":
        return gen_one if (n10 == 1 and n100 != 11) else gen_many
    if 11 <= n100 <= 14:
        return nom_many
    if n10 == 1:
        return nom_one
    if 2 <= n10 <= 4:
        return nom_few
    return nom_many


_UNIT_FORMS: dict[str, tuple[tuple[str, str, str, str, str], bool]] = {
    "rub": (("рубль", "рубля", "рублей", "рубля", "рублей"), False),
    "mbps": (("мегабит", "мегабита", "мегабит", "мегабита", "мегабит"), False),
    "gbps": (("гигабит", "гигабита", "гигабит", "гигабита", "гигабит"), False),
    "day": (("день", "дня", "дней", "дня", "дней"), False),
    "month": (("месяц", "месяца", "месяцев", "месяца", "месяцев"), False),
    "hour": (("час", "часа", "часов", "часа", "часов"), False),
    "year": (("год", "года", "лет", "года", "лет"), False),
    "point": (("точка", "точки", "точек", "точки", "точек"), True),
    "room": (("комната", "комнаты", "комнат", "комнаты", "комнат"), True),
    "minute": (("минута", "минуты", "минут", "минуты", "минут"), True),
    "channel": (("канал", "канала", "каналов", "канала", "каналов"), False),
    "person": (("человек", "человека", "человек", "человека", "человек"), False),
    "device": (("устройство", "устройства", "устройств", "устройства", "устройств"), False),
    "percent": (("процент", "процента", "процентов", "процента", "процентов"), False),
}

_UNIT_WORD_TO_KEY: dict[str, str] = {
    "рубль": "rub", "рубля": "rub", "рублей": "rub",
    "мегабит": "mbps", "мегабита": "mbps", "мегабитов": "mbps",
    "гигабит": "gbps", "гигабита": "gbps", "гигабитов": "gbps",
    "день": "day", "дня": "day", "дней": "day",
    "месяц": "month", "месяца": "month", "месяцев": "month",
    "час": "hour", "часа": "hour", "часов": "hour", "часам": "hour",
    "год": "year", "года": "year", "лет": "year",
    "точка": "point", "точки": "point", "точек": "point",
    "комната": "room", "комнаты": "room", "комнат": "room",
    "минута": "minute", "минуты": "minute", "минут": "minute",
    "канал": "channel", "канала": "channel", "каналов": "channel",
    "человек": "person", "человека": "person",
    "устройство": "device", "устройства": "device", "устройств": "device",
    "процент": "percent", "процента": "percent", "процентов": "percent",
}

_DIGIT_WORDS = ("ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")

_MONTH_GEN = {
    1: "января", 2: "февраля", 3: "марта", 4: "апреля", 5: "мая", 6: "июня",
    7: "июля", 8: "августа", 9: "сентября", 10: "октября", 11: "ноября", 12: "декабря",
}
_ORDINAL_DAY_GEN = {
    1: "первого", 2: "второго", 3: "третьего", 4: "четвёртого", 5: "пятого",
    6: "шестого", 7: "седьмого", 8: "восьмого", 9: "девятого", 10: "десятого",
    11: "одиннадцатого", 12: "двенадцатого", 13: "тринадцатого", 14: "четырнадцатого", 15: "пятнадцатого",
    16: "шестнадцатого", 17: "семнадцатого", 18: "восемнадцатого", 19: "девятнадцатого", 20: "двадцатого",
    21: "двадцать первого", 22: "двадцать второго", 23: "двадцать третьего", 24: "двадцать четвёртого",
    25: "двадцать пятого", 26: "двадцать шестого", 27: "двадцать седьмого", 28: "двадцать восьмого",
    29: "двадцать девятого", 30: "тридцатого", 31: "тридцать первого",
}

_GEN_PREP_BEFORE_RE = re.compile(
    r"\b(?:от|до|с|со|из|без|около|вместо|старше|более|больше|меньше|выше|ниже|свыше|дольше|после|для)\s+$",
    flags=re.I,
)
_DAT_PREP_BEFORE_RE = re.compile(r"\b(?:к|ко)\s+$", flags=re.I)

_UNIT_WORDS_ALT = "|".join(sorted(_UNIT_WORD_TO_KEY, key=len, reverse=True))
_NUM_WITH_UNIT_RE = re.compile(rf"\b(\d{{1,6}})\s+({_UNIT_WORDS_ALT})\b", flags=re.I)
_ORDINAL_SUFFIX_RE = re.compile(r"^\s*-(?:я|й|е|го|му|ой|ая|ое|ые|их|ым|ом)\b", flags=re.I)

_STRAND_WORD_PREFIX = {
    4: "четырёхжильн",
    8: "восьмижильн",
}


def _spell_digits_hyphen(digits: str) -> str:
    return "-".join(_DIGIT_WORDS[int(ch)] for ch in digits if ch.isdigit())


def _format_clock_spoken(hour: int, minute: int, *, case: str = "nom") -> str:
    h_word = int_to_ru_words(hour, case=case)
    if minute == 0:
        return h_word
    if minute < 10:
        return f"{h_word} ноль {int_to_ru_words(minute, case=case)}"
    return f"{h_word} {int_to_ru_words(minute, case=case)}"


def _clock_to_words(match: re.Match, full_text: str) -> str:
    hour, minute = int(match[1]), int(match[2])
    before = full_text[:match.start()]
    if _GEN_PREP_BEFORE_RE.search(before):
        spoken = _format_clock_spoken(hour, minute, case="gen")
        return f"{spoken} часов" if minute == 0 else spoken
    if _DAT_PREP_BEFORE_RE.search(before):
        h_dat = _int_to_ru_dat(hour)
        if minute == 0:
            return f"{h_dat} часам"
        return f"{h_dat} {int_to_ru_words(minute, case='gen')}"
    if minute == 0:
        return f"{int_to_ru_words(hour)} {_unit_form(hour, _UNIT_FORMS['hour'][0])}"
    if minute < 10:
        return f"{int_to_ru_words(hour)} ноль {int_to_ru_words(minute)}"
    return f"{int_to_ru_words(hour)} {int_to_ru_words(minute)}"


def _replace_ticket_ids(text: str) -> str:
    out = re.sub(
        r"\b([Нн]омер(?:\s+вашей)?(?:\s+(?:заявки|запроса|обращения))?)\s+(?:SKY|CHK|PLN|B2B|SUP|BIL)-\d{4}-(\d{4})\b",
        lambda m: f"{'Н' if m[1][0].isupper() else 'н'}омер заявки: {_spell_digits_hyphen(m[2])}",
        text,
    )
    out = re.sub(
        r"\bЗаявка\s+(?:SKY|CHK|PLN|B2B|SUP|BIL)-\d{4}-(\d{4})\s+оформлена(?:\s*[:;])?",
        lambda m: f"Заявка оформлена, номер заявки: {_spell_digits_hyphen(m[1])},",
        out,
    )
    out = re.sub(r"(номер заявки:\s*[а-яё-]+),\s*([.,!?])", r"\1\2", out)
    out = re.sub(
        r"\b(Запрос|Обращение)\s+(?:SKY|CHK|PLN|B2B|SUP|BIL)-\d{4}-(\d{4})\b",
        lambda m: f"{m[1]}, номер заявки: {_spell_digits_hyphen(m[2])},",
        out,
    )
    out = re.sub(
        r"\b(?:SKY|CHK|PLN|B2B|SUP|BIL)-\d{4}-(\d{4})\b",
        lambda m: f"номер заявки: {_spell_digits_hyphen(m[1])}",
        out,
    )
    return out


def format_address_colloquial(spoken_address: str) -> str:
    """Strip bookish 'улица'/'д.' and house-number commas for smooth Russian telephony speech."""
    addr = str(spoken_address or "").strip()
    if not addr:
        return addr
    # Strip leading "Улица <Имя>" (not general noun like "Назовите улицу и дом")
    out = re.sub(r"(^|,\s*|\b(?:по|на|в|во|с|к|у)\s+)[Уу]лиц[аеу]\s+(?=[А-ЯЁA-Z0-9])", r"\1", addr)
    # Strip trailing "<Прил>ая/ой/ую улица/улице/улицу" before comma, house number, or end
    out = re.sub(r"\s+улиц[аеу]\b(?=\s*(?:,|д\.|дом|\d|$))", "", out, flags=re.I)
    # Remove "д." abbreviation before house numbers (keep explicit full word "дом" if already present)
    out = re.sub(r"(?:,\s*|\s+)\bд\.\s*(?=\d+[а-яёa-z]?(?:/\d+)?\b)", " ", out, flags=re.I)
    out = re.sub(r"^д\.\s*(?=\d)", "", out, flags=re.I)
    out = strip_house_number_commas(out)
    return " ".join(out.split())


_NON_STREET_BEFORE_NUM = frozenset((
    "здравствуйте", "привет", "ага", "угу", "понял", "поняла", "хорошо", "окей", "ясно",
    "супер", "слушайте", "да", "не", "нет", "давайте", "договорились", "придержите",
    "сегодня", "завтра", "послезавтра", "сейчас", "утром", "днем", "вечером",
    "дом", "корпус", "строение", "этаж", "квартира", "по", "на", "в", "во", "у",
    "к", "ко", "до", "от", "для", "про", "при", "за", "через", "мастер", "визит",
    "запланирован", "оформлена", "адрес", "адресу", "вы", "подключен", "обновила",
    "записала", "записан", "подходит", "подойдет", "удобно", "нормально", "точно", "ладно",
))

_NUM_WORDS_ALT = (
    r"один|одна|два|две|три|четыре|пять|шесть|семь|восемь|девять|десять|"
    r"одиннадцать|двенадцать|тринадцать|четырнадцать|пятнадцать|"
    r"шестнадцать|семнадцать|восемнадцать|девятнадцать|двадцать|"
    r"тридцать|сорок|пятьдесят|шестьдесят|семьдесят|восемьдесят|девяносто|сто"
)
_HOUSE_NUM_START = rf"(?:\d+[а-яёa-z]?(?:/\d+)?|(?:{_NUM_WORDS_ALT})\b)"
_HOUSE_COMMA_RE = re.compile(rf"\b([а-яё-]{{3,}}),\s+(?={_HOUSE_NUM_START})", re.I)

_OPENER_PERIOD_RE = re.compile(
    r"^(Здравствуйте|Хорошо|Поняла|Понял|Ага|Угу|Ясно|Окей|Отлично|Давайте|Конечно|Готово|Договорились|Тогда|Всё|Да|Да-да)\.\s+(.+)$"
)
_LOWERCASE_AFTER_OPENER = frozenset((
    "а", "и", "но", "да", "нет", "не", "на", "по", "к", "в", "во", "с", "со", "от", "до", "для", "из", "за",
    "сегодня", "завтра", "послезавтра", "сейчас", "тогда", "там", "тут", "здесь", "куда", "когда", "как", "какой",
    "сколько", "у", "уже", "если", "это", "этот", "эта", "всё", "все", "мы", "вы", "он", "она", "они", "ваш",
    "наш", "можно", "нужно", "надо", "подойдёт", "подойдет", "получится", "удобно", "нормально", "назовите",
    "уточните", "подскажите", "проверим", "проверю", "оформлять", "оформить", "оформляем", "бронь", "заявку",
    "роутер", "кабель", "тариф", "подключение", "дом", "адрес", "мастер", "расчёт",
))
_STMT_Q_SPLIT_RE = re.compile(
    r"^((?:(?:Ага|Угу|Поняла|Понял|Хорошо|Окей|Ясно|Отлично|Давайте|Тогда|Да),\s+)?[^?.!]+?\S+\s+\S+),\s+"
    r"((?:подойд\w*|удобно(?:\s+будет)?|нормально|получится|оформ\w*|проверим[^?.!]*|или\s+проверим[^?.!]*|"
    r"что\s+скаж\w*|как\s+лучше|всё\s+верно)[^?.!]*\?)$",
    re.I,
)


def strip_house_number_commas(text: str) -> str:
    """Remove commas directly before house numbers (digits or spoken Russian words)."""
    def _drop_if_street(m: re.Match) -> str:
        w = m.group(1)
        if w.casefold().replace("ё", "е") in _NON_STREET_BEFORE_NUM:
            return m.group(0)
        return w + " "

    return _HOUSE_COMMA_RE.sub(_drop_if_street, text)


def format_russian_prosody_punctuation(text: str) -> str:
    """Apply the unified 6-rule Russian punctuation contract for natural pauses and questions."""
    s = " ".join(str(text or "").replace("\n", " ").split())
    s = re.sub(r"[*_`#]+", "", s).strip()
    if not s:
        return ""

    # Rule A: calm punctuation without !, —, «», (), ...
    s = s.replace("«", "").replace("»", "")
    s = re.sub(r"\(([^()]+)\)", lambda m: f", {m.group(1).strip()},", s)
    s = s.replace("!", ".")
    s = re.sub(r"\s+[—–]\s+", ", ", s)
    s = re.sub(r"(?:\.\.\.|…)(?=\s+\S)", ", ", s)
    s = re.sub(r"\.\.\.|…", ".", s)
    s = re.sub(r",\s*,+", ", ", s)
    s = re.sub(r"\.\s*\.+", ".", s)

    # Rule B: short openers take comma, never period
    m_open = _OPENER_PERIOD_RE.match(s)
    if m_open:
        opener, rest = m_open.group(1), m_open.group(2).strip()
        first_tok = re.split(r"[\s,?!.]+", rest, maxsplit=1)[0].casefold()
        if first_tok in _LOWERCASE_AFTER_OPENER and rest:
            rest = rest[0].lower() + rest[1:]
        s = f"{opener}, {rest}"

    # Rule C: no comma directly before house number
    s = strip_house_number_commas(s)

    # Rules D & E: sentence-level question splitting (statement before question -> period)
    parts = re.split(r"(?<=[.?!])\s+", s)
    rebuilt: list[str] = []
    for sent in parts:
        chunk = sent.strip()
        if not chunk:
            continue
        if not chunk.endswith("?"):
            rebuilt.append(chunk)
            continue
        low_c = chunk.casefold()
        if not low_c.endswith((", да?", ", верно?", ", всё верно?", ", все верно?", ", правильно?", ", ладно?")):
            m_st = _STMT_Q_SPLIT_RE.match(chunk)
            if m_st:
                left = m_st.group(1).strip()
                right = m_st.group(2).strip()
                if not re.search(r"\b(?:куда|какой|какое|сколько|где)\b", left.casefold()):
                    right = (right[0].upper() + right[1:]) if right else right
                    rebuilt.append(f"{left}.")
                    rebuilt.append(right)
                    continue
        rebuilt.append(chunk)
    s = " ".join(rebuilt)

    # Rule F: comma before 'пожалуйста' and period before farewell
    s = re.sub(r"([^,\s.?!])\s+(пожа\u0301?луйста)\b", r"\1, \2", s, flags=re.I)
    s = re.sub(
        r"[,;]\s*(до\s+(?:встречи|свидания)|хорошего\s+дня)",
        lambda m: f". {m.group(1)[0].upper()}{m.group(1)[1:].lower()}",
        s,
        flags=re.I,
    )
    s = re.sub(r"(до\s+(?:встречи|свидания)|хорошего\s+дня)$", r"\1.", s, flags=re.I)
    s = re.sub(r"\s+([.,!?;:])", r"\1", s)
    s = re.sub(r"(?:,\s*){2,}", ", ", s)
    s = re.sub(r",\s*([.!?])", r"\1", s)
    s = re.sub(r"\.\s*\.+", ".", s)
    return " ".join(s.split()).strip(" ,")


def _expand_numbers_to_ru_words(text: str) -> str:
    """Convert numbers, time intervals, dates, and telecom units into Russian spoken words with case agreement."""
    out = text

    # 8-жильный / 4-жильный cables
    out = re.sub(
        r"\b([48])-?жильн([а-яё]+)\b",
        lambda m: f"{_STRAND_WORD_PREFIX[int(m[1])]}{m[2]}",
        out,
        flags=re.I,
    )

    # Clock intervals like "с 13:00–17:00" or "10:00–13:00"
    def _clock_range_repl(m: re.Match) -> str:
        prefix = m.group(1) or ""
        h1, m1, h2, m2 = int(m[2]), int(m[3]), int(m[4]), int(m[5])
        s1 = _format_clock_spoken(h1, m1, case="gen")
        s2 = _format_clock_spoken(h2, m2, case="gen")
        lead = prefix if prefix else "с "
        return f"{lead}{s1} до {s2}"

    out = re.sub(
        r"(\bс\s+)?(?<![\w:])([01]?\d|2[0-3]):([0-5]\d)\s*[–—-]\s*([01]?\d|2[0-3]):([0-5]\d)(?![\w:])",
        _clock_range_repl,
        out,
        flags=re.I,
    )

    # Single clocks like "18:00" or "16:30"
    out = re.sub(
        r"(?<![\w:])([01]?\d|2[0-3]):([0-5]\d)(?![\w:])",
        lambda m: _clock_to_words(m, out),
        out,
    )

    # Dates like "29.11" (day.month)
    def _date_repl(m: re.Match) -> str:
        day, mon = int(m[1]), int(m[2])
        if 1 <= day <= 31 and 1 <= mon <= 12:
            return f"{_ORDINAL_DAY_GEN[day]} {_MONTH_GEN[mon]}"
        return m.group(0)

    out = re.sub(r"\b(\d{1,2})\.(\d{2})(?!\.\d|\d)\b", _date_repl, out)

    # Small day/month ranges like "1–2 дня" or "1-2 дня"
    out = re.sub(
        r"\b(1)\s*[–—-]\s*(2)\s+(дня|месяца|точки)\b",
        lambda m: (
            f"{'одна' if m[3].lower() == 'точки' else 'один'}-"
            f"{'две' if m[3].lower() == 'точки' else 'два'} {m[3].lower()}"
        ),
        out,
        flags=re.I,
    )

    # Numeric ranges like "400–1000 мегабит" / "100–120 дней"
    def _num_range_repl(m: re.Match) -> str:
        n1, n2, unit_raw = int(m[1]), int(m[2]), m[3]
        unit_key = _UNIT_WORD_TO_KEY.get(unit_raw.casefold())
        fem = _UNIT_FORMS[unit_key][1] if unit_key else False
        w1 = int_to_ru_words(n1, case="gen", feminine=fem)
        w2 = int_to_ru_words(n2, case="gen", feminine=fem)
        unit_spoken = _unit_form(n2, _UNIT_FORMS[unit_key][0], case="gen") if unit_key else unit_raw
        return f"от {w1} до {w2} {unit_spoken}"

    out = re.sub(
        rf"(?<!\d)(\d{{1,6}})\s*[–—-]\s*(\d{{1,6}})\s+({_UNIT_WORDS_ALT})\b",
        _num_range_repl,
        out,
        flags=re.I,
    )

    # Number + unit with preposition-aware case and gender agreement
    def _num_unit_repl(m: re.Match) -> str:
        val = int(m[1])
        unit_raw = m[2]
        unit_key = _UNIT_WORD_TO_KEY.get(unit_raw.casefold())
        if not unit_key:
            return m.group(0)
        forms, fem = _UNIT_FORMS[unit_key]
        before = out[:m.start()]
        if _DAT_PREP_BEFORE_RE.search(before) and unit_key == "hour":
            return f"{_int_to_ru_dat(val)} часам"
        case = "gen" if _GEN_PREP_BEFORE_RE.search(before) else "nom"
        return f"{int_to_ru_words(val, case=case, feminine=fem)} {_unit_form(val, forms, case=case)}"

    # Replace iteratively right-to-left or using fresh match indices safely via callback with match.string
    def _num_unit_sub(src: str) -> str:
        res: list[str] = []
        last = 0
        for m in _NUM_WITH_UNIT_RE.finditer(src):
            res.append(src[last:m.start()])
            val = int(m[1])
            unit_raw = m[2]
            unit_key = _UNIT_WORD_TO_KEY[unit_raw.casefold()]
            forms, fem = _UNIT_FORMS[unit_key]
            before = src[:m.start()]
            if _DAT_PREP_BEFORE_RE.search(before) and unit_key == "hour":
                res.append(f"{_int_to_ru_dat(val)} часам")
            else:
                case = "gen" if _GEN_PREP_BEFORE_RE.search(before) else "nom"
                res.append(f"{int_to_ru_words(val, case=case, feminine=fem)} {_unit_form(val, forms, case=case)}")
            last = m.end()
        res.append(src[last:])
        return "".join(res)

    out = _num_unit_sub(out)

    # Remaining standalone numbers 0..999_999 (skip ordinals with -й/-я and long phone-like 7+ digit sequences)
    def _standalone_num_sub(src: str) -> str:
        res: list[str] = []
        last = 0
        for m in re.finditer(r"(?<!\d)(\d{1,6})(?!\d)", src):
            res.append(src[last:m.start()])
            after = src[m.end():]
            before = src[:m.start()]
            if _ORDINAL_SUFFIX_RE.match(after) or re.search(r"(?:\+\s*|\d-)$", before) or after.startswith("-"):
                res.append(m.group(0))
            else:
                val = int(m[1])
                if _DAT_PREP_BEFORE_RE.search(before):
                    res.append(_int_to_ru_dat(val))
                elif _GEN_PREP_BEFORE_RE.search(before):
                    res.append(int_to_ru_words(val, case="gen"))
                else:
                    res.append(int_to_ru_words(val, case="nom"))
            last = m.end()
        res.append(src[last:])
        return "".join(res)

    out = _standalone_num_sub(out)

    # Split attached letter suffix in flats/houses like "42а" -> "сорок два а" if digits already expanded or before
    return out


def normalize_for_tts(
    text: str,
    *,
    add_stress: bool = True,
    toponyms_only: bool = True,
    voice6_tuning: bool = False,
    tune_pauses: bool = True,
) -> str:
    """Clean markdown/model codes, expand addresses/numbers/tickets to Russian words, apply 6 prosody rules & stress."""
    out = " ".join(str(text or "").split())
    if not out:
        return ""

    out = re.sub(r"[*_`#]+", "", out)
    out = BANNED_MODEL_CODES_RE.sub("", out)
    out = re.sub(r"\(\s*\)", "", out)

    # Ticket IDs (without SKY/CHK prefix or year) & tariff codes
    out = _replace_ticket_ids(out)
    out = re.sub(r"\b([ТT])[- ](\d{2,4})\s*/\s*([ТT])[- ](\d{2,4})\b", r"Тэ \2 или Тэ \4", out)
    out = re.sub(r"\b([ТT])[- ](\d{2,4})\b", r"Тэ \2", out)

    # Collapse spaced thousands (e.g., "1 700" -> "1700")
    out = re.sub(r"(?<!\d)(\d{1,3})\s+(\d{3})(?!\d)", r"\1\2", out)

    # Slashes between numeric options (e.g. "30/90" -> "30 или 90", "3/6/12" -> "3, 6 или 12")
    out = re.sub(
        r"\b(\d{1,4})\s*/\s*(\d{1,4})\s*/\s*(\d{1,4})\b(?=\s*(?:дн|мес|₽|руб|Мбит|Гбит))",
        r"\1, \2 или \3",
        out,
        flags=re.I,
    )
    out = re.sub(r"\b(\d{1,4})\s*/\s*(\d{1,4})\b(?=\s*(?:дн|мес|₽|руб|Мбит|Гбит))", r"\1 или \2", out, flags=re.I)

    # Telecom acronyms and brands
    out = re.sub(r"\b(?:SkyNet|СкайНэт)\b", "Скайнэт", out, flags=re.I)
    out = re.sub(r"\bWi[\s-]*Fi\b", "Вай-Фай", out, flags=re.I)
    out = re.sub(r"\bGPON\b", "джи-пон", out, flags=re.I)
    out = re.sub(r"\bPON\b", "пон", out, flags=re.I)
    out = re.sub(r"\bSmart\s*TV\b", "Смарт ТВ", out, flags=re.I)
    out = re.sub(r"\bMesh\b", "меш", out, flags=re.I)
    out = re.sub(r"\bPro\b", "Про", out, flags=re.I)
    out = re.sub(r"\bIP\b", "ай-пи", out)
    out = re.sub(r"\b4[KК]\b", "четыре ка", out)
    out = re.sub(r"\bHD\b", "эйч-ди", out)
    out = re.sub(r"\bB2B\b", "би-ту-би", out, flags=re.I)
    out = re.sub(r"\bСМС\b", "эс-эм-эс", out)
    out = re.sub(r"\bЛК\b", "личного кабинета", out)
    out = re.sub(r"\bСПб\b", "Санкт-Петербург", out)
    out = re.sub(r"\bВ\.О\.", "Васильевского острова", out)
    out = re.sub(r"\bП\.С\.", "Петроградской стороны", out)

    # Units & currency BEFORE word expansion so _NUM_WITH_UNIT_RE agrees cases & genders
    out = re.sub(r"\bМбит/с(?:ек)?\b", "мегабит в секунду", out, flags=re.I)
    out = re.sub(r"\bГбит/с(?:ек)?\b", "гигабит в секунду", out, flags=re.I)
    out = re.sub(
        r"(\d+)\s*₽\s*/\s*мес(?:\.(?!\s+[А-ЯЁ]|$))?",
        lambda m: f"{m[1]} {_unit_form(int(m[1]), _UNIT_FORMS['rub'][0])} в месяц",
        out,
    )
    out = re.sub(
        r"(\d+)\s*(?:₽|руб(?:\.(?!\s+[А-ЯЁ]|$))?(?![а-яёa-z]))",
        lambda m: f"{m[1]} {_unit_form(int(m[1]), _UNIT_FORMS['rub'][0])}",
        out,
        flags=re.I,
    )
    out = re.sub(
        r"\b(\d+)\s*дн(?:\.(?!\s+[А-ЯЁ]|$)|(?![а-яё]))",
        lambda m: f"{m[1]} {_unit_form(int(m[1]), _UNIT_FORMS['day'][0])}",
        out,
    )
    out = re.sub(
        r"\b(\d+)\s*мес(?:\.(?!\s+[А-ЯЁ]|$)|(?![а-яё]))",
        lambda m: f"{m[1]} {_unit_form(int(m[1]), _UNIT_FORMS['month'][0])}",
        out,
    )
    out = re.sub(r"\b(\d+)\s*чел(?:\.(?!\s+[А-ЯЁ]|$)|(?![а-яё]))", r"\1 человек", out)
    out = re.sub(
        r"\b(\d+)\s*комн(?:\.(?!\s+[А-ЯЁ]|$)|(?![а-яё]))",
        lambda m: f"{m[1]} {_unit_form(int(m[1]), _UNIT_FORMS['room'][0])}",
        out,
    )

    # Address abbreviations -> colloquial spoken street/house format
    out = re.sub(r"\bул\.\s*", "улица ", out, flags=re.I)
    out = re.sub(r"\bпр(?:-к?т)?\.\s*", "проспект ", out, flags=re.I)
    out = re.sub(r"\bб-р\.?\s*", "бульвар ", out, flags=re.I)
    out = re.sub(r"\bнаб\.\s*", "набережная ", out, flags=re.I)
    out = re.sub(r"\bпер\.\s*", "переулок ", out, flags=re.I)
    out = re.sub(r"\bш\.\s*", "шоссе ", out, flags=re.I)
    out = re.sub(r"\bпл\.\s*", "площадь ", out, flags=re.I)
    out = re.sub(r"\bпос\.\s*", "посёлок ", out, flags=re.I)
    out = re.sub(r"\bд\.\s*(\d+[а-яa-z]?)\s*/\s*(\d+[а-яa-z]?)", r"\1 дробь \2", out, flags=re.I)
    out = re.sub(r"\b(?:корп\.?|к\.)\s*(\d+[а-яa-z]?)\b", r"корпус \1", out, flags=re.I)
    out = re.sub(
        r"\b((?:д\.\s*)?\d+[а-яa-z]?(?:,\s*|\s+))к\s+(\d+[а-яa-z]?)\b",
        r"\1корпус \2",
        out,
        flags=re.I,
    )
    out = re.sub(r"\b(?:стр\.|с\.)\s*(\d+[а-яa-z]?)\b", r"строение \1", out, flags=re.I)
    out = re.sub(r"\bлит\.\s*([а-яa-z])\b", r"литера \1", out, flags=re.I)
    out = re.sub(r"\bэт\.\s*(\d+)", r"этаж \1", out, flags=re.I)
    out = re.sub(r"\bкв\.\s*(\d+[а-яa-z]?)", r"квартира \1", out, flags=re.I)
    out = format_address_colloquial(out)
    # House fractions without "д.": 15/2 -> 15 дробь 2
    out = re.sub(r"(?<!\d)(\d{1,4})\s*/\s*(\d{1,4})(?!\d)", r"\1 дробь \2", out)
    # Split attached letter in house/flat like "42а" -> "42 а"
    out = re.sub(r"\b(\d{1,4})([а-я])\b", r"\1 \2", out, flags=re.I)

    # Expand remaining numbers/dates/clocks to Russian words
    out = _expand_numbers_to_ru_words(out)

    # Clean commas around house/corpus/building/flat and apply 6 prosody rules
    if tune_pauses:
        out = re.sub(
            rf"\b({_NUM_WORDS_ALT})\s+(?=(?:корпус|строение|литера|квартира|этаж)\s+(?:{_NUM_WORDS_ALT}|[А-ЯЁA-Z]))",
            r"\1, ",
            out,
            flags=re.I,
        )
        out = format_russian_prosody_punctuation(out)
    else:
        out = strip_house_number_commas(out)

    if add_stress:
        out = _TOPO_RE.sub(lambda m: _apply_stress_match(m, _TOPO_LOOKUP), out)
        if voice6_tuning or not toponyms_only:
            out = _VOICE6_RE.sub(lambda m: _apply_stress_match(m, _VOICE6_LOOKUP), out)

    return " ".join(out.split())
