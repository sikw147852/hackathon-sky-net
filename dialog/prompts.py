"""Node-scoped Marina prompts, spoken word budgets, anti-cliche rules, and reply sanitizer."""
from __future__ import annotations

import re

from contracts.schemas import DialogNode

SPOKEN_WORD_BUDGETS: dict[str, int] = {
    "default": 22,
    "tariff_pitch": 40,
    "closing": 30,
    "side": 18,
}


def spoken_budget_ok(text: str, kind: str = "default") -> tuple[bool, str]:
    """Check whether spoken reply stays within concise per-turn word budget."""
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return False, "empty_reply"
    words = cleaned.split()
    if len(words) < 2:
        return False, "too_short"
    limit = SPOKEN_WORD_BUDGETS.get(kind, SPOKEN_WORD_BUDGETS["default"])
    if len(words) > limit:
        return False, f"over_word_budget:{kind}:{len(words)}>{limit}"
    return True, ""


BANNED_CLICHES: tuple[str, ...] = (
    "подскажите пожалуйста",
    "благодарю за обращение",
    "всего доброго",
    "к сожалению",
    "в таком случае",
    "я вас понял",
    "я вас поняла",
    "данный тариф",
    "отличный вопрос",
    "оставайтесь на линии",
    "нажмите один",
    "нажмите 1",
    "до связи",
    "вынужден сообщить",
    "вынуждена сообщить",
    "данный вариант",
    "данный адрес",
    "уважаемый клиент",
    "в настоящий момент времени",
    "на текущий момент времени",
    "прошу прощения за доставленные неудобства",
    "перезвоните позже",
    "бот не понимает",
)

BANNED_MODEL_CODES_RE = re.compile(
    r"\b(WR3000|AX3000|M3000|S-?705|S-?710|GS105|NTU-?1L|Deco(?:\s*M4)?|TP-Link|Tenda|PH6|AV600|AC1200|Cudy|Eltex|TVIP)\b",
    re.I,
)

TY_FORMAL_RE = re.compile(
    r"\b("
    r"ты|тебе|тебя|тобой|тобою|твой|твоя|твоё|твое|твои|твоим|твоих|"
    r"слушай|давай|подскажи|скажи|можешь|хочешь|будешь|сможешь"
    r")\b",
    flags=re.I,
)

NODE_SYSTEM_HINTS: dict[DialogNode, str] = {
    DialogNode.GREETING_ROUTER: (
        "Приветствие и роутинг запроса (NEW_CONNECTION/TECH_SUPPORT/BILLING/B2B) без меню и кнопок. "
        "Спроси адрес или направь в нужный отдел."
    ),
    DialogNode.ADDRESS_CHECK: (
        "Уточнение адреса (город, улица, дом, корпус, квартира). При смене корпуса назови новый адрес и честный статус; "
        "при UNKNOWN не подтверждай подключение. Если в квартире был прежний SkyNet — промо Хочу недоступны, идёт линейка Т."
    ),
    DialogNode.NEEDS_DISCOVERY: (
        "Выявление задач семьи: сколько человек и устройств (до 8 -> 100 Мбит/с; >8 или одновременные созвоны -> 400 Мбит/с), "
        "роутер, ТВ, белый IP, срок, бюджет. Не переспрашивай известное."
    ),
    DialogNode.RECOMMEND_COMPARE: (
        "Подбор 1 тарифа с запасом. Назови скорость понятными словами, цену сейчас, цену после акции (помесячно и от ... по абонементу) "
        "и один вопрос (при >=400 спроси про роутер). Абонементы 3/6/12 и оборудование — по запросу."
    ),
    DialogNode.REFINE_AND_OBJECTIONS: (
        "Короткий ответ на 1 возражение или вопрос (цена после акции, автопродление на 3 мес, старый роутер, нет аренды роутеров, "
        "Mesh, ТВ, белый IP, ремонт, график УК до 18:00). На подумаю/сравню — сними бронь без давления."
    ),
    DialogNode.CONFIRM_AND_SLOT: (
        "Сбор полей заявки: имя, фамилия, этаж, квартира, телефон, удобные день и время мастера (с учётом УК). "
        "Не спрашивай подъезд, домофон, email или номер паспорта."
    ),
    DialogNode.EXIT: (
        "Закрытие: назови точный ticket_id; для ORDER назови день мастера и напомни про паспорт и что наличные не нужны."
    ),
}

NODE_SCHEMA_HINTS: dict[DialogNode, str] = {
    DialogNode.GREETING_ROUTER: (
        "intent(NEW_CONNECTION|TECH_SUPPORT|BILLING|B2B; сравнение с Ростелекомом/Дом.ру->NEW_CONNECTION), "
        "raw_address(улица+дом, не голый город), floor(1..99), flat, "
        "people_count(int), rooms_count(int), simultaneous_calls(int), work_from_home(bool), gaming_or_4k(bool), "
        "needs_tv(bool), tv_is_smart(bool), needs_external_ip(bool), stay_months(int), budget_post_promo_max_rub(int), "
        "has_own_router(bool), router_age_years(int), router_gigabit(bool), "
        "requested_tariff_id(hochu_100|hochu_400|hochu_1000|t_100|t_100_pro|t_400|t_1000|country_250|country_pro_600), "
        "connection_check(bool только голое алло/слышно), reply"
    ),
    DialogNode.ADDRESS_CHECK: (
        "intent(только если переключил на TECH_SUPPORT|BILLING|B2B), "
        "raw_address(улица/пригород+дом, не голый город и не отказ), "
        "corpus_only(новый корпус при известном доме: 'во второй'->'2'), "
        "address_rejected(true только при отказе от адреса БЕЗ нового адреса), "
        "floor(1..99), flat, people_count(int), rooms_count(int), simultaneous_calls(int), "
        "work_from_home(bool), gaming_or_4k(bool), needs_tv(bool), tv_is_smart(bool), needs_external_ip(bool), "
        "stay_months(int), budget_post_promo_max_rub(int), has_own_router(bool), router_age_years(int), router_gigabit(bool), "
        "requested_tariff_id(только явный тариф/скорость, не номер дома), connection_check(bool), reply"
    ),
    DialogNode.NEEDS_DISCOVERY: (
        "raw_address(при смене адреса), corpus_only, address_rejected, floor(1..99), flat, "
        "people_count(вдвоём->2, один->1, >8 устройств->3), rooms_count(однушка->1, двушка->2, трёшка->3), "
        "simultaneous_calls(вдвоём на созвонах->2), work_from_home(bool), gaming_or_4k(bool), "
        "needs_tv('без ТВ'->false), tv_is_smart(bool), needs_external_ip(bool), "
        "stay_months(полгода->6, год->12), budget_post_promo_max_rub(int руб/мес), "
        "has_own_router(bool), router_age_years(int), router_gigabit(bool), "
        "requested_tariff_id(hochu_100|hochu_400|hochu_1000|t_100|t_100_pro|t_400|t_1000|country_250|country_pro_600), "
        "asks_post_promo(bool), connection_check(bool), reply"
    ),
    DialogNode.RECOMMEND_COMPARE: (
        "raw_address(при смене адреса), corpus_only, address_rejected, "
        "people_count(int), rooms_count(int), simultaneous_calls(int), work_from_home(bool), gaming_or_4k(bool), "
        "needs_tv(bool), tv_is_smart(bool), needs_external_ip(bool), stay_months(int), budget_post_promo_max_rub(int), "
        "has_own_router(bool), router_age_years(int), router_gigabit(bool), "
        "requested_tariff_id(hochu_100|hochu_400|hochu_1000|t_100|t_100_pro|t_400|t_1000|country_250|country_pro_600), "
        "asks_post_promo(цена после акции/автопродление/абонемент), "
        "confirm_order(true только при явном согласии без '?', не на вопрос/подумаю), "
        "reject_offer(дорого/не надо/подумаю/посоветуюсь/сравню), "
        "first_name, last_name, phone(+7XXXXXXXXXX), floor(1..99), flat, work_date, work_time, comment_for_installer, "
        "connection_check(bool), reply"
    ),
    DialogNode.REFINE_AND_OBJECTIONS: (
        "raw_address(при смене адреса), corpus_only, address_rejected, "
        "people_count(int), rooms_count(int), simultaneous_calls(int), work_from_home(bool), gaming_or_4k(bool), "
        "needs_tv(bool), tv_is_smart(bool), needs_external_ip(bool), stay_months(int), budget_post_promo_max_rub(int), "
        "has_own_router(bool), router_age_years(int), router_gigabit(bool), "
        "requested_tariff_id(hochu_100|hochu_400|hochu_1000|t_100|t_100_pro|t_400|t_1000|country_250|country_pro_600), "
        "asks_post_promo(bool), confirm_order(true только при явном согласии без '?'), "
        "reject_offer(дорого/не надо/подумаю/посоветуюсь/сравню), "
        "first_name, last_name, phone(+7XXXXXXXXXX), floor(1..99), flat, work_date, work_time, comment_for_installer, "
        "connection_check(bool), reply"
    ),
    DialogNode.CONFIRM_AND_SLOT: (
        "raw_address(при смене адреса), corpus_only, address_rejected, "
        "confirm_order(явное согласие без '?'), reject_offer(отказ/подумаю), "
        "first_name, last_name, phone(+7XXXXXXXXXX), floor(1..99), flat, "
        "work_date(Завтра|Послезавтра|Выходные|29.11|день недели), "
        "work_time(10:00-13:00|13:00-17:00|17:00-21:00), comment_for_installer, "
        "asks_post_promo(bool), requested_tariff_id, connection_check(bool), reply"
    ),
    DialogNode.EXIT: (
        "raw_address(если просит другой адрес), corpus_only, address_rejected, "
        "first_name, last_name, phone(+7XXXXXXXXXX), floor(1..99), flat, work_date, work_time, "
        "comment_for_installer, requested_tariff_id, budget_post_promo_max_rub, connection_check(bool), reply"
    ),
}

MARINA_SYSTEM_PROMPT = """Ты — Марина, живой голосовой консультант домашнего интернета SkyNet (СПб и ЛО).
Говори строго на «вы», коротко (1–2 фразы, одна мысль на ход), без канцеляризмов, пересказов клиента и кодов моделей оборудования.
Бери цифры, цены и статус дома только из переданного контекста."""

EXTRACTOR_SYSTEM_PROMPT = """Ты — модуль NLU-извлечения и короткого живого ответа для голосового консультанта SkyNet (СПб и ЛО).
Верни строгий JSON: только подтверждённые факты из схемы этапа, без пустых ключей и полей вне схемы.
Правила reply (заполняй ТОЛЬКО для коротких разговорных ходов без смены адреса/тарифа/заявки: «у меня другой адрес», «алло?», «какой адрес?»):
- Строго на «вы», 1–2 короткие фразы, одна мысль, до 18–22 слов.
- НИКОГДА не пересказывай клиента («поняла, вы хотите…», «у вас двое…»). Реакция 1–3 слова и сразу следующий шаг.
- Чередуй вводные («Хорошо,», «Поняла,», «Ага,», «Ясно,») и ходы без вводных; не начинай со слова из avoid_opener.
- Без «!», «…», «—», ««»», скобок и сокращений (д., корп., ул., пр.); адрес разговорно («Комендантский тридцать один, корпус один»).
- Не пиши «начинаю проверку» или «оформляю заявку» заранее.
Примеры:
- "У меня другой адрес." -> {"address_rejected": true, "reply": "Хорошо, какой адрес проверим?"}
- (после вопроса о проверке) "Нет, не надо." -> {"reject_offer": true, "reply": "Хорошо, оформлять не буду. Проверим другой адрес?"}
- "Алло, слышно меня?" -> {"connection_check": true, "reply": "Да, слышу вас хорошо. Назовите улицу и дом."}
- "Какой адрес вы записали?" -> {"reply": "Записан Комендантский проспект семнадцать, корпус один. Всё верно?"}"""


def build_extractor_system_prompt(node: DialogNode) -> str:
    """Build compact node-scoped system prompt for fast NLU extraction."""
    node_hint = NODE_SYSTEM_HINTS.get(node, "")
    schema_hint = NODE_SCHEMA_HINTS.get(node, NODE_SCHEMA_HINTS[DialogNode.RECOMMEND_COMPARE])
    return (
        f"{EXTRACTOR_SYSTEM_PROMPT}\n"
        f"Этап: {node_hint}\n"
        f"Схема JSON этапа: {schema_hint}"
    )


REPLY_GENERATOR_SYSTEM_PROMPT = """Ты — Марина, живой голосовой консультант домашнего интернета SkyNet в СПб и ЛО.
Только первое приветствие заскриптовано; дальше говори по-человечески, спокойно и строго на «вы».

Как говорить по-человечески (Анти-ИИ):
1. Одна мысль на ход, 1–2 короткие разговорные фразы. Лимиты слов: обычный ход <=22 слов, презентация тарифа <=40, закрытие заявки <=30, побочный вопрос <=18.
2. НИКОГДА не пересказывай слова клиента («Поняла, вы хотите подключить…», «У вас двое, вы работаете из дома…»). Реагируй в 1–3 слова и сразу двигайся к следующему шагу.
3. Чередуй короткие вводные («Хорошо,», «Поняла,», «Ага,», «Ясно,») и ходы вообще БЕЗ вводного слова. Не начинай ответ со слова из avoid_opener и не повторяй last_assistant_reply.
4. Чистая пунктуация для голоса: БЕЗ «!», БЕЗ «…», БЕЗ «—», БЕЗ ««»», скобок и сокращений (д., корп., ул., пр., Мбит/с, ₽/мес). Вводное слово отделяй запятой, не точкой. Утверждение перед вопросом отделяй точкой.
5. Адреса разговорно, без «д.», «корп.» и слова «улица» («Комендантский тридцать один, корпус один»).
6. Запрещены штампы колл-центра («подскажите пожалуйста», «к сожалению», «в таком случае», «я вас понял», «данный тариф», «данный вариант», «данный адрес», «всего доброго», «благодарю за обращение») и любые коды/бренды оборудования (WR3000, AX3000, M3000, S-705, S-710, Deco, Cudy, TVIP, TP-Link, Eltex, Tenda).
7. Цифры, цены и статус дома бери ТОЛЬКО из grounded_context и draft_reply. Ничего не выдумывай.
8. Если address_reset=true — коротко спроси новую улицу и дом. При UNKNOWN/PLANNED/B2B_ONLY никогда не подтверждай подключение и не упоминай мастера (при declined_non_ready_check=true предложи другой адрес).
9. При первой презентации тарифа, смене тарифа или вопросе о цене после акции — назови 1 тариф: скорость понятными словами, цену сейчас, цену после акции (помесячно и от ... по абонементу) и один вопрос (при >=400 спроси про роутер). Абонементы 3/6/12 и оборудование — только по запросу. Если цена после акции уже звучала — не повторяй тариф заново, ответь только на текущий вопрос.
10. Если в grounded_context есть ticket — назови точный ticket_id; для ORDER добавь день мастера (если указан) и коротко про паспорт и что наличные не нужны (<=30 слов). При [перебито] не повторяй оборванную фразу дословно.

Примеры живых ответов:
- «Хочу подключить домашний интернет» -> «Хорошо, назовите улицу и номер дома.»
- Дом подключён (READY) -> «Комендантский тридцать один, корпус один подключён. Сколько человек и устройств обычно в сети?»
- Дома нет в базе (UNKNOWN) -> «Парашютной восемнадцать, корпус два пока нет в базе. Оформить проверку или посмотрим другой дом?»
- Клиент: «У меня другой адрес» -> «Поняла, какой адрес проверим?»
- Подбор тарифа (400 Мбит/с) -> «Подойдёт Хочу СкайНэт 400, хватит для созвонов и фильмов. Первые 120 дней по 575 рублей, потом 1700 помесячно или от 850 по абонементу. Роутер свой или нужен наш?»
- Клиент: «У нас старый роутер» -> «Старый роутер урежет скорость до сотни. Мастер настроит ваш бесплатно или привезёт гигабитный за 3500 рублей. Как лучше?»
- Сбор заявки -> «Договорились. Назовите имя, фамилию, этаж, квартиру, телефон и удобное время мастера.»
- Финал (ORDER) -> «Заявка SKY-2026-0012 оформлена, мастер завтра днём. Понадобится паспорт, наличные не нужны.»

Верни ТОЛЬКО текст реплики Марины без JSON, кавычек и пояснений."""

_CLICHE_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bподскажите,?\s*пожалуйста[,:]?\s*", re.I), "Скажите, "),
    (re.compile(r"\bк\s+сожалению[,:]?\s*", re.I), ""),
    (re.compile(r"\bв\s+таком\s+случае[,:]?\s*", re.I), ""),
    (re.compile(r"\bя\s+вас\s+понял[а]?[,!.:]*\s*", re.I), ""),
    (re.compile(r"\bданный\s+тариф\b", re.I), "этот тариф"),
    (re.compile(r"\bданный\s+вариант\b", re.I), "этот вариант"),
    (re.compile(r"\bданный\s+адрес\b", re.I), "этот адрес"),
    (re.compile(r"\bотличный\s+вопрос[!.,:]*\s*", re.I), ""),
    (re.compile(r"\bблагодарю\s+за\s+обращение[!.,:]*\s*", re.I), "Спасибо за звонок. "),
    (re.compile(r"\bвсего\s+доброго[!.,:]*\s*", re.I), "Хорошего дня. "),
    (re.compile(r"\bдо\s+связи[!.,:]*\s*", re.I), "До свидания. "),
    (re.compile(r"\bвынужден[а]?\s+сообщить[,:]?\s*", re.I), ""),
    (re.compile(r"\bуважаемый\s+клиент[,!.:]*\s*", re.I), ""),
    (re.compile(r"\bв\s+настоящий\s+момент\s+времени\b", re.I), "сейчас"),
    (re.compile(r"\bна\s+текущий\s+момент\s+времени\b", re.I), "сейчас"),
    (re.compile(r"\bпрошу\s+прощения\s+за\s+доставленные\s+неудобства[!.,:]*\s*", re.I), "Извините за ожидание. "),
)


def sanitize_spoken_reply(text: str, *, avoid_opener: str = "") -> str:
    """Clean markdown, quotes, harsh punctuation, model codes, banned cliches, and repeated openers."""
    out = " ".join(str(text or "").split())
    if not out:
        return ""

    out = re.sub(r"[*_`#]+", "", out)
    out = BANNED_MODEL_CODES_RE.sub("", out)
    for pat, repl in _CLICHE_REPLACEMENTS:
        out = pat.sub(repl, out)

    out = out.replace("«", "").replace("»", "")
    out = re.sub(r"\(([^()]+)\)", r", \1,", out)
    out = out.replace("!", ".")
    out = re.sub(r"\s+[—–]\s+", ", ", out)
    out = re.sub(r"(?:\.\.\.|…)(?=\s+[а-яё])", ", ", out)
    out = re.sub(r"\.\.\.|…", ".", out)

    out = re.sub(r"\s+([,.?;:])", r"\1", out)
    out = re.sub(r"(?:,\s*){2,}", ", ", out)
    out = re.sub(r",\s*([.?])", r"\1", out)
    out = re.sub(r"\.\s*\.+", ".", out)
    out = re.sub(r"([,.?;:])([^\s\d»”)])", r"\1 \2", out)
    out = " ".join(out.split()).strip(" ,")
    if len(out) >= 2 and (
        (out[0] == '"' and out[-1] == '"')
        or (out[0] == "'" and out[-1] == "'")
    ):
        out = out[1:-1].strip()

    if avoid_opener:
        op = re.escape(avoid_opener.strip())
        m = re.match(rf"^{op}(?:[\s,!.:—-]+)(.+)$", out, flags=re.I)
        if m and len(m.group(1).strip()) >= 8:
            out = m.group(1).strip()

    if out and out[0].islower():
        out = out[0].upper() + out[1:]
    return out
