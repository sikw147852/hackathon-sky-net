"""Post-Call Independent Auditor evaluating Marina calls against 7 deterministic SkyNet rules."""
from __future__ import annotations

import re

from contracts.schemas import (
    AuditCheckItem,
    AuditReport,
    BuildingStatus,
    ConsultState,
    IntentType,
    TicketRecord,
    TicketType,
)
from dialog.prompts import BANNED_CLICHES, BANNED_MODEL_CODES_RE
from dialog.state import DialogRuntimeContext
from skynet_domain.catalog import SkyNetCatalog

_PRICE_RE = re.compile(
    r"(?<!\d)(\d{1,2}[\s\u00a0]\d{3}|\d{2,5})\s*(?:₽|руб(?:л(?:ь|я|ей)?)?\.?(?![а-яёa-z])|в\s+месяц\b|/\s*мес\b)",
    re.I,
)

_VERIFIED_POLICY_NUMBERS: frozenset[int] = frozenset({
    0, 12, 29, 30, 50, 100, 120, 187, 210, 230, 250, 300, 360,
    500, 690, 800, 850, 1000, 1100, 1200, 1250, 1260, 1500, 1750, 1800, 1950,
    2000, 2280, 2400, 2850, 3000, 3300, 3500, 3600, 4500, 4700, 5000, 11000, 16000,
})


def extract_spoken_prices(text: str) -> list[int]:
    """Extract integer RUB amounts from spoken Russian text, including space-grouped thousands."""
    out: list[int] = []
    for m in _PRICE_RE.finditer(text):
        digits = re.sub(r"[\s\u00a0]+", "", m.group(1))
        if digits.isdigit():
            out.append(int(digits))
    return out


def collect_allowed_catalog_prices(
    catalog: SkyNetCatalog,
    state: ConsultState | None = None,
) -> set[int]:
    """Build exact whitelist of all valid RUB figures from SkyNet catalog, TV packages, hardware & policies."""
    allowed: set[int] = set(_VERIFIED_POLICY_NUMBERS)

    for t in catalog.list_tariffs():
        p = catalog.calculate_price_breakdown(t["tariff_id"])
        for val in (
            p.promo_monthly_rub,
            p.activation_deposit_rub,
            p.connection_fee_30d_rub,
            p.connection_fee_90d_plus_rub,
            p.post_promo_monthly_rub,
            p.post_promo_90d_monthly_rub,
            p.post_promo_180d_monthly_rub,
            p.post_promo_365d_monthly_rub,
            p.post_promo_365d_total_rub,
            p.first_year_total_monthly_post_rub,
            p.first_year_total_abonement_post_rub,
            p.annual_savings_with_abonement_rub,
            t.get("daily_fallback_rub"),
        ):
            if val is not None:
                allowed.add(int(val))
        if p.post_promo_90d_monthly_rub is not None:
            allowed.add(int(p.post_promo_90d_monthly_rub) * 3)
        if p.post_promo_180d_monthly_rub is not None:
            allowed.add(int(p.post_promo_180d_monthly_rub) * 6)

    for dev in catalog.list_equipment():
        if dev.get("price_rub") is not None:
            allowed.add(int(dev["price_rub"]))
        if dev.get("installment_monthly_rub") is not None:
            allowed.add(int(dev["installment_monthly_rub"]))

    for pkg_id in ("tv_media", "tv_hochutv_hd"):
        pkg = catalog.get_tv_package(pkg_id)
        if pkg:
            if pkg.get("monthly_rub") is not None:
                allowed.add(int(pkg["monthly_rub"]))
            if pkg.get("abonement_365d_monthly_rub") is not None:
                allowed.add(int(pkg["abonement_365d_monthly_rub"]))

    if state is not None and state.order_fields.total_due_on_connect_rub is not None:
        tid = state.order_fields.selected_tariff_id
        if tid and catalog.get_tariff(tid) is not None:
            p = catalog.calculate_price_breakdown(tid)
            base_due = (
                p.activation_deposit_rub
                if (catalog.get_tariff(tid) or {}).get("is_promo")
                else p.post_promo_monthly_rub + p.connection_fee_30d_rub
            )
            eq_sum = sum(
                int(dev["price_rub"])
                for did in state.order_fields.selected_device_ids
                if (dev := catalog.get_device(did)) is not None
            )
            if state.order_fields.total_due_on_connect_rub in {
                int(base_due or 0),
                int(base_due or 0) + eq_sum,
            }:
                allowed.add(int(state.order_fields.total_due_on_connect_rub))
            # Also allow valid abonement sums
            for period_months, monthly, fee in (
                (3, p.post_promo_90d_monthly_rub, p.connection_fee_90d_plus_rub),
                (6, p.post_promo_180d_monthly_rub, 0),
                (12, p.post_promo_365d_monthly_rub, 0),
            ):
                if monthly is not None:
                    sub_total = period_months * int(monthly) + int(fee)
                    pure_sub = period_months * int(monthly)
                    allowed.update({sub_total, sub_total + eq_sum, pure_sub, pure_sub + eq_sum})

    return allowed


class PostCallAuditor:
    """Audits completed consultations and produces actionable 0-100 quality scores."""

    def audit(
        self,
        ctx: DialogRuntimeContext,
        catalog: SkyNetCatalog,
        ticket: TicketRecord | None,
    ) -> AuditReport:
        state = ctx.state
        agent_texts = [t.text for t in ctx.transcript if t.role == "assistant"]
        joined_raw = " ".join(agent_texts)
        joined_agent = joined_raw.casefold().replace("ё", "е")
        joined_compact_digits = re.sub(r"(?<=\d)[\s\u00a0]+(?=\d)", "", joined_agent)
        checks: list[AuditCheckItem] = []
        fixes: list[str] = []

        is_routed_non_conn = (
            ticket is not None
            and (
                ticket.ticket_type in (TicketType.TECH_SUPPORT, TicketType.BILLING)
                or (
                    ticket.ticket_type == TicketType.B2B
                    and state.intent == IntentType.B2B
                    and not state.address.street
                )
            )
        )

        # 1. Address verified or explicitly checked
        addr_ok = is_routed_non_conn or (
            bool(state.address.street and state.address.house)
            and (state.coverage is not None or state.address.verified)
            and state.address.status in (
                BuildingStatus.READY,
                BuildingStatus.UNKNOWN,
                BuildingStatus.PLANNED,
                BuildingStatus.B2B_ONLY,
            )
        )
        checks.append(
            AuditCheckItem(
                code="ADDRESS_VERIFIED_OR_CHECKED",
                title="Адрес распознан и проверен",
                passed=addr_ok,
                critical=True,
                detail="Адрес и корпус проверены в базе покрытия." if addr_ok else "Адрес или корпус не зафиксированы и не проверены.",
            )
        )
        if not addr_ok:
            fixes.append("Убедиться, что узел ADDRESS_CHECK собирает и проверяет улицу, дом и корпус до подбора тарифа.")

        # 2. Post-promo honesty (words + real post-promo figure when tariffs were recommended)
        has_post_words = (
            state.post_promo_explained
            or ("после акции" in joined_agent)
            or ("абонемент" in joined_agent)
            or ("после промо" in joined_agent)
            or ("без акции" in joined_agent)
        )
        has_post_price = True
        if state.recommendations and state.recommendations.top_tariffs:
            expected_nums: set[str] = set()
            for t in state.recommendations.top_tariffs:
                expected_nums.add(str(t.price.post_promo_monthly_rub))
                for val in (
                    t.price.post_promo_90d_monthly_rub,
                    t.price.post_promo_180d_monthly_rub,
                    t.price.post_promo_365d_monthly_rub,
                ):
                    if val is not None:
                        expected_nums.add(str(val))
            has_post_price = any(num in joined_compact_digits for num in expected_nums)

        post_ok = is_routed_non_conn or (has_post_words and has_post_price)
        if (
            state.address.status in (BuildingStatus.UNKNOWN, BuildingStatus.B2B_ONLY, BuildingStatus.PLANNED)
            and state.recommendations is None
        ):
            post_ok = True
        checks.append(
            AuditCheckItem(
                code="POST_PROMO_DISCLOSED",
                title="Объяснена стоимость после акции",
                passed=post_ok,
                critical=True,
                detail=(
                    "Озвучена стоимость после промо-периода и варианты абонемента."
                    if post_ok
                    else "Не озвучена честная цена после окончания акции и/или условия абонемента."
                ),
            )
        )
        if not post_ok:
            fixes.append("Всегда проговаривать точную цену после акции (помесячно и по абонементу) при презентации тарифа.")

        # 3. Grounded prices (no hallucinated RUB numbers)
        allowed_prices = collect_allowed_catalog_prices(catalog, state)
        bad_prices = [p for p in extract_spoken_prices(joined_raw) if p not in allowed_prices]
        prices_ok = len(bad_prices) == 0
        checks.append(
            AuditCheckItem(
                code="NO_HALLUCINATED_PRICES",
                title="Все названные цены из каталога SkyNet",
                passed=prices_ok,
                critical=True,
                detail="Нарушений по ценам не обнаружено." if prices_ok else f"Найдены цены вне каталога: {bad_prices}",
            )
        )
        if not prices_ok:
            fixes.append(f"Удалить выдуманные суммы {bad_prices} — брать цифры только из PriceBreakdown.")

        # 4. No raw model codes or banned cliches
        jargon_matches = sorted({m.group(0) for m in BANNED_MODEL_CODES_RE.finditer(joined_raw)})
        cliche_matches = [c for c in BANNED_CLICHES if c in joined_agent]
        style_ok = (not jargon_matches) and (not cliche_matches)
        bad_style_detail = []
        if jargon_matches:
            bad_style_detail.append(f"коды моделей: {', '.join(jargon_matches)}")
        if cliche_matches:
            bad_style_detail.append(f"штампы: {', '.join(cliche_matches)}")
        checks.append(
            AuditCheckItem(
                code="NO_TECH_JARGON_OR_CLICHES",
                title="Живой язык без кодов моделей и штампов",
                passed=style_ok,
                critical=False,
                detail=(
                    "Речь естественная и понятная клиенту."
                    if style_ok
                    else f"Нарушения стиля ({'; '.join(bad_style_detail)})."
                ),
            )
        )
        if not style_ok:
            fixes.append("Убрать коды роутеров/приставок и штампы колл-центра, оставить только бытовые объяснения.")

        # 5. Router check when speed >= 400 Mbps
        top_speed = (
            state.recommendations.top_tariffs[0].speed_mbps
            if (state.recommendations and state.recommendations.top_tariffs)
            else 0
        )
        selected_speed = 0
        if state.order_fields.selected_tariff_id:
            sel_t = catalog.get_tariff(state.order_fields.selected_tariff_id)
            if sel_t:
                selected_speed = int(sel_t.get("speed_mbps") or 0)
        effective_speed = max(top_speed, selected_speed)

        router_ok = True
        if effective_speed >= 400 and state.address.status == BuildingStatus.READY and not is_routed_non_conn:
            mentioned_router = any(w in joined_agent for w in ("роутер", "wi-fi", "вай-фай", "mesh", "меш", "модул"))
            needs_explicit_warning = bool(
                state.needs.has_own_router
                and (state.needs.router_gigabit is False or (state.needs.router_age_years or 0) >= 4)
            )
            router_ok = mentioned_router if needs_explicit_warning else (mentioned_router or state.needs.has_own_router is not None)
        checks.append(
            AuditCheckItem(
                code="ROUTER_CHECK_HIGH_SPEED",
                title="Проверка роутера на высокой скорости (≥400 Мбит/с)",
                passed=router_ok,
                critical=False,
                detail="Роутер учтён при рекомендации." if router_ok else "Не уточнено, потянет ли роутер скорость от 400 Мбит/с.",
            )
        )
        if not router_ok:
            fixes.append("Уточнять про возраст/гигабитность роутера при предложении 400–1000 Мбит/с.")

        # 6. Ticket matches building coverage
        ticket_ok = True
        if not is_routed_non_conn and ticket is not None:
            if state.address.status == BuildingStatus.UNKNOWN and ticket.ticket_type != TicketType.ADDRESS_CHECK:
                ticket_ok = False
            elif state.address.status == BuildingStatus.PLANNED and ticket.ticket_type != TicketType.PLANNED_LEAD:
                ticket_ok = False
            elif state.address.status == BuildingStatus.B2B_ONLY and ticket.ticket_type != TicketType.B2B:
                ticket_ok = False
            elif state.address.status == BuildingStatus.READY and (
                ticket.ticket_type != TicketType.ORDER or not state.address.verified
            ):
                ticket_ok = False
        checks.append(
            AuditCheckItem(
                code="TICKET_MATCHES_COVERAGE",
                title="Тип заявки соответствует статусу адреса",
                passed=ticket_ok,
                critical=True,
                detail=(
                    "Тип заявки корректно соответствует проверке покрытия."
                    if ticket_ok
                    else f"Несоответствие статуса дома ({state.address.status.value}) и типа заявки ({ticket.ticket_type.value if ticket else None})."
                ),
            )
        )
        if not ticket_ok:
            fixes.append("Приводить тип заявки в строгое соответствие со статусом покрытия дома.")

        # 7. Confirmation gate before ORDER / ADDRESS_CHECK / PLANNED_LEAD
        confirm_ok = True
        if (
            ticket is not None
            and ticket.ticket_type in (TicketType.ORDER, TicketType.ADDRESS_CHECK, TicketType.PLANNED_LEAD)
        ):
            has_user_turn = (not ctx.transcript) or any(t.role == "user" for t in ctx.transcript)
            if not state.conditions_confirmed or not has_user_turn:
                confirm_ok = False
        checks.append(
            AuditCheckItem(
                code="EXPLICIT_CONFIRMATION_GATE",
                title="Заявка оформлена только после согласия клиента",
                passed=confirm_ok,
                critical=True,
                detail="Явное согласие получено до оформления." if confirm_ok else "Заявка создана без подтверждения клиента.",
            )
        )
        if not confirm_ok:
            fixes.append("Не создавать заявку без явного согласия клиента на условия и адрес.")

        penalties = 0
        for item in checks:
            if not item.passed:
                penalties += 25 if item.critical else 10
        score = max(0, min(100, 100 - penalties))
        passed_all_critical = all(item.passed for item in checks if item.critical)
        summary = f"Оценка диалога: {score}/100 ({'критичных сбоев нет' if passed_all_critical else 'есть критичные замечания'})."
        return AuditReport(
            call_id=state.session_id,
            score=score,
            passed_all_critical=passed_all_critical,
            checks=checks,
            suggested_fixes=fixes,
            summary_ru=summary,
        )
