"""Dialog flow state machine, static RAM bridge fillers, canonical static questions, and /order/ speech builders."""
from __future__ import annotations

import re
from typing import Any
from typing import TYPE_CHECKING

from contracts.schemas import (
    BuildingStatus,
    ConsultState,
    CustomerNeeds,
    DialogNode,
    FitVerdict,
    IntentType,
    RecommendationBundle,
    ScoredTariff,
    TicketRecord,
    TicketType,
)
from skynet_domain.catalog import SkyNetCatalog

if TYPE_CHECKING:
    from dialog.state import DialogRuntimeContext

GREETING_PHRASE = "Здравствуйте, меня зовут Марина, консультант компании СкайНэт. Чем могу вам помочь?"

FILLER_PHRASES: dict[str, tuple[str, ...]] = {
    "check_address": (
        "Сейчас проверю.",
        "Так, секунду.",
        "Ага, смотрю.",
    ),
    "recommend_tariffs": (
        "Так, смотрю.",
        "Сейчас подберу.",
        "Секунду, смотрю.",
    ),
    "recalc_post_promo": (
        "Сейчас посчитаю.",
        "Секунду, проверю.",
        "Так, считаю.",
    ),
    "create_ticket": (
        "Сейчас запишу.",
        "Секунду, фиксирую.",
        "Ага, записываю.",
    ),
}

# Static concise questions & policy blocks (one thought per turn, <=18 words).
STATIC_QUESTIONS: dict[str, str] = {
    "greeting": GREETING_PHRASE,
    "ask_address": "Назовите улицу и номер дома.",
    "ask_house_only": "Назовите номер дома и корпус, если есть.",
    "ask_needs": "Сколько человек дома и для чего обычно нужен интернет?",
    "ask_cable_left": "Кабель в квартире остался от прежнего подключения?",
    "ask_router_high_speed": "Роутер свой или нужен наш?",
    "status_unknown": "Этого адреса пока нет в базе. Оформить проверку или посмотрим другой дом?",
    "status_planned": "Дом пока готовится к подключению. Оставить контакты, чтобы позвонить после запуска?",
    "status_b2b_only": "Здесь подключаем только организации. Передать бизнес-менеджеру или проверим другой адрес?",
    "ask_all_order_fields": "Договорились, назовите имя, фамилию, этаж, квартиру, телефон и удобное время мастера.",
    "ask_check_contacts": "Хорошо, назовите ваше имя и телефон для связи.",
    "cancel_tentative_booking": "Хорошо, бронь сняла, заявку оформлять не буду. Расчёт сохранится на полчаса.",
    "install_rules_memo": "Понадобится паспорт, наличные мастер не берёт.",
    "connection_and_cable_info": "Подключение по акции бесплатно. Мастер проверит кабель и подключит за 1-2 дня.",
    "uk_schedule_note": "Время мастера зависит от графика управляющей компании, часто до 18:00.",
    "autoprolongation_info": "После акции включается автопродление на 3 месяца, срок можно сменить в личном кабинете.",
    "router_buy_and_remote_setup": "Аренды роутеров нет. Наш гигабитный стоит 3500 рублей, а ваш мастер настроит бесплатно.",
    "soft_start_t100": "Можно начать с Т-100 на месяц за 1100 рублей, а потом сменить скорость.",
    "no_tv_policy": "За ТВ не переплачиваете, 22 федеральных канала уже включены бесплатно.",
    "payment_and_freeze_policy": "Наличные мастер не берёт, пополнение через личный кабинет, на встречу нужен паспорт.",
    "promo_restrictions_policy": "Акция Хочу только для новых квартир, где раньше не было СкайНэт.",
}

STATIC_PHRASE_BY_TEXT: dict[str, str] = {
    text: f"static:{key}" for key, text in STATIC_QUESTIONS.items()
}


def is_static_phrase(text: str) -> bool:
    """Return True if text matches a canonical verbatim static question or policy block."""
    return " ".join(str(text or "").split()) in STATIC_PHRASE_BY_TEXT


def build_resume_greeting(state: ConsultState) -> str:
    addr = (state.address.normalized_label or "").strip()
    if addr:
        return f"Здравствуйте, это снова Марина из СкайНэт. Продолжим подбор по адресу {addr}?"
    return "Здравствуйте, это снова Марина из СкайНэт. Продолжим подбор интернета?"


def select_next_node(state: ConsultState) -> DialogNode:
    """Deterministic state transitions enforcing address verification before tariff recommendations."""
    if state.ticket_id:
        return DialogNode.EXIT
    if state.intent in (IntentType.TECH_SUPPORT, IntentType.BILLING, IntentType.B2B):
        return DialogNode.CONFIRM_AND_SLOT
    if not state.address.street or not state.address.house or state.coverage is None:
        return DialogNode.ADDRESS_CHECK
    if state.address.status in (BuildingStatus.B2B_ONLY, BuildingStatus.PLANNED, BuildingStatus.UNKNOWN):
        return DialogNode.CONFIRM_AND_SLOT
    has_needs = any([
        state.needs.people_count is not None,
        state.needs.simultaneous_calls is not None,
        state.needs.work_from_home,
        state.needs.gaming_or_4k,
        state.needs.rooms_count is not None,
        state.needs.requested_tariff_id is not None,
        state.needs.budget_post_promo_max_rub is not None,
        state.needs.needs_external_ip,
        state.needs.stay_months is not None,
        state.needs.needs_tv,
    ])
    if not has_needs and state.recommendations is None:
        return DialogNode.NEEDS_DISCOVERY
    if state.recommendations is None:
        return DialogNode.RECOMMEND_COMPARE
    if state.conditions_confirmed:
        return DialogNode.CONFIRM_AND_SLOT
    return DialogNode.REFINE_AND_OBJECTIONS


def address_key(state: ConsultState) -> str:
    """Return canonical lowercase key for the current address and building status."""
    a = state.address
    status_val = state.coverage.status.value if state.coverage is not None else a.status.value
    parts = (
        a.city,
        a.street,
        a.house,
        a.corpus,
        a.building,
        a.literal,
        status_val,
    )
    return "|".join(str(p or "").strip().casefold().replace("ё", "е") for p in parts)


def has_required_contact_fields(state: ConsultState) -> bool:
    """Return True when mandatory contact fields (name + phone) are collected."""
    return bool(state.order_fields.first_name.strip() and state.order_fields.phone.strip())


def required_action(state: ConsultState, ctx: DialogRuntimeContext | None = None) -> str:
    """Determine mandatory next conversational action from verified state and offer delivery."""
    if state.ticket_id or state.node == DialogNode.EXIT:
        return "close"
    if ctx is not None and ctx.declined_non_ready_check:
        return "ask_address"
    if not state.address.street.strip():
        return "ask_address"
    if not state.address.house.strip():
        return "ask_house"
    if state.coverage is None:
        return "ask_address"
    if state.coverage.status != BuildingStatus.READY:
        return "ask_contacts" if state.conditions_confirmed else "present_check_offer"

    if state.recommendations is None:
        return "ask_needs"
    if state.conditions_confirmed:
        return "ask_contacts"

    selected_tid = state.order_fields.selected_tariff_id or (
        state.recommendations.top_tariffs[0].tariff_id
        if state.recommendations.top_tariffs
        else ""
    )
    if ctx is None:
        tariff_delivered = bool(state.post_promo_explained)
    else:
        delivered = ctx.get_delivered_offer()
        offer_delivered = bool(
            delivered is not None
            and delivered.kind == "tariff"
            and delivered.address_key == address_key(state)
            and (
                not selected_tid
                or delivered.tariff_id == selected_tid
                or selected_tid in delivered.offered_tariff_ids
            )
        )
        tariff_delivered = bool(ctx.presented_tariffs and state.post_promo_explained and offer_delivered)

    if not tariff_delivered:
        return "present_tariff"

    active_speed = 0
    pool = state.recommendations.all_scored_tariffs or state.recommendations.top_tariffs
    if selected_tid:
        matched = next((t for t in pool if t.tariff_id == selected_tid), None)
        if matched is not None:
            active_speed = matched.speed_mbps
    if active_speed == 0 and state.recommendations.top_tariffs:
        active_speed = state.recommendations.top_tariffs[0].speed_mbps

    if (
        active_speed >= 400
        and state.needs.has_own_router is None
        and (ctx is None or not getattr(ctx, "asked_router_question", False))
    ):
        return "ask_router"
    return "confirm_offer"


ABONEMENT_GUIDE_RU = (
    "Абонемент — это предоплата интернета в личном кабинете сразу за 3 месяца, полгода или год. "
    "За счёт этого месяц выходит почти вдвое дешевле помесячной оплаты. "
    "После акции по умолчанию включается автопродление на 3 месяца, но период или тариф всегда можно поменять в личном кабинете."
)

TARIFF_DEVICE_CAPACITY: dict[int, str] = {
    100: "до 8 устройств одновременно (комфортно для 1–2 человек)",
    250: "до 10–12 устройств одновременно (для семьи в частном доме)",
    400: "комфортно 10–15 устройств одновременно без просадок",
    500: "комфортно 12–18 устройств одновременно без просадок",
    600: "15–20 устройств одновременно в частном доме",
    800: "десятки устройств одновременно, гигабитный запас",
    1000: "десятки устройств одновременно, максимальный гигабитный запас",
}


def tariff_device_capacity(speed_mbps: int) -> str:
    """Describe realistic simultaneous device capacity for spoken explanations."""
    if speed_mbps <= 100:
        return TARIFF_DEVICE_CAPACITY[100]
    if speed_mbps <= 250:
        return TARIFF_DEVICE_CAPACITY[250]
    if speed_mbps <= 500:
        return TARIFF_DEVICE_CAPACITY[400]
    if speed_mbps <= 700:
        return TARIFF_DEVICE_CAPACITY[600]
    return TARIFF_DEVICE_CAPACITY[1000]


TARIFF_PLAIN_GUIDES: dict[str, str] = {
    "hochu_100": (
        "Хочу СкайНэт 100 — скорость до 100 мегабит в секунду, базовый домашний тариф. "
        "Спокойно потянет до 8 устройств одновременно: фильмы, соцсети, мессенджеры, видеозвонки и обычную работу одного-двух человек. "
        "По акции подключён бесплатный монтаж за 0 рублей, ТВ Медиа на 30 дней и подписка Иви на 30 дней; скорость потом легко поднять в личном кабинете."
    ),
    "t_100": (
        "Т-100 — базовый тариф со скоростью до 100 мегабит в секунду (на части домов до 250) без резких скачков цены. "
        "Хватает до 8 устройств одновременно на фильмы, соцсети и удалённую работу; уже включены 22 федеральных ТВ-канала."
    ),
    "t_100_pro": (
        "Т-100 Pro — 100 мегабит в секунду до 8 устройств для фильмов и работы, "
        "плюс уже включён выделенный внешний IP-адрес для камер, домашнего сервера или удалённого доступа и 22 федеральных ТВ-канала."
    ),
    "hochu_400": (
        "Хочу СкайНэт 400 — скорость до 400 мегабит в секунду, в 4 раза быстрее базового тарифа. "
        "Золотая середина для пары или семьи: уверенно тянет 10–15 устройств одновременно — параллельные видеосозвоны по работе, фильмы в высоком качестве, "
        "быстрое скачивание файлов и обновления игр без задержек. В тариф уже включены внешний IP, ТВ Медиа на 30 дней, Иви на 30 дней и бесплатное подключение за 0 рублей."
    ),
    "t_400": (
        "Т-400 — скорость 400 мегабит в секунду (на части домов до 500), золотая середина для семьи и удалённой работы: "
        "тянет 10–15 устройств одновременно, одновременные созвоны, фильмы и загрузки, внешний IP и 22 ТВ-канала уже включены."
    ),
    "hochu_1000": (
        "Хочу СкайНэт 1000 — это скорость 1000 мегабит в секунду, то есть целый 1 гигабит. "
        "Самый максимальный тариф в линейке, потянет десятки устройств одновременно с огромным запасом: можно параллельно работать на созвонах, "
        "смотреть 4K на нескольких экранах, играть онлайн и скачивать большие файлы или игры за несколько минут. Включены внешний IP, ТВ Медиа на 30 дней, Иви на 30 дней и подключение за 0 рублей."
    ),
    "t_1000": (
        "Т-1000 — максимальная скорость 1000 мегабит в секунду, то есть целый 1 гигабит. "
        "Хватает на десятки устройств: 4K-стриминг, одновременные созвоны, онлайн-игры и загрузка тяжёлых файлов за несколько минут. Внешний IP и 22 ТВ-канала включены."
    ),
    "country_250": (
        "Кантри — 250 мегабит в секунду для частного дома, хватает до 10–12 устройств одновременно на удалённую работу, созвоны, фильмы и 22 бесплатных ТВ-канала."
    ),
    "country_pro_600": (
        "Кантри Pro — 600 мегабит в секунду для частного дома, выдерживает 15–20 устройств одновременно, подходит для большой семьи, 4K-экранов, игр и камер видеонаблюдения; внешний IP и 22 ТВ-канала включены."
    ),
}


def tariff_plain_guide(tariff_id: str, speed_mbps: int = 0) -> str:
    """Return plain-language explanation of what a specific SkyNet tariff means in daily use."""
    if tariff_id in TARIFF_PLAIN_GUIDES:
        return TARIFF_PLAIN_GUIDES[tariff_id]
    if speed_mbps >= 800:
        return TARIFF_PLAIN_GUIDES["hochu_1000"]
    if speed_mbps >= 400:
        return TARIFF_PLAIN_GUIDES["hochu_400"]
    return TARIFF_PLAIN_GUIDES["hochu_100"]


SPEED_GUIDE_RU = (
    "100 Мбит/с — базовый тариф: спокойно хватает до 8 устройств одновременно на фильмы, соцсети и обычную работу. "
    "400 Мбит/с — золотая середина для семьи: уверенный запас на одновременные видеосозвоны, фильмы, игры и загрузки плюс внешний IP. "
    "1000 Мбит/с — это 1 гигабит, самый максимальный тариф, которого с запасом хватает абсолютно всем: "
    "4K на нескольких экранах, параллельная работа, игры и скачивание больших файлов за несколько минут. "
    "Скорость всегда можно изменить в личном кабинете."
)

INSTALLER_SCHEDULE_POLICY_RU = (
    "Монтажники работают ежедневно с 10 до 21 часа: доступны интервалы с 10 до 13, "
    "с 13 до 17 и с 17 до 21 часа, а в домах с ограничениями управляющей компании — до 18 часов. "
    "Если нужен визит к конкретному часу, например с 11 часов, записываем подходящий интервал и ставим точную пометку мастеру."
)

SKYNET_KB_ENTRIES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "installation_and_cable",
        re.compile(r"\b(?:подключ\w*|монтаж\w*|кабел\w*|провод\w*|мастер\w*|приед\w*|долго\s+ждать|сколько\s+дней|подъезд|сверл\w*|настро\w*|управляющ\w*|ук\b)\b", re.I),
        "Подключение обычно занимает 1–2 дня, накануне приходит СМС с напоминанием. Мастера работают ежедневно с 10 до 21 часа (интервалы с 10 до 13, с 13 до 17 и с 17 до 21; в домах с графиком УК — до 18 часов). Мастер сам заведёт 8-жильный кабель (если нужен ремонт старого кабеля в квартире — это бесплатно), бесплатно настроит ваш роутер и выдаст доступ в личный кабинет. Нужны личное присутствие абонента и паспорт.",
    ),
    (
        "payment_and_billing",
        re.compile(r"\b(?:оплат\w*|плат\w*|налич\w*|пополн\w*|личный\s+кабинет|абонемент\w*|автопродлен\w*|посуточ\w*|депозит|спис\w*)\b", re.I),
        "Наличные мастеру не нужны, оплата проходит через личный кабинет СкайНэт (расчётный период 30 дней). По промо «Хочу» при подключении нужно разово пополнить счёт на сумму первого периода (1300 рублей на 120 дней для Хочу 100, 2300 на 120 дней для Хочу 400 или 1800 на 100 дней для Хочу 1000, сам монтаж 0 рублей). После акции действует автопродление на 3 месяца со скидкой, но период или тариф всегда можно поменять в личном кабинете; при нехватке средств на месяц включается посуточное списание (30, 60 или 80 рублей в день).",
    ),
    (
        "freeze_and_deferred",
        re.compile(r"\b(?:замороз\w*|отпуск\w*|пауз\w*|блокир\w*|уеду|отъезд|не\s+буду\s+пользоваться|отложенн\w*\s+плат\w*|обещанн\w*)\b", re.I),
        "При отрицательном балансе более 10 дней договор автоматически замораживается, списания останавливаются; управлять услугами и паузой можно в личном кабинете (заморозка недоступна только на тарифе «В квартире ремонт»). Также есть отложенный платёж: на 1 день бесплатно за 0 рублей, на 5 дней — 30 рублей.",
    ),
    (
        "tv_and_cinema",
        re.compile(r"\b(?:тв|телевиз\w*|канал\w*|иви|ivi|кино\w*|приставк\w*|смарт\s*тв|smart\s*tv|медиа|хочутв)\b", re.I),
        "В промо-тарифах «Хочу» на первые 30 дней уже включены пакет ТВ «Медиа» (70–71 канал, из них 25–26 в HD) и подписка Иви на 30 дней (активируются в личном кабинете, Иви — один раз на номер телефона). В базовых тарифах линейки «Т» и «Кантри» бесплатно включены 22 федеральных ТВ-канала. Отдельно пакет «Медиа» стоит 250 рублей в месяц (от 187 рублей по годовому абонементу), «ХочуТВ HD» (135 каналов) — 300 рублей в месяц. Для Smart TV приставка не нужна, для обычного телевизора есть проводная ТВ-приставка за 3600 рублей (или 360 рублей в месяц в рассрочку) и беспроводная по Wi-Fi за 4700 рублей.",
    ),
    (
        "routers_and_wifi",
        re.compile(r"\b(?:роутер\w*|вай-?фай|wi-?fi|аренд\w*|рассрочк\w*|модул\w*|комнат\w*|м[еэ]ш|mesh|сигнал\w*|покрыт\w*|разветвит\w*)\b", re.I),
        "Покупать роутер у СкайНэт не обязательно: подойдёт свой совместимый, а мастер бесплатно настроит его при подключении. Аренды или рассрочки на роутеры нет, только покупка. Для скорости 400–1000 мегабит нужен современный гигабитный роутер (старый 100-мегабитный урежет скорость до сотни). Наш гигабитный Wi-Fi 6 роутер стоит 3500 рублей, Wi-Fi модуль — 4500, комплект из 2 модулей для трёхкомнатной квартиры — 11000, комплект из 3 модулей для 4+ комнат — 16000 рублей, гигабитный разветвитель на 5 портов — 1200 рублей.",
    ),
    (
        "external_ip_and_extras",
        re.compile(r"\b(?:белый\s+айпи|внешн\w*\s+(?:ip|айпи)|статическ\w*|камер\w*|сервер\w*|доп\w*\s+услуг\w*|контроль\s+времени|смс|sms)\b", re.I),
        "Внешний IP-адрес уже бесплатно включён в тарифы от 400 мегабит и в Т-100 Pro (от 700 рублей в месяц по абонементу). Из дополнительных сервисов в личном кабинете есть родительский «Контроль времени» за 29 рублей в месяц и СМС-чек за 50 рублей в год.",
    ),
    (
        "bonuses_and_promos",
        re.compile(r"\b(?:бонус\w*|акци\w*|ограничен\w*|прошл\w*|стары[ей]\s+жильц\w*|подключи\s+друга|переход\w*|скидк\w*|выгод\w*)\b", re.I),
        "Промо-тарифы «Хочу» действуют только для новых абонентов и квартир, где раньше не было подключения СкайНэт, и не суммируются с другими акциями. «Бонус за переход» от другого провайдера не складывается с промо «Хочу» (промо обычно выгоднее). По программе «Подключи друга» начисляют по 500 рублей обоим при пополнении другом счёта от 1000 рублей и указании ID в личном кабинете за 10 дней.",
    ),
    (
        "repair_tariff",
        re.compile(r"\b(?:ремонт\w*|заезд\w*|отделк\w*|резерв\w*)\b", re.I),
        "На время ремонта есть специальный тариф «В квартире ремонт» за 50 рублей в месяц для резервирования линии: разовый депозит 1250 рублей, при необходимости закладка 8-жильного кабеля заранее плюс 1950 рублей. После ремонта можно переключиться на обычный или промо-тариф в личном кабинете.",
    ),
    (
        "company_and_support",
        re.compile(r"\b(?:компани\w*|скайн[еэ]т|skynet|поддержк\w*|техподдержк\w*|оператор\w*|круглосуточн\w*|график\s+работ\w*|частн\w*\s+дом\w*|област\w*|город\w*)\b", re.I),
        "СкайНэт работает по Санкт-Петербургу и Ленинградской области (квартиры, частные дома по линейке «Кантри» и бизнес), служба поддержки и колл-центр работают круглосуточно 24 часа в сутки.",
    ),
)


def retrieve_skynet_kb_facts(
    user_text: str,
    objection_topics: list[str] | None = None,
    state: ConsultState | None = None,
    *,
    limit: int = 3,
) -> list[str]:
    """Retrieve relevant verified SkyNet catalog and operations facts for LLM grounding."""
    norm = " ".join(str(user_text or "").casefold().replace("ё", "е").split())
    topics = set(objection_topics or ())
    scored: list[tuple[int, str]] = []
    topic_boost_map = {
        "cable_and_install": "installation_and_cable",
        "uk_schedule": "installation_and_cable",
        "payment_explain": "payment_and_billing",
        "payment_and_freeze": "freeze_and_deferred",
        "autoprolongation": "payment_and_billing",
        "post_promo": "payment_and_billing",
        "no_tv": "tv_and_cinema",
        "tv_setup": "tv_and_cinema",
        "old_router": "routers_and_wifi",
        "router_rent_or_buy": "routers_and_wifi",
        "remote_router_setup": "routers_and_wifi",
        "large_flat_mesh": "routers_and_wifi",
        "external_ip": "external_ip_and_extras",
        "switch_provider_bonus": "bonuses_and_promos",
        "promo_restrictions": "bonuses_and_promos",
        "repair_tariff": "repair_tariff",
    }
    boosted_keys = {topic_boost_map[t] for t in topics if t in topic_boost_map}

    asks_whats_included = bool(
        re.search(r"что\s+(?:там\s+)?(?:в\s+него\s+|в\s+тариф\s+)?(?:ещ[её]\s+)?входит", norm)
        or "подробн" in norm
        or "что за тариф" in norm
        or "tariff_details" in topics
    )

    for key, pat, fact in SKYNET_KB_ENTRIES:
        hits = len(pat.findall(norm))
        score = hits * 2 + (3 if key in boosted_keys else 0)
        if key == "tv_and_cinema" and state is not None and (state.needs.needs_tv or asks_whats_included):
            score += 2
        if key == "external_ip_and_extras" and asks_whats_included:
            score += 2
        if key == "payment_and_billing" and asks_whats_included:
            score += 1
        if score > 0:
            scored.append((score, fact))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [fact for _, fact in scored[:limit]]

_EQUIPMENT_SPOKEN_META: dict[str, dict[str, Any]] = {
    "deco_m4_3pack": {
        "spoken_name": "комплект Wi-Fi из 3 модулей",
        "accusative_short": "3 модуля",
        "accusative_long": "комплект из 3 модулей",
        "modules_count": 3,
    },
    "deco_m4_2pack": {
        "spoken_name": "комплект Wi-Fi из 2 модулей",
        "accusative_short": "2 модуля",
        "accusative_long": "комплект из 2 модулей",
        "modules_count": 2,
    },
    "cudy_m3000": {
        "spoken_name": "Wi-Fi модуль",
        "accusative_short": "Wi-Fi модуль",
        "accusative_long": "Wi-Fi модуль",
        "modules_count": 1,
    },
    "cudy_wr3000": {
        "spoken_name": "гигабитный Wi-Fi роутер",
        "accusative_short": "роутер",
        "accusative_long": "гигабитный роутер",
        "modules_count": 1,
    },
    "tvip_s705": {
        "spoken_name": "беспроводная ТВ-приставка",
        "accusative_short": "ТВ-приставку",
        "accusative_long": "ТВ-приставку",
        "modules_count": 1,
    },
    "tvip_s710": {
        "spoken_name": "проводная ТВ-приставка",
        "accusative_short": "ТВ-приставку",
        "accusative_long": "ТВ-приставку",
        "modules_count": 1,
    },
    "cudy_gs105": {
        "spoken_name": "гигабитный разветвитель",
        "accusative_short": "разветвитель",
        "accusative_long": "разветвитель",
        "modules_count": 1,
    },
    "eltex_ntu1l": {
        "spoken_name": "оптический терминал",
        "accusative_short": "терминал",
        "accusative_long": "терминал",
        "modules_count": 1,
    },
}


def equipment_spoken_meta(
    device_id: str,
    model_name: str = "",
    price_rub: int = 0,
    spoken_description: str = "",
) -> dict[str, Any]:
    """Return spoken Russian equipment name, module count, and price without raw model codes."""
    meta = _EQUIPMENT_SPOKEN_META.get(device_id)
    if meta is None:
        clean_name = "Wi-Fi оборудование" if "mesh" in model_name.casefold() else "оборудование"
        meta = {
            "spoken_name": clean_name,
            "accusative_short": "оборудование",
            "accusative_long": "оборудование",
            "modules_count": 1,
        }
    return {
        "device_id": device_id,
        "spoken_name": meta["spoken_name"],
        "accusative_short": meta["accusative_short"],
        "accusative_long": meta["accusative_long"],
        "modules_count": meta["modules_count"],
        "price_rub": int(price_rub),
        "spoken_description": spoken_description,
    }


def _active_tariff_for_payment(state: ConsultState) -> ScoredTariff | None:
    bundle = state.recommendations
    if bundle is None:
        return None
    pool = bundle.all_scored_tariffs or bundle.top_tariffs
    tid = state.order_fields.selected_tariff_id
    if tid:
        matched = next((t for t in pool if t.tariff_id == tid), None)
        if matched is not None:
            return matched
    return bundle.top_tariffs[0] if bundle.top_tariffs else None


def build_payment_summary(
    state: ConsultState,
    catalog: SkyNetCatalog | None = None,
    *,
    include_recommended_equipment: bool = True,
) -> dict[str, Any] | None:
    """Compute exact tariff, equipment, module count, and grand total due on connect."""
    chosen = _active_tariff_for_payment(state)
    if chosen is None and catalog is not None and state.order_fields.selected_tariff_id:
        t_raw = catalog.get_tariff(state.order_fields.selected_tariff_id)
        if t_raw is not None:
            p = catalog.calculate_price_breakdown(t_raw["tariff_id"])
            promo_label = f"{int(p.activation_deposit_rub or 0)} {_rub(int(p.activation_deposit_rub or 0))} за первые {p.promo_days} дней"
            base_due = int(p.activation_deposit_rub or 0) if t_raw.get("is_promo") else int(p.post_promo_monthly_rub) + int(p.connection_fee_30d_rub)
            chosen_name = t_raw["name"]
            tariff_due_rub = base_due
            tariff_due_label = promo_label if t_raw.get("is_promo") else f"{base_due} {_rub(base_due)}"
        else:
            return None
    elif chosen is not None:
        chosen_name = chosen.name
        p = chosen.price
        if chosen.is_promo:
            tariff_due_rub = int(p.activation_deposit_rub or 0)
            tariff_due_label = f"{tariff_due_rub} {_rub(tariff_due_rub)} за первые {p.promo_days} дней"
        else:
            period = state.order_fields.selected_payment_period
            if period == "365d" and p.post_promo_365d_monthly_rub:
                tariff_due_rub = 12 * int(p.post_promo_365d_monthly_rub)
                tariff_due_label = f"{tariff_due_rub} {_rub(tariff_due_rub)} на год"
            elif period == "180d" and p.post_promo_180d_monthly_rub:
                tariff_due_rub = 6 * int(p.post_promo_180d_monthly_rub)
                tariff_due_label = f"{tariff_due_rub} {_rub(tariff_due_rub)} на полгода"
            elif period == "90d" and p.post_promo_90d_monthly_rub:
                tariff_due_rub = 3 * int(p.post_promo_90d_monthly_rub) + int(p.connection_fee_90d_plus_rub)
                tariff_due_label = f"{tariff_due_rub} {_rub(tariff_due_rub)} на 3 месяца"
            else:
                tariff_due_rub = int(p.post_promo_monthly_rub) + int(p.connection_fee_30d_rub)
                tariff_due_label = f"{tariff_due_rub} {_rub(tariff_due_rub)} за первый месяц"
    else:
        return None

    equipment_items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    device_ids = list(state.order_fields.selected_device_ids or [])
    if not device_ids and include_recommended_equipment and state.recommendations is not None:
        seen_cats: set[str] = set()
        for dev in state.recommendations.equipment:
            if dev.needed == "RECOMMENDED" and dev.category.value not in seen_cats:
                seen_cats.add(dev.category.value)
                device_ids.append(dev.device_id)

    for did in device_ids:
        if did in seen_ids:
            continue
        seen_ids.add(did)
        dev_dict = catalog.get_device(did) if catalog is not None else None
        if dev_dict is None and state.recommendations is not None:
            matched_dev = next((d for d in state.recommendations.equipment if d.device_id == did), None)
            if matched_dev is not None:
                equipment_items.append(
                    equipment_spoken_meta(
                        did,
                        matched_dev.model_name,
                        int(matched_dev.price_rub),
                        matched_dev.spoken_description,
                    )
                )
        elif dev_dict is not None:
            equipment_items.append(
                equipment_spoken_meta(
                    did,
                    dev_dict.get("model_name", ""),
                    int(dev_dict.get("price_rub", 0)),
                    dev_dict.get("spoken_description", ""),
                )
            )

    equipment_due_rub = sum(int(item["price_rub"]) for item in equipment_items)
    total_due_rub = tariff_due_rub + equipment_due_rub

    if equipment_items:
        eq_short = equipment_items[0]["accusative_short"] if len(equipment_items) == 1 else "оборудование"
        eq_long = equipment_items[0]["accusative_long"] if len(equipment_items) == 1 else "оборудование"
        spoken_total_summary = (
            f"Итого к оплате {total_due_rub} {_rub(total_due_rub)}: "
            f"{tariff_due_rub} за тариф и {equipment_due_rub} за {eq_long}."
        )
        closing_payment_note = (
            f"К оплате {total_due_rub} {_rub(total_due_rub)}: "
            f"{tariff_due_rub} за тариф и {equipment_due_rub} за {eq_short}."
        )
    else:
        spoken_total_summary = f"К оплате при подключении {tariff_due_label}."
        closing_payment_note = f"К оплате {total_due_rub} {_rub(total_due_rub)} через личный кабинет."

    return {
        "tariff_name": chosen_name,
        "tariff_due_rub": tariff_due_rub,
        "tariff_due_label": tariff_due_label,
        "equipment_items": equipment_items,
        "equipment_due_rub": equipment_due_rub,
        "total_due_on_connect_rub": total_due_rub,
        "spoken_total_summary": spoken_total_summary,
        "closing_payment_note": closing_payment_note,
    }


def _best_monthly_rub(tariff: ScoredTariff) -> int:
    p = tariff.price
    return int(
        p.post_promo_365d_monthly_rub
        or p.post_promo_180d_monthly_rub
        or p.post_promo_90d_monthly_rub
        or p.post_promo_monthly_rub
    )


def find_cheaper_alternative(
    bundle: RecommendationBundle | None,
    current: ScoredTariff | None,
) -> ScoredTariff | None:
    """Return an available tariff that is cheaper or lower-tier than current."""
    if bundle is None or current is None:
        return None
    pool = bundle.all_scored_tariffs or bundle.top_tariffs
    cur_best = _best_monthly_rub(current)
    cur_post = int(current.price.post_promo_monthly_rub)
    cands = [
        t
        for t in pool
        if t.fit_verdict != FitVerdict.UNAVAILABLE
        and t.tariff_id != current.tariff_id
        and (_best_monthly_rub(t) < cur_best or int(t.price.post_promo_monthly_rub) < cur_post)
    ]
    if not cands:
        return None
    cands.sort(
        key=lambda t: (
            t.is_promo == current.is_promo,
            t.fit_verdict in (FitVerdict.IDEAL, FitVerdict.GOOD_WITH_HEADROOM),
            _best_monthly_rub(t),
            t.speed_mbps,
        ),
        reverse=True,
    )
    return cands[0]


def find_faster_alternative(
    bundle: RecommendationBundle | None,
    current: ScoredTariff | None,
) -> ScoredTariff | None:
    """Return the next higher-speed available tariff above current."""
    if bundle is None or current is None:
        return None
    pool = bundle.all_scored_tariffs or bundle.top_tariffs
    cands = [
        t
        for t in pool
        if t.fit_verdict != FitVerdict.UNAVAILABLE
        and t.tariff_id != current.tariff_id
        and t.speed_mbps > current.speed_mbps
    ]
    if not cands:
        return None
    cands.sort(
        key=lambda t: (
            0 if t.is_promo == current.is_promo else 1,
            t.speed_mbps,
            _best_monthly_rub(t),
        )
    )
    return cands[0]


def _rub(n: int) -> str:
    n100 = abs(n) % 100
    n10 = abs(n) % 10
    if 11 <= n100 <= 14:
        return "рублей"
    if n10 == 1:
        return "рубль"
    if 2 <= n10 <= 4:
        return "рубля"
    return "рублей"


def _short_speed_explainer(speed_mbps: int, needs: CustomerNeeds | None = None) -> str:
    if speed_mbps <= 100:
        return "хватит до 8 устройств для фильмов и работы"
    if speed_mbps <= 250:
        return "хватит для работы и фильмов всей семье"
    if speed_mbps <= 500:
        if needs is not None and needs.gaming_or_4k:
            return "даст запас для 4K, игр и фильмов"
        if needs is not None and (needs.work_from_home or (needs.simultaneous_calls or 0) >= 2):
            return "даст запас для созвонов, работы и фильмов"
        return "даст запас для семьи, созвонов и фильмов"
    return "максимум для большой семьи, 4K и игр"


def format_spoken_tariff_summary(
    tariff: ScoredTariff,
    *,
    include_post_promo: bool = True,
    detailed_abonements: bool = False,
    stay_months: int | None = None,
    needs: CustomerNeeds | None = None,
) -> str:
    """Format 1 tariff in concise everyday Russian with clear pacing for speech."""
    p = tariff.price
    abon = _best_monthly_rub(tariff)
    explainer = _short_speed_explainer(tariff.speed_mbps, needs)

    if detailed_abonements:
        opts: list[str] = []
        if p.post_promo_90d_monthly_rub:
            opts.append(f"{p.post_promo_90d_monthly_rub} {_rub(p.post_promo_90d_monthly_rub)} на 3 месяца")
        if p.post_promo_180d_monthly_rub:
            opts.append(f"{p.post_promo_180d_monthly_rub} на полгода")
        if p.post_promo_365d_monthly_rub:
            opts.append(f"{p.post_promo_365d_monthly_rub} на год")
        if len(opts) >= 2:
            abon_text = ", ".join(opts[:-1]) + " и " + opts[-1]
        elif opts:
            abon_text = opts[0]
        else:
            abon_text = f"от {abon} по абонементу"
        if tariff.is_promo:
            return (
                f"На {tariff.name} после акции помесячно {p.post_promo_monthly_rub} {_rub(p.post_promo_monthly_rub)}. "
                f"По абонементу дешевле: {abon_text}."
            )
        return (
            f"На {tariff.name} помесячно {p.post_promo_monthly_rub} {_rub(p.post_promo_monthly_rub)}. "
            f"По абонементу дешевле: {abon_text}."
        )

    speed_in_name = str(tariff.speed_mbps) in tariff.name
    head = (
        f"{tariff.name}, {explainer}."
        if speed_in_name
        else f"{tariff.name}, {tariff.speed_mbps} мегабит, {explainer}."
    )

    if tariff.is_promo and p.promo_monthly_rub is not None:
        base = (
            f"{head} "
            f"Первые {p.promo_days} дней по {p.promo_monthly_rub} {_rub(p.promo_monthly_rub)}."
        )
        if include_post_promo:
            base += f" После акции {p.post_promo_monthly_rub} помесячно или от {abon} по абонементу."
        elif stay_months is not None and stay_months <= 5:
            base += f" Промо на {p.promo_days} дней закроет ваш срок."
        return base

    return (
        f"{head} "
        f"Без акции {p.post_promo_monthly_rub} {_rub(p.post_promo_monthly_rub)} помесячно или от {abon} по абонементу."
    )


def format_spoken_equipment_hint(bundle: RecommendationBundle) -> str:
    """Describe recommended hardware briefly in human language (never raw model codes)."""
    if bundle.router_warning:
        return "Старый роутер урежет скорость до сотни, нужен гигабитный."
    for dev in bundle.equipment:
        if dev.needed == "RECOMMENDED":
            return f"Подойдёт {dev.spoken_description}."
    return ""


_OBJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("abonement_explain", re.compile(r"\b(?:что\s+(?:это\s+)?(?:такое|за)\s+абонемент\w*|как\s+работает\s+абонемент\w*|в\s+ч[её]м\s+смысл\s+абонемент\w*|(?:расскаж\w*|объясни\w*)[^.?!]{0,30}абонемент\w*)\b", re.I)),
    (
        "payment_explain",
        re.compile(
            r"\b(?:не\s+(?:очень\s+)?понима\w*[^.?!]{0,35}(?:оплат\w*|плат\w*|денег|сумм\w*|пополн\w*|сч[её]т\w*)|"
            r"(?:объясни\w*|расскаж\w*|поясни\w*)[^.?!]{0,40}(?:по\s+оплате|про\s+оплат\w*|как\s+платить|как\s+оплачива\w*)|"
            r"как\s+(?:именно\s+)?(?:устроена|происходит|работает)\s+оплат\w*|конкретно\s+по\s+оплате)\b",
            re.I,
        ),
    ),
    (
        "tariff_details",
        re.compile(
            r"\b(?:подробн\w*[^.?!]{0,35}(?:тариф\w*|расскаж\w*|про\s+него|про\s+этот|что\s+там)|"
            r"(?:что\s+(?:это\s+)?за\s+тариф|что\s+там,?\s*где)|"
            r"что\s+(?:там\s+)?(?:в\s+него\s+|в\s+тариф\s+)?(?:ещ[её]\s+)?входит|"
            r"какая\s+(?:у\s+него\s+|там\s+)?скорост\w*|"
            r"сколько\s+(?:там\s+)?(?:мегабит\w*|устройств\w*|человек)[^.?!]{0,30}(?:потянет|выдержит|можно|одновременно|у\s+него)|"
            r"на\s+сколько\s+устройств|"
            r"расскаж\w*[^.?!]{0,30}(?:про\s+(?:этот\s+)?тариф|про\s+скорост\w*))\b",
            re.I,
        ),
    ),
    (
        "tariff_why_fit",
        re.compile(
            r"\b(?:почему\s+именно|чем\s+(?:именно\s+)?(?:он|этот\s+тариф|тариф)\s+подойд\w*|"
            r"(?:100|сотк\w*|ста\s+мегабит\w*)\s+(?:нам\s+|мне\s+)?(?:не\s+)?хватит|"
            r"хватит\s+ли\s+(?:нам\s+|мне\s+)?(?:100|сотк\w*|ста)|"
            r"подойд[её]т\s+ли\s+(?:нам\s+|мне\s+)?(?:100|сотк\w*|ста)|"
            r"чем\s+отлича\w*|в\s+ч[её]м\s+разница|не\s+(?:очень\s+)?понима\w*[^.?!]{0,30}разниц\w*|"
            r"(?:не\s*много\s*(?:ли|будет|вато)?|многовато|не\s+перебор)|зачем\s+(?:мне|нам)\s+стольк\w*|"
            r"(?:объясни\w*|расскаж\w*|поясни\w*)[^.?!]{0,25}(?:простым|человеческим)\s+языком|"
            r"что\s+(?:это\s+)?(?:значит|такое)\s+(?:100|400|1000|тысяч\w*|гигабит\w*|мегабит\w*)|"
            r"какие\s+ещ[её]\s+(?:есть\s+)?тариф\w*|что\s+ещ[её]\s+(?:есть|посовету\w*))\b",
            re.I,
        ),
    ),
    ("can_switch_tariff", re.compile(r"\b(?:можно\s+(?:ли\s+)?(?:потом\s+|позже\s+)?(?:поменять|сменить|перейти|увеличить|снизить|поднять)\s+(?:тариф\w*|скорост\w*)|если\s+(?:скорости\s+)?не\s+хватит|как\s+(?:потом\s+)?(?:поменять|сменить|увеличить)\s+(?:тариф\w*|скорост\w*))\b", re.I)),
    ("autoprolongation", re.compile(r"\b(?:автопродлен\w*|продл\w*\s+автоматическ\w*|как\s+продлева\w*|что\s+будет\s+после\s+промо)\b", re.I)),
    ("post_promo", re.compile(r"\b(?:после\s+акции|после\s+промо|когда\s+акция\s+законч\w*|на\s+[45]-?[йм]\s+месяц|потом\s+сколько|сколько\s+будем\s+платить|без\s+скачка|абонемент\w*)\b", re.I)),
    (
        "price_too_high",
        re.compile(
            r"\b(?:дорого\w*|подешевле|давайте\s+дешевле|другой\s+тариф|не\s+подходит\s+по\s+цене|"
            r"снизить\s+цену|дороговат\w*|мягкий\s+старт|на\s+(?:один|1)\s+месяц|"
            r"не\s+(?:очень\s+)?хочу\s+тратить\s+много|тратить\s+много\s+денег|не\s+хочу\s+переплач\w*|побюджетн\w*)\b",
            re.I,
        ),
    ),
    ("hesitation_defer", re.compile(r"\b(?:подумаю|посоветуюсь|перезвоню\s+позже|пока\s+не\s+готов\w*|не\s+сейчас|посмотрю\s+условия|сравню|сравнить\s+с|отмените\s+бронь|пока\s+не\s+оформля\w*)\b", re.I)),
    ("short_stay", re.compile(r"\b(?:съ[её]мн\w*|снимаю|снимаем|арендую|временн\w*|на\s+(?:полгода|\d{1,2}\s*месяц\w*|пару\s+месяц\w*))\b", re.I)),
    ("remote_router_setup", re.compile(r"\b(?:куплю\s+(?:роутер\s+)?позже|удаленн\w*\s+настройк\w*|потом\s+настро\w*\s+роутер\w*|настроить\s+удаленн\w*)\b", re.I)),
    ("router_rent_or_buy", re.compile(r"\b(?:аренд\w*\s+роутер\w*|роутер\w*\s+в\s+аренд\w*|рассрочк\w*\s+на\s+роутер\w*|обязательно\s+(?:ли\s+)?(?:брать|покупать)\s+роутер\w*|сколько\s+стоит\s+роутер\w*|роутер\w*[^.?!]{0,25}входит\s+в\s+стоимость|входит\s+ли\s+роутер|роутер\s+бесплатн\w*|настро\w*\s+роутер\w*)\b", re.I)),
    (
        "old_router",
        re.compile(
            r"\b(?:старый\s+роутер\w*|стареньк\w*|"
            r"роутер\w*[^.?!]{0,35}(?:стареньк\w*|слабеньк\w*|древн\w*|100\s*мегабит\w*|не\s+гигабит\w*)|"
            r"роутер\w*(?:[,;\s]+(?:ему|ей|нам|уже|около|примерно|лет|года)){0,3}\s*\d{1,2}\s*(?:лет|года|год)|"
            r"роутер\w*\s+(?:лет|года)\s+\d+|роутеру\s+(?:\d+\s*(?:лет|года|год)|(?:лет|года))|"
            r"две\s+антенны|100\s*мегабит\w*\s+роутер\w*|потянет\s+ли\s+(?:мой\s+)?роутер\w*|не\s+знаю\s+какой\s+роутер\w*)\b",
            re.I,
        ),
    ),
    ("large_flat_mesh", re.compile(
        r"\b(?:тр[её]шк\w*|3\s*комн|4\s*комн|толст\w*\s+стен\w*|дальн\w*\s+комнат\w*|м[её]ртв\w*\s+зон\w*|два\s+этажа|"
        r"mesh|м[еэ]ш\w*|дополнительн\w*\s+роутер\w*|(?:вай-?фай|wi-?fi)\s+(?:точ\w*|модул\w*|систем\w*)|"
        r"сколько\s+модул\w*|сколько\s+стоит\s+(?:м[еэ]ш\w*|mesh|комплект\w*|модул\w*))\b",
        re.I,
    )),
    ("no_tv", re.compile(r"\b(?:без\s+тв|тв\s+не\s+нужн\w*|телевизор\s+не\s+нужн\w*|уберите\s+тв|отключите\s+тв|не\s+смотрю\s+телевизор)\b", re.I)),
    ("tv_setup", re.compile(r"\b(?:приставк\w*|смарт\s*тв|smart\s*tv|обычн\w*\s+телевизор|старый\s+телевизор|как\s+смотреть\s+тв|два\s+телевизора|федеральн\w*\s+канал|иви|ivi)\b", re.I)),
    ("external_ip", re.compile(r"\b(?:белый\s+ip|белый\s+айпи|внешний\s+ip|статический\s+ip|выделенный\s+ip|для\s+камер|для\s+сервера|удаленн\w*\s+доступ)\b", re.I)),
    ("switch_provider_bonus", re.compile(r"\b(?:бонус\s+за\s+переход|другого?\s+провайдер\w*|перехожу\s+от|ростелеком\w*|дом[\s.]*ру|билайн\w*|мтс|подключи\s+друга)\b", re.I)),
    ("repair_tariff", re.compile(r"\b(?:ид[её]т\s+ремонт|в\s+квартире\s+ремонт|заедем\s+позже|чернов\w*\s+отделк\w*|кабель\s+заранее)\b", re.I)),
    ("uk_schedule", re.compile(
        r"\b(?:график\s+ук|управляющ\w*\s+компан\w*|щитов\w*|до\s+18(?::00)?|вечером\s+можно\s+ли|"
        r"в\s+какое\s+время\s+мастер|с\s+какого\s+времени\s+вы\s+работа\w*|какого\s+времени\s+вы\s+(?:точно\s+)?работа\w*|"
        r"во\s+сколько\s+работа\w*\s+мастер\w*|график\s+работы\s+мастер\w*|когда\s+подъедет\s+мастер)\b",
        re.I,
    )),
    ("cable_and_install", re.compile(r"\b(?:8-?жильн\w*|4-?жильн\w*|какой\s+кабель|скрыт\w*\s+платеж\w*|когда\s+приедет\s+мастер|как\s+быстро\s+подключ\w*)\b", re.I)),
    ("payment_and_freeze", re.compile(r"\b(?:наличн\w*|оплата\s+мастеру|заморозк\w*|в\s+отпуск|блокировк\w*|посуточн\w*|отложенн\w*\s+плат[её]ж)\b", re.I)),
    ("promo_restrictions", re.compile(r"\b(?:кто\s+может\s+подключ\w*|условия\s+акции|ограничения\s+акции|уже\s+был\s+скайн[еэ]т|была\s+подключена)\b", re.I)),
)

CONSULTATIVE_TOPICS: frozenset[str] = frozenset({
    "abonement_explain",
    "payment_explain",
    "tariff_details",
    "tariff_why_fit",
    "can_switch_tariff",
    "price_too_high",
    "post_promo",
    "large_flat_mesh",
})

STATIC_POLICY_TOPICS: frozenset[str] = frozenset({
    "no_tv",
    "router_rent_or_buy",
    "remote_router_setup",
    "cable_and_install",
    "uk_schedule",
    "autoprolongation",
    "payment_and_freeze",
    "promo_restrictions",
    "repair_tariff",
    "switch_provider_bonus",
    "external_ip",
})


def detect_objection_topics(user_text: str, state: ConsultState) -> list[str]:
    """Detect SkyNet customer objection / clarification topics from user utterance."""
    norm = " ".join(str(user_text or "").casefold().replace("ё", "е").split())
    if not norm:
        return []
    found: list[str] = []
    for name, pat in _OBJECTION_PATTERNS:
        if pat.search(norm):
            found.append(name)
    if state.needs.stay_months is not None and state.needs.stay_months <= 6 and "short_stay" not in found:
        if re.search(r"\b(?:месяц|срок|жив[её]м|сним|переед)\b", norm):
            found.append("short_stay")
    return found


def build_abonement_explanation(tariff: ScoredTariff | None, *, followup: bool = False) -> str:
    """Explain SkyNet abonement in plain spoken Russian without dumping numbers all at once."""
    if tariff is None:
        return (
            "Абонемент работает так: вы в личном кабинете оплачиваете интернет сразу за 3 месяца, полгода или год. "
            "За счёт предоплаты цена за месяц получается заметно ниже помесячной."
        )
    p = tariff.price
    best_abon = _best_monthly_rub(tariff)
    monthly = int(p.post_promo_monthly_rub)
    if followup:
        opts: list[str] = []
        if p.post_promo_90d_monthly_rub:
            opts.append(f"{p.post_promo_90d_monthly_rub} рублей на 3 месяца")
        if p.post_promo_180d_monthly_rub:
            opts.append(f"{p.post_promo_180d_monthly_rub} на полгода")
        if p.post_promo_365d_monthly_rub:
            opts.append(f"{p.post_promo_365d_monthly_rub} на год")
        opts_str = (", ".join(opts[:-1]) + " и " + opts[-1]) if len(opts) >= 2 else (opts[0] if opts else f"от {best_abon}")
        return (
            f"Если проще, вы оплачиваете весь период одним платежом: для {tariff.name} это {opts_str}. "
            "Срок и тариф потом можно поменять в личном кабинете."
        )
    discount_note = "почти вдвое дешевле" if best_abon * 2 <= monthly else "дешевле"
    return (
        "Абонемент работает так: вы в личном кабинете оплачиваете интернет сразу за 3 месяца, полгода или год. "
        f"За счёт этого месяц выходит {discount_note}, от {best_abon} рублей вместо {monthly}."
    )


def build_price_objection_reply(
    state: ConsultState,
    top: ScoredTariff | None,
    cheaper: ScoredTariff | None,
    *,
    include_abonement_explain: bool = False,
) -> str:
    """Address price objection with abonement savings and a cheaper tariff alternative when available."""
    if state.coverage and not state.coverage.promo_eligible and cheaper is None:
        return STATIC_QUESTIONS["soft_start_t100"]

    if top is None:
        return STATIC_QUESTIONS["soft_start_t100"]

    p = top.price
    best_abon = _best_monthly_rub(top)
    monthly = int(p.post_promo_monthly_rub)

    if cheaper is not None:
        cp = cheaper.price
        c_abon = _best_monthly_rub(cheaper)
        if cheaper.is_promo and cp.promo_monthly_rub is not None:
            c_part = f"{cp.promo_monthly_rub} рублей по акции и от {c_abon} потом"
        else:
            c_start = int(cp.post_promo_monthly_rub) + int(cp.connection_fee_30d_rub)
            c_part = f"первый месяц {c_start} рублей и от {c_abon} по абонементу"

        c_fit = (
            "его хватает до 8 устройств"
            if cheaper.speed_mbps <= 100
            else _short_speed_explainer(cheaper.speed_mbps, state.needs)
        )

        if include_abonement_explain:
            return (
                "По абонементу оплачивается сразу 3 месяца, полгода или год, "
                f"тогда выйдет от {best_abon} рублей вместо {monthly}. "
                f"Либо есть {cheaper.name}: {c_part}, {c_fit}."
            )
        return (
            f"По абонементу {top.name} выходит от {best_abon} рублей вместо {monthly}. "
            f"А если хочется дешевле, есть {cheaper.name}: {c_part}, {c_fit}."
        )

    if include_abonement_explain:
        return build_abonement_explanation(top, followup=False)
    return (
        f"Можно взять {top.name} по годовому абонементу за {best_abon} {_rub(best_abon)} "
        f"вместо {monthly} помесячно."
    )


def build_tariff_details_reply(state: ConsultState, top: ScoredTariff | None) -> str:
    """Build a detailed, plain-language explanation of speed, capacity, tasks, and extras for a tariff."""
    if top is None:
        return (
            "На тарифе 400 мегабит комфортно работают 10–15 устройств одновременно: "
            "фильмы, видеосозвоны и быстрая загрузка файлов идут без задержек."
        )
    cap = tariff_device_capacity(top.speed_mbps)
    speed_note = (
        f"{top.name} даёт 1000 мегабит в секунду, то есть целый 1 гигабит"
        if top.speed_mbps >= 800
        else f"{top.name} даёт скорость {top.speed_mbps} мегабит в секунду"
    )
    if top.speed_mbps >= 800:
        tasks_note = "тянет " + cap + ": фильмы в 4K, параллельные созвоны, игры и скачивание больших файлов за минуты"
    elif top.speed_mbps >= 400:
        tasks_note = "тянет " + cap + ": одновременные созвоны по работе, фильмы, игры на приставке и быструю загрузку файлов"
    else:
        tasks_note = "тянет " + cap + " на фильмы, соцсети, звонки и обычную работу"
    extras_parts: list[str] = []
    if top.includes_external_ip:
        extras_parts.append("внешний IP-адрес")
    if top.is_promo:
        extras_parts.append("бесплатное подключение за 0 рублей")
        extras_parts.append("ТВ и Иви на 30 дней в подарок")
    else:
        extras_parts.append("22 федеральных ТВ-канала бесплатно")
    extras_note = ", ".join(extras_parts)
    return f"{speed_note}, {tasks_note}. В тариф уже включены {extras_note}."


def build_payment_explanation(state: ConsultState, top: ScoredTariff | None) -> str:
    """Explain payment mechanics step by step in plain everyday Russian."""
    if top is None:
        return (
            "Наличные мастеру не нужны, оплата идёт через личный кабинет: сначала пополнение за первый период, "
            "а потом можно платить помесячно или взять абонемент со скидкой."
        )
    p = top.price
    best_abon = _best_monthly_rub(top)
    monthly = int(p.post_promo_monthly_rub)
    if top.is_promo and p.activation_deposit_rub is not None:
        dep = int(p.activation_deposit_rub)
        return (
            f"На {top.name} при подключении вы один раз пополняете счёт на {dep} {_rub(dep)}, "
            f"это оплата первых {p.promo_days} дней, само подключение бесплатное. "
            f"Дальше по желанию: {monthly} помесячно или от {best_abon} в месяц по абонементу."
        )
    conn = int(p.connection_fee_30d_rub)
    conn_note = f"плюс подключение {conn} {_rub(conn)}, " if conn else "подключение бесплатное, "
    return (
        f"Оплата через личный кабинет без наличных: на {top.name} помесячно {monthly} {_rub(monthly)}, "
        f"{conn_note}или по абонементу на 3, 6 или 12 месяцев выйдет от {best_abon} {_rub(best_abon)} в месяц."
    )


def build_tariff_fit_reply(
    state: ConsultState,
    top: ScoredTariff | None,
    cheaper: ScoredTariff | None,
    faster: ScoredTariff | None,
    *,
    include_price_comparison: bool = False,
) -> str:
    """Explain in plain Russian why the recommended speed fits vs an adjacent tier."""
    if top is None:
        return (
            "100 мегабит хватает до 8 устройств на фильмы и обычную работу, "
            "400 дают запас на одновременные созвоны и игры, а 1000 — это 1 гигабит с максимальным запасом."
        )

    if top.speed_mbps >= 800 and cheaper is not None:
        top_abon = _best_monthly_rub(top)
        ch_abon = _best_monthly_rub(cheaper)
        price_tail = ""
        if include_price_comparison:
            ch_promo = f"{cheaper.price.promo_monthly_rub} по акции и " if cheaper.is_promo and cheaper.price.promo_monthly_rub else ""
            price_tail = f" По деньгам {cheaper.name} дешевле: {ch_promo}от {ch_abon} в месяц вместо {top_abon}."
        return (
            f"1000 мегабит — это 1 гигабит, максимальный тариф: фильмы в 4K и большие игры скачиваются за минуты, "
            f"и при параллельной работе с запасом. На {cheaper.name} скорость {cheaper.speed_mbps} мегабит — "
            f"её уже хватает на удалёнку, созвоны и игры.{price_tail} Какой вариант ближе?"
        )

    if top.speed_mbps >= 400 and cheaper is not None and cheaper.speed_mbps <= 100:
        if include_price_comparison:
            ch_abon = _best_monthly_rub(cheaper)
            top_abon = _best_monthly_rub(top)
            return (
                f"{cheaper.speed_mbps} мегабит хватает до 8 устройств на фильмы и обычную работу, стоит от {ch_abon} по абонементу. "
                f"{top.speed_mbps} мегабит даёт запас на одновременные видеосозвоны и загрузки (от {top_abon} по абонементу), плюс включён внешний IP. "
                f"Оставим {top.name} или посмотрим {cheaper.name}?"
            )
        return (
            f"{cheaper.speed_mbps} мегабит хватает до 8 устройств на фильмы и обычную работу. "
            f"{top.speed_mbps} мегабит даёт запас, чтобы одновременные видеосозвоны и загрузки не тормозили, плюс включён внешний IP. "
            f"Оставим {top.name} или посмотрим {cheaper.name}?"
        )
    if top.speed_mbps <= 100:
        if faster is not None:
            return (
                "100 мегабит хватает до 8 устройств одновременно: фильмы, соцсети и обычная работа идут без тормозов. "
                f"Если захочется запас на тяжёлые загрузки, в личном кабинете всегда можно перейти на {faster.name}."
            )
        return "100 мегабит спокойно хватает до 8 устройств одновременно на фильмы, соцсети и обычную работу."
    return f"{tariff_plain_guide(top.tariff_id, top.speed_mbps)} Скорость потом можно сменить в личном кабинете."


def build_equipment_explanation(
    state: ConsultState,
    catalog: SkyNetCatalog,
    *,
    user_asked_mesh: bool = False,
) -> str:
    """Explain recommended Wi-Fi modules / router in plain Russian with module count, price, and total."""
    did = ""
    if state.recommendations is not None:
        for dev in state.recommendations.equipment:
            if dev.needed == "RECOMMENDED" and dev.category.value in ("wifi_large_flat", "wifi"):
                did = dev.device_id
                break
    if not did:
        rooms = state.needs.rooms_count or 0
        if rooms >= 4:
            did = "deco_m4_3pack"
        elif rooms >= 3:
            did = "deco_m4_2pack"
        else:
            did = "cudy_wr3000"

    dev_dict = catalog.get_device(did)
    price_rub = int(dev_dict["price_rub"]) if dev_dict is not None else 3500
    meta = equipment_spoken_meta(
        did,
        dev_dict.get("model_name", "") if dev_dict else "",
        price_rub,
        dev_dict.get("spoken_description", "") if dev_dict else "",
    )

    lead = "Это " if user_asked_mesh else "Подойдёт "
    if meta["modules_count"] >= 2:
        desc = (
            f"{lead}{meta['spoken_name']} за {price_rub} {_rub(price_rub)}: "
            "они работают как одна сеть, чтобы сигнал не пропадал в дальних комнатах."
        )
    elif did == "cudy_m3000":
        desc = f"{lead}{meta['spoken_name']} за {price_rub} {_rub(price_rub)} для ровного сигнала по всей квартире."
    else:
        desc = f"{lead}наш {meta['spoken_name']} за {price_rub} {_rub(price_rub)}, мастер настроит его бесплатно."

    payment = build_payment_summary(state, catalog, include_recommended_equipment=False)
    if payment is not None:
        total_with_eq = int(payment["tariff_due_rub"]) + price_rub
        return f"{desc} Вместе с тарифом итого {total_with_eq} {_rub(total_with_eq)}."
    return desc


def build_objection_reply(topics: list[str], state: ConsultState, catalog: SkyNetCatalog) -> str:
    """Build concise, verified, jargon-free answer for consultative and policy objections."""
    if not topics:
        return ""
    fragments: list[str] = []
    bundle = state.recommendations
    pool = (bundle.all_scored_tariffs or bundle.top_tariffs) if bundle else []
    selected_tid = state.order_fields.selected_tariff_id
    top = next((t for t in pool if t.tariff_id == selected_tid), None) if selected_tid else None
    if top is None and bundle and bundle.top_tariffs:
        top = bundle.top_tariffs[0]
    cheaper = find_cheaper_alternative(bundle, top)
    faster = find_faster_alternative(bundle, top)

    if "abonement_explain" in topics and "price_too_high" in topics:
        return build_price_objection_reply(state, top, cheaper, include_abonement_explain=True)
    if "tariff_why_fit" in topics and "price_too_high" in topics:
        return build_tariff_fit_reply(state, top, cheaper, faster, include_price_comparison=True)

    for topic in topics:
        if len(fragments) >= 1:
            break
        if topic == "abonement_explain":
            fragments.append(build_abonement_explanation(top, followup=False))
        elif topic == "payment_explain":
            fragments.append(build_payment_explanation(state, top))
        elif topic == "tariff_details":
            fragments.append(build_tariff_details_reply(state, top))
        elif topic == "tariff_why_fit":
            fragments.append(build_tariff_fit_reply(state, top, cheaper, faster))
        elif topic == "can_switch_tariff":
            fragments.append(
                "Скорость и срок оплаты всегда можно поменять в личном кабинете, например начать со ста мегабит и потом поднять до четырёхсот."
            )
        elif topic == "no_tv":
            fragments.append(STATIC_QUESTIONS["no_tv_policy"])
        elif topic in ("router_rent_or_buy", "remote_router_setup"):
            fragments.append(STATIC_QUESTIONS["router_buy_and_remote_setup"])
        elif topic == "autoprolongation":
            fragments.append(STATIC_QUESTIONS["autoprolongation_info"])
        elif topic == "uk_schedule":
            fragments.append(
                "Монтажники работают с 10 до 21 часа: интервалы с 10 до 13, с 13 до 17 или с 17 до 21 часа. В домах с графиком УК — обычно до 18 часов."
            )
        elif topic == "cable_and_install":
            fragments.append(STATIC_QUESTIONS["connection_and_cable_info"])
        elif topic == "payment_and_freeze":
            fragments.append(STATIC_QUESTIONS["payment_and_freeze_policy"])
        elif topic == "promo_restrictions":
            fragments.append(STATIC_QUESTIONS["promo_restrictions_policy"])
        elif topic == "hesitation_defer":
            fragments.append(STATIC_QUESTIONS["cancel_tentative_booking"])
        elif topic == "old_router":
            fragments.append(
                "Старый роутер урежет скорость до сотни. Мастер настроит ваш бесплатно или привезёт гигабитный за 3500 рублей."
            )
        elif topic == "tv_setup":
            if state.needs.tv_is_smart is True:
                fragments.append(
                    "На Smart TV приставка не нужна, 22 канала идут бесплатно."
                )
            else:
                fragments.append(
                    "Для обычного телевизора есть проводная приставка за 3600 рублей или беспроводная за 4700."
                )
        elif topic == "large_flat_mesh":
            fragments.append(build_equipment_explanation(state, catalog))
        elif topic == "short_stay":
            stay = state.needs.stay_months
            if state.coverage and state.coverage.promo_eligible and top and top.is_promo:
                p = top.price
                fragments.append(
                    f"На {stay or 4} месяца подойдёт {top.name}: пополнение {p.activation_deposit_rub} рублей за {p.promo_days} дней, без привязки."
                )
            else:
                fragments.append(
                    "На короткий срок подойдёт абонемент на 90 дней от 800 рублей в месяц или Т-100 на месяц за 1100."
                )
        elif topic == "external_ip":
            fragments.append(
                "Внешний IP включён в тарифы от 400 мегабит, либо есть Т-100 Pro от 700 рублей в месяц."
            )
        elif topic == "switch_provider_bonus":
            fragments.append(
                "Бонус за переход не суммируется с промо Хочу, обычно промо-тариф выгоднее."
            )
        elif topic == "repair_tariff":
            fragments.append(
                "На время ремонта есть тариф за 50 рублей в месяц для резервирования линии."
            )
        elif topic == "price_too_high":
            fragments.append(build_price_objection_reply(state, top, cheaper, include_abonement_explain=False))

    return " ".join(fragments).strip()


def missing_order_fields_ru(state: ConsultState) -> list[str]:
    """List missing /order/-aligned fields needed to finalize a ticket."""
    f = state.order_fields
    missing: list[str] = []
    if state.address.status == BuildingStatus.READY:
        if not f.first_name and not f.last_name:
            missing.append("имя и фамилию")
        elif not f.last_name:
            missing.append("фамилию")
        elif not f.first_name:
            missing.append("имя")

        floor_val = f.floor if f.floor is not None else state.address.floor
        flat_val = f.flat or state.address.flat
        if floor_val is None and not flat_val:
            missing.append("этаж и номер квартиры")
        elif floor_val is None:
            missing.append("этаж")
        elif not flat_val:
            missing.append("номер квартиры")

        if not f.phone:
            missing.append("телефон")
        if not f.work_date and not f.work_time:
            missing.append("удобный день и время мастера")
        elif not f.work_time:
            missing.append("время визита мастера")
        elif not f.work_date:
            missing.append("день визита мастера")
    else:
        if not f.phone:
            missing.append("телефон")
        if not f.first_name:
            missing.append("имя")
    return missing


def format_missing_order_prompt(
    state: ConsultState,
    catalog: SkyNetCatalog | None = None,
    *,
    include_payment_summary: bool = False,
    ask_router: bool = False,
) -> str:
    """Ask concisely only for missing /order/ fields, optionally stating exact totals and router choice first."""
    missing = missing_order_fields_ru(state)
    if state.address.status != BuildingStatus.READY:
        if not missing:
            return "Контакты записаны. Скажите оформляйте, и я передам запрос."
        if len(missing) == 2:
            return STATIC_QUESTIONS["ask_check_contacts"]
        return f"Хорошо, назовите {missing[0]} для связи."

    prefix = ""
    if include_payment_summary and catalog is not None:
        payment = build_payment_summary(state, catalog)
        if payment is not None:
            prefix = f"{payment['spoken_total_summary']} "

    if not missing:
        if ask_router:
            return f"{prefix}Скажите, роутер свой или добавить наш за 3500 рублей, и подтвердите оформление.".strip()
        return f"{prefix}Все данные готовы. Подтвердите оформление заявки.".strip()
    if len(missing) == 4 and not prefix and not ask_router:
        return STATIC_QUESTIONS["ask_all_order_fields"]
    fields_str = missing[0] if len(missing) == 1 else ", ".join(missing[:-1]) + " и " + missing[-1]
    if ask_router:
        lead = prefix or "Договорились. "
        return f"{lead}Скажите, роутер свой или добавить наш за 3500 рублей, и назовите {fields_str}.".strip()
    lead = prefix or "Договорились, "
    if prefix:
        return f"{prefix}Назовите {fields_str}.".strip()
    return f"{lead}назовите {fields_str}.".strip()


_WEEKDAY_SLOT_LABELS: dict[str, str] = {
    "сегодня": "сегодня",
    "завтра": "завтра",
    "послезавтра": "послезавтра",
    "выходные": "в выходные",
    "будни": "в будни",
    "понедельник": "в понедельник",
    "вторник": "во вторник",
    "среда": "в среду",
    "среду": "в среду",
    "четверг": "в четверг",
    "пятница": "в пятницу",
    "пятницу": "в пятницу",
}


def _format_slot_day(work_date: str) -> str:
    raw = str(work_date or "").strip()
    mapped = _WEEKDAY_SLOT_LABELS.get(raw.casefold())
    if mapped:
        return mapped
    return raw


def format_order_closing_reply(
    state: ConsultState,
    ticket: TicketRecord,
    catalog: SkyNetCatalog | None = None,
) -> str:
    """Format concise final ticket confirmation (<=30 words) with exact ticket_id and totals."""
    if ticket.ticket_type == TicketType.ORDER:
        f = state.order_fields
        slot_parts = [p for p in (_format_slot_day(f.work_date), f.work_time) if p]
        slot_note = f", мастер {' '.join(slot_parts)}" if slot_parts else ""
        pay_note = ""
        if catalog is not None:
            payment = build_payment_summary(state, catalog)
            if payment is not None:
                pay_note = f" {payment['closing_payment_note']}"
        elif f.total_due_on_connect_rub is not None:
            pay_note = f" К оплате {f.total_due_on_connect_rub} {_rub(int(f.total_due_on_connect_rub))}."
        slot_ask = "" if slot_parts else " На какой день записать мастера?"
        reply = f"Заявка {ticket.ticket_id} оформлена{slot_note}.{pay_note} Понадобится паспорт, наличные не нужны.{slot_ask}"
        if len(reply.split()) > 30:
            # Keep strictly <= 30 words while preserving ticket_id, exact total, passport/cash memo, and slot status
            compact_pay = ""
            if catalog is not None:
                payment = build_payment_summary(state, catalog)
                if payment is not None:
                    tot = int(payment["total_due_on_connect_rub"])
                    compact_pay = f" Итого {tot} {_rub(tot)}."
            elif f.total_due_on_connect_rub is not None:
                compact_pay = f" Итого {f.total_due_on_connect_rub} {_rub(int(f.total_due_on_connect_rub))}."
            reply = f"Заявка {ticket.ticket_id} оформлена{slot_note}.{compact_pay} Нужен паспорт, наличные не нужны.{slot_ask}"
        return " ".join(reply.split())
    if ticket.ticket_type == TicketType.ADDRESS_CHECK:
        return f"Запрос {ticket.ticket_id} на проверку адреса оформила. Специалисты проверят дом и свяжутся с вами."
    if ticket.ticket_type == TicketType.PLANNED_LEAD:
        return f"Обращение {ticket.ticket_id} записала. Как только дом подключат, мы вам позвоним."
    return f"Обращение {ticket.ticket_id} передала бизнес-менеджеру, он скоро с вами свяжется."
