"""Dialog flow state machine, static RAM bridge fillers, and jargon-free Russian speech builders."""
from __future__ import annotations

from contracts.schemas import (
    BuildingStatus,
    ConsultState,
    DialogNode,
    IntentType,
    RecommendationBundle,
    ScoredTariff,
)

GREETING_PHRASE = "Здравствуйте, меня зовут Марина, консультант компании СкайНэт. Чем могу вам помочь?"

FILLER_PHRASES: dict[str, tuple[str, ...]] = {
    "check_address": (
        "Секундочку, проверю ваш дом по базе...",
        "Минутку, посмотрю, что можно подключить по этому адресу...",
        "Сейчас быстро проверю техническую возможность по дому...",
    ),
    "recommend_tariffs": (
        "Так, секунду, подберу лучшие варианты под ваши задачи...",
        "Минутку, посмотрю, какие тарифы дадут нужный запас скорости...",
        "Секундочку, прикину пару вариантов под вашу квартиру...",
    ),
    "recalc_post_promo": (
        "Сейчас быстро пересчитаю стоимость после окончания акции...",
        "Секундочку, сравню помесячную оплату и абонементы после промо...",
        "Минутку, посмотрю, какой вариант выгоднее на длинном сроке...",
    ),
    "create_ticket": (
        "Секундочку, всё фиксирую и оформляю заявку...",
        "Минутку, передаю данные специалисту и формирую номер...",
        "Сейчас всё запишу и сразу назову вам номер...",
    ),
}


def build_resume_greeting(state: ConsultState) -> str:
    addr = state.address.normalized_label or "вашему адресу"
    return (
        f"Здравствуйте, это снова Марина из СкайНэт. Вижу, мы недавно остановились на подборе "
        f"по адресу {addr}. Продолжим с этого места?"
    )


def select_next_node(state: ConsultState) -> DialogNode:
    """Deterministic state transitions enforcing address verification before tariff recommendations."""
    if state.ticket_id:
        return DialogNode.EXIT
    if state.intent in (IntentType.TECH_SUPPORT, IntentType.BILLING, IntentType.B2B):
        return DialogNode.CONFIRM_AND_SLOT
    if not state.address.street or not state.address.house or state.coverage is None:
        return DialogNode.ADDRESS_CHECK
    if state.address.status in (BuildingStatus.B2B_ONLY, BuildingStatus.PLANNED):
        return DialogNode.CONFIRM_AND_SLOT
    if state.address.status == BuildingStatus.UNKNOWN:
        return DialogNode.CONFIRM_AND_SLOT
    has_needs = any([
        state.needs.people_count is not None,
        state.needs.simultaneous_calls is not None,
        state.needs.work_from_home,
        state.needs.gaming_or_4k,
        state.needs.rooms_count is not None,
    ])
    if not has_needs and state.recommendations is None:
        return DialogNode.NEEDS_DISCOVERY
    if state.recommendations is None:
        return DialogNode.RECOMMEND_COMPARE
    if state.conditions_confirmed:
        return DialogNode.CONFIRM_AND_SLOT
    return DialogNode.REFINE_AND_OBJECTIONS


def format_spoken_tariff_summary(tariff: ScoredTariff, *, include_post_promo: bool = True) -> str:
    """Format tariff in plain everyday Russian without technical jargon."""
    p = tariff.price
    if tariff.is_promo and p.promo_monthly_rub is not None:
        base = (
            f"«{tariff.name}» — {tariff.speed_mbps} мегабит в секунду. {tariff.human_speed_explainer} "
            f"Первые {p.promo_days} дней по {p.promo_monthly_rub} рублей в месяц "
            f"(при подключении вносится {p.activation_deposit_rub} рублей, монтаж бесплатно)."
        )
        if include_post_promo:
            abon = p.post_promo_365d_monthly_rub or p.post_promo_180d_monthly_rub or p.post_promo_monthly_rub
            base += (
                f" После акции — {p.post_promo_monthly_rub} рублей при помесячной оплате "
                f"или от {abon} рублей в месяц по абонементу."
            )
        return base

    abon = p.post_promo_365d_monthly_rub or p.post_promo_180d_monthly_rub or p.post_promo_monthly_rub
    return (
        f"«{tariff.name}» — {tariff.speed_mbps} мегабит в секунду. {tariff.human_speed_explainer} "
        f"Без акции: {p.post_promo_monthly_rub} рублей помесячно или от {abon} рублей в месяц по абонементу."
    )


def format_spoken_equipment_hint(bundle: RecommendationBundle) -> str:
    """Describe recommended hardware in human language (never raw model codes)."""
    parts: list[str] = []
    if bundle.router_warning:
        parts.append(bundle.router_warning)
    rec_devices = [d for d in bundle.equipment if d.needed == "RECOMMENDED"]
    if rec_devices:
        parts.append(f"Из оборудования лучше всего подойдёт {rec_devices[0].spoken_description}.")
    return " ".join(parts).strip()
