"""Deterministic Product, Conversion, Geo-Coverage, QA & Voice Ops Analytics for SkyNet Signal."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from functools import lru_cache
import inspect
import io
import json
from pathlib import Path
import statistics
from typing import Any

from contracts.schemas import (
    AuditCheckItem,
    BuildingStatus,
    ConsultState,
    CustomerNeeds,
    DialogNode,
    IntentType,
    TicketRecord,
)
from dialog.flows import detect_objection_topics
from geo.spb_resolver import format_address_label
from skynet_domain.catalog import SkyNetCatalog
from skynet_domain.coverage import (
    CoverageService,
    _canonical_city_label,
    _extract_street_components,
    _norm_city,
    canonical_street_key,
    normalize_street_parts,
)
from skynet_domain.recommender import estimate_required_bandwidth_mbps
from skynet_domain.storage import SkyNetStorage
from voice_core.call_recorder import list_recorded_calls

_STREETS_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "spb_streets_data.json"
_SCENARIOS_PATH = Path(__file__).resolve().parent.parent / "tests" / "arena" / "scenarios.json"
_ALLOWED_SOURCES: frozenset[str] = frozenset({"all", "live", "arena_demo"})

# All 73 metro stations from data/spb_streets_data.json mapped to administrative districts.
_METRO_TO_DISTRICT: dict[str, str] = {
    # Приморский район
    "Беговая": "Приморский район",
    "Зенит": "Приморский район",
    "Комендантский проспект": "Приморский район",
    "Старая Деревня": "Приморский район",
    "Пионерская": "Приморский район",
    "Чёрная речка": "Приморский район",
    # Выборгский район
    "Парнас": "Выборгский район",
    "Проспект Просвещения": "Выборгский район",
    "Озерки": "Выборгский район",
    "Удельная": "Выборгский район",
    "Лесная": "Выборгский район",
    "Выборгская": "Выборгский район",
    # Калининский район
    "Гражданский проспект": "Калининский район",
    "Академическая": "Калининский район",
    "Политехническая": "Калининский район",
    "Площадь Мужества": "Калининский район",
    "Площадь Ленина": "Калининский район",
    # Мурино (ЛО)
    "Девяткино": "Мурино (ЛО)",
    # Центральный район
    "Чернышевская": "Центральный район",
    "Площадь Восстания": "Центральный район",
    "Владимирская": "Центральный район",
    "Маяковская": "Центральный район",
    "Гостиный двор": "Центральный район",
    "Невский проспект": "Центральный район",
    "Достоевская": "Центральный район",
    "Лиговский проспект": "Центральный район",
    "Площадь Александра Невского": "Центральный район",
    # Адмиралтейский район
    "Адмиралтейская": "Адмиралтейский район",
    "Садовая": "Адмиралтейский район",
    "Сенная площадь": "Адмиралтейский район",
    "Спасская": "Адмиралтейский район",
    "Звенигородская": "Адмиралтейский район",
    "Пушкинская": "Адмиралтейский район",
    "Технологический институт": "Адмиралтейский район",
    "Балтийская": "Адмиралтейский район",
    "Фрунзенская": "Адмиралтейский район",
    "Театральная": "Адмиралтейский район",
    # Василеостровский район
    "Василеостровская": "Василеостровский район",
    "Приморская": "Василеостровский район",
    "Горный институт": "Василеостровский район",
    # Петроградский район
    "Петроградская": "Петроградский район",
    "Горьковская": "Петроградский район",
    "Спортивная": "Петроградский район",
    "Чкаловская": "Петроградский район",
    "Крестовский остров": "Петроградский район",
    # Кировский / Красносельский
    "Нарвская": "Кировский / Красносельский",
    "Кировский завод": "Кировский / Красносельский",
    "Автово": "Кировский / Красносельский",
    "Ленинский проспект": "Кировский / Красносельский",
    "Ленинский": "Кировский / Красносельский",
    "Проспект Ветеранов": "Кировский / Красносельский",
    # Московский район
    "Московские ворота": "Московский район",
    "Электросила": "Московский район",
    "Парк Победы": "Московский район",
    "Московская": "Московский район",
    "Звёздная": "Московский район",
    "Купчино": "Московский район",
    # Фрунзенский район
    "Обводный канал": "Фрунзенский район",
    "Волковская": "Фрунзенский район",
    "Бухарестская": "Фрунзенский район",
    "Международная": "Фрунзенский район",
    "Проспект Славы": "Фрунзенский район",
    "Дунайская": "Фрунзенский район",
    # Пушкинский (Шушары)
    "Шушары": "Пушкинский (Шушары)",
    # Невский район
    "Елизаровская": "Невский район",
    "Ломоносовская": "Невский район",
    "Пролетарская": "Невский район",
    "Обухово": "Невский район",
    "Рыбацкое": "Невский район",
    "Проспект Большевиков": "Невский район",
    "Улица Дыбенко": "Невский район",
    # Красногвардейский район
    "Новочеркасская": "Красногвардейский район",
    "Ладожская": "Красногвардейский район",
}

_SUBURB_DISTRICT_MAP: dict[str, tuple[str, str]] = {
    "мурино": ("Мурино (ЛО)", "Девяткино"),
    "девяткино": ("Мурино (ЛО)", "Девяткино"),
    "новое девяткино": ("Новое Девяткино (ЛО)", "Девяткино"),
    "кудрово": ("Кудрово (ЛО)", "Улица Дыбенко"),
    "шушары": ("Пушкинский (Шушары)", "Шушары"),
    "парголово": ("Выборгский (Парголово)", "Парнас"),
    "колпино": ("Колпинский район", ""),
    "пушкин": ("Пушкинский район", ""),
    "всеволожск": ("Всеволожский р-н (ЛО)", ""),
    "янино-1": ("Янино (ЛО)", "Ладожская"),
    "янино": ("Янино (ЛО)", "Ладожская"),
    "бугры": ("Бугры (ЛО)", "Девяткино"),
    "новогорелово": ("Новогорелово (ЛО)", "Проспект Ветеранов"),
}

_STREET_TYPE_PRIORITY: dict[str, int] = {
    "проспект": 0,
    "улица": 1,
    "бульвар": 2,
    "набережная": 3,
    "шоссе": 4,
    "площадь": 5,
    "линия": 6,
    "переулок": 7,
    "аллея": 8,
    "проезд": 9,
    "дорога": 10,
}

_DROP_NODE_LABELS: dict[str, str] = {
    DialogNode.GREETING_ROUTER.value: "Приветствие и маршрутизация",
    DialogNode.ADDRESS_CHECK.value: "Проверка адреса",
    DialogNode.NEEDS_DISCOVERY.value: "Выяснение потребностей",
    DialogNode.RECOMMEND_COMPARE.value: "Подбор и презентация тарифа",
    DialogNode.REFINE_AND_OBJECTIONS.value: "Отработка возражений и цены после акции",
    DialogNode.CONFIRM_AND_SLOT.value: "Сбор контактов и слота",
    DialogNode.EXIT.value: "Завершено без заявки",
}

_PAYMENT_PERIOD_LABELS: tuple[tuple[str, str], ...] = (
    ("promo", "Промо-период (Хочу)"),
    ("30d", "Помесячно (30 дн.)"),
    ("90d", "Абонемент 90 дн."),
    ("180d", "Абонемент 180 дн."),
    ("365d", "Годовой абонемент (365 дн.)"),
)

_BUILDING_STATUS_LABELS: tuple[tuple[str, str], ...] = (
    (BuildingStatus.READY.value, "Подключён (READY)"),
    (BuildingStatus.UNKNOWN.value, "Нет в базе / проверка (UNKNOWN)"),
    (BuildingStatus.PLANNED.value, "Планируется (PLANNED)"),
    (BuildingStatus.B2B_ONLY.value, "Только юрлица (B2B_ONLY)"),
)

_OBJECTION_TITLES: dict[str, str] = {
    "post_promo": "Цена после окончания промо-акции",
    "price_too_high": "Возражение «Дорого» / запрос дешевле",
    "abonement_explain": "Как работает абонемент",
    "tariff_why_fit": "Почему выбран тариф / сравнение вариантов",
    "can_switch_tariff": "Можно ли позже сменить тариф или скорость",
    "old_router": "Сомнения по старому роутеру",
    "hesitation_defer": "Пауза «Подумаю / не готов сейчас»",
    "short_stay": "Съёмное жильё / короткий срок",
    "switch_provider_bonus": "Переход от другого провайдера / бонус",
    "no_tv": "Отказ от ТВ / «телевизор не нужен»",
    "tv_setup": "Подключение ТВ / нужна ли приставка",
    "large_flat_mesh": "Большая квартира / мёртвые зоны Wi-Fi",
    "external_ip": "Запрос внешнего (белого) IP-адреса",
    "router_rent_or_buy": "Аренда, рассрочка или покупка роутера",
    "remote_router_setup": "Покупка и настройка роутера позже",
    "autoprolongation": "Автопродление абонемента после промо",
    "uk_schedule": "График работы мастера и УК",
    "cable_and_install": "Кабель в квартире и сроки монтажа",
    "payment_and_freeze": "Способ оплаты / наличные / заморозка",
    "promo_restrictions": "Условия и ограничения акции «Хочу»",
    "repair_tariff": "Резервирование линии на время ремонта",
}

_AUDIT_CHECKS_META: tuple[tuple[str, str, bool], ...] = (
    ("ADDRESS_VERIFIED_OR_CHECKED", "Адрес распознан и проверен", True),
    ("POST_PROMO_DISCLOSED", "Объяснена стоимость после акции", True),
    ("NO_HALLUCINATED_PRICES", "Все названные цены из каталога SkyNet", True),
    ("NO_TECH_JARGON_OR_CLICHES", "Живой язык без кодов моделей и штампов", False),
    ("ROUTER_CHECK_HIGH_SPEED", "Проверка роутера на высокой скорости (≥400 Мбит/с)", False),
    ("TICKET_MATCHES_COVERAGE", "Тип заявки соответствует статусу адреса", True),
    ("EXPLICIT_CONFIRMATION_GATE", "Заявка оформлена только после согласия клиента", True),
)

_MEANINGFUL_NEEDS_KEYS: tuple[str, ...] = (
    "people_count",
    "rooms_count",
    "simultaneous_calls",
    "work_from_home",
    "gaming_or_4k",
    "needs_tv",
    "needs_external_ip",
    "stay_months",
    "budget_monthly_rub",
    "budget_post_promo_max_rub",
    "has_own_router",
    "requested_tariff_id",
)

_CUSTOMER_NEEDS_ALLOWED_FIELDS: frozenset[str] = frozenset(CustomerNeeds.model_fields.keys())


def _norm_street_text(street: str) -> str:
    return " ".join(str(street or "").strip().casefold().replace("ё", "е").split())


@lru_cache(maxsize=1)
def _load_spb_geo_index() -> tuple[
    tuple[tuple[str, float, float], ...],
    dict[str, tuple[float, float]],
    dict[str, tuple[float, float]],
    dict[str, tuple[float, float]],
]:
    if not _STREETS_DATA_PATH.is_file():
        return (), {}, {}, {}
    payload = json.loads(_STREETS_DATA_PATH.read_text(encoding="utf-8"))
    metros = tuple(
        (str(m[0]), float(m[1]), float(m[2]))
        for m in payload.get("metro", [])
        if isinstance(m, list) and len(m) >= 3
    )
    by_exact: dict[str, tuple[float, float]] = {}
    by_canonical: dict[str, tuple[float, float]] = {}
    core_ranked: dict[str, tuple[int, tuple[float, float]]] = {}

    for item in payload.get("streets", []):
        if not isinstance(item, list) or len(item) < 4:
            continue
        name, city_name, lat, lon = str(item[0]), str(item[1]), float(item[2]), float(item[3])
        if city_name != "Санкт-Петербург":
            continue
        coords = (lat, lon)
        norm_name = _norm_street_text(name)
        by_exact.setdefault(norm_name, coords)
        ck = canonical_street_key(name)
        if ck:
            by_canonical.setdefault(ck, coords)
        stype, number, base_name, _ = _extract_street_components(name)
        core = " ".join(p for p in (number, base_name) if p)
        if core:
            prio = _STREET_TYPE_PRIORITY.get(stype, 50)
            prev = core_ranked.get(core)
            if prev is None or prio < prev[0]:
                core_ranked[core] = (prio, coords)

    by_core = {k: v[1] for k, v in core_ranked.items()}
    return metros, by_exact, by_canonical, by_core


def resolve_district_and_metro(city: str, street: str) -> tuple[str, str]:
    """Resolve administrative district (SPb/LO) and nearest metro station using street centroid."""
    clean_city = str(city or "").strip()
    clean_street = str(street or "").strip()
    norm_c = _norm_city(clean_city)

    if norm_c != "санкт-петербург":
        if norm_c in _SUBURB_DISTRICT_MAP:
            return _SUBURB_DISTRICT_MAP[norm_c]
        label = _canonical_city_label(clean_city)
        return (f"{label} (ЛО)", "") if label else ("Не указан", "")

    if not clean_street:
        return "Не указан", ""

    metros, by_exact, by_canonical, by_core = _load_spb_geo_index()
    if not metros:
        return "Санкт-Петербург (прочие)", ""

    norm_s = _norm_street_text(clean_street)
    coords = by_exact.get(norm_s)
    if coords is None:
        ck = canonical_street_key(clean_street)
        if ck:
            coords = by_canonical.get(ck)
    if coords is None:
        core, _, _ = normalize_street_parts(clean_street)
        if core:
            coords = by_core.get(core)

    if coords is None:
        return "Санкт-Петербург (прочие)", ""

    lat, lon = coords
    nearest_name, _, _ = min(
        metros,
        key=lambda m: (lat - m[1]) ** 2 + ((lon - m[2]) * 0.5) ** 2,
    )
    district = _METRO_TO_DISTRICT.get(nearest_name, "Санкт-Петербург (прочие)")
    return district, nearest_name


def _synthesize_legacy_row(
    session_id: str,
    *,
    cp_state: ConsultState | None,
    cp_epoch: float | None,
    ticket: TicketRecord | None,
) -> dict[str, Any]:
    """Build a PII-free analytics dict from legacy ticket/checkpoint tables."""
    t_type = ticket.ticket_type.value if ticket is not None else ""
    agr_status = ticket.agreement_status.value if ticket is not None else ""
    addr = ticket.address if ticket is not None else (cp_state.address if cp_state is not None else None)

    city = str(addr.city if addr else "Санкт-Петербург").strip() or "Санкт-Петербург"
    street = str(addr.street if addr else "").strip()
    house = str(addr.house if addr else "").strip()
    corpus = str(addr.corpus if addr else "").strip()
    address_label = (
        str(addr.normalized_label or "").strip()
        or format_address_label(city=city, street=street, house=house, corpus=corpus)
    )

    if cp_state is not None and cp_state.coverage is not None:
        building_status = cp_state.coverage.status.value
    elif addr is not None and street and house:
        building_status = addr.status.value
    elif t_type == "ORDER":
        building_status = BuildingStatus.READY.value
    elif t_type == "ADDRESS_CHECK":
        building_status = BuildingStatus.UNKNOWN.value
    elif t_type == "PLANNED_LEAD":
        building_status = BuildingStatus.PLANNED.value
    elif t_type == "B2B" and street:
        building_status = BuildingStatus.B2B_ONLY.value
    else:
        building_status = "UNCHECKED"

    if cp_state is not None and cp_state.intent != IntentType.UNKNOWN:
        intent = cp_state.intent.value
    elif t_type in ("TECH_SUPPORT", "BILLING", "B2B"):
        intent = t_type
    elif t_type in ("ORDER", "ADDRESS_CHECK", "PLANNED_LEAD") or bool(street):
        intent = IntentType.NEW_CONNECTION.value
    else:
        intent = IntentType.UNKNOWN.value

    if ticket is not None:
        final_node = DialogNode.EXIT.value
    elif cp_state is not None:
        final_node = cp_state.node.value
    else:
        final_node = DialogNode.GREETING_ROUTER.value

    is_order = t_type == "ORDER"
    address_checked = bool(
        (cp_state is not None and cp_state.coverage is not None)
        or (bool(street and house) and building_status != "UNCHECKED")
    )
    recommended = bool(is_order or (cp_state is not None and cp_state.recommendations is not None))
    post_promo_explained = bool(is_order or (cp_state is not None and cp_state.post_promo_explained))
    conditions_confirmed = bool(
        t_type in ("ORDER", "ADDRESS_CHECK", "PLANNED_LEAD")
        or (cp_state is not None and cp_state.conditions_confirmed)
    )

    # Strictly guard against counting non-ORDER tickets (CHK/PLN/SUP/BIL/B2B) as tariff orders
    if is_order and ticket is not None:
        selected_tariff_id = str(ticket.order_fields.selected_tariff_id or "")
        selected_payment_period = str(ticket.order_fields.selected_payment_period or "")
        selected_devices = list(ticket.order_fields.selected_device_ids or [])
        total_due_rub = ticket.order_fields.total_due_on_connect_rub
    elif ticket is None and cp_state is not None and building_status == BuildingStatus.READY.value:
        selected_tariff_id = str(cp_state.order_fields.selected_tariff_id or "")
        selected_payment_period = str(cp_state.order_fields.selected_payment_period or "")
        selected_devices = list(cp_state.order_fields.selected_device_ids or [])
        total_due_rub = cp_state.order_fields.total_due_on_connect_rub if selected_tariff_id else None
    else:
        selected_tariff_id = ""
        selected_payment_period = ""
        selected_devices = []
        total_due_rub = None

    needs_dict: dict[str, Any] = {}
    if cp_state is not None:
        needs_dict = cp_state.needs.model_dump(exclude={"notes"})

    ts_fallback = (
        datetime.fromtimestamp(cp_epoch, timezone.utc).isoformat()
        if cp_epoch is not None
        else datetime.now(timezone.utc).isoformat()
    )
    created_at = ticket.created_at if ticket is not None else ((cp_state.updated_at if cp_state else "") or ts_fallback)
    updated_at = created_at

    return {
        "session_id": session_id,
        "source": "live",
        "channel": "chat",
        "created_at": created_at,
        "updated_at": updated_at,
        "intent": intent,
        "final_node": final_node,
        "building_status": building_status,
        "city": city,
        "street": street,
        "house": house,
        "corpus": corpus,
        "address_label": address_label,
        "address_checked": address_checked,
        "recommended": recommended,
        "post_promo_explained": post_promo_explained,
        "conditions_confirmed": conditions_confirmed,
        "resumed_from_checkpoint": False,
        "address_switched": False,
        "tariff_switched": False,
        "router_warning": bool(
            cp_state is not None and cp_state.recommendations and cp_state.recommendations.router_warning
        ),
        "promo_eligible": (cp_state.coverage.promo_eligible if (cp_state and cp_state.coverage) else None),
        "max_mbps": int(cp_state.coverage.max_mbps) if (cp_state and cp_state.coverage) else (1000 if is_order else 0),
        "requested_tariff_id": str(cp_state.needs.requested_tariff_id or "") if cp_state else "",
        "requested_tariff_verdict": (
            str(cp_state.recommendations.requested_tariff_check.verdict_code)
            if (cp_state and cp_state.recommendations and cp_state.recommendations.requested_tariff_check)
            else ""
        ),
        "selected_tariff_id": selected_tariff_id,
        "selected_payment_period": selected_payment_period,
        "selected_devices": selected_devices,
        "needs": needs_dict,
        "objections": [],
        "ticket_id": ticket.ticket_id if ticket is not None else (str(cp_state.ticket_id or "") if cp_state else ""),
        "ticket_type": t_type,
        "agreement_status": agr_status,
        "total_due_rub": total_due_rub,
        "audit_score": None,
        "audit_passed_critical": None,
        "audit_checks": [],
        "turns_count": 0,
        "duration_s": None,
        "latency_p50_ms": None,
        "barge_in_count": 0,
    }


def _load_unified_rows(
    storage: SkyNetStorage,
    *,
    source: str,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if source not in _ALLOWED_SOURCES:
        raise ValueError(f"Unsupported analytics source: {source!r}")

    all_persisted = storage.list_session_analytics(source=None, limit=5000)
    persisted_ids = {str(r["session_id"]) for r in all_persisted}
    persisted_live = [r for r in all_persisted if r.get("source") != "arena_demo"]
    persisted_demo = [r for r in all_persisted if r.get("source") == "arena_demo"]

    tickets = storage.list_tickets(limit=500)
    checkpoints = storage.list_session_checkpoints_raw(limit=500)

    tickets_by_sid: dict[str, TicketRecord] = {}
    for t in tickets:
        if t.session_id and t.session_id not in tickets_by_sid:
            tickets_by_sid[t.session_id] = t

    checkpoints_by_sid: dict[str, tuple[float, ConsultState]] = {}
    for sid, _completed, epoch_ts, cp_state in checkpoints:
        if sid and sid not in checkpoints_by_sid:
            checkpoints_by_sid[sid] = (epoch_ts, cp_state)

    legacy_live: list[dict[str, Any]] = []
    legacy_sids = (set(tickets_by_sid) | set(checkpoints_by_sid)) - persisted_ids
    for sid in legacy_sids:
        if sid.startswith("demo-arena-"):
            continue
        cp_entry = checkpoints_by_sid.get(sid)
        cp_epoch, cp_state = cp_entry if cp_entry is not None else (None, None)
        ticket = tickets_by_sid.get(sid)
        legacy_live.append(
            _synthesize_legacy_row(sid, cp_state=cp_state, cp_epoch=cp_epoch, ticket=ticket)
        )

    live_rows = persisted_live + legacy_live
    demo_rows = persisted_demo
    total_count = len(live_rows) + len(demo_rows)
    counts_by_source = {
        "total": total_count,
        "all": total_count,
        "live": len(live_rows),
        "arena_demo": len(demo_rows),
    }

    if source == "live":
        active = live_rows
    elif source == "arena_demo":
        active = demo_rows
    else:
        active = live_rows + demo_rows

    active.sort(key=lambda r: str(r.get("updated_at") or r.get("created_at") or ""), reverse=True)
    return active, counts_by_source


def _is_routed_other(row: dict[str, Any]) -> bool:
    return (
        row.get("intent") in ("TECH_SUPPORT", "BILLING", "B2B")
        or row.get("ticket_type") in ("TECH_SUPPORT", "BILLING", "B2B")
    )


def _is_target_new_connection(row: dict[str, Any]) -> bool:
    intent = str(row.get("intent") or "UNKNOWN")
    if intent == "NEW_CONNECTION":
        return True
    if intent == "UNKNOWN":
        return bool(
            row.get("address_checked")
            or row.get("ticket_type") in ("ORDER", "ADDRESS_CHECK", "PLANNED_LEAD")
        )
    return False


def _is_valid_order(row: dict[str, Any]) -> bool:
    return (
        row.get("ticket_type") == "ORDER"
        and row.get("agreement_status") in ("CONDITIONS_AGREED", "")
    )


def _derive_order_financials(
    row: dict[str, Any],
    catalog: SkyNetCatalog,
) -> tuple[int, int, int, int]:
    """Return (connect_due_rub, post_promo_arpu_rub, first_year_ltv_rub, equipment_rub) for an ORDER row."""
    eq_rub = sum(
        int(dev["price_rub"])
        for did in (row.get("selected_devices") or [])
        if (dev := catalog.get_device(str(did))) is not None
    )
    tid = str(row.get("selected_tariff_id") or "")
    tariff = catalog.get_tariff(tid) if tid else None
    stored_due = row.get("total_due_rub")

    if tariff is None:
        due = int(stored_due) if stored_due is not None else eq_rub
        return due, 0, due, eq_rub

    price = catalog.calculate_price_breakdown(tid)
    if stored_due is not None:
        connect_due = int(stored_due)
    else:
        if tariff.get("is_promo"):
            base_due = int(price.activation_deposit_rub or 0)
        else:
            period = str(row.get("selected_payment_period") or "")
            if not period:
                period = "365d" if price.post_promo_365d_monthly_rub else "30d"
            if period == "365d" and price.post_promo_365d_monthly_rub:
                base_due = 12 * int(price.post_promo_365d_monthly_rub)
            elif period == "180d" and price.post_promo_180d_monthly_rub:
                base_due = 6 * int(price.post_promo_180d_monthly_rub)
            elif period == "90d" and price.post_promo_90d_monthly_rub:
                base_due = 3 * int(price.post_promo_90d_monthly_rub) + int(price.connection_fee_90d_plus_rub)
            else:
                base_due = int(price.post_promo_monthly_rub) + int(price.connection_fee_30d_rub)
        connect_due = base_due + eq_rub

    arpu = int(price.post_promo_365d_monthly_rub or price.post_promo_monthly_rub)
    first_year_ltv = int(price.first_year_total_abonement_post_rub) + eq_rub
    return connect_due, arpu, first_year_ltv, eq_rub


def _safe_customer_needs(raw_needs: Any) -> tuple[CustomerNeeds | None, bool]:
    if not isinstance(raw_needs, dict):
        return None, False
    has_meaningful = any(
        raw_needs.get(k) not in (None, False, "", [], {})
        for k in _MEANINGFUL_NEEDS_KEYS
    )
    if not has_meaningful:
        return None, False
    filtered = {k: v for k, v in raw_needs.items() if k in _CUSTOMER_NEEDS_ALLOWED_FIELDS}
    try:
        return CustomerNeeds.model_validate(filtered), True
    except Exception:
        return None, False


def _build_voice_ops(
    call_logs_dir: Path | str | None,
    *,
    source: str,
) -> dict[str, Any]:
    if source == "arena_demo" or call_logs_dir is None:
        note = (
            "В срезе «Демо (Арена)» прогоняются текстовые сценарии; живые аудиозаписи доступны во вкладках «Все» и «Live»."
            if source == "arena_demo"
            else "Директория логов аудиозвонков не подключена; локальный STT GigaAM-v3 ONNX работает по 0 ₽/мин."
        )
        return {
            "recorded_calls": 0,
            "avg_duration_s": None,
            "latency_p50_e2e_ms": None,
            "latency_p95_e2e_ms": None,
            "avg_asr_ms": None,
            "avg_tts_ttfb_ms": None,
            "total_replies": 0,
            "cached_replies": 0,
            "cache_hit_pct": 0.0,
            "avg_barge_ins": 0.0,
            "clean_audio_pct": 0.0,
            "stt_cost_per_min_rub": 0,
            "scope_note": note,
        }

    calls = [c for c in list_recorded_calls(call_logs_dir, limit=200) if isinstance(c, dict)]
    if not calls:
        return {
            "recorded_calls": 0,
            "avg_duration_s": None,
            "latency_p50_e2e_ms": None,
            "latency_p95_e2e_ms": None,
            "avg_asr_ms": None,
            "avg_tts_ttfb_ms": None,
            "total_replies": 0,
            "cached_replies": 0,
            "cache_hit_pct": 0.0,
            "avg_barge_ins": 0.0,
            "clean_audio_pct": 0.0,
            "stt_cost_per_min_rub": 0,
            "scope_note": "Записанных голосовых звонков пока нет. После первого WebSocket-звонка здесь появятся реальные задержки, TTFB и кэш мостиков.",
        }

    durations: list[float] = []
    p50_vals: list[float] = []
    p95_vals: list[float] = []
    asr_vals: list[float] = []
    ttfb_vals: list[float] = []
    barge_vals: list[int] = []
    total_replies = 0
    cached_replies = 0
    clean_count = 0

    for c in calls:
        if c.get("duration_s") is not None:
            try:
                durations.append(float(c["duration_s"]))
            except (TypeError, ValueError):
                pass
        lat = c.get("latency_summary") if isinstance(c.get("latency_summary"), dict) else {}
        if lat.get("p50_e2e_ms") is not None:
            try:
                p50_vals.append(float(lat["p50_e2e_ms"]))
            except (TypeError, ValueError):
                pass
        if lat.get("p95_e2e_ms") is not None:
            try:
                p95_vals.append(float(lat["p95_e2e_ms"]))
            except (TypeError, ValueError):
                pass
        stt = c.get("stt_summary") if isinstance(c.get("stt_summary"), dict) else {}
        if stt.get("avg_asr_ms") is not None:
            try:
                asr_vals.append(float(stt["avg_asr_ms"]))
            except (TypeError, ValueError):
                pass
        tts = c.get("tts_summary") if isinstance(c.get("tts_summary"), dict) else {}
        if tts.get("avg_ttfb_ms") is not None:
            try:
                ttfb_vals.append(float(tts["avg_ttfb_ms"]))
            except (TypeError, ValueError):
                pass
        total_replies += int(tts.get("replies") or 0)
        cached_replies += int(tts.get("cached_replies") or 0)
        barge_vals.append(int(c.get("barge_in_count") or 0))
        issues = c.get("issues_detected")
        if isinstance(issues, list) and len(issues) == 0:
            clean_count += 1

    n_calls = len(calls)
    return {
        "recorded_calls": n_calls,
        "avg_duration_s": round(statistics.mean(durations), 1) if durations else None,
        "latency_p50_e2e_ms": round(statistics.median(p50_vals), 1) if p50_vals else None,
        "latency_p95_e2e_ms": round(statistics.median(p95_vals), 1) if p95_vals else None,
        "avg_asr_ms": round(statistics.mean(asr_vals), 1) if asr_vals else None,
        "avg_tts_ttfb_ms": round(statistics.mean(ttfb_vals), 1) if ttfb_vals else None,
        "total_replies": total_replies,
        "cached_replies": cached_replies,
        "cache_hit_pct": round(cached_replies * 100.0 / total_replies, 1) if total_replies else 0.0,
        "avg_barge_ins": round(statistics.mean(barge_vals), 1) if barge_vals else 0.0,
        "clean_audio_pct": round(clean_count * 100.0 / n_calls, 1),
        "stt_cost_per_min_rub": 0,
        "scope_note": f"По {n_calls} живым аудиозаписям из браузерного WebSocket; локальный GigaAM-v3 ONNX STT — 0 ₽/мин.",
    }


def build_analytics_summary(
    storage: SkyNetStorage,
    catalog: SkyNetCatalog,
    call_logs_dir: Path | str | None = None,
    *,
    source: str = "all",
) -> dict[str, Any]:
    """Compute complete PII-free 7-block SkyNet Signal analytics summary."""
    rows, counts_by_source = _load_unified_rows(storage, source=source)
    total_sessions = len(rows)

    target_new_connection = sum(1 for r in rows if _is_target_new_connection(r))
    routed_other_dept = sum(1 for r in rows if _is_routed_other(r))
    order_rows = [r for r in rows if _is_valid_order(r)]
    orders_count = len(order_rows)
    address_checks_count = sum(1 for r in rows if r.get("ticket_type") == "ADDRESS_CHECK")
    planned_leads_count = sum(1 for r in rows if r.get("ticket_type") == "PLANNED_LEAD")
    abandoned_count = max(
        0,
        total_sessions - orders_count - address_checks_count - planned_leads_count - routed_other_dept,
    )

    connect_dues: list[int] = []
    arpu_vals: list[int] = []
    ltv_vals: list[int] = []
    router_attach_count = 0
    equipment_revenue_rub = 0

    order_fin_by_sid: dict[str, tuple[int, int, int, int]] = {}
    for r in order_rows:
        due, arpu, ltv, eq_rub = _derive_order_financials(row=r, catalog=catalog)
        order_fin_by_sid[str(r["session_id"])] = (due, arpu, ltv, eq_rub)
        connect_dues.append(due)
        if arpu > 0:
            arpu_vals.append(arpu)
        ltv_vals.append(ltv)
        valid_devs = [did for did in (r.get("selected_devices") or []) if catalog.get_device(str(did)) is not None]
        if valid_devs:
            router_attach_count += 1
        equipment_revenue_rub += eq_rub

    scored_rows = [r for r in rows if r.get("audit_score") is not None]
    avg_audit_score = (
        round(sum(int(r["audit_score"]) for r in scored_rows) / len(scored_rows), 1)
        if scored_rows
        else None
    )
    audit_pass_critical_pct = (
        round(sum(1 for r in scored_rows if r.get("audit_passed_critical")) * 100.0 / len(scored_rows), 1)
        if scored_rows
        else None
    )

    resumed_rows = [r for r in rows if r.get("resumed_from_checkpoint")]
    resumed_sessions_count = len(resumed_rows)
    resumed_converted_count = sum(
        1 for r in resumed_rows if r.get("ticket_type") in ("ORDER", "ADDRESS_CHECK", "PLANNED_LEAD")
    )

    overview = {
        "total_sessions": total_sessions,
        "target_new_connection": target_new_connection,
        "routed_other_dept": routed_other_dept,
        "orders_count": orders_count,
        "address_checks_count": address_checks_count,
        "planned_leads_count": planned_leads_count,
        "abandoned_count": abandoned_count,
        "conversion_to_order_pct": (
            round(orders_count * 100.0 / target_new_connection, 1) if target_new_connection else 0.0
        ),
        "conversion_all_sessions_pct": (
            round(orders_count * 100.0 / total_sessions, 1) if total_sessions else 0.0
        ),
        "avg_connect_check_rub": round(sum(connect_dues) / len(connect_dues)) if connect_dues else 0,
        "total_connect_revenue_rub": sum(connect_dues),
        "avg_post_promo_arpu_rub": round(sum(arpu_vals) / len(arpu_vals)) if arpu_vals else 0,
        "estimated_first_year_ltv_rub": sum(ltv_vals),
        "router_attach_count": router_attach_count,
        "router_attach_rate_pct": (
            round(router_attach_count * 100.0 / orders_count, 1) if orders_count else 0.0
        ),
        "equipment_revenue_rub": equipment_revenue_rub,
        "avg_audit_score": avg_audit_score,
        "audit_pass_critical_pct": audit_pass_critical_pct,
        "resumed_sessions_count": resumed_sessions_count,
        "resumed_converted_count": resumed_converted_count,
    }

    # --- Block 1: Funnel ---
    step_counts = {
        "started": total_sessions,
        "new_connection": 0,
        "address_checked": 0,
        "house_ready": 0,
        "recommended": 0,
        "post_promo": 0,
        "confirmed": 0,
        "order_created": 0,
    }
    for r in rows:
        is_ord = _is_valid_order(r)
        is_ready = r.get("building_status") == BuildingStatus.READY.value
        has_rec = bool(r.get("recommended"))
        s_order = is_ord
        s_confirmed = s_order or (bool(r.get("conditions_confirmed")) and (is_ready or has_rec))
        s_post_promo = s_confirmed or (bool(r.get("post_promo_explained")) and (is_ready or has_rec))
        s_recommended = s_post_promo or has_rec
        s_house_ready = s_recommended or is_ready
        s_addr_checked = s_house_ready or bool(r.get("address_checked")) or (
            r.get("building_status") in ("READY", "UNKNOWN", "PLANNED", "B2B_ONLY") and bool(str(r.get("street") or "").strip())
        )
        s_new_conn = s_addr_checked or _is_target_new_connection(r)

        if s_new_conn:
            step_counts["new_connection"] += 1
        if s_addr_checked:
            step_counts["address_checked"] += 1
        if s_house_ready:
            step_counts["house_ready"] += 1
        if s_recommended:
            step_counts["recommended"] += 1
        if s_post_promo:
            step_counts["post_promo"] += 1
        if s_confirmed:
            step_counts["confirmed"] += 1
        if s_order:
            step_counts["order_created"] += 1

    step_defs = (
        ("started", "Всего обращений"),
        ("new_connection", "Запрос нового подключения"),
        ("address_checked", "Адрес распознан и проверен"),
        ("house_ready", "Дом подключён к SkyNet (READY)"),
        ("recommended", "Подобран и озвучен тариф"),
        ("post_promo", "Раскрыта цена после акции"),
        ("confirmed", "Клиент подтвердил условия"),
        ("order_created", "Оформлена заявка SKY"),
    )
    funnel_steps: list[dict[str, Any]] = []
    prev_cnt = total_sessions
    for idx, (skey, slabel) in enumerate(step_defs):
        cnt = step_counts[skey]
        pct_start = round(cnt * 100.0 / total_sessions, 1) if total_sessions else 0.0
        if idx == 0:
            pct_prev = 100.0 if total_sessions else 0.0
        else:
            pct_prev = round(cnt * 100.0 / prev_cnt, 1) if prev_cnt else 0.0
        funnel_steps.append(
            {
                "key": skey,
                "label": slabel,
                "count": cnt,
                "pct_of_start": pct_start,
                "pct_of_prev": pct_prev,
            }
        )
        prev_cnt = cnt

    outcomes = [
        {"key": "ORDER", "label": "Заявка на подключение", "count": orders_count},
        {"key": "ADDRESS_CHECK", "label": "Проверка адреса (CHK)", "count": address_checks_count},
        {"key": "PLANNED_LEAD", "label": "Лист ожидания (PLN)", "count": planned_leads_count},
        {"key": "ROUTED", "label": "Перевод в отдел", "count": routed_other_dept},
        {"key": "ABANDONED", "label": "Отвал / без заявки", "count": abandoned_count},
    ]
    for o in outcomes:
        o["pct"] = round(o["count"] * 100.0 / total_sessions, 1) if total_sessions else 0.0

    abandoned_rows = [r for r in rows if not str(r.get("ticket_id") or "").strip() and not _is_routed_other(r)]
    drop_counts: dict[str, int] = {}
    for r in abandoned_rows:
        node = str(r.get("final_node") or DialogNode.GREETING_ROUTER.value)
        drop_counts[node] = drop_counts.get(node, 0) + 1
    abandoned_denom = len(abandoned_rows)
    drop_offs = [
        {
            "node": node,
            "label": _DROP_NODE_LABELS.get(node, node),
            "count": cnt,
            "pct": round(cnt * 100.0 / abandoned_denom, 1) if abandoned_denom else 0.0,
        }
        for node, cnt in sorted(drop_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    funnel = {
        "steps": funnel_steps,
        "outcomes": outcomes,
        "drop_offs": drop_offs,
    }

    # --- Block 2: Tariff Mix ---
    tariff_buckets: dict[str, dict[str, Any]] = {}
    period_counts: dict[str, int] = {}
    eq_buckets: dict[str, dict[str, Any]] = {}

    for r in order_rows:
        sid = str(r["session_id"])
        due, _arpu, ltv, _eq = order_fin_by_sid[sid]
        tid = str(r.get("selected_tariff_id") or "")
        if tid:
            b = tariff_buckets.get(tid)
            if b is None:
                t_info = catalog.get_tariff(tid)
                price = catalog.calculate_price_breakdown(tid) if t_info else None
                abon = (
                    (
                        price.post_promo_365d_monthly_rub
                        or price.post_promo_180d_monthly_rub
                        or price.post_promo_90d_monthly_rub
                        or price.post_promo_monthly_rub
                    )
                    if price
                    else 0
                )
                b = {
                    "tariff_id": tid,
                    "name": t_info["name"] if t_info else tid,
                    "speed_mbps": int(t_info["speed_mbps"]) if t_info else 0,
                    "is_promo": bool(t_info.get("is_promo")) if t_info else False,
                    "count": 0,
                    "dues": [],
                    "post_promo_monthly_rub": int(price.post_promo_monthly_rub) if price else 0,
                    "post_promo_abon_rub": int(abon),
                    "first_year_potential_rub": 0,
                }
                tariff_buckets[tid] = b
            b["count"] += 1
            b["dues"].append(due)
            b["first_year_potential_rub"] += ltv

        period = str(r.get("selected_payment_period") or "")
        if period:
            period_counts[period] = period_counts.get(period, 0) + 1

        for did in (r.get("selected_devices") or []):
            dev = catalog.get_device(str(did))
            if dev is None:
                continue
            eb = eq_buckets.get(dev["device_id"])
            if eb is None:
                eb = {
                    "device_id": dev["device_id"],
                    "name": dev["model_name"],
                    "price_rub": int(dev["price_rub"]),
                    "count": 0,
                    "revenue_rub": 0,
                }
                eq_buckets[dev["device_id"]] = eb
            eb["count"] += 1
            eb["revenue_rub"] += int(dev["price_rub"])

    tariffs_list = [
        {
            "tariff_id": b["tariff_id"],
            "name": b["name"],
            "speed_mbps": b["speed_mbps"],
            "is_promo": b["is_promo"],
            "count": b["count"],
            "share_pct": round(b["count"] * 100.0 / orders_count, 1) if orders_count else 0.0,
            "avg_connect_check_rub": round(sum(b["dues"]) / len(b["dues"])) if b["dues"] else 0,
            "post_promo_monthly_rub": b["post_promo_monthly_rub"],
            "post_promo_abon_rub": b["post_promo_abon_rub"],
            "first_year_potential_rub": b["first_year_potential_rub"],
        }
        for b in sorted(tariff_buckets.values(), key=lambda x: (-x["count"], -x["speed_mbps"]))
    ]

    payment_periods = [
        {
            "period": pkey,
            "label": plabel,
            "count": period_counts.get(pkey, 0),
            "share_pct": round(period_counts.get(pkey, 0) * 100.0 / orders_count, 1) if orders_count else 0.0,
        }
        for pkey, plabel in _PAYMENT_PERIOD_LABELS
        if period_counts.get(pkey, 0) > 0
    ]

    equipment_list = [
        {
            "device_id": e["device_id"],
            "name": e["name"],
            "count": e["count"],
            "revenue_rub": e["revenue_rub"],
            "share_of_orders_pct": round(e["count"] * 100.0 / orders_count, 1) if orders_count else 0.0,
        }
        for e in sorted(eq_buckets.values(), key=lambda x: (-x["count"], -x["revenue_rub"]))
    ]

    tariff_mix = {
        "orders_total": orders_count,
        "tariffs": tariffs_list,
        "payment_periods": payment_periods,
        "equipment": equipment_list,
        "consultant_impact": {
            "tariff_switched_count": sum(1 for r in rows if r.get("tariff_switched")),
            "requested_underpowered_caught": sum(
                1 for r in rows if r.get("requested_tariff_verdict") == "UNDERPOWERED"
            ),
            "requested_unavailable_caught": sum(
                1 for r in rows if r.get("requested_tariff_verdict") == "UNAVAILABLE_AT_ADDRESS"
            ),
            "router_warnings_issued": sum(1 for r in rows if r.get("router_warning")),
        },
    }

    # --- Block 3: Demand & Coverage ---
    checked_rows = [
        r
        for r in rows
        if r.get("address_checked")
        and r.get("building_status") in ("READY", "UNKNOWN", "PLANNED", "B2B_ONLY")
    ]
    checked_total = len(checked_rows)
    status_counts: dict[str, int] = {}
    for r in checked_rows:
        st = str(r["building_status"])
        status_counts[st] = status_counts.get(st, 0) + 1

    building_statuses = [
        {
            "status": st,
            "label": label,
            "count": status_counts.get(st, 0),
            "pct": round(status_counts.get(st, 0) * 100.0 / checked_total, 1) if checked_total else 0.0,
        }
        for st, label in _BUILDING_STATUS_LABELS
    ]

    district_buckets: dict[str, dict[str, Any]] = {}
    uncovered_addr_buckets: dict[tuple[str, str, str, str], dict[str, Any]] = {}

    for r in rows:
        street = str(r.get("street") or "").strip()
        if not (r.get("address_checked") or street):
            continue
        city = str(r.get("city") or "Санкт-Петербург").strip() or "Санкт-Петербург"
        house = str(r.get("house") or "").strip()
        corpus = str(r.get("corpus") or "").strip()
        district, metro = resolve_district_and_metro(city, street)
        b_status = str(r.get("building_status") or "UNCHECKED")

        db = district_buckets.get(district)
        if db is None:
            db = {
                "district": district,
                "total": 0,
                "ready": 0,
                "uncovered": 0,
                "planned": 0,
                "b2b_only": 0,
                "orders": 0,
                "sample_metro": metro,
            }
            district_buckets[district] = db
        elif not db["sample_metro"] and metro:
            db["sample_metro"] = metro

        db["total"] += 1
        if b_status == BuildingStatus.READY.value:
            db["ready"] += 1
        elif b_status == BuildingStatus.UNKNOWN.value:
            db["uncovered"] += 1
        elif b_status == BuildingStatus.PLANNED.value:
            db["planned"] += 1
        elif b_status == BuildingStatus.B2B_ONLY.value:
            db["b2b_only"] += 1
        if _is_valid_order(r):
            db["orders"] += 1

        if r.get("address_checked") and b_status in ("UNKNOWN", "PLANNED", "B2B_ONLY") and street:
            canon_city = _canonical_city_label(city)
            addr_key = (
                _norm_city(canon_city),
                canonical_street_key(street) or _norm_street_text(street),
                house.casefold(),
                corpus.casefold(),
            )
            ub = uncovered_addr_buckets.get(addr_key)
            if ub is None:
                # Format without city prefix because top_uncovered_addresses carries city separately
                addr_no_city = format_address_label(
                    city="Санкт-Петербург",
                    street=street,
                    house=house,
                    corpus=corpus,
                )
                ub = {
                    "address": addr_no_city,
                    "city": canon_city,
                    "district": district,
                    "nearest_metro": metro,
                    "status": b_status,
                    "requests_count": 0,
                    "ticket_ids": [],
                }
                uncovered_addr_buckets[addr_key] = ub
            ub["requests_count"] += 1
            tid_val = str(r.get("ticket_id") or "").strip()
            if tid_val and tid_val not in ub["ticket_ids"]:
                ub["ticket_ids"].append(tid_val)

    by_district = sorted(
        district_buckets.values(),
        key=lambda d: (-(d["uncovered"] + d["planned"]), -d["uncovered"], -d["total"], d["district"]),
    )
    top_uncovered_addresses = sorted(
        uncovered_addr_buckets.values(),
        key=lambda u: (-u["requests_count"], u["address"]),
    )[:15]

    saved_truck_rolls = {
        "address_switches_caught": sum(1 for r in rows if r.get("address_switched")),
        "old_routers_caught": sum(1 for r in rows if r.get("router_warning")),
        "non_promo_houses": sum(
            1
            for r in checked_rows
            if r.get("building_status") == BuildingStatus.READY.value and r.get("promo_eligible") is False
        ),
        "speed_capped_houses": sum(
            1
            for r in checked_rows
            if r.get("building_status") == BuildingStatus.READY.value and 0 < int(r.get("max_mbps") or 0) < 1000
        ),
    }

    demand_and_coverage = {
        "building_statuses": building_statuses,
        "by_district": by_district,
        "top_uncovered_addresses": top_uncovered_addresses,
        "saved_truck_rolls": saved_truck_rolls,
    }

    # --- Block 4: Customer Insights ---
    parsed_needs_list: list[CustomerNeeds] = []
    for r in rows:
        cn, meaningful = _safe_customer_needs(r.get("needs"))
        if meaningful and cn is not None:
            parsed_needs_list.append(cn)

    sessions_with_needs = len(parsed_needs_list)
    people_vals = [cn.people_count for cn in parsed_needs_list if cn.people_count is not None]
    mbps_vals = [estimate_required_bandwidth_mbps(cn)[0] for cn in parsed_needs_list]

    segment_defs = (
        ("work_from_home", "Удалённая работа и созвоны", lambda cn: cn.work_from_home or (cn.simultaneous_calls or 0) > 0),
        ("gaming_or_4k", "Игры и 4K-стриминг", lambda cn: cn.gaming_or_4k),
        ("needs_tv", "Цифровое ТВ / приставка", lambda cn: cn.needs_tv),
        ("short_stay", "Краткосрочная аренда (≤6 мес.)", lambda cn: cn.stay_months is not None and cn.stay_months <= 6),
        ("needs_external_ip", "Нужен внешний (белый) IP", lambda cn: cn.needs_external_ip),
        ("has_own_router", "Есть свой роутер", lambda cn: cn.has_own_router is True),
        (
            "budget_sensitive",
            "Чувствительность к бюджету",
            lambda cn: cn.budget_post_promo_max_rub is not None or cn.budget_monthly_rub is not None,
        ),
    )
    segments = []
    for seg_key, seg_label, pred in segment_defs:
        cnt = sum(1 for cn in parsed_needs_list if pred(cn))
        segments.append(
            {
                "key": seg_key,
                "label": seg_label,
                "count": cnt,
                "pct": round(cnt * 100.0 / sessions_with_needs, 1) if sessions_with_needs else 0.0,
            }
        )

    objection_counts: dict[str, int] = {}
    for r in rows:
        seen_in_row = {str(o) for o in (r.get("objections") or []) if o}
        for code in seen_in_row:
            objection_counts[code] = objection_counts.get(code, 0) + 1

    top_objections = [
        {
            "code": code,
            "title": _OBJECTION_TITLES.get(code, code),
            "label": _OBJECTION_TITLES.get(code, code),
            "count": cnt,
            "pct": round(cnt * 100.0 / total_sessions, 1) if total_sessions else 0.0,
        }
        for code, cnt in sorted(objection_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    customer_insights = {
        "sessions_with_needs": sessions_with_needs,
        "avg_people_count": round(statistics.mean(people_vals), 1) if people_vals else None,
        "avg_estimated_mbps": round(statistics.mean(mbps_vals), 1) if mbps_vals else None,
        "segments": segments,
        "top_objections": top_objections,
    }

    # --- Block 5: Quality Audit ---
    check_stats: dict[str, dict[str, int]] = {
        code: {"passed": 0, "total": 0} for code, _title, _crit in _AUDIT_CHECKS_META
    }
    for r in scored_rows:
        for item in (r.get("audit_checks") or []):
            if not isinstance(item, dict):
                continue
            code = str(item.get("code") or "")
            if code in check_stats:
                check_stats[code]["total"] += 1
                if item.get("passed"):
                    check_stats[code]["passed"] += 1

    checks_summary = []
    for code, title, critical in _AUDIT_CHECKS_META:
        tot = check_stats[code]["total"]
        pas = check_stats[code]["passed"]
        checks_summary.append(
            {
                "code": code,
                "title": title,
                "passed": pas,
                "total": tot,
                "pass_rate_pct": round(pas * 100.0 / tot, 1) if tot else 0.0,
                "critical": critical,
            }
        )

    hall_stat = check_stats["NO_HALLUCINATED_PRICES"]
    jargon_stat = check_stats["NO_TECH_JARGON_OR_CLICHES"]
    quality_audit = {
        "audited_sessions": len(scored_rows),
        "avg_score": avg_audit_score,
        "passed_all_critical_pct": audit_pass_critical_pct,
        "price_hallucinations_count": max(0, hall_stat["total"] - hall_stat["passed"]),
        "jargon_leaks_count": max(0, jargon_stat["total"] - jargon_stat["passed"]),
        "checks": checks_summary,
    }

    # --- Block 6: Voice Ops ---
    voice_ops = _build_voice_ops(call_logs_dir, source=source)

    return {
        "source": source,
        "counts_by_source": counts_by_source,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overview": overview,
        "funnel": funnel,
        "tariff_mix": tariff_mix,
        "demand_and_coverage": demand_and_coverage,
        "customer_insights": customer_insights,
        "quality_audit": quality_audit,
        "voice_ops": voice_ops,
    }


def export_analytics_csv(
    storage: SkyNetStorage,
    catalog: SkyNetCatalog,
    *,
    source: str = "all",
) -> str:
    """Export PII-free session analytics rows as UTF-8 BOM CSV."""
    rows, _ = _load_unified_rows(storage, source=source)
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(
        [
            "created_at",
            "source",
            "channel",
            "intent",
            "final_node",
            "building_status",
            "city",
            "district",
            "nearest_metro",
            "address_no_flat",
            "selected_tariff_id",
            "selected_devices",
            "ticket_id",
            "ticket_type",
            "total_due_rub",
            "audit_score",
            "objections",
        ]
    )
    for r in rows:
        city = str(r.get("city") or "Санкт-Петербург").strip() or "Санкт-Петербург"
        street = str(r.get("street") or "").strip()
        house = str(r.get("house") or "").strip()
        corpus = str(r.get("corpus") or "").strip()
        district, metro = resolve_district_and_metro(city, street)
        addr_no_flat = (
            format_address_label(city=city, street=street, house=house, corpus=corpus)
            if street
            else ""
        )
        tid = str(r.get("selected_tariff_id") or "") if _is_valid_order(r) else ""
        devs = (
            ";".join(str(d) for d in (r.get("selected_devices") or []) if catalog.get_device(str(d)) is not None)
            if _is_valid_order(r)
            else ""
        )
        total_due = r.get("total_due_rub") if _is_valid_order(r) else None
        audit_score = r.get("audit_score")
        objs = ";".join(str(o) for o in (r.get("objections") or []))
        writer.writerow(
            [
                str(r.get("created_at") or ""),
                str(r.get("source") or ""),
                str(r.get("channel") or ""),
                str(r.get("intent") or ""),
                str(r.get("final_node") or ""),
                str(r.get("building_status") or ""),
                _canonical_city_label(city),
                district,
                metro,
                addr_no_flat,
                tid,
                devs,
                str(r.get("ticket_id") or ""),
                str(r.get("ticket_type") or ""),
                "" if total_due is None else str(int(total_due)),
                "" if audit_score is None else str(int(audit_score)),
                objs,
            ]
        )
    return buf.getvalue()


async def _start_engine_session(
    engine: Any,
    session_id: str,
    *,
    caller_id: str,
    source: str,
    channel: str,
) -> None:
    params = inspect.signature(engine.start_session).parameters
    kwargs: dict[str, Any] = {"caller_id": caller_id}
    if "source" in params:
        kwargs["source"] = source
    if "channel" in params:
        kwargs["channel"] = channel
    await engine.start_session(session_id, **kwargs)


def _persist_fallback_snapshot(
    storage: SkyNetStorage,
    ctx: Any,
    *,
    source: str,
    channel: str,
    ticket: TicketRecord | None,
    audit: Any,
    objections: list[str],
    turns_count: int,
) -> None:
    """Fallback upsert in case engine was invoked without built-in analytics hook."""
    state: ConsultState = ctx.state
    now_iso = datetime.now(timezone.utc).isoformat()
    is_ready = bool(state.coverage and state.coverage.status == BuildingStatus.READY)
    total_due = (
        state.order_fields.total_due_on_connect_rub
        if ((ticket and ticket.ticket_type.value == "ORDER") or is_ready)
        else None
    )
    storage.upsert_session_analytics(
        {
            "session_id": state.session_id,
            "source": source,
            "channel": channel,
            "created_at": now_iso,
            "updated_at": now_iso,
            "intent": state.intent.value,
            "final_node": state.node.value,
            "building_status": state.coverage.status.value if state.coverage else "UNCHECKED",
            "city": state.address.city,
            "street": state.address.street,
            "house": state.address.house,
            "corpus": state.address.corpus,
            "address_label": state.address.normalized_label,
            "address_checked": int(state.coverage is not None),
            "recommended": int(state.recommendations is not None and bool(state.recommendations.top_tariffs)),
            "post_promo_explained": int(bool(state.post_promo_explained)),
            "conditions_confirmed": int(bool(state.conditions_confirmed)),
            "resumed_from_checkpoint": int(bool(getattr(ctx, "resumed_from_checkpoint", False))),
            "address_switched": int(bool(getattr(ctx, "address_switched", False))),
            "tariff_switched": int(bool(getattr(ctx, "tariff_switched", False))),
            "router_warning": int(bool(state.recommendations and state.recommendations.router_warning)),
            "promo_eligible": (1 if state.coverage.promo_eligible else 0) if state.coverage else None,
            "max_mbps": int(state.coverage.max_mbps) if state.coverage else 0,
            "requested_tariff_id": str(state.needs.requested_tariff_id or ""),
            "requested_tariff_verdict": (
                str(state.recommendations.requested_tariff_check.verdict_code)
                if (state.recommendations and state.recommendations.requested_tariff_check)
                else ""
            ),
            "selected_tariff_id": str(state.order_fields.selected_tariff_id or ""),
            "selected_payment_period": str(state.order_fields.selected_payment_period or ""),
            "selected_devices": list(state.order_fields.selected_device_ids or []),
            "needs": state.needs.model_dump(exclude={"notes"}),
            "objections": sorted(set(objections)),
            "ticket_id": ticket.ticket_id if ticket else str(state.ticket_id or ""),
            "ticket_type": ticket.ticket_type.value if ticket else "",
            "agreement_status": ticket.agreement_status.value if ticket else "",
            "total_due_rub": total_due,
            "audit_score": int(audit.score) if audit is not None else None,
            "audit_passed_critical": (1 if audit.passed_all_critical else 0) if audit is not None else None,
            "audit_checks": [
                c.model_dump() if isinstance(c, AuditCheckItem) else dict(c)
                for c in (audit.checks if audit is not None else [])
            ],
            "turns_count": turns_count,
        }
    )


async def seed_demo_analytics(
    storage: SkyNetStorage,
    catalog: SkyNetCatalog,
    coverage: CoverageService,
    *,
    call_logs_dir: Path | str | None = None,
    summary_source: str = "all",
) -> dict[str, Any]:
    """Idempotently seed 36 Voice Arena scenarios + 4 realistic drop-off sessions under arena_demo."""
    from dialog.engine import MarinaDialogEngine
    from dialog.llm_client import OpenAICompatibleExtractor

    storage.delete_demo_analytics()
    scenarios = json.loads(_SCENARIOS_PATH.read_text(encoding="utf-8"))
    extractor = OpenAICompatibleExtractor(api_key="")
    engine = MarinaDialogEngine(
        catalog=catalog,
        coverage=coverage,
        storage=storage,
        extractor=extractor,
    )

    for idx, sc in enumerate(scenarios, 1):
        sid = f"demo-arena-{idx:02d}"
        caller_id = f"demo-caller-{idx:02d}"
        await _start_engine_session(
            engine,
            sid,
            caller_id=caller_id,
            source="arena_demo",
            channel="chat",
        )
        last_res = None
        seen_objs: set[str] = set()

        for turn_idx, turn in enumerate(sc["turns"]):
            ctx_before = engine.get_context(sid)
            if ctx_before is not None:
                seen_objs.update(detect_objection_topics(turn, ctx_before.state))

            last_res = await engine.process_turn(sid, turn)
            if sc.get("interrupt_after_turn") == turn_idx:
                engine.mark_interrupted(sid, float(sc.get("interrupt_heard_ratio", 0.45)))
            else:
                engine.mark_reply_delivered(sid, last_res.reply_text, 1.0)

            if sc.get("simulate_drop_after_turn") == turn_idx:
                ctx_drop = engine.get_context(sid)
                if ctx_drop is not None:
                    _persist_fallback_snapshot(
                        storage,
                        ctx_drop,
                        source="arena_demo",
                        channel="chat",
                        ticket=last_res.ticket,
                        audit=last_res.audit,
                        objections=sorted(seen_objs),
                        turns_count=sum(1 for t in ctx_drop.transcript if t.role == "user"),
                    )
                await engine.simulate_drop(sid)
                sid = f"{sid}-resumed"
                seen_objs.clear()
                engine = MarinaDialogEngine(
                    catalog=catalog,
                    coverage=coverage,
                    storage=storage,
                    extractor=extractor,
                )
                await _start_engine_session(
                    engine,
                    sid,
                    caller_id=caller_id,
                    source="arena_demo",
                    channel="chat",
                )

        ctx_final = engine.get_context(sid)
        if ctx_final is not None and last_res is not None:
            _persist_fallback_snapshot(
                storage,
                ctx_final,
                source="arena_demo",
                channel="chat",
                ticket=last_res.ticket,
                audit=last_res.audit,
                objections=sorted(getattr(ctx_final, "all_objections_seen", set()) or seen_objs),
                turns_count=sum(1 for t in ctx_final.transcript if t.role == "user"),
            )

    drop_scenarios: tuple[tuple[str, list[str]], ...] = (
        ("demo-arena-drop-01", ["Алло, здравствуйте"]),
        ("demo-arena-drop-02", ["Проспект Просвещения, 30 корпус 1"]),
        (
            "demo-arena-drop-03",
            [
                "Комендантский проспект, 17 корпус 1. Работаем из дома вдвоём.",
                "Сколько после акции? Понятно, я подумаю.",
            ],
        ),
        ("demo-arena-drop-04", ["Улица Савушкина, 999", "Нет, проверку оформлять не надо"]),
    )
    for drop_sid, turns in drop_scenarios:
        await _start_engine_session(
            engine,
            drop_sid,
            caller_id=f"{drop_sid}-caller",
            source="arena_demo",
            channel="chat",
        )
        last_res = None
        seen_objs = set()
        for turn in turns:
            ctx_cur = engine.get_context(drop_sid)
            if ctx_cur is not None:
                seen_objs.update(detect_objection_topics(turn, ctx_cur.state))
            last_res = await engine.process_turn(drop_sid, turn, deliver_immediately=True)
        ctx_drop_final = engine.get_context(drop_sid)
        if ctx_drop_final is not None and last_res is not None:
            _persist_fallback_snapshot(
                storage,
                ctx_drop_final,
                source="arena_demo",
                channel="chat",
                ticket=last_res.ticket,
                audit=last_res.audit,
                objections=sorted(getattr(ctx_drop_final, "all_objections_seen", set()) or seen_objs),
                turns_count=sum(1 for t in ctx_drop_final.transcript if t.role == "user"),
            )

    seeded_sessions = len(storage.list_session_analytics(source="arena_demo", limit=2000))
    return {
        "seeded_sessions": seeded_sessions,
        "summary": build_analytics_summary(storage, catalog, call_logs_dir, source=summary_source),
    }
