"""Dialog flow state machine, static RAM bridge fillers, canonical static questions, and /order/ speech builders."""
from __future__ import annotations

import re
from typing import Any
from typing import TYPE_CHECKING

from contracts.schemas import (
    BuildingStatus,
    ConsultState,
    DialogNode,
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


def address_key(state: ConsultState) -> str:
    """Canonical normalized key for current address so offers never carry over across address changes."""
    a = state.address
    parts = (a.city, a.street, a.house, a.corpus, a.building, a.literal)
    return "|".join(" ".join(str(p or "").casefold().replace("ё", "е").split()) for p in parts)


def has_required_contact_fields(state: ConsultState) -> bool:
    """Minimum required caller contacts before creating any ticket: first_name + phone."""
    f = state.order_fields
    return bool(str(f.first_name or "").strip() and str(f.phone or "").strip())


def required_action(state: ConsultState, ctx: Any = None) -> str:
    """Determine next required dialog action for route guardrails and delivery tracking."""
    if state.ticket_id or state.node == DialogNode.EXIT:
        return "close"
    if state.intent in (IntentType.TECH_SUPPORT, IntentType.BILLING, IntentType.B2B):
        return "close"
    if state.address.street and not state.address.house:
        return "ask_house"
    if not state.address.street or not state.address.house or state.coverage is None:
        return "ask_address"
    if state.address.status in (BuildingStatus.UNKNOWN, BuildingStatus.PLANNED, BuildingStatus.B2B_ONLY):
        return "ask_contacts" if state.conditions_confirmed else "present_check_offer"
    if state.recommendations is None or state.node == DialogNode.NEEDS_DISCOVERY:
        return "ask_needs"
    if state.conditions_confirmed:
        return "ask_contacts"
    delivered = ctx.get_delivered_offer() if (ctx is not None and hasattr(ctx, "get_delivered_offer")) else None
    cur_addr_key = address_key(state)
    chosen_tid = state.order_fields.selected_tariff_id
    tariff_delivered = bool(
        delivered is not None
        and delivered.delivered
        and delivered.kind == "tariff"
        and delivered.address_key == cur_addr_key
        and (not chosen_tid or delivered.tariff_id == chosen_tid or chosen_tid in delivered.offered_tariff_ids)
        and (ctx is None or ctx.presented_tariffs)
        and state.post_promo_explained
    )
    if not tariff_delivered:
        return "present_tariff"
    top = state.recommendations.top_tariffs[0] if state.recommendations.top_tariffs else None
    if (
        top is not None
        and top.speed_mbps >= 400
        and state.needs.has_own_router is None
        and ctx is not None
        and not getattr(ctx, "asked_router_question", False)
    ):
        return "ask_router"
    return "confirm_offer"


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

    if active_speed >= 400 and state.needs.has_own_router is None:
        return "ask_router"
    return "confirm_offer"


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


def _short_speed_explainer(speed_mbps: int) -> str:
    if speed_mbps <= 100:
        return "хватит для фильмов и работы"
    if speed_mbps <= 250:
        return "хватит для работы и фильмов"
    if speed_mbps <= 500:
        return "хватит для созвонов и фильмов"
    return "хватит для большой семьи и 4K"


def format_spoken_tariff_summary(
    tariff: ScoredTariff,
    *,
    include_post_promo: bool = True,
    detailed_abonements: bool = False,
    stay_months: int | None = None,
) -> str:
    """Format 1 tariff in concise everyday Russian (<=32 words, abonements on request)."""
    p = tariff.price
    abon = (
        p.post_promo_365d_monthly_rub
        or p.post_promo_180d_monthly_rub
        or p.post_promo_90d_monthly_rub
        or p.post_promo_monthly_rub
    )
    explainer = _short_speed_explainer(tariff.speed_mbps)

    if detailed_abonements:
        opts: list[str] = []
        if p.post_promo_90d_monthly_rub:
            opts.append(f"{p.post_promo_90d_monthly_rub} {_rub(p.post_promo_90d_monthly_rub)} на 3 месяца")
        if p.post_promo_180d_monthly_rub:
            opts.append(f"{p.post_promo_180d_monthly_rub} на полгода")
        if p.post_promo_365d_monthly_rub:
            opts.append(f"{p.post_promo_365d_monthly_rub} на год")
        abon_text = ", ".join(opts) if opts else f"от {abon} по абонементу"
        if tariff.is_promo:
            return (
                f"{tariff.name}, после акции {p.post_promo_monthly_rub} {_rub(p.post_promo_monthly_rub)} "
                f"помесячно или по абонементу: {abon_text}."
            )
        return (
            f"{tariff.name}, без акции {p.post_promo_monthly_rub} {_rub(p.post_promo_monthly_rub)} "
            f"помесячно или по абонементу: {abon_text}."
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
            f"Первые {p.promo_days} дней по {p.promo_monthly_rub} {_rub(p.promo_monthly_rub)} в месяц."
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
    ("autoprolongation", re.compile(r"\b(?:автопродлен\w*|продл\w*\s+автоматическ\w*|как\s+продлева\w*|что\s+будет\s+после\s+промо)\b", re.I)),
    ("post_promo", re.compile(r"\b(?:после\s+акции|после\s+промо|когда\s+акция\s+законч\w*|на\s+[45]-?[йм]\s+месяц|потом\s+сколько|сколько\s+будем\s+платить|без\s+скачка|абонемент\w*)\b", re.I)),
    ("price_too_high", re.compile(r"\b(?:дорого\w*|подешевле|давайте\s+дешевле|другой\s+тариф|не\s+подходит\s+по\s+цене|снизить\s+цену|дороговат\w*|мягкий\s+старт|на\s+(?:один|1)\s+месяц)\b", re.I)),
    ("hesitation_defer", re.compile(r"\b(?:подумаю|посоветуюсь|перезвоню\s+позже|пока\s+не\s+готов\w*|не\s+сейчас|посмотрю\s+условия|сравню|сравнить\s+с|отмените\s+бронь|пока\s+не\s+оформля\w*)\b", re.I)),
    ("short_stay", re.compile(r"\b(?:съ[её]мн\w*|снимаю|снимаем|арендую|временн\w*|на\s+(?:полгода|\d{1,2}\s*месяц\w*|пару\s+месяц\w*))\b", re.I)),
    ("remote_router_setup", re.compile(r"\b(?:куплю\s+(?:роутер\s+)?позже|удаленн\w*\s+настройк\w*|потом\s+настро\w*\s+роутер\w*|настроить\s+удаленн\w*)\b", re.I)),
    ("router_rent_or_buy", re.compile(r"\b(?:аренд\w*\s+роутер\w*|роутер\w*\s+в\s+аренд\w*|рассрочк\w*\s+на\s+роутер\w*|обязательно\s+(?:ли\s+)?(?:брать|покупать)\s+роутер\w*|сколько\s+стоит\s+роутер\w*|настро\w*\s+роутер\w*)\b", re.I)),
    ("old_router", re.compile(r"\b(?:старый\s+роутер\w*|роутер\w*(?:[,;\s]+(?:ему|ей|нам|уже|около|примерно|лет|года)){0,3}\s*\d{1,2}\s*(?:лет|года|год)|роутер\w*\s+(?:лет|года)\s+\d+|роутеру\s+(?:\d+\s*(?:лет|года|год)|(?:лет|года))|две\s+антенны|100\s*мегабит\w*\s+роутер\w*|потянет\s+ли\s+(?:мой\s+)?роутер\w*|не\s+знаю\s+какой\s+роутер\w*)\b", re.I)),
    ("large_flat_mesh", re.compile(r"\b(?:тр[её]шк\w*|3\s*комн|4\s*комн|толст\w*\s+стен\w*|дальн\w*\s+комнат\w*|м[её]ртв\w*\s+зон\w*|два\s+этажа|mesh|меш)\b", re.I)),
    ("no_tv", re.compile(r"\b(?:без\s+тв|тв\s+не\s+нужн\w*|телевизор\s+не\s+нужн\w*|уберите\s+тв|отключите\s+тв|не\s+смотрю\s+телевизор)\b", re.I)),
    ("tv_setup", re.compile(r"\b(?:приставк\w*|смарт\s*тв|smart\s*tv|обычн\w*\s+телевизор|старый\s+телевизор|как\s+смотреть\s+тв|два\s+телевизора|федеральн\w*\s+канал|иви|ivi)\b", re.I)),
    ("external_ip", re.compile(r"\b(?:белый\s+ip|белый\s+айпи|внешний\s+ip|статический\s+ip|выделенный\s+ip|для\s+камер|для\s+сервера|удаленн\w*\s+доступ)\b", re.I)),
    ("switch_provider_bonus", re.compile(r"\b(?:бонус\s+за\s+переход|другого?\s+провайдер\w*|перехожу\s+от|ростелеком\w*|дом[\s.]*ру|билайн\w*|мтс|подключи\s+друга)\b", re.I)),
    ("repair_tariff", re.compile(r"\b(?:ид[её]т\s+ремонт|в\s+квартире\s+ремонт|заедем\s+позже|чернов\w*\s+отделк\w*|кабель\s+заранее)\b", re.I)),
    ("uk_schedule", re.compile(r"\b(?:график\s+ук|управляющ\w*\s+компан\w*|щитов\w*|до\s+18(?::00)?|вечером\s+можно\s+ли|в\s+какое\s+время\s+мастер)\b", re.I)),
    ("cable_and_install", re.compile(r"\b(?:8-?жильн\w*|4-?жильн\w*|какой\s+кабель|скрыт\w*\s+платеж\w*|когда\s+приедет\s+мастер|как\s+быстро\s+подключ\w*)\b", re.I)),
    ("payment_and_freeze", re.compile(r"\b(?:наличн\w*|оплата\s+мастеру|заморозк\w*|в\s+отпуск|блокировк\w*|посуточн\w*|отложенн\w*\s+плат[её]ж)\b", re.I)),
    ("promo_restrictions", re.compile(r"\b(?:кто\s+может\s+подключ\w*|условия\s+акции|ограничения\s+акции|уже\s+был\s+скайн[еэ]т|была\s+подключена)\b", re.I)),
)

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


def build_objection_reply(topics: list[str], state: ConsultState, catalog: SkyNetCatalog) -> str:
    """Build concise, verified, jargon-free answer for 1 topic per turn."""
    if not topics:
        return ""
    fragments: list[str] = []
    top = state.recommendations.top_tariffs[0] if (state.recommendations and state.recommendations.top_tariffs) else None

    for topic in topics:
        if len(fragments) >= 1:
            break
        if topic == "no_tv":
            fragments.append(STATIC_QUESTIONS["no_tv_policy"])
        elif topic in ("router_rent_or_buy", "remote_router_setup"):
            fragments.append(STATIC_QUESTIONS["router_buy_and_remote_setup"])
        elif topic == "autoprolongation":
            fragments.append(STATIC_QUESTIONS["autoprolongation_info"])
        elif topic == "uk_schedule":
            fragments.append(STATIC_QUESTIONS["uk_schedule_note"])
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
            fragments.append(
                "Для большой квартиры есть комплект из 2 точек за 11000 рублей или из 3 точек за 16000."
            )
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
            if state.coverage and not state.coverage.promo_eligible:
                fragments.append(STATIC_QUESTIONS["soft_start_t100"])
            elif top is not None:
                p = top.price
                best_abon = p.post_promo_365d_monthly_rub or p.post_promo_180d_monthly_rub or p.post_promo_monthly_rub
                fragments.append(
                    f"Можно взять {top.name} по годовому абонементу за {best_abon} {_rub(best_abon)} вместо {p.post_promo_monthly_rub} помесячно."
                )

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


def format_missing_order_prompt(state: ConsultState) -> str:
    """Ask concisely only for missing /order/ fields."""
    missing = missing_order_fields_ru(state)
    if state.address.status != BuildingStatus.READY:
        if not missing:
            return "Контакты записаны. Скажите оформляйте, и я передам запрос."
        if len(missing) == 2:
            return STATIC_QUESTIONS["ask_check_contacts"]
        return f"Хорошо, назовите {missing[0]} для связи."

    if not missing:
        return "Все данные готовы. Подтвердите оформление заявки."
    if len(missing) == 4:
        return STATIC_QUESTIONS["ask_all_order_fields"]
    fields_str = missing[0] if len(missing) == 1 else ", ".join(missing[:-1]) + " и " + missing[-1]
    return f"Договорились, назовите {fields_str}."


def _format_slot_day(work_date: str) -> str:
    raw = str(work_date or "").strip()
    if raw in ("Сегодня", "Завтра", "Послезавтра", "Выходные", "Будни", "Понедельник", "Вторник", "Среда", "Четверг", "Пятница"):
        return raw.lower()
    return raw


def format_order_closing_reply(state: ConsultState, ticket: TicketRecord) -> str:
    """Format concise final ticket confirmation (<=30 words) with exact ticket_id."""
    if ticket.ticket_type == TicketType.ORDER:
        f = state.order_fields
        slot_parts = [p for p in (_format_slot_day(f.work_date), f.work_time) if p]
        slot_note = f", мастер {' '.join(slot_parts)}" if slot_parts else ""
        return f"Заявка {ticket.ticket_id} оформлена{slot_note}. Понадобится паспорт, наличные не нужны."
    if ticket.ticket_type == TicketType.ADDRESS_CHECK:
        return f"Запрос {ticket.ticket_id} на проверку адреса оформила. Специалисты проверят дом и свяжутся с вами."
    if ticket.ticket_type == TicketType.PLANNED_LEAD:
        return f"Обращение {ticket.ticket_id} записала. Как только дом подключат, мы вам позвоним."
    return f"Обращение {ticket.ticket_id} передала бизнес-менеджеру, он скоро с вами свяжется."
