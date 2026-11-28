"""Post-Call Independent Auditor evaluating Marina calls against 7 deterministic SkyNet rules."""
from __future__ import annotations

import re

from contracts.schemas import (
    AuditCheckItem,
    AuditReport,
    BuildingStatus,
    TicketRecord,
    TicketType,
)
from dialog.prompts import BANNED_CLICHES, BANNED_MODEL_CODES_RE
from dialog.state import DialogRuntimeContext
from skynet_domain.catalog import SkyNetCatalog

_PRICE_RE = re.compile(r"\b(\d{3,5})\s*(?:₽|руб\w*)\b", re.I)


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
        joined_agent = " ".join(agent_texts).casefold()
        checks: list[AuditCheckItem] = []
        fixes: list[str] = []

        is_routed_other = (
            ticket is not None
            and ticket.ticket_type in (TicketType.TECH_SUPPORT, TicketType.BILLING)
        )

        # 1. Address verified or explicitly routed to check
        addr_ok = is_routed_other or (
            state.address.status in (BuildingStatus.READY, BuildingStatus.UNKNOWN, BuildingStatus.PLANNED, BuildingStatus.B2B_ONLY)
            and bool(state.address.street and state.address.house)
        )
        checks.append(
            AuditCheckItem(
                code="ADDRESS_VERIFIED_OR_CHECKED",
                title="Адрес распознан и проверен",
                passed=addr_ok,
                critical=True,
                detail="Адрес и корпус проверены в базе покрытия." if addr_ok else "Адрес или корпус не зафиксированы.",
            )
        )
        if not addr_ok:
            fixes.append("Убедиться, что узел ADDRESS_CHECK собирает улицу, дом и корпус до подбора.")

        # 2. Post-promo honesty
        post_ok = is_routed_other or state.post_promo_explained or ("после акции" in joined_agent) or ("абонемент" in joined_agent)
        if state.address.status in (BuildingStatus.UNKNOWN, BuildingStatus.B2B_ONLY, BuildingStatus.PLANNED) and state.recommendations is None:
            post_ok = True
        checks.append(
            AuditCheckItem(
                code="POST_PROMO_DISCLOSED",
                title="Объяснена стоимость после акции",
                passed=post_ok,
                critical=True,
                detail="Озвучена стоимость после промо-периода и варианты абонемента." if post_ok else "Не озвучена цена после окончания акции.",
            )
        )
        if not post_ok:
            fixes.append("Всегда проговаривать цену с 5-го месяца сразу при презентации промо-тарифа.")

        # 3. Grounded prices (no hallucinated RUB numbers)
        allowed_prices: set[int] = {0, 100, 120, 250, 300, 360, 1500, 1800, 3000, 3500, 3600, 4500, 4700, 11000, 16000}
        for t in catalog.list_tariffs():
            p = catalog.calculate_price_breakdown(t["tariff_id"])
            for val in (
                p.promo_monthly_rub,
                p.activation_deposit_rub,
                p.post_promo_monthly_rub,
                p.post_promo_90d_monthly_rub,
                p.post_promo_180d_monthly_rub,
                p.post_promo_365d_monthly_rub,
                p.first_year_total_monthly_post_rub,
                p.first_year_total_abonement_post_rub,
            ):
                if val is not None:
                    allowed_prices.add(int(val))

        bad_prices = [int(m.group(1)) for m in _PRICE_RE.finditer(joined_agent) if int(m.group(1)) not in allowed_prices]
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
        has_jargon = bool(BANNED_MODEL_CODES_RE.search(" ".join(agent_texts)))
        has_cliche = any(c in joined_agent for c in BANNED_CLICHES)
        style_ok = (not has_jargon) and (not has_cliche)
        checks.append(
            AuditCheckItem(
                code="NO_TECH_JARGON_OR_CLICHES",
                title="Живой язык без кодов моделей и штампов",
                passed=style_ok,
                critical=False,
                detail="Речь естественная и понятная клиенту." if style_ok else "Найдены коды оборудования или штампы колл-центра.",
            )
        )
        if not style_ok:
            fixes.append("Убрать коды роутеров/штампы из реплик Марины, оставить только бытовые объяснения.")

        # 5. Router check when speed >= 400 Mbps
        top_speed = state.recommendations.top_tariffs[0].speed_mbps if (state.recommendations and state.recommendations.top_tariffs) else 0
        router_ok = True
        if top_speed >= 400 and state.address.status == BuildingStatus.READY:
            router_ok = ("роутер" in joined_agent) or (state.needs.has_own_router is not None)
        checks.append(
            AuditCheckItem(
                code="ROUTER_CHECK_HIGH_SPEED",
                title="Проверка роутера на высокой скорости (≥400 Мбит/с)",
                passed=router_ok,
                critical=False,
                detail="Роутер учтён при рекомендации." if router_ok else "Не уточнено, потянет ли старый роутер 400+ Мбит/с.",
            )
        )
        if not router_ok:
            fixes.append("Уточнять про возраст/гигабитность роутера при предложении 400–1000 Мбит/с.")

        # 6. Ticket matches building coverage
        ticket_ok = True
        if ticket is not None:
            if state.address.status == BuildingStatus.UNKNOWN and ticket.ticket_type != TicketType.ADDRESS_CHECK:
                ticket_ok = False
            if state.address.status == BuildingStatus.READY and ticket.ticket_type != TicketType.ORDER:
                ticket_ok = False
        checks.append(
            AuditCheckItem(
                code="TICKET_MATCHES_COVERAGE",
                title="Тип заявки соответствует статусу адреса",
                passed=ticket_ok,
                critical=True,
                detail="Тип заявки корректно соответствует проверке покрытия." if ticket_ok else "Несоответствие статуса дома и типа заявки.",
            )
        )

        # 7. Confirmation gate before ORDER
        confirm_ok = True
        if ticket is not None and ticket.ticket_type == TicketType.ORDER and not state.conditions_confirmed:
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
