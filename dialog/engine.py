"""Core Marina dialog engine orchestrating state, SPb geo, SkyNet domain, Session Resume & Auditor."""
from __future__ import annotations

import re
from typing import Awaitable, Callable

from contracts.schemas import (
    AgreementStatus,
    AuditReport,
    BuildingStatus,
    ConsultState,
    DialogNode,
    DialogTurnResult,
    ExtractedTurn,
    IntentType,
    TicketRecord,
    TicketType,
)
from dialog.auditor import PostCallAuditor
from dialog.flows import (
    GREETING_PHRASE,
    build_resume_greeting,
    format_spoken_equipment_hint,
    format_spoken_tariff_summary,
    select_next_node,
)
from dialog.llm_client import OpenAICompatibleExtractor
from dialog.state import DialogRuntimeContext
from geo.spb_resolver import resolve_spb_address
from skynet_domain.catalog import SkyNetCatalog
from skynet_domain.coverage import CoverageService
from skynet_domain.recommender import recommend
from skynet_domain.storage import SkyNetStorage


class MarinaDialogEngine:
    """Stateful consultant engine adhering strictly to SkyNet TZ + Clodex enhancements."""

    def __init__(
        self,
        *,
        catalog: SkyNetCatalog | None = None,
        coverage: CoverageService | None = None,
        storage: SkyNetStorage,
        extractor: OpenAICompatibleExtractor | None = None,
        auditor: PostCallAuditor | None = None,
    ) -> None:
        self.catalog = catalog or SkyNetCatalog()
        self.coverage = coverage or CoverageService()
        self.storage = storage
        self.extractor = extractor or OpenAICompatibleExtractor()
        self.auditor = auditor or PostCallAuditor()
        self._sessions: dict[str, DialogRuntimeContext] = {}

    def get_context(self, session_id: str) -> DialogRuntimeContext | None:
        return self._sessions.get(session_id)

    def mark_interrupted(self, session_id: str, heard_ratio: float) -> None:
        ctx = self._sessions.get(session_id)
        if ctx is not None:
            ctx.mark_last_reply_interrupted(heard_ratio)

    async def start_session(self, session_id: str, *, caller_id: str = "") -> DialogTurnResult:
        resumed = self.storage.load_resumable_session(caller_id, ttl_minutes=30) if caller_id else None
        if resumed is not None:
            resumed.session_id = session_id
            ctx = DialogRuntimeContext(
                state=resumed,
                awaiting_resume_confirmation=True,
                resumed_from_checkpoint=True,
            )
            reply = build_resume_greeting(resumed)
            ctx.add_assistant_turn(reply)
            self._sessions[session_id] = ctx
            return DialogTurnResult(
                session_id=session_id,
                reply_text=reply,
                state=resumed,
                resumed_from_checkpoint=True,
            )

        state = ConsultState(session_id=session_id, caller_id=caller_id, node=DialogNode.GREETING_ROUTER)
        ctx = DialogRuntimeContext(state=state)
        ctx.add_assistant_turn(GREETING_PHRASE)
        self._sessions[session_id] = ctx
        return DialogTurnResult(session_id=session_id, reply_text=GREETING_PHRASE, state=state)

    async def simulate_drop(self, session_id: str) -> None:
        ctx = self._sessions.get(session_id)
        if ctx is not None:
            self.storage.save_session_checkpoint(ctx.state, completed=False)

    async def process_turn(
        self,
        session_id: str,
        user_text: str,
        *,
        on_filler: Callable[[str], Awaitable[None]] | None = None,
    ) -> DialogTurnResult:
        ctx = self._sessions.get(session_id)
        if ctx is None:
            await self.start_session(session_id)
            ctx = self._sessions[session_id]

        state = ctx.state
        clean_text = str(user_text or "").strip()
        ctx.add_user_turn(clean_text)

        # Handle Session Resume prompt answer
        if ctx.awaiting_resume_confirmation:
            ctx.awaiting_resume_confirmation = False
            low = clean_text.casefold()
            if re.search(r"\b(?:нет|заново|сначала|другой)\b", low):
                state = ConsultState(session_id=session_id, caller_id=state.caller_id, node=DialogNode.GREETING_ROUTER)
                ctx.state = state
            elif re.search(r"\b(?:да|ага|угу|продолжим|конечно|давайте)\b", low):
                reply = self._build_current_step_reply(state, ExtractedTurn())
                ctx.add_assistant_turn(reply)
                self.storage.save_session_checkpoint(state, completed=False)
                return DialogTurnResult(session_id=session_id, reply_text=reply, state=state, resumed_from_checkpoint=True)

        extracted = await self.extractor(clean_text, state, ctx.recent_turns_for_llm())
        filler_cat: str | None = None

        if extracted.intent and state.intent == IntentType.UNKNOWN:
            state.intent = extracted.intent

        # Handle non-connection branches lightly (1-2 turns -> department queue ticket)
        if state.intent in (IntentType.TECH_SUPPORT, IntentType.BILLING, IntentType.B2B):
            ticket, reply = self._handle_non_connection_branch(state, clean_text, extracted)
            ctx.add_assistant_turn(reply)
            audit = self.auditor.audit(ctx, self.catalog, ticket)
            self.storage.mark_session_completed(state.session_id)
            return DialogTurnResult(
                session_id=session_id,
                reply_text=reply,
                state=state,
                ticket=ticket,
                audit=audit,
                should_end_call=True,
            )

        # Apply address or corpus update (strictly resets verification & recommendations on change)
        address_updated = False
        if extracted.corpus_only:
            address_updated = state.apply_address_update(
                corpus=extracted.corpus_only,
                raw_input=clean_text,
                floor=extracted.floor,
                flat=extracted.flat or None,
            )
        elif extracted.raw_address:
            parsed = resolve_spb_address(extracted.raw_address)
            address_updated = state.apply_address_update(
                city=parsed.city,
                street=parsed.street,
                house=parsed.house,
                corpus=parsed.corpus,
                building=parsed.building,
                literal=parsed.literal,
                raw_input=parsed.raw_input,
                normalized_label=parsed.normalized_label,
                floor=extracted.floor or parsed.floor,
                flat=extracted.flat or parsed.flat,
            )
        else:
            if extracted.floor is not None:
                state.address.floor = extracted.floor
                state.order_fields.floor = extracted.floor
            if extracted.flat:
                state.address.flat = extracted.flat
                state.order_fields.flat = extracted.flat

        # Merge customer needs & order contact fields
        self._merge_needs_and_fields(state, extracted)

        # Run coverage check whenever address is present & unverified
        if state.address.street and state.address.house and state.coverage is None:
            filler_cat = "check_address"
            if on_filler:
                await on_filler(filler_cat)
            checked_addr, cov_rec = self.coverage.check_address(state.address)
            state.address = checked_addr
            state.coverage = cov_rec
            if cov_rec.status == BuildingStatus.READY:
                state.order_fields.floor = state.address.floor
                state.order_fields.flat = state.address.flat

        # Run deterministic recommender when house is READY & needs or tariff check changed
        if state.coverage and state.coverage.status == BuildingStatus.READY:
            if extracted.asks_post_promo or extracted.budget_post_promo_max_rub is not None or extracted.reject_offer:
                filler_cat = filler_cat or "recalc_post_promo"
            elif state.recommendations is None:
                filler_cat = filler_cat or "recommend_tariffs"

            has_any_needs = any([
                state.needs.people_count is not None,
                state.needs.simultaneous_calls is not None,
                state.needs.work_from_home,
                state.needs.gaming_or_4k,
                state.needs.rooms_count is not None,
                state.needs.requested_tariff_id is not None,
                state.needs.budget_post_promo_max_rub is not None,
            ])
            if has_any_needs:
                if on_filler and filler_cat in ("recommend_tariffs", "recalc_post_promo"):
                    await on_filler(filler_cat)
                state.recommendations = recommend(state.needs, state.coverage, self.catalog)
                if state.recommendations.top_tariffs and not extracted.reject_offer:
                    chosen = state.recommendations.top_tariffs[0]
                    state.order_fields.selected_tariff_id = chosen.tariff_id
                    state.order_fields.total_due_on_connect_rub = (
                        chosen.price.activation_deposit_rub
                        if chosen.is_promo
                        else chosen.price.post_promo_monthly_rub + chosen.price.connection_fee_30d_rub
                    )
                    state.order_fields.post_promo_summary = (
                        f"После акции ({chosen.post_promo_tariff_name}): "
                        f"{chosen.price.post_promo_monthly_rub} ₽/мес или "
                        f"от {chosen.price.post_promo_365d_monthly_rub or chosen.price.post_promo_monthly_rub} ₽/мес по абонементу"
                    )

        # Confirmation gate & ticket creation
        ticket: TicketRecord | None = None
        audit: AuditReport | None = None
        should_end = False

        if extracted.confirm_order and state.coverage is not None and not address_updated:
            state.conditions_confirmed = True
            if on_filler:
                await on_filler("create_ticket")
            ticket = self._create_ticket_for_state(state)
            state.ticket_id = ticket.ticket_id
            state.node = DialogNode.EXIT
            should_end = True
        else:
            state.node = select_next_node(state)

        reply = self._build_current_step_reply(state, extracted, address_updated=address_updated, ticket=ticket)
        if "после акции" in reply.casefold() or "абонемент" in reply.casefold():
            state.post_promo_explained = True

        ctx.add_assistant_turn(reply)
        if should_end:
            audit = self.auditor.audit(ctx, self.catalog, ticket)
            self.storage.mark_session_completed(state.session_id)
        else:
            self.storage.save_session_checkpoint(state, completed=False)

        return DialogTurnResult(
            session_id=session_id,
            reply_text=reply,
            filler_category=filler_cat,
            state=state,
            ticket=ticket,
            audit=audit,
            should_end_call=should_end,
        )

    def _merge_needs_and_fields(self, state: ConsultState, ext: ExtractedTurn) -> None:
        n = state.needs
        if ext.people_count is not None:
            n.people_count = ext.people_count
        if ext.rooms_count is not None:
            n.rooms_count = ext.rooms_count
        if ext.simultaneous_calls is not None:
            n.simultaneous_calls = ext.simultaneous_calls
        if ext.work_from_home is not None:
            n.work_from_home = ext.work_from_home
        if ext.gaming_or_4k is not None:
            n.gaming_or_4k = ext.gaming_or_4k
        if ext.needs_tv is not None:
            n.needs_tv = ext.needs_tv
        if ext.tv_is_smart is not None:
            n.tv_is_smart = ext.tv_is_smart
        if ext.needs_external_ip is not None:
            n.needs_external_ip = ext.needs_external_ip
        if ext.stay_months is not None:
            n.stay_months = ext.stay_months
        if ext.budget_post_promo_max_rub is not None:
            n.budget_post_promo_max_rub = ext.budget_post_promo_max_rub
        if ext.has_own_router is not None:
            n.has_own_router = ext.has_own_router
        if ext.router_age_years is not None:
            n.router_age_years = ext.router_age_years
        if ext.router_gigabit is not None:
            n.router_gigabit = ext.router_gigabit
        if ext.requested_tariff_id is not None:
            n.requested_tariff_id = ext.requested_tariff_id

        f = state.order_fields
        if ext.first_name:
            f.first_name = ext.first_name
        if ext.last_name:
            f.last_name = ext.last_name
        if ext.phone:
            f.phone = ext.phone
        if ext.work_date:
            f.work_date = ext.work_date
        if ext.work_time:
            f.work_time = ext.work_time
        if ext.comment_for_installer:
            f.comment_for_installer = ext.comment_for_installer

    def _create_ticket_for_state(self, state: ConsultState) -> TicketRecord:
        cov = state.coverage
        status = cov.status if cov else BuildingStatus.UNKNOWN
        if status == BuildingStatus.READY:
            t_type = TicketType.ORDER
            agr = AgreementStatus.CONDITIONS_AGREED
        elif status == BuildingStatus.PLANNED:
            t_type = TicketType.PLANNED_LEAD
            agr = AgreementStatus.TECH_CHECK_REQUIRED
        elif status == BuildingStatus.B2B_ONLY:
            t_type = TicketType.B2B
            agr = AgreementStatus.ROUTED_TO_DEPARTMENT
        else:
            t_type = TicketType.ADDRESS_CHECK
            agr = AgreementStatus.TECH_CHECK_REQUIRED

        citations = []
        tariff_snap: dict = {}
        if state.recommendations and state.recommendations.top_tariffs:
            top = state.recommendations.top_tariffs[0]
            tariff_snap = top.model_dump(include={"tariff_id", "name", "speed_mbps", "post_promo_tariff_name"})
            citations.append({"url": top.source_url, "verified_at": top.verified_at})

        needs_parts = []
        if state.needs.people_count:
            needs_parts.append(f"{state.needs.people_count} чел.")
        if state.needs.rooms_count:
            needs_parts.append(f"{state.needs.rooms_count} комн.")
        if state.needs.work_from_home:
            needs_parts.append("работа из дома / созвоны")
        if state.needs.budget_post_promo_max_rub:
            needs_parts.append(f"бюджет после акции до {state.needs.budget_post_promo_max_rub} ₽")
        needs_summary = ", ".join(needs_parts) or "Подбор домашнего интернета"

        return self.storage.create_ticket(
            ticket_type=t_type,
            agreement_status=agr,
            session_id=state.session_id,
            caller_id=state.caller_id,
            address=state.address,
            needs_summary=needs_summary,
            order_fields=state.order_fields,
            tariff_snapshot=tariff_snap,
            source_citations=citations,
        )

    def _handle_non_connection_branch(
        self,
        state: ConsultState,
        user_text: str,
        ext: ExtractedTurn,
    ) -> tuple[TicketRecord, str]:
        if state.intent == IntentType.TECH_SUPPORT:
            t_type = TicketType.TECH_SUPPORT
            dept = "в службу технической поддержки"
        elif state.intent == IntentType.BILLING:
            t_type = TicketType.BILLING
            dept = "в отдел расчётов и платежей"
        else:
            t_type = TicketType.B2B
            dept = "менеджеру по работе с бизнесом"

        ticket = self.storage.create_ticket(
            ticket_type=t_type,
            agreement_status=AgreementStatus.ROUTED_TO_DEPARTMENT,
            session_id=state.session_id,
            caller_id=state.caller_id,
            address=state.address,
            needs_summary=user_text[:200],
            order_fields=state.order_fields,
        )
        state.ticket_id = ticket.ticket_id
        state.node = DialogNode.EXIT
        reply = (
            f"Поняла вас, чтобы не терять время, сразу передала ваше обращение {dept} с полным описанием. "
            f"Номер обращения {ticket.ticket_id}, специалист с вами свяжется."
        )
        return ticket, reply

    def _build_current_step_reply(
        self,
        state: ConsultState,
        ext: ExtractedTurn,
        *,
        address_updated: bool = False,
        ticket: TicketRecord | None = None,
    ) -> str:
        if ticket is not None:
            if ticket.ticket_type == TicketType.ORDER:
                return (
                    f"Заявка {ticket.ticket_id} по адресу {state.address.normalized_label} оформлена. "
                    f"Накануне придёт СМС с напоминанием. При визите мастера понадобятся паспорт и пополнение личного кабинета — наличные монтажник не принимает."
                )
            return (
                f"Оформила запрос на проверку адреса {ticket.ticket_id} по дому {state.address.normalized_label}. "
                f"Подключение пока не подтверждено — специалисты проверят техническую возможность и свяжутся с вами."
            )

        if state.address.street and not state.address.house:
            return f"Улицу {state.address.street} записала. Назовите номер дома и корпус, если есть."

        if not state.address.street or not state.address.house:
            return "Давайте сначала проверю ваш дом — назовите улицу, дом и корпус, если есть."

        cov = state.coverage
        if cov and cov.status == BuildingStatus.UNKNOWN:
            prefix = f"Адрес обновила на {state.address.normalized_label}. " if address_updated else ""
            return (
                f"{prefix}По этому адресу или корпусу в базе пока нет сведений, поэтому подключение сразу подтвердить не могу. "
                "Оформлю запрос на проверку технической возможности, чтобы специалисты всё уточнили — оформляем?"
            )
        if cov and cov.status == BuildingStatus.B2B_ONLY:
            return "По этому адресу мы подключаем только организации. Передать запрос бизнес-менеджеру или проверим другой домашний адрес?"
        if cov and cov.status == BuildingStatus.PLANNED:
            return "Этот дом сейчас готовится к подключению. Могу сразу оставить ваши контакты, чтобы мы позвонили сразу после запуска — оформить запрос?"

        if state.node == DialogNode.NEEDS_DISCOVERY or state.recommendations is None:
            return (
                f"Отлично, дом {state.address.normalized_label} подключён. "
                "Сколько человек будет пользоваться интернетом и какие главные задачи — работа, видеозвонки, фильмы, игры?"
            )

        bundle = state.recommendations
        if ext.asks_post_promo and bundle.top_tariffs:
            lines = [format_spoken_tariff_summary(t, include_post_promo=True) for t in bundle.top_tariffs[:2]]
            state.post_promo_explained = True
            return " ".join(lines) + " Какой из этих вариантов вам ближе?"

        if ext.reply and state.recommendations is not None:
            return ext.reply

        parts: list[str] = []
        if bundle.requested_tariff_check is not None:
            parts.append(bundle.requested_tariff_check.spoken_explanation)
            if bundle.requested_tariff_check.better_alternative:
                parts.append(
                    "Лучше подойдёт " + format_spoken_tariff_summary(bundle.requested_tariff_check.better_alternative)
                )
        elif bundle.top_tariffs:
            parts.append("По вашим задачам лучше всего подойдёт " + format_spoken_tariff_summary(bundle.top_tariffs[0]))
            if len(bundle.top_tariffs) > 1:
                parts.append("Как более доступный запасной вариант: " + format_spoken_tariff_summary(bundle.top_tariffs[1]))
        state.post_promo_explained = True

        eq_hint = format_spoken_equipment_hint(bundle)
        if eq_hint:
            parts.append(eq_hint)
        elif bundle.top_tariffs and bundle.top_tariffs[0].speed_mbps >= 400 and state.needs.has_own_router is None:
            parts.append("Кстати, роутер у вас уже свой или понадобится от нас?")

        parts.append("Если всё подходит, скажите — и я сразу оформлю заявку и выберем удобное время мастера.")
        return " ".join(parts)
