"""Core Marina dialog engine orchestrating state, SPb geo, SkyNet domain, Session Resume & Auditor."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import logging
import re
import secrets
from typing import Any, Awaitable, Callable

_log = logging.getLogger("dialog.engine")

from contracts.schemas import (
    AddressInfo,
    AgreementStatus,
    AuditReport,
    BuildingStatus,
    ConsultState,
    DialogNode,
    DialogTurnResult,
    ExtractedTurn,
    FitVerdict,
    IntentType,
    ScoredTariff,
    TicketRecord,
    TicketType,
)
from dialog.auditor import PostCallAuditor, collect_allowed_catalog_prices, extract_spoken_prices
from dialog.flows import (
    ABONEMENT_GUIDE_RU,
    CONSULTATIVE_TOPICS,
    GREETING_PHRASE,
    INSTALLER_SCHEDULE_POLICY_RU,
    SPEED_GUIDE_RU,
    STATIC_POLICY_TOPICS,
    STATIC_QUESTIONS,
    address_key,
    build_abonement_explanation,
    build_equipment_explanation,
    build_objection_reply,
    build_payment_explanation,
    build_payment_summary,
    build_price_objection_reply,
    build_resume_greeting,
    build_tariff_details_reply,
    build_tariff_fit_reply,
    detect_objection_topics,
    equipment_spoken_meta,
    find_cheaper_alternative,
    find_faster_alternative,
    format_missing_order_prompt,
    format_order_closing_reply,
    format_spoken_equipment_hint,
    format_spoken_tariff_summary,
    has_required_contact_fields,
    missing_order_fields_ru,
    required_action,
    retrieve_skynet_kb_facts,
    select_next_node,
    tariff_device_capacity,
    tariff_plain_guide,
)
from dialog.llm_client import (
    OpenAICompatibleExtractor,
    heuristic_extract,
    is_explicit_submit,
    sanitize_work_date,
    sanitize_work_time,
)
from dialog.prompts import (
    BANNED_CLICHES,
    BANNED_MODEL_CODES_RE,
    TY_FORMAL_RE,
    sanitize_spoken_reply,
    spoken_budget_ok,
)

_ASK_RECORDED_ADDRESS_RE = re.compile(
    r"(?:какой\s+адрес.*(?:запис|указ|поня|назва|получи|у\s+вас)|правильно.*адрес|адрес.*записал)",
    re.I,
)
_PURE_FAREWELL_RE = re.compile(
    r"^\s*(?:да|ага|угу|окей|ок|хорошо|ладно|понял|поняла|понятно|спасибо|пожалуйста|"
    r"до\s+свидания|пока|счастливо|всего\s+доброго|хорошего\s+дня)"
    r"(?:[\s,!?.—-]+(?:да|ага|угу|хорошо|ладно|спасибо|до\s+свидания|пока|всего\s+доброго|хорошего\s+дня))*\s*[.!?\s]*$",
    re.I,
)
_RESTART_SESSION_RE = re.compile(
    r"\b(?:(?:давай|давайте|начн[её]м|начать)\s+(?:вс[её]\s+)?(?:сначала|заново)|(?:сначала|заново)\s+(?:давай|давайте|начн[её]м))\b",
    re.I,
)
_CHOOSE_CHEAPER_RE = re.compile(
    r"\b(?:давайте|бер[её]м|возьм[её]м|хочу|выбира\w*|оформ\w*|переключ\w*|поставь\w*|лучше|подключ\w*)"
    r"\s+(?:тогда\s+)?(?:вариант\s+|тариф\s+)?(?:подешевле|дешевле|бюджетн\w*|эконом\w*|второй\s+вариант)\b",
    re.I,
)
_ABONEMENT_DEF_Q_RE = re.compile(
    r"\b(?:что\s+(?:это\s+)?(?:такое|за)\s+абонемент\w*|как\s+работает\s+абонемент\w*|в\s+ч[её]м\s+смысл\s+абонемент\w*|"
    r"(?:расскаж\w*|объясни\w*)[^.?!]{0,30}абонемент\w*)\b",
    re.I,
)
_USER_EXPLAIN_OR_QA_RE = re.compile(
    r"\b(?:объясни\w*|расскаж\w*|поясни\w*|не\s+(?:очень\s+)?понима\w*|не\s+поня\w*|"
    r"простым\s+языком|другим\s+языком|человеческим\s+языком|попроще|"
    r"в\s+ч[её]м\s+разниц\w*|чем\s+отлича\w*|(?:не\s*много\s*(?:ли|будет|вато)?|многовато)|не\s+перебор|"
    r"зачем\s+(?:мне|нам)\s+стольк\w*|что\s+(?:это\s+)?(?:значит|такое)|"
    r"не\s+знаю[^.?!]{0,25}(?:какой\s+тариф|что\s+выбрать)|какой\s+тариф\s+(?:лучше|подойд[её]т|нужен)|чтобы\s+вс[её]\s+быстро|"
    r"как\s+(?:именно\s+)?(?:работает|устроена|происходит)|конкретно\s+по\s+оплате)\b",
    re.I,
)
_SOFT_DECLINE_NO_PRICE_RE = re.compile(
    r"\b(?:думаю,?\s*нет|наверное,?\s*нет|пока\s+нет|не\s+уверен\w*|пока\s+не\s+знаю)\b",
    re.I,
)
_PRICE_REJECTION_CUE_RE = re.compile(
    r"\b(?:дорого\w*|подешевле|дешевле|тратить\s+много|много\s+денег|переплач\w*|побюджетн\w*|другой\s+тариф|бюджет)\b",
    re.I,
)
_KB_OR_TARIFF_QUESTION_RE = re.compile(
    r"\b(?:тариф\w*|скорост\w*|мегабит\w*|гигабит\w*|устройств\w*|входит|подробн\w*|"
    r"тв|канал\w*|иви|подключ\w*|кабел\w*|мастер\w*|монтажник\w*|замороз\w*|отпуск\w*|пауз\w*|"
    r"оплат\w*|абонемент\w*|цен\w*|рубл\w*|акци\w*|бонус\w*|ремонт\w*|айпи|ip|приставк\w*|модул\w*|"
    r"аренд\w*|рассрочк\w*|стоит\w*|сколько|что\s+(?:это|там|входит|значит|ещ[её])|"
    r"роутер\w*[^.?!]{0,25}(?:входит|стоимость|стоит|бесплатн|аренд|рассрочк)|"
    r"как\s+(?:происход\w*|работа\w*|подключ\w*|плат\w*)|можно\s+ли)\b",
    re.I,
)
from dialog.state import DialogRuntimeContext, PendingOffer
from geo.spb_resolver import format_address_label, resolve_spb_address
from skynet_domain.catalog import SkyNetCatalog
from skynet_domain.coverage import CoverageService
from skynet_domain.recommender import recommend
from skynet_domain.storage import SkyNetStorage


def _norm_cmp(text: str) -> str:
    return " ".join(str(text or "").casefold().replace("ё", "е").split())


def _token_jaccard(a: str, b: str) -> float:
    stop = {"ага", "да", "хорошо", "смотрите", "так", "поняла", "конечно", "слушайте"}
    toks_a = {w for w in re.findall(r"[а-яa-z0-9]+", _norm_cmp(a)) if len(w) >= 2 and w not in stop}
    toks_b = {w for w in re.findall(r"[а-яa-z0-9]+", _norm_cmp(b)) if len(w) >= 2 and w not in stop}
    if not toks_a or not toks_b:
        return 0.0
    return len(toks_a & toks_b) / len(toks_a | toks_b)


def _tariff_name_aliases(tariff: ScoredTariff) -> list[str]:
    norm_full = _norm_cmp(tariff.name).replace("скайнэт", "скайнет")
    aliases: list[str] = []
    bases = [norm_full]
    if norm_full.startswith("тариф "):
        bases.append(norm_full[len("тариф ") :].strip())
    for base in bases:
        for part in [base, *[p.strip() for p in base.split("/") if p.strip()]]:
            if len(part) >= 3:
                aliases.append(part)
                sp = re.sub(r"[-–—]+", " ", part).strip()
                if sp and sp != part:
                    aliases.append(sp)
    return list(dict.fromkeys(aliases))


def _reply_mentions_tariff(reply: str, tariffs: list[ScoredTariff]) -> list[str]:
    low = _norm_cmp(reply).replace("скайнэт", "скайнет")
    low_sp = re.sub(r"[-–—]+", " ", low)
    mentioned: list[str] = []
    for tariff in tariffs:
        for alias in _tariff_name_aliases(tariff):
            pat = rf"(?<![а-яa-z0-9]){re.escape(alias)}(?![а-яa-z0-9])"
            if re.search(pat, low) or re.search(pat, low_sp):
                if tariff.tariff_id not in mentioned:
                    mentioned.append(tariff.tariff_id)
                break
    return mentioned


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

    def snapshot_session(self, session_id: str) -> object:
        ctx = self._sessions.get(session_id)
        return copy.deepcopy(ctx) if ctx is not None else None

    def restore_session(self, session_id: str, snap: object) -> None:
        if snap is None:
            self._sessions.pop(session_id, None)
            return
        if not isinstance(snap, DialogRuntimeContext):
            raise TypeError("snap must be DialogRuntimeContext or None")
        self._sessions[session_id] = copy.deepcopy(snap)

    def _active_tariff_for_state(self, state: ConsultState) -> ScoredTariff | None:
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

    def _sync_flags_from_delivered_offer(self, ctx: DialogRuntimeContext) -> None:
        delivered = ctx.get_delivered_offer()
        if delivered is not None and delivered.kind == "tariff":
            ctx.presented_tariffs = True
            ctx.state.post_promo_explained = bool(delivered.has_post_promo)
            ctx.asked_router_question = bool(delivered.asked_router)
            if ctx.state.recommendations:
                pool = ctx.state.recommendations.all_scored_tariffs or ctx.state.recommendations.top_tariffs
                primary = next((t for t in pool if t.tariff_id == delivered.tariff_id), None)
                cheaper_alt = find_cheaper_alternative(ctx.state.recommendations, primary)
                if cheaper_alt is not None and cheaper_alt.tariff_id in delivered.offered_tariff_ids:
                    ctx.offered_cheaper_tariff_id = cheaper_alt.tariff_id
                else:
                    ctx.offered_cheaper_tariff_id = None
        else:
            ctx.presented_tariffs = False
            ctx.state.post_promo_explained = False
            ctx.asked_router_question = False
            ctx.offered_cheaper_tariff_id = None

    def mark_reply_delivered(self, session_id: str, reply_text: str, heard_ratio: float) -> None:
        ctx = self._sessions.get(session_id)
        if ctx is None:
            return
        norm_reply = _norm_cmp(reply_text)
        offer = ctx.pending_offer
        offer_matches = bool(
            offer is not None
            and (not norm_reply or _norm_cmp(offer.text) == norm_reply)
        )
        if heard_ratio >= 0.8:
            if offer_matches and offer is not None:
                offer.delivered = True
                ctx.last_delivered_offer = copy.deepcopy(offer)
                if offer.kind == "tariff":
                    ctx.presented_tariffs = True
                    if offer.has_post_promo:
                        ctx.state.post_promo_explained = True
                    if ctx.state.recommendations:
                        pool = ctx.state.recommendations.all_scored_tariffs or ctx.state.recommendations.top_tariffs
                        primary = next((t for t in pool if t.tariff_id == offer.tariff_id), None)
                        cheaper_alt = find_cheaper_alternative(ctx.state.recommendations, primary)
                        if cheaper_alt is not None and cheaper_alt.tariff_id in offer.offered_tariff_ids:
                            ctx.offered_cheaper_tariff_id = cheaper_alt.tariff_id
                if offer.asked_router:
                    ctx.asked_router_question = True
            if norm_reply:
                if any(k in norm_reply for k in ("роутер", "wi-fi", "вай-фай", "mesh", "меш")):
                    ctx.asked_router_question = True
                if any(k in norm_reply for k in ("старый роутер", "урежет скорость")):
                    ctx.handled_objections.add("old_router")
                if any(k in norm_reply for k in ("после акции", "абонемент", "без акции", "после промо")):
                    ctx.state.post_promo_explained = True
                if "кабел" in norm_reply:
                    ctx.asked_cable_question = True
            if ctx.state.node == DialogNode.CONFIRM_AND_SLOT and ctx.state.conditions_confirmed:
                ctx.asked_order_fields = True
            self.storage.save_session_checkpoint(ctx.state, completed=bool(ctx.state.ticket_id))
            if ctx.state.ticket_id or ctx.state.post_promo_explained:
                self._record_analytics(ctx)
        else:
            if offer_matches and offer is not None:
                offer.delivered = False
                if ctx.last_delivered_offer is not None and ctx.last_delivered_offer.offer_id == offer.offer_id:
                    ctx.last_delivered_offer = None
                self._sync_flags_from_delivered_offer(ctx)

    def mark_interrupted(self, session_id: str, heard_ratio: float) -> None:
        ctx = self._sessions.get(session_id)
        if ctx is None:
            return
        last_text = ""
        for entry in reversed(ctx.transcript):
            if entry.role == "assistant":
                last_text = entry.text
                break
        ctx.mark_last_reply_interrupted(heard_ratio)
        if last_text:
            self.mark_reply_delivered(session_id, last_text, heard_ratio)

    def rollback_unspoken_reply(self, session_id: str, reply_text: str) -> bool:
        """Undo trailing unspoken assistant entry if browser overlap suppression dropped it before TTS."""
        ctx = self._sessions.get(session_id)
        if ctx is None:
            return False
        removed = False
        if ctx.transcript:
            last = ctx.transcript[-1]
            if last.role == "assistant" and last.text == reply_text:
                ctx.transcript.pop()
                removed = True
        norm_reply = _norm_cmp(reply_text)
        if ctx.pending_offer is not None and (not norm_reply or _norm_cmp(ctx.pending_offer.text) == norm_reply):
            rolled_id = ctx.pending_offer.offer_id
            ctx.pending_offer = None
            if ctx.last_delivered_offer is not None and ctx.last_delivered_offer.offer_id == rolled_id:
                ctx.last_delivered_offer = None
            self._sync_flags_from_delivered_offer(ctx)
        return removed

    def _reset_address_state(self, ctx: DialogRuntimeContext, state: ConsultState) -> None:
        """Reset verified address, coverage, tariffs, and address-bound order fields when switching address."""
        state.address = AddressInfo()
        state.coverage = None
        state.recommendations = None
        state.conditions_confirmed = False
        state.post_promo_explained = False
        state.ticket_id = None
        f = state.order_fields
        f.floor = None
        f.flat = ""
        f.selected_tariff_id = ""
        f.selected_device_ids = []
        f.total_due_on_connect_rub = None
        f.post_promo_summary = ""
        ctx.reset_for_address_change()
        state.node = DialogNode.ADDRESS_CHECK

    def _record_analytics(
        self,
        ctx: DialogRuntimeContext,
        *,
        ticket: TicketRecord | None = None,
        audit: AuditReport | None = None,
    ) -> None:
        """Persist PII-free session telemetry snapshot without ever interrupting the dialog turn."""
        try:
            ctx.last_ticket = ticket or ctx.last_ticket
            ctx.last_audit = audit or ctx.last_audit
            upsert_fn = getattr(self.storage, "upsert_session_analytics", None)
            if upsert_fn is None:
                return
            state = ctx.state
            eff_ticket = ticket or ctx.last_ticket
            eff_audit = audit or ctx.last_audit
            now_iso = datetime.now(timezone.utc).isoformat()
            total_due = (
                state.order_fields.total_due_on_connect_rub
                if (
                    (eff_ticket and eff_ticket.ticket_type == TicketType.ORDER)
                    or (state.coverage and state.coverage.status == BuildingStatus.READY)
                )
                else None
            )
            record: dict[str, Any] = {
                "session_id": state.session_id,
                "source": ctx.source,
                "channel": ctx.channel,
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
                "resumed_from_checkpoint": int(bool(ctx.resumed_from_checkpoint)),
                "address_switched": int(bool(ctx.address_switched)),
                "tariff_switched": int(bool(ctx.tariff_switched)),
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
                "objections": sorted(ctx.all_objections_seen),
                "ticket_id": eff_ticket.ticket_id if eff_ticket else str(state.ticket_id or ""),
                "ticket_type": eff_ticket.ticket_type.value if eff_ticket else "",
                "agreement_status": eff_ticket.agreement_status.value if eff_ticket else "",
                "total_due_rub": total_due,
                "audit_score": eff_audit.score if eff_audit else None,
                "audit_passed_critical": (1 if eff_audit.passed_all_critical else 0) if eff_audit else None,
                "audit_checks": [c.model_dump() for c in eff_audit.checks] if eff_audit else [],
                "turns_count": sum(1 for t in ctx.transcript if t.role == "user"),
            }
            upsert_fn(record)
        except Exception as exc:
            _log.debug("Analytics record failed: %s", exc)

    async def start_session(
        self,
        session_id: str,
        *,
        caller_id: str = "",
        source: str = "live",
        channel: str = "chat",
    ) -> DialogTurnResult:
        resumed = self.storage.load_resumable_session(caller_id, ttl_minutes=30) if caller_id else None
        if resumed is not None:
            orig_sid = resumed.session_id
            resumed.session_id = session_id
            resumed.post_promo_explained = False
            ctx = DialogRuntimeContext(
                state=resumed,
                awaiting_resume_confirmation=True,
                resumed_from_checkpoint=True,
                resumed_source_session_id=orig_sid,
                presented_tariffs=False,
                last_reply_source="greeting",
                source=source,
                channel=channel,
                initial_recommended_tariff_id=str(resumed.order_fields.selected_tariff_id or ""),
            )
            reply = build_resume_greeting(resumed)
            ctx.add_assistant_turn(reply)
            self._sessions[session_id] = ctx
            self._record_analytics(ctx)
            return DialogTurnResult(
                session_id=session_id,
                reply_text=reply,
                state=resumed,
                resumed_from_checkpoint=True,
            )

        state = ConsultState(session_id=session_id, caller_id=caller_id, node=DialogNode.GREETING_ROUTER)
        ctx = DialogRuntimeContext(
            state=state,
            last_reply_source="greeting",
            source=source,
            channel=channel,
        )
        ctx.add_assistant_turn(GREETING_PHRASE)
        self._sessions[session_id] = ctx
        self._record_analytics(ctx)
        return DialogTurnResult(session_id=session_id, reply_text=GREETING_PHRASE, state=state)

    def _mark_checkpoints_completed(self, ctx: DialogRuntimeContext, session_id: str, caller_id: str) -> None:
        self.storage.mark_session_completed(session_id)
        if ctx.resumed_source_session_id:
            self.storage.mark_session_completed(ctx.resumed_source_session_id)
        if caller_id:
            self.storage.mark_caller_checkpoints_completed(caller_id)

    def _register_pending_offer(
        self,
        ctx: DialogRuntimeContext,
        state: ConsultState,
        reply: str,
        *,
        action_name: str,
        ticket: TicketRecord | None,
        address_reset: bool,
        asked_recorded_address: bool,
        hesitating: bool,
    ) -> None:
        if (
            ticket is not None
            or address_reset
            or asked_recorded_address
            or ctx.declined_non_ready_check
            or hesitating
        ):
            return
        low = _norm_cmp(reply)
        has_post_promo = any(k in low for k in ("после акции", "абонемент", "без акции", "после промо"))
        asked_router = any(k in low for k in ("роутер", "wi-fi", "вай-фай", "mesh", "меш"))

        if (
            state.coverage is not None
            and state.coverage.status == BuildingStatus.READY
            and state.recommendations is not None
            and state.recommendations.top_tariffs
        ):
            bundle = state.recommendations
            active_tariff = self._active_tariff_for_state(state)
            candidates: list[ScoredTariff] = list(bundle.top_tariffs[:2])
            if active_tariff is not None and all(t.tariff_id != active_tariff.tariff_id for t in candidates):
                candidates.append(active_tariff)
            cheaper_alt = find_cheaper_alternative(bundle, active_tariff)
            faster_alt = find_faster_alternative(bundle, active_tariff)
            for extra in (cheaper_alt, faster_alt):
                if extra is not None and all(t.tariff_id != extra.tariff_id for t in candidates):
                    candidates.append(extra)
            if bundle.requested_tariff_check and bundle.requested_tariff_check.better_alternative:
                alt = bundle.requested_tariff_check.better_alternative
                if all(t.tariff_id != alt.tariff_id for t in candidates):
                    candidates.append(alt)
            mentioned_ids = _reply_mentions_tariff(reply, candidates)
            cur_addr = address_key(state)
            prev_delivered = ctx.get_delivered_offer()
            keep_post = has_post_promo or bool(
                prev_delivered
                and prev_delivered.kind == "tariff"
                and prev_delivered.address_key == cur_addr
                and prev_delivered.has_post_promo
            )
            if action_name == "present_tariff" or (mentioned_ids and keep_post and not state.conditions_confirmed):
                tid = ""
                if (
                    bundle.requested_tariff_check
                    and bundle.requested_tariff_check.better_alternative
                    and bundle.requested_tariff_check.better_alternative.tariff_id in mentioned_ids
                    and state.order_fields.selected_tariff_id != ctx.offered_cheaper_tariff_id
                ):
                    tid = bundle.requested_tariff_check.better_alternative.tariff_id
                elif state.order_fields.selected_tariff_id in mentioned_ids:
                    tid = state.order_fields.selected_tariff_id
                elif state.order_fields.selected_tariff_id:
                    tid = state.order_fields.selected_tariff_id
                elif mentioned_ids:
                    tid = mentioned_ids[0]
                else:
                    tid = bundle.top_tariffs[0].tariff_id

                keep_prev_cheaper = (
                    (ctx.offered_cheaper_tariff_id,)
                    if (
                        ctx.offered_cheaper_tariff_id
                        and prev_delivered is not None
                        and prev_delivered.kind == "tariff"
                        and prev_delivered.address_key == cur_addr
                    )
                    else ()
                )
                offered_ids = tuple(dict.fromkeys([t for t in (tid, *mentioned_ids, *keep_prev_cheaper) if t]))
                keep_router = asked_router or ctx.asked_router_question or bool(
                    prev_delivered and prev_delivered.kind == "tariff" and prev_delivered.address_key == cur_addr and prev_delivered.asked_router
                )
                ctx.pending_offer = PendingOffer(
                    offer_id=secrets.token_hex(8),
                    kind="tariff",
                    tariff_id=tid,
                    offered_tariff_ids=offered_ids,
                    address_key=cur_addr,
                    text=reply,
                    delivered=False,
                    has_post_promo=keep_post,
                    asked_router=keep_router,
                )
        elif (
            state.coverage is not None
            and state.coverage.status != BuildingStatus.READY
            and action_name == "present_check_offer"
        ):
            kind = "planned_lead" if state.coverage.status == BuildingStatus.PLANNED else "address_check"
            ctx.pending_offer = PendingOffer(
                offer_id=secrets.token_hex(8),
                kind=kind,
                tariff_id="",
                offered_tariff_ids=(),
                address_key=address_key(state),
                text=reply,
                delivered=False,
            )

    def _can_confirm_current_offer(
        self,
        ctx: DialogRuntimeContext,
        state: ConsultState,
        ext: ExtractedTurn,
        *,
        address_updated: bool,
        address_reset: bool,
    ) -> bool:
        if state.coverage is None or address_updated or address_reset or ctx.declined_non_ready_check:
            return False
        offer = ctx.get_delivered_offer()
        if offer is None or not offer.delivered:
            return False
        if offer.address_key != address_key(state):
            return False
        if state.coverage.status == BuildingStatus.READY:
            if offer.kind != "tariff" or not ctx.presented_tariffs or not state.post_promo_explained:
                return False
            chosen_tid = state.order_fields.selected_tariff_id
            if not chosen_tid:
                return False
            if offer.tariff_id != chosen_tid and chosen_tid not in offer.offered_tariff_ids:
                return False
            tariff_unavailable = bool(
                state.recommendations
                and state.recommendations.requested_tariff_check
                and state.recommendations.requested_tariff_check.verdict_code == "UNAVAILABLE_AT_ADDRESS"
                and ext.requested_tariff_id == state.needs.requested_tariff_id
                and chosen_tid == state.needs.requested_tariff_id
            )
            return not tariff_unavailable
        if state.coverage.status == BuildingStatus.PLANNED:
            return offer.kind == "planned_lead"
        return offer.kind == "address_check"

    async def simulate_drop(self, session_id: str) -> None:
        ctx = self._sessions.get(session_id)
        if ctx is not None:
            self.storage.save_session_checkpoint(ctx.state, completed=False)

    def _avoid_verbatim_fallback_repeat(
        self,
        fallback_clean: str,
        *,
        ctx: DialogRuntimeContext,
        state: ConsultState,
        objection_topics: list[str],
        avoid_opener: str,
        action_name: str,
        is_consultative_branch: bool,
    ) -> str:
        # Never suppress re-delivery of an unheard/undelivered tariff pitch or non-consultative step
        if (
            not ctx.presented_tariffs
            or not state.post_promo_explained
            or action_name == "present_tariff"
            or not is_consultative_branch
        ):
            return fallback_clean

        recent_prevs = [
            e.text
            for e in ctx.transcript[-6:]
            if e.role == "assistant" and not e.interrupted and e.text
        ]
        prev_norms = {_norm_cmp(p) for p in recent_prevs}
        is_repeated = _norm_cmp(fallback_clean) in prev_norms or any(
            _token_jaccard(fallback_clean, p) >= 0.88 for p in recent_prevs
        )
        if not is_repeated:
            return fallback_clean

        active = self._active_tariff_for_state(state)
        cheaper = find_cheaper_alternative(state.recommendations, active)
        faster = find_faster_alternative(state.recommendations, active)
        alt = ""
        if "payment_explain" in objection_topics:
            alt = f"{build_payment_explanation(state, active)} Если нужно, расскажу подробнее про абонемент. Понятно объяснила?"
        elif "abonement_explain" in objection_topics:
            alt = f"{build_abonement_explanation(active, followup=True)} Понятно объяснила?"
        elif "tariff_details" in objection_topics and active is not None:
            alt = (
                f"На {active.name} скорость {active.speed_mbps} мегабит в секунду, "
                f"хватает на {tariff_device_capacity(active.speed_mbps)}. "
                "Остались вопросы или переходим к оформлению?"
            )
        elif "tariff_why_fit" in objection_topics:
            alt = build_tariff_fit_reply(state, active, cheaper, faster, include_price_comparison=True)
        elif "large_flat_mesh" in objection_topics:
            pay = build_payment_summary(state, self.catalog)
            if pay and pay.get("equipment_items"):
                it = pay["equipment_items"][0]
                alt = (
                    f"Да, это {it['modules_count']} связанных Wi-Fi модуля за {it['price_rub']} рублей "
                    f"для уверенного сигнала в дальних комнатах, итого с тарифом {pay['total_due_on_connect_rub']} рублей. Добавить?"
                )
            else:
                alt = build_equipment_explanation(state, self.catalog, user_asked_mesh=True) + " Добавить?"
        elif cheaper is not None and active is not None:
            alt = f"{build_price_objection_reply(state, active, cheaper, include_abonement_explain=False)} Какой вариант удобнее?"
        elif state.recommendations and state.recommendations.top_tariffs:
            alt = "Если хотите, расскажу про вариант подешевле или подробнее про скорость. Что объяснить?"

        if alt:
            alt_clean = sanitize_spoken_reply(alt, avoid_opener=avoid_opener)
            if alt_clean and _norm_cmp(alt_clean) not in prev_norms:
                return alt_clean

        last_resort = sanitize_spoken_reply(
            "Поясню иначе: можно снизить цену по абонементу или выбрать тариф с меньшей скоростью. Что ближе?",
            avoid_opener=avoid_opener,
        )
        return last_resort or fallback_clean

    async def _finalize_spoken_reply(
        self,
        *,
        ctx: DialogRuntimeContext,
        state: ConsultState,
        user_text: str,
        ext: ExtractedTurn,
        draft_reply: str,
        objection_topics: list[str],
        address_updated: bool,
        address_reset: bool,
        asked_recorded_address: bool,
        allow_fast_path: bool,
        require_post_promo: bool,
        ticket: TicketRecord | None,
        required_action_name: str | None = None,
        is_side_turn: bool = False,
        is_consultative_branch: bool = False,
        existing_ticket: TicketRecord | None = None,
    ) -> str:
        """Select live LLM reply (1-call fast path or 2nd grounded call) with deterministic safety guardrails."""
        reply = draft_reply
        ctx.last_reply_fallback_reason = ""
        action_name = required_action_name or required_action(state, ctx)
        avoid_opener = ctx.last_assistant_opener()

        if not self.extractor.is_configured:
            ctx.last_reply_source = "deterministic_fallback"
            ctx.last_reply_fallback_reason = "llm_not_configured"
            fallback_clean = sanitize_spoken_reply(reply, avoid_opener=avoid_opener)
            return self._avoid_verbatim_fallback_repeat(
                fallback_clean,
                ctx=ctx,
                state=state,
                objection_topics=objection_topics,
                avoid_opener=avoid_opener,
                action_name=action_name,
                is_consultative_branch=is_consultative_branch,
            )

        if allow_fast_path and ticket is None and ext.reply.strip():
            cand1 = sanitize_spoken_reply(ext.reply, avoid_opener=avoid_opener)
            ok1, _ = self._check_grounded_reply(
                cand1,
                state,
                ticket,
                ctx=ctx,
                ext=ext,
                address_reset=address_reset,
                asked_recorded_address=asked_recorded_address,
                require_post_promo=require_post_promo,
                fast_path=True,
                required_action_name=action_name,
                is_side_turn=is_side_turn,
                is_consultative_branch=is_consultative_branch,
                objection_topics=objection_topics,
            )
            if ok1:
                ctx.last_reply_source = "extractor_fast_path"
                return cand1

        grounded_ctx = self._build_reply_grounded_context(
            state,
            ctx=ctx,
            user_text=user_text,
            ticket=ticket,
            objection_topics=objection_topics,
            address_updated=address_updated,
            address_reset=address_reset,
            asked_recorded_address=asked_recorded_address,
            required_action_name=action_name,
            is_consultative_branch=is_consultative_branch,
            existing_ticket=existing_ticket,
        )
        candidate = await self.extractor.generate_reply(
            user_text=user_text,
            state=state,
            recent_turns=ctx.recent_turns_for_llm(),
            grounded_context=grounded_ctx,
            draft_reply=draft_reply,
            avoid_opener=avoid_opener,
            last_assistant_reply=ctx.last_completed_assistant_text(),
        )
        cleaned = sanitize_spoken_reply(candidate, avoid_opener=avoid_opener)
        ok2, reason2 = self._check_grounded_reply(
            cleaned,
            state,
            ticket,
            ctx=ctx,
            ext=ext,
            address_reset=address_reset,
            asked_recorded_address=asked_recorded_address,
            require_post_promo=require_post_promo,
            fast_path=False,
            required_action_name=action_name,
            is_side_turn=is_side_turn,
            is_consultative_branch=is_consultative_branch,
            objection_topics=objection_topics,
        )
        if ok2:
            ctx.last_reply_source = "reply_generator"
            return cleaned

        ctx.last_reply_source = "deterministic_fallback"
        ctx.last_reply_fallback_reason = reason2 or "validation_rejected"
        fallback_clean = sanitize_spoken_reply(draft_reply, avoid_opener=avoid_opener)
        return self._avoid_verbatim_fallback_repeat(
            fallback_clean,
            ctx=ctx,
            state=state,
            objection_topics=objection_topics,
            avoid_opener=avoid_opener,
            action_name=action_name,
            is_consultative_branch=is_consultative_branch,
        )

    async def process_turn(
        self,
        session_id: str,
        user_text: str,
        *,
        on_filler: Callable[[str], Awaitable[None]] | None = None,
        pre_extracted: ExtractedTurn | None = None,
        deliver_immediately: bool = False,
    ) -> DialogTurnResult:
        ctx = self._sessions.get(session_id)
        if ctx is None:
            await self.start_session(session_id)
            ctx = self._sessions[session_id]

        state = ctx.state
        clean_text = str(user_text or "").strip()
        ctx.add_user_turn(clean_text)

        # Global restart command ("давай сначала" / "давайте заново") at any point in dialog
        if _RESTART_SESSION_RE.search(clean_text):
            self._mark_checkpoints_completed(ctx, session_id, state.caller_id)
            new_state = ConsultState(
                session_id=session_id,
                caller_id=state.caller_id,
                node=DialogNode.ADDRESS_CHECK,
            )
            ctx.reset_for_full_restart(new_state)
            ctx.transcript = [ctx.transcript[-1]]
            restart_draft = f"Хорошо, начнём сначала. {STATIC_QUESTIONS['ask_address']}"
            reply = await self._finalize_spoken_reply(
                ctx=ctx,
                state=new_state,
                user_text=clean_text,
                ext=ExtractedTurn(),
                draft_reply=restart_draft,
                objection_topics=[],
                address_updated=False,
                address_reset=False,
                asked_recorded_address=False,
                allow_fast_path=False,
                require_post_promo=False,
                ticket=None,
                required_action_name="ask_address",
                is_side_turn=False,
            )
            ctx.add_assistant_turn(reply)
            if deliver_immediately:
                self.mark_reply_delivered(session_id, reply, 1.0)
            self._record_analytics(ctx)
            return DialogTurnResult(
                session_id=session_id,
                reply_text=reply,
                state=new_state,
                resumed_from_checkpoint=False,
            )

        # Handle Session Resume prompt answer
        resumed_now = False
        if ctx.awaiting_resume_confirmation:
            low = clean_text.casefold().replace("ё", "е")
            if re.search(r"\b(?:нет|не-не|не\s+надо|заново|сначала|другой)\b", low):
                ctx.awaiting_resume_confirmation = False
                self._mark_checkpoints_completed(ctx, session_id, state.caller_id)
                state = ConsultState(
                    session_id=session_id,
                    caller_id=state.caller_id,
                    node=DialogNode.ADDRESS_CHECK,
                )
                ctx.reset_for_full_restart(state)
                ctx.transcript = [ctx.transcript[-1]]
                probe = heuristic_extract(clean_text, state)
                if not probe.raw_address:
                    decline_draft = f"Хорошо, начнём с чистого листа. {STATIC_QUESTIONS['ask_address']}"
                    reply = await self._finalize_spoken_reply(
                        ctx=ctx,
                        state=state,
                        user_text=clean_text,
                        ext=ExtractedTurn(),
                        draft_reply=decline_draft,
                        objection_topics=[],
                        address_updated=False,
                        address_reset=False,
                        asked_recorded_address=False,
                        allow_fast_path=False,
                        require_post_promo=False,
                        ticket=None,
                        required_action_name="ask_address",
                        is_side_turn=False,
                    )
                    ctx.add_assistant_turn(reply)
                    if deliver_immediately:
                        self.mark_reply_delivered(session_id, reply, 1.0)
                    self._record_analytics(ctx)
                    return DialogTurnResult(
                        session_id=session_id,
                        reply_text=reply,
                        state=state,
                        resumed_from_checkpoint=False,
                    )
            elif re.search(r"\b(?:да|ага|угу|продолж\w*|конечно|давайте|верно|окей|ок)\b", low):
                ctx.awaiting_resume_confirmation = False
                resumed_draft, _ = self._build_current_step_reply(ctx, state, ExtractedTurn(), [])
                act = required_action(state, ctx)
                reply = await self._finalize_spoken_reply(
                    ctx=ctx,
                    state=state,
                    user_text=clean_text,
                    ext=ExtractedTurn(),
                    draft_reply=resumed_draft,
                    objection_topics=[],
                    address_updated=False,
                    address_reset=False,
                    asked_recorded_address=False,
                    allow_fast_path=False,
                    require_post_promo=(act == "present_tariff"),
                    ticket=None,
                    required_action_name=act,
                    is_side_turn=False,
                )
                self._register_pending_offer(
                    ctx,
                    state,
                    reply,
                    action_name=act,
                    ticket=None,
                    address_reset=False,
                    asked_recorded_address=False,
                    hesitating=False,
                )
                ctx.add_assistant_turn(reply)
                if deliver_immediately:
                    self.mark_reply_delivered(session_id, reply, 1.0)
                else:
                    self.storage.save_session_checkpoint(state, completed=False)
                self._record_analytics(ctx)
                return DialogTurnResult(
                    session_id=session_id,
                    reply_text=reply,
                    state=state,
                    resumed_from_checkpoint=True,
                )
            else:
                addr_lbl = (state.address.normalized_label or "").strip()
                if addr_lbl:
                    reprompt = (
                        f"Извините, не расслышала. Продолжим подбор по адресу {addr_lbl} или начнём заново?"
                    )
                else:
                    reprompt = "Извините, не расслышала. Продолжим прошлый подбор интернета или начнём заново?"
                ctx.last_reply_source = "resume_reprompt"
                ctx.add_assistant_turn(reprompt)
                self._record_analytics(ctx)
                return DialogTurnResult(
                    session_id=session_id,
                    reply_text=reprompt,
                    state=state,
                    resumed_from_checkpoint=True,
                )

        prev_node = state.node
        had_recommendations_before = ctx.presented_tariffs or (state.recommendations is not None)
        prev_top_ids = (
            tuple(t.tariff_id for t in state.recommendations.top_tariffs[:2])
            if state.recommendations
            else ()
        )
        prev_req_verdict = (
            state.recommendations.requested_tariff_check.verdict_code
            if (state.recommendations and state.recommendations.requested_tariff_check)
            else None
        )
        prev_router_warn = state.recommendations.router_warning if state.recommendations else None
        prev_eq_ids = (
            tuple(d.device_id for d in state.recommendations.equipment if d.needed == "RECOMMENDED")
            if state.recommendations
            else ()
        )
        objection_topics = detect_objection_topics(clean_text, state)
        ctx.all_objections_seen.update(objection_topics)
        explicit_submit = is_explicit_submit(clean_text)
        asked_recorded_address = bool(_ASK_RECORDED_ADDRESS_RE.search(clean_text))

        catalog_ctx = self._build_extractor_catalog_context(state)
        if pre_extracted is not None:
            extracted = pre_extracted
        else:
            extracted = await self.extractor(
                clean_text,
                state,
                ctx.recent_turns_for_llm(),
                catalog_context=catalog_ctx,
                last_assistant_reply=ctx.last_completed_assistant_text(),
                avoid_opener=ctx.last_assistant_opener(),
                missing_order_fields=missing_order_fields_ru(state),
            )
        low_clean = clean_text.casefold().replace("ё", "е")
        explicit_tariff_pick = bool(
            re.search(
                r"\b(?:давайте|бер[её]м|возьм[её]м|выбира\w*|оставим|оставь\w*|переключ\w*|поставь\w*|оформ\w*|подключ\w*|хотим)\s+"
                r"(?:тогда\s+)?(?:тариф\s+|вариант\s+)?(?:хочу(?:\s+скайн[еэ]т)?\s*(?:1000|400|100)|т[\s-]*\d+|1000|400|100|сотк\w*|четырест\w*|тысяч\w*|гигабит\w*)",
                low_clean,
            )
        )
        is_soft_decline = bool(
            _SOFT_DECLINE_NO_PRICE_RE.search(low_clean)
            and not _PRICE_REJECTION_CUE_RE.search(low_clean)
            and not explicit_submit
        )
        is_kb_or_tariff_q = bool(_KB_OR_TARIFF_QUESTION_RE.search(low_clean))
        user_asks_explanation = bool(_USER_EXPLAIN_OR_QA_RE.search(low_clean))
        user_asks_qa = bool("?" in clean_text or user_asks_explanation or (is_kb_or_tariff_q and not explicit_submit))
        if (
            ctx.presented_tariffs
            and state.recommendations is not None
            and (
                any(t in ("tariff_details", "tariff_why_fit", "can_switch_tariff", "payment_explain") for t in objection_topics)
                or _USER_EXPLAIN_OR_QA_RE.search(low_clean)
                or "?" in clean_text
            )
            and not explicit_tariff_pick
        ):
            extracted.requested_tariff_id = None
        filler_cat: str | None = None

        # Post-ticket follow-up: pure farewell ends cleanly; address/tariff change reopens consultation
        if state.ticket_id:
            if (
                _PURE_FAREWELL_RE.match(clean_text)
                and not extracted.address_rejected
                and not extracted.raw_address
                and not extracted.corpus_only
                and not extracted.requested_tariff_id
            ):
                draft_bye = f"Спасибо за звонок. Заявка {state.ticket_id} уже у специалистов, хорошего дня."
                reply = await self._finalize_spoken_reply(
                    ctx=ctx,
                    state=state,
                    user_text=clean_text,
                    ext=extracted,
                    draft_reply=draft_bye,
                    objection_topics=[],
                    address_updated=False,
                    address_reset=False,
                    asked_recorded_address=False,
                    allow_fast_path=False,
                    require_post_promo=False,
                    ticket=None,
                )
                ctx.add_assistant_turn(reply)
                self._record_analytics(ctx)
                return DialogTurnResult(
                    session_id=session_id,
                    reply_text=reply,
                    state=state,
                    should_end_call=True,
                )
            if (
                extracted.address_rejected
                or extracted.raw_address
                or extracted.corpus_only
                or extracted.requested_tariff_id
                or extracted.budget_post_promo_max_rub is not None
            ):
                if state.intent in (IntentType.TECH_SUPPORT, IntentType.BILLING, IntentType.B2B) and (
                    extracted.raw_address
                    or re.search(
                        r"\b(?:домой|домашн\w*\s+интернет\w*|в\s+квартир\w*|на\s+дом)\b",
                        clean_text.casefold().replace("ё", "е"),
                    )
                ):
                    state.intent = IntentType.NEW_CONNECTION
                state.ticket_id = None
                state.conditions_confirmed = False
            else:
                return await self._handle_post_ticket_followup(
                    ctx=ctx,
                    state=state,
                    session_id=session_id,
                    clean_text=clean_text,
                    extracted=extracted,
                    objection_topics=objection_topics,
                    deliver_immediately=deliver_immediately,
                )

        # Handle mid-call connection checks ("Алло?", "Слышно?") without mutating dialog state
        has_actionable_facts = any([
            bool(extracted.raw_address),
            bool(extracted.corpus_only),
            extracted.address_rejected,
            extracted.confirm_order,
            extracted.reject_offer,
            extracted.asks_post_promo,
            extracted.floor is not None,
            bool(extracted.flat),
            extracted.people_count is not None,
            extracted.rooms_count is not None,
            extracted.work_from_home is not None,
            extracted.gaming_or_4k is not None,
            extracted.needs_tv is not None,
            extracted.needs_external_ip is not None,
            extracted.requested_tariff_id is not None,
            bool(extracted.first_name),
            bool(extracted.last_name),
            bool(extracted.phone),
            bool(extracted.work_date),
            bool(extracted.work_time),
        ])
        if extracted.connection_check and not has_actionable_facts and ctx.heard_check_count < 2:
            ctx.heard_check_count += 1
            step_draft, _ = self._build_current_step_reply(ctx, state, ExtractedTurn(), [])
            short_step = step_draft if len(step_draft.split()) <= 12 else "Продолжим подбор?"
            draft_check = f"Да, слышу вас хорошо. {short_step}"
            act_check = required_action(state, ctx)
            reply = await self._finalize_spoken_reply(
                ctx=ctx,
                state=state,
                user_text=clean_text,
                ext=extracted,
                draft_reply=draft_check,
                objection_topics=[],
                address_updated=False,
                address_reset=False,
                asked_recorded_address=False,
                allow_fast_path=True,
                require_post_promo=False,
                ticket=None,
                required_action_name=act_check,
                is_side_turn=True,
            )
            self._register_pending_offer(
                ctx,
                state,
                reply,
                action_name=act_check,
                ticket=None,
                address_reset=False,
                asked_recorded_address=False,
                hesitating=False,
            )
            ctx.add_assistant_turn(reply)
            if deliver_immediately:
                self.mark_reply_delivered(session_id, reply, 1.0)
            else:
                self.storage.save_session_checkpoint(state, completed=False)
            self._record_analytics(ctx)
            return DialogTurnResult(session_id=session_id, reply_text=reply, state=state)

        if extracted.intent and state.intent == IntentType.UNKNOWN:
            state.intent = extracted.intent

        # Handle non-connection branches lightly (1-2 turns -> department queue ticket)
        if state.intent in (IntentType.TECH_SUPPORT, IntentType.BILLING, IntentType.B2B) and not state.ticket_id:
            self._merge_needs_and_fields(ctx, state, extracted, clean_text)
            ticket, draft_non_conn = self._handle_non_connection_branch(state, clean_text)
            reply = await self._finalize_spoken_reply(
                ctx=ctx,
                state=state,
                user_text=clean_text,
                ext=extracted,
                draft_reply=draft_non_conn,
                objection_topics=[],
                address_updated=False,
                address_reset=False,
                asked_recorded_address=False,
                allow_fast_path=False,
                require_post_promo=False,
                ticket=ticket,
                required_action_name="close",
                is_side_turn=False,
            )
            ctx.add_assistant_turn(reply)
            if deliver_immediately:
                self.mark_reply_delivered(session_id, reply, 1.0)
            audit = self.auditor.audit(ctx, self.catalog, ticket)
            self._mark_checkpoints_completed(ctx, state.session_id, state.caller_id)
            self._record_analytics(ctx, ticket=ticket, audit=audit)
            return DialogTurnResult(
                session_id=session_id,
                reply_text=reply,
                state=state,
                ticket=ticket,
                audit=audit,
                should_end_call=True,
            )

        # Apply address reset, corpus update, or new street/house update
        had_prev_address = bool(state.address.street and state.address.house)
        address_updated = False
        address_reset_this_turn = False
        if extracted.corpus_only:
            next_label = format_address_label(
                city=state.address.city,
                street=state.address.street,
                house=state.address.house,
                corpus=extracted.corpus_only,
                building=state.address.building,
                literal=state.address.literal,
            )
            address_updated = state.apply_address_update(
                corpus=extracted.corpus_only,
                raw_input=clean_text,
                normalized_label=next_label,
                floor=extracted.floor,
                flat=extracted.flat or None,
            )
        elif extracted.raw_address:
            parsed = resolve_spb_address(extracted.raw_address)
            if not parsed.street.strip() and parsed.house.strip() and state.address.street.strip():
                parsed = resolve_spb_address(f"{state.address.city}, {state.address.street}, {extracted.raw_address}")
            if parsed.street.strip():
                same_as_verified = bool(
                    state.address.verified
                    and not extracted.address_rejected
                    and parsed.city.casefold() == state.address.city.casefold()
                    and parsed.street.casefold() == state.address.street.casefold()
                    and parsed.house.casefold() == state.address.house.casefold()
                    and (not parsed.corpus or parsed.corpus.casefold() == state.address.corpus.casefold())
                )
                if same_as_verified:
                    if extracted.floor is not None or parsed.floor is not None:
                        fl = extracted.floor if extracted.floor is not None else parsed.floor
                        state.address.floor = fl
                        state.order_fields.floor = fl
                    if extracted.flat or parsed.flat:
                        flt = extracted.flat or parsed.flat
                        state.address.flat = flt
                        state.order_fields.flat = flt
                else:
                    if extracted.address_rejected:
                        state.address.floor = None
                        state.address.flat = ""
                        state.order_fields.floor = None
                        state.order_fields.flat = ""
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
        elif extracted.address_rejected:
            self._reset_address_state(ctx, state)
            address_reset_this_turn = True
        else:
            if extracted.floor is not None:
                state.address.floor = extracted.floor
                state.order_fields.floor = extracted.floor
            if extracted.flat:
                state.address.flat = extracted.flat
                state.order_fields.flat = extracted.flat

        if address_updated:
            ctx.reset_for_address_change()
        if address_reset_this_turn or (address_updated and had_prev_address):
            ctx.address_switched = True

        # Merge customer needs & order contact fields
        self._merge_needs_and_fields(ctx, state, extracted, clean_text)

        # Run coverage check whenever address is present & unverified
        cov_checked_now = False
        if state.address.street and state.address.house and state.coverage is None:
            filler_cat = "check_address"
            if on_filler:
                await on_filler(filler_cat)
            checked_addr, cov_rec = self.coverage.check_address(state.address)
            state.address = checked_addr
            state.coverage = cov_rec
            cov_checked_now = True
            ctx.declined_non_ready_check = False
            if cov_rec.status == BuildingStatus.READY:
                state.order_fields.floor = state.address.floor
                state.order_fields.flat = state.address.flat

        # Run deterministic recommender when house is READY & needs/objections are present
        rec_updated_now = False
        prev_active_tid = state.order_fields.selected_tariff_id
        rejected_step_down_anchor = ""
        if state.coverage and state.coverage.status == BuildingStatus.READY:
            if extracted.asks_post_promo or extracted.budget_post_promo_max_rub is not None or extracted.reject_offer:
                filler_cat = filler_cat or "recalc_post_promo"
            elif state.recommendations is None:
                filler_cat = filler_cat or "recommend_tariffs"

            if (
                extracted.reject_offer
                and not is_soft_decline
                and extracted.budget_post_promo_max_rub is None
                and extracted.requested_tariff_id is None
                and prev_active_tid
                and (
                    state.needs.requested_tariff_id is not None
                    or ctx.explicit_tariff_choice_id is not None
                    or bool(re.search(r"\b(?:давайте\s+дешевле|подешевле|другой\s+тариф)\b", low_clean))
                )
            ):
                rejected_step_down_anchor = prev_active_tid
                state.needs.requested_tariff_id = None
                ctx.explicit_tariff_choice_id = None

            has_any_needs = any([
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
            if has_any_needs:
                if on_filler and filler_cat in ("recommend_tariffs", "recalc_post_promo"):
                    await on_filler(filler_cat)
                eff_coverage = (
                    state.coverage.model_copy(update={"promo_eligible": False})
                    if ctx.flat_had_previous_contract and state.coverage.promo_eligible
                    else state.coverage
                )
                state.recommendations = recommend(state.needs, eff_coverage, self.catalog)
                self._sync_order_selection(
                    ctx,
                    state,
                    extracted,
                    step_down_from_tid=rejected_step_down_anchor,
                    is_soft_decline=is_soft_decline,
                )
                if not ctx.initial_recommended_tariff_id and state.order_fields.selected_tariff_id:
                    ctx.initial_recommended_tariff_id = state.order_fields.selected_tariff_id
                elif (
                    ctx.initial_recommended_tariff_id
                    and state.order_fields.selected_tariff_id
                    and state.order_fields.selected_tariff_id != ctx.initial_recommended_tariff_id
                ):
                    ctx.tariff_switched = True
                rec_updated_now = True

        # Handle explicit decline on UNKNOWN / PLANNED / B2B_ONLY check request
        if (
            state.coverage is not None
            and state.coverage.status != BuildingStatus.READY
            and not address_updated
            and not address_reset_this_turn
            and not explicit_submit
            and not extracted.confirm_order
            and extracted.reject_offer
        ):
            ctx.declined_non_ready_check = True
            state.conditions_confirmed = False
        elif explicit_submit or extracted.confirm_order:
            ctx.declined_non_ready_check = False

        # Confirmation & /order/ field gate + tentative booking cancellation on hesitation
        ticket: TicketRecord | None = None
        audit: AuditReport | None = None
        should_end = False

        hesitating = "hesitation_defer" in objection_topics
        if hesitating or is_soft_decline:
            state.conditions_confirmed = False
            state.order_fields.work_date = ""
            state.order_fields.work_time = ""

        is_question = "?" in clean_text
        provided_order_fields = any([
            bool(extracted.first_name),
            bool(extracted.last_name),
            bool(extracted.phone),
            extracted.floor is not None,
            bool(extracted.flat),
            bool(extracted.work_date),
            bool(extracted.work_time),
        ])
        has_post_ticket_update = bool(state.ticket_id and (provided_order_fields or bool(extracted.comment_for_installer)))
        offer_confirmable = self._can_confirm_current_offer(
            ctx,
            state,
            extracted,
            address_updated=address_updated,
            address_reset=address_reset_this_turn,
        )
        client_consents = (
            (explicit_submit or extracted.confirm_order)
            and not is_question
            and not user_asks_explanation
            and not hesitating
            and not is_soft_decline
            and not extracted.reject_offer
            and not extracted.asks_post_promo
        )
        contacts_followup = (
            state.conditions_confirmed
            and (provided_order_fields or has_post_ticket_update)
            and not is_question
            and not hesitating
            and not is_soft_decline
            and not extracted.reject_offer
            and not extracted.asks_post_promo
        )

        finalize_now = False
        if hesitating or is_soft_decline or address_reset_this_turn or ctx.declined_non_ready_check:
            finalize_now = False
        elif offer_confirmable and (client_consents or contacts_followup):
            state.conditions_confirmed = True
            if has_required_contact_fields(state):
                finalize_now = True
        elif not offer_confirmable:
            state.conditions_confirmed = False

        if finalize_now:
            if on_filler:
                await on_filler("create_ticket")
            updated_ticket = (
                self.storage.update_ticket(
                    state.ticket_id,
                    order_fields=state.order_fields,
                    address=state.address,
                )
                if state.ticket_id
                else None
            )
            ticket = updated_ticket or self._create_ticket_for_state(state, ctx=ctx)
            state.ticket_id = ticket.ticket_id
            state.node = DialogNode.EXIT
            should_end = True
        else:
            state.node = select_next_node(state)

        action_name = required_action(state, ctx)

        new_top_ids = (
            tuple(t.tariff_id for t in state.recommendations.top_tariffs[:2])
            if state.recommendations
            else ()
        )
        new_req_verdict = (
            state.recommendations.requested_tariff_check.verdict_code
            if (state.recommendations and state.recommendations.requested_tariff_check)
            else None
        )
        new_router_warn = state.recommendations.router_warning if state.recommendations else None
        new_eq_ids = (
            tuple(d.device_id for d in state.recommendations.equipment if d.needed == "RECOMMENDED")
            if state.recommendations
            else ()
        )
        tariffs_changed = (new_top_ids != prev_top_ids) or (new_req_verdict != prev_req_verdict)
        rec_changed = bool(
            (not had_recommendations_before and state.recommendations is not None)
            or tariffs_changed
            or (new_router_warn != prev_router_warn)
            or (new_eq_ids != prev_eq_ids)
        )
        is_confirm_followup_qa = bool(
            ticket is None
            and not address_updated
            and not address_reset_this_turn
            and not asked_recorded_address
            and not ctx.declined_non_ready_check
            and state.coverage is not None
            and state.coverage.status == BuildingStatus.READY
            and state.conditions_confirmed
            and not provided_order_fields
            and (
                is_question
                or is_kb_or_tariff_q
                or bool(objection_topics)
                or extracted.has_own_router is not None
            )
        )
        is_consultative_branch = bool(
            is_confirm_followup_qa
            or (
                ticket is None
                and not address_updated
                and not address_reset_this_turn
                and not asked_recorded_address
                and not ctx.declined_non_ready_check
                and state.coverage is not None
                and state.coverage.status == BuildingStatus.READY
                and state.recommendations is not None
                and ctx.presented_tariffs
                and not state.conditions_confirmed
                and (
                    bool(objection_topics)
                    or user_asks_qa
                    or extracted.reject_offer
                    or extracted.asks_post_promo
                    or is_soft_decline
                    or (
                        state.node == DialogNode.REFINE_AND_OBJECTIONS
                        and state.post_promo_explained
                        and action_name != "present_tariff"
                        and not client_consents
                        and not explicit_tariff_pick
                    )
                )
            )
        )
        active_tid_now = state.order_fields.selected_tariff_id
        delivered_now = ctx.get_delivered_offer()
        switched_to_unpitched_tariff = bool(
            active_tid_now
            and (
                delivered_now is None
                or delivered_now.kind != "tariff"
                or (
                    active_tid_now != delivered_now.tariff_id
                    and active_tid_now not in delivered_now.offered_tariff_ids
                )
            )
        )
        require_post_promo = bool(
            ticket is None
            and state.coverage
            and state.coverage.status == BuildingStatus.READY
            and state.recommendations
            and state.recommendations.top_tariffs
            and (
                not state.post_promo_explained
                or not had_recommendations_before
                or switched_to_unpitched_tariff
                or extracted.asks_post_promo
                or extracted.budget_post_promo_max_rub is not None
                or (action_name == "present_tariff" and not is_consultative_branch)
            )
        )
        facts_changed_this_turn = bool(cov_checked_now or rec_changed or (ticket is not None))
        is_off_route_question = bool(
            is_question
            and not is_kb_or_tariff_q
            and not facts_changed_this_turn
            and not extracted.raw_address
            and not extracted.corpus_only
            and not extracted.asks_post_promo
            and not extracted.requested_tariff_id
            and extracted.budget_post_promo_max_rub is None
            and action_name not in ("present_tariff", "present_check_offer", "ask_contacts", "close")
        )
        is_side_turn = bool(
            address_reset_this_turn
            or asked_recorded_address
            or ctx.declined_non_ready_check
            or extracted.connection_check
            or is_off_route_question
        )
        safe_fast_path = bool(
            (not facts_changed_this_turn)
            and (ticket is None)
            and (not extracted.raw_address)
            and (not extracted.corpus_only)
            and (not extracted.confirm_order)
            and (not explicit_submit)
            and (not provided_order_fields)
            and (not extracted.reject_offer)
            and (not extracted.asks_post_promo)
            and (not extracted.requested_tariff_id)
            and (extracted.budget_post_promo_max_rub is None)
            and (not hesitating)
            and (not is_soft_decline)
            and (not is_kb_or_tariff_q)
            and (not is_confirm_followup_qa)
            and not any(t in CONSULTATIVE_TOPICS for t in objection_topics)
            and is_side_turn
        )
        changed_from_prev_address = bool(address_updated and had_prev_address)

        draft_reply, _ = self._build_current_step_reply(
            ctx,
            state,
            extracted,
            objection_topics,
            user_text=clean_text,
            address_updated=changed_from_prev_address,
            address_reset=address_reset_this_turn,
            asked_recorded_address=asked_recorded_address,
            ticket=ticket,
            prev_active_tid=prev_active_tid,
            is_soft_decline=is_soft_decline,
            switched_to_unpitched_tariff=switched_to_unpitched_tariff,
        )
        reply = await self._finalize_spoken_reply(
            ctx=ctx,
            state=state,
            user_text=clean_text,
            ext=extracted,
            draft_reply=draft_reply,
            objection_topics=objection_topics,
            address_updated=changed_from_prev_address,
            address_reset=address_reset_this_turn,
            asked_recorded_address=asked_recorded_address,
            allow_fast_path=safe_fast_path,
            require_post_promo=require_post_promo,
            ticket=ticket,
            required_action_name=action_name,
            is_side_turn=is_side_turn,
            is_consultative_branch=is_consultative_branch,
        )

        self._register_pending_offer(
            ctx,
            state,
            reply,
            action_name=action_name,
            ticket=ticket,
            address_reset=address_reset_this_turn,
            asked_recorded_address=asked_recorded_address,
            hesitating=hesitating,
        )

        ctx.add_assistant_turn(reply)
        if deliver_immediately:
            self.mark_reply_delivered(session_id, reply, 1.0)
        if should_end:
            audit = self.auditor.audit(ctx, self.catalog, ticket)
            self._mark_checkpoints_completed(ctx, state.session_id, state.caller_id)
        else:
            self.storage.save_session_checkpoint(state, completed=False)
        self._record_analytics(ctx, ticket=ticket, audit=audit)

        return DialogTurnResult(
            session_id=session_id,
            reply_text=reply,
            filler_category=filler_cat,
            state=state,
            ticket=ticket,
            audit=audit,
            should_end_call=should_end,
            resumed_from_checkpoint=resumed_now,
        )

    def _build_extractor_catalog_context(self, state: ConsultState) -> dict[str, Any]:
        ctx: dict[str, Any] = {
            "building_status": state.address.status.value if state.coverage else "UNCHECKED",
        }
        if state.recommendations and state.recommendations.top_tariffs:
            ctx["top_tariffs"] = [
                {
                    "tariff_id": t.tariff_id,
                    "name": t.name,
                    "speed_mbps": t.speed_mbps,
                    "promo_monthly_rub": t.price.promo_monthly_rub,
                    "post_promo_monthly_rub": t.price.post_promo_monthly_rub,
                    "post_promo_365d_monthly_rub": t.price.post_promo_365d_monthly_rub,
                }
                for t in state.recommendations.top_tariffs
            ]
        return ctx

    def _merge_needs_and_fields(
        self,
        ctx: DialogRuntimeContext,
        state: ConsultState,
        ext: ExtractedTurn,
        clean_text: str,
    ) -> None:
        low = clean_text.casefold().replace("ё", "е")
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
            ctx.explicit_tariff_choice_id = ext.requested_tariff_id
            accepting_alternative = bool(
                n.requested_tariff_id is not None
                and ext.requested_tariff_id != n.requested_tariff_id
                and ext.confirm_order
                and state.recommendations is not None
                and state.recommendations.requested_tariff_check is not None
                and not state.recommendations.requested_tariff_check.fits_tasks
            )
            if not accepting_alternative:
                n.requested_tariff_id = ext.requested_tariff_id
        elif (
            ext.budget_post_promo_max_rub is None
            and not re.search(r"\bдорого\w*\b", low)
            and _CHOOSE_CHEAPER_RE.search(low)
        ):
            target_cheaper_id = ctx.offered_cheaper_tariff_id
            if not target_cheaper_id and state.recommendations is not None:
                active_cur = self._active_tariff_for_state(state)
                cheaper_cand = find_cheaper_alternative(state.recommendations, active_cur)
                if cheaper_cand is not None:
                    target_cheaper_id = cheaper_cand.tariff_id
            if target_cheaper_id:
                ctx.explicit_tariff_choice_id = target_cheaper_id

        # Track explicit payment period & promo code (never treat "что такое абонемент?" as choosing 365d)
        is_abonement_def_q = bool(_ABONEMENT_DEF_Q_RE.search(low))
        if not is_abonement_def_q:
            if re.search(r"\b(?:годов\w*\s+абонемент\w*|на\s+год|365\s*дн|за\s+700\b|за\s+850\b|за\s+1000\b)\b", low) and "абонемент" in low:
                ctx.explicit_payment_period = "365d"
            elif re.search(r"\b(?:на\s+полгода|180\s*дн|полугодов\w*)\b", low) and "абонемент" in low:
                ctx.explicit_payment_period = "180d"
            elif re.search(r"\b(?:на\s+3\s+месяца|90\s*дн)\b", low) and "абонемент" in low:
                ctx.explicit_payment_period = "90d"
            elif "по абонементу" in low or ("абонемент" in low and "?" not in clean_text):
                if ctx.explicit_payment_period is None:
                    ctx.explicit_payment_period = "365d"
            elif re.search(r"\bпомесячн\w*|на\s+30\s*дн\w*\b", low):
                ctx.explicit_payment_period = "30d"

        if m := re.search(r"\bпромокод\s+([a-zA-Z0-9_-]{3,20})\b", clean_text, re.I):
            state.order_fields.promo_code = m.group(1).upper()

        # Apartment history, cable presence, and router label model (Записи 13 & 14)
        if "?" not in clean_text and re.search(
            r"\b(?:уже\s+был\s+(?:договор|скайн[еэ]т)|раньше\s+был\s+(?:договор|скайн[еэ]т)|"
            r"у\s+(?:прошлых|прежних)\s+жильцов\s+был\s+скайн[еэ]т|квартира\s+(?:уже\s+)?была\s+подключена)\b",
            low,
        ):
            ctx.flat_had_previous_contract = True
        if re.search(r"\b(?:кабель\s+(?:уже\s+)?(?:остался|есть|завед[её]н|торчит)|провод\s+остался)\b", low):
            ctx.cable_present = True
        elif re.search(r"\b(?:кабеля\s+нет|провода\s+нет|кабель\s+(?:сняли|убрали|обрезали))\b", low):
            ctx.cable_present = False
        if m := re.search(r"\bмодел[ьи](?:\s+роутера)?\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9\- ]{2,24})", clean_text, re.I):
            ctx.router_model_named = m.group(1).strip()

        # Track equipment declines
        if re.search(r"\b(?:роутер\s+не\s+нуж\w*|без\s+роутера|оставлю\s+свой\s+роутер)\b", low):
            ctx.declined_equipment.add("wifi")
            ctx.declined_equipment.add("wifi_large_flat")
        if re.search(r"\b(?:приставка\s+не\s+нуж\w*|без\s+приставки)\b", low):
            ctx.declined_equipment.add("tv")

        f = state.order_fields
        if ext.first_name:
            f.first_name = ext.first_name
        if ext.last_name:
            f.last_name = ext.last_name
        if ext.phone:
            f.phone = ext.phone
        if ext.floor is not None:
            f.floor = ext.floor
        if ext.flat:
            f.flat = ext.flat
        if ext.work_date:
            wdate = sanitize_work_date(ext.work_date)
            if wdate:
                f.work_date = wdate
        if ext.work_time:
            wtime = sanitize_work_time(ext.work_time)
            if wtime:
                f.work_time = wtime
        if ext.comment_for_installer:
            c_clean = " ".join(ext.comment_for_installer.split()).strip(" .;")
            is_boilerplate = bool(
                re.fullmatch(
                    r"(?:нужен\s+роутер|свой\s+роутер|нет\s+роутера|нету\s+роутера|роутер\s+от\s+скайн[еэ]т|"
                    r"без\s+роутера|хочу\s+скайн[еэ]т.*|тариф\s+.*|быстрый\s+интернет|работа\s+из\s+дома)",
                    c_clean,
                    re.I,
                )
            )
            if c_clean and not is_boilerplate:
                if f.comment_for_installer and c_clean not in f.comment_for_installer:
                    f.comment_for_installer = f"{f.comment_for_installer}; {c_clean}"
                else:
                    f.comment_for_installer = c_clean

    def _pick_active_tariff(
        self,
        ctx: DialogRuntimeContext,
        state: ConsultState,
        ext: ExtractedTurn,
        *,
        step_down_from_tid: str = "",
        is_soft_decline: bool = False,
    ) -> ScoredTariff | None:
        bundle = state.recommendations
        if bundle is None or not bundle.top_tariffs:
            return None

        # If caller switched to budget cap or rejected offer, clear prior explicit tariff unless set in this turn
        if ext.budget_post_promo_max_rub is not None and ext.requested_tariff_id is None:
            ctx.explicit_tariff_choice_id = None

        if step_down_from_tid and not is_soft_decline and ext.requested_tariff_id is None:
            anchor = next(
                (
                    t
                    for t in bundle.all_scored_tariffs
                    if t.tariff_id == step_down_from_tid and t.fit_verdict != FitVerdict.UNAVAILABLE
                ),
                None,
            ) or bundle.top_tariffs[0]
            step_down = find_cheaper_alternative(bundle, anchor)
            if step_down is not None:
                ctx.explicit_tariff_choice_id = step_down.tariff_id
                return step_down

        if ctx.explicit_tariff_choice_id:
            explicit = next(
                (
                    t
                    for t in bundle.all_scored_tariffs
                    if t.tariff_id == ctx.explicit_tariff_choice_id and t.fit_verdict != FitVerdict.UNAVAILABLE
                ),
                None,
            )
            if explicit is not None:
                # Only override top_tariffs[0] when caller explicitly picked a tariff with enough speed or explicitly insisted
                req_check = bundle.requested_tariff_check
                if (
                    req_check is None
                    or req_check.fits_tasks
                    or ext.requested_tariff_id == ctx.explicit_tariff_choice_id
                    or (ctx.offered_cheaper_tariff_id and ctx.explicit_tariff_choice_id == ctx.offered_cheaper_tariff_id)
                ):
                    return explicit

        if (
            ext.reject_offer
            and not is_soft_decline
            and len(bundle.top_tariffs) > 1
            and ext.budget_post_promo_max_rub is None
            and ctx.explicit_tariff_choice_id is None
        ):
            return min(
                bundle.top_tariffs,
                key=lambda t: t.price.post_promo_365d_monthly_rub or t.price.post_promo_monthly_rub,
            )

        return bundle.top_tariffs[0]

    def _sync_order_selection(
        self,
        ctx: DialogRuntimeContext,
        state: ConsultState,
        ext: ExtractedTurn,
        *,
        step_down_from_tid: str = "",
        is_soft_decline: bool = False,
    ) -> None:
        bundle = state.recommendations
        if bundle is None:
            return

        chosen = self._pick_active_tariff(
            ctx,
            state,
            ext,
            step_down_from_tid=step_down_from_tid,
            is_soft_decline=is_soft_decline,
        )
        if chosen is None:
            return

        f = state.order_fields
        f.selected_tariff_id = chosen.tariff_id

        # Payment period selection
        if chosen.is_promo:
            f.selected_payment_period = "promo"
            base_due = int(chosen.price.activation_deposit_rub or 0)
        else:
            period = ctx.explicit_payment_period or ("365d" if chosen.price.post_promo_365d_monthly_rub else "30d")
            if period not in ("30d", "90d", "180d", "365d"):
                period = "365d"
            f.selected_payment_period = period  # type: ignore[assignment]
            p = chosen.price
            if period == "365d" and p.post_promo_365d_monthly_rub:
                base_due = 12 * int(p.post_promo_365d_monthly_rub)
            elif period == "180d" and p.post_promo_180d_monthly_rub:
                base_due = 6 * int(p.post_promo_180d_monthly_rub)
            elif period == "90d" and p.post_promo_90d_monthly_rub:
                base_due = 3 * int(p.post_promo_90d_monthly_rub) + int(p.connection_fee_90d_plus_rub)
            else:
                f.selected_payment_period = "30d"
                base_due = int(p.post_promo_monthly_rub) + int(p.connection_fee_30d_rub)

        # Equipment selection (recommended devices across distinct categories, excluding declined)
        selected_devices: list[str] = []
        seen_cats: set[str] = set()
        eq_due = 0
        for dev in bundle.equipment:
            if dev.needed != "RECOMMENDED":
                continue
            if dev.category.value in ctx.declined_equipment or dev.category.value in seen_cats:
                continue
            seen_cats.add(dev.category.value)
            selected_devices.append(dev.device_id)
            eq_due += int(dev.price_rub)

        f.selected_device_ids = selected_devices
        f.total_due_on_connect_rub = base_due + eq_due
        abon_val = (
            chosen.price.post_promo_365d_monthly_rub
            or chosen.price.post_promo_180d_monthly_rub
            or chosen.price.post_promo_monthly_rub
        )
        f.post_promo_summary = (
            f"После акции ({chosen.post_promo_tariff_name}): "
            f"{chosen.price.post_promo_monthly_rub} ₽/мес или "
            f"от {abon_val} ₽/мес по абонементу"
        )

    def _create_ticket_for_state(
        self,
        state: ConsultState,
        *,
        ctx: DialogRuntimeContext | None = None,
    ) -> TicketRecord:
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

        citations: list[dict[str, str]] = []
        tariff_snap: dict[str, Any] = {}
        selected_tariff: ScoredTariff | None = None
        if state.recommendations:
            pool = state.recommendations.all_scored_tariffs or state.recommendations.top_tariffs
            if state.order_fields.selected_tariff_id:
                selected_tariff = next(
                    (t for t in pool if t.tariff_id == state.order_fields.selected_tariff_id),
                    None,
                )
            if selected_tariff is None and state.recommendations.top_tariffs:
                selected_tariff = state.recommendations.top_tariffs[0]

        if selected_tariff is not None:
            tariff_snap = {
                **selected_tariff.model_dump(include={"tariff_id", "name", "speed_mbps", "post_promo_tariff_name"}),
                "is_promo": selected_tariff.is_promo,
                "promo_monthly_rub": selected_tariff.price.promo_monthly_rub,
                "post_promo_monthly_rub": selected_tariff.price.post_promo_monthly_rub,
                "post_promo_365d_monthly_rub": selected_tariff.price.post_promo_365d_monthly_rub,
            }
            citations.append({"url": selected_tariff.source_url, "verified_at": selected_tariff.verified_at})

        equipment_snap: list[dict[str, Any]] = []
        for did in state.order_fields.selected_device_ids:
            dev = self.catalog.get_device(did)
            if dev is not None:
                equipment_snap.append({
                    "device_id": dev["device_id"],
                    "model_name": dev["model_name"],
                    "price_rub": int(dev["price_rub"]),
                    "installment_monthly_rub": dev.get("installment_monthly_rub"),
                })
                citations.append({"url": dev["source_url"], "verified_at": dev["verified_at"]})

        # Leave comment_for_installer strictly to explicit caller requests for the installer (no auto-generated notes).

        needs_parts: list[str] = []
        if state.needs.people_count:
            needs_parts.append(f"{state.needs.people_count} чел.")
        if state.needs.rooms_count:
            needs_parts.append(f"{state.needs.rooms_count} комн.")
        if state.needs.work_from_home:
            calls_note = f" ({state.needs.simultaneous_calls} одновр. созвона)" if state.needs.simultaneous_calls else ""
            needs_parts.append(f"работа из дома / созвоны{calls_note}")
        if state.needs.gaming_or_4k:
            needs_parts.append("4K / игры")
        if state.needs.needs_tv:
            needs_parts.append("ТВ" + (" (Smart TV)" if state.needs.tv_is_smart else " (нужна приставка)" if state.needs.tv_is_smart is False else ""))
        if state.needs.needs_external_ip:
            needs_parts.append("внешний IP")
        if state.needs.stay_months:
            needs_parts.append(f"срок ~{state.needs.stay_months} мес.")
        if state.needs.budget_post_promo_max_rub:
            needs_parts.append(f"бюджет после акции до {state.needs.budget_post_promo_max_rub} ₽")
        if state.needs.has_own_router is True:
            needs_parts.append("свой роутер" + (" (требует проверки на гигабит)" if state.needs.router_gigabit is False else ""))
        elif state.needs.has_own_router is False:
            needs_parts.append("нужен роутер от SkyNet")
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
            equipment_snapshot=equipment_snap,
            source_citations=citations,
        )

    def _handle_non_connection_branch(
        self,
        state: ConsultState,
        user_text: str,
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
        reply = f"Передала обращение {ticket.ticket_id} {dept}. Специалист скоро с вами свяжется."
        return ticket, reply

    async def _handle_post_ticket_followup(
        self,
        *,
        ctx: DialogRuntimeContext,
        state: ConsultState,
        session_id: str,
        clean_text: str,
        extracted: ExtractedTurn,
        objection_topics: list[str],
        deliver_immediately: bool,
    ) -> DialogTurnResult:
        """Handle post-ticket questions, slot updates, and B2B follow-ups without creating duplicate tickets."""
        low = clean_text.casefold().replace("ё", "е")
        existing_t = self.storage.get_ticket(state.ticket_id) if state.ticket_id else None

        # Non-connection follow-ups (B2B / TECH_SUPPORT / BILLING): never create a duplicate ticket
        if state.intent in (IntentType.B2B, IntentType.TECH_SUPPORT, IntentType.BILLING):
            switch_to_home = bool(
                re.search(
                    r"\b(?:домой|домашн\w*\s+интернет\w*|в\s+квартир\w*|на\s+дом|обычн\w*\s+интернет\w*)\b",
                    low,
                )
            )
            if switch_to_home:
                state.intent = IntentType.NEW_CONNECTION
                state.ticket_id = None
                state.conditions_confirmed = False
                ctx.declined_non_ready_check = False
                draft_home = "Хорошо, с радостью подберу интернет для дома. Назовите улицу и номер дома."
                reply = await self._finalize_spoken_reply(
                    ctx=ctx,
                    state=state,
                    user_text=clean_text,
                    ext=extracted,
                    draft_reply=draft_home,
                    objection_topics=[],
                    address_updated=False,
                    address_reset=True,
                    asked_recorded_address=False,
                    allow_fast_path=False,
                    require_post_promo=False,
                    ticket=None,
                    required_action_name="ask_address",
                    is_side_turn=False,
                    is_consultative_branch=True,
                )
                ctx.add_assistant_turn(reply)
                if deliver_immediately:
                    self.mark_reply_delivered(session_id, reply, 1.0)
                self.storage.save_session_checkpoint(state, completed=False)
                self._record_analytics(ctx)
                return DialogTurnResult(session_id=session_id, reply_text=reply, state=state)

            if state.intent == IntentType.B2B:
                draft_non_conn = (
                    f"По офисам и бизнес-тарифам консультирует отдельный менеджер, обращение {state.ticket_id} уже у него. "
                    "Если нужен домашний интернет в квартиру, могу подобрать сейчас."
                )
            elif state.intent == IntentType.BILLING:
                draft_non_conn = (
                    f"Обращение {state.ticket_id} уже в отделе расчётов, специалист скоро свяжется. "
                    "Если нужен домашний интернет на новый адрес, могу подобрать сейчас."
                )
            else:
                draft_non_conn = (
                    f"Обращение {state.ticket_id} уже в службе поддержки, специалист скоро свяжется. "
                    "Могу ещё чем-то помочь?"
                )
            reply = await self._finalize_spoken_reply(
                ctx=ctx,
                state=state,
                user_text=clean_text,
                ext=extracted,
                draft_reply=draft_non_conn,
                objection_topics=objection_topics,
                address_updated=False,
                address_reset=False,
                asked_recorded_address=False,
                allow_fast_path=False,
                require_post_promo=False,
                ticket=None,
                required_action_name="close",
                is_side_turn=False,
                is_consultative_branch=True,
                existing_ticket=existing_t,
            )
            ctx.add_assistant_turn(reply)
            if deliver_immediately:
                self.mark_reply_delivered(session_id, reply, 1.0)
            audit_nc = self.auditor.audit(ctx, self.catalog, existing_t)
            self._record_analytics(ctx, ticket=existing_t, audit=audit_nc)
            return DialogTurnResult(
                session_id=session_id,
                reply_text=reply,
                state=state,
                ticket=existing_t,
                audit=audit_nc,
                should_end_call=False,
            )

        # ORDER / ADDRESS_CHECK / PLANNED_LEAD post-ticket updates & follow-up questions
        f = state.order_fields
        prev_snapshot = (
            f.work_date,
            f.work_time,
            f.comment_for_installer,
            f.floor,
            f.flat,
            f.first_name,
            f.last_name,
            f.phone,
        )
        prev_time = f.work_time
        prev_date = f.work_date
        self._merge_needs_and_fields(ctx, state, extracted, clean_text)

        # If caller confirms a previously offered interval without repeating hours, adopt offered interval
        if (
            not f.work_time
            and "?" not in clean_text
            and re.search(r"\b(?:да|подойд[её]т|подходит|записыва\w*|давайте|хорошо|окей|ок)\b", low)
        ):
            last_ai = ctx.last_completed_assistant_text().casefold().replace("ё", "е")
            if "с 10 до 13" in last_ai or "с 11" in last_ai or "с одиннадцат" in last_ai:
                f.work_time = "10:00–13:00"
            elif "с 13 до 17" in last_ai:
                f.work_time = "13:00–17:00"
            elif "с 17 до 21" in last_ai:
                f.work_time = "17:00–21:00"

        after_snapshot = (
            f.work_date,
            f.work_time,
            f.comment_for_installer,
            f.floor,
            f.flat,
            f.first_name,
            f.last_name,
            f.phone,
        )
        fields_updated = after_snapshot != prev_snapshot

        if fields_updated:
            updated_t = (
                self.storage.update_ticket(
                    state.ticket_id,
                    order_fields=state.order_fields,
                    address=state.address,
                )
                or existing_t
            )
            if updated_t is not None and updated_t.ticket_type == TicketType.ORDER:
                day_str = (
                    f.work_date.lower()
                    if f.work_date in ("Сегодня", "Завтра", "Послезавтра", "Выходные", "Будни", "Понедельник", "Вторник", "Среда", "Четверг", "Пятница")
                    else f.work_date
                )
                pass_ticket: TicketRecord | None = updated_t
                consult_upd = False
                if f.work_date and f.work_time:
                    draft_upd = format_order_closing_reply(state, updated_t, self.catalog)
                elif f.work_time and not f.work_date:
                    note_part = " с пометкой прийти с 11 часов" if "прийти с 11" in f.comment_for_installer else ""
                    if prev_time != f.work_time and "?" in clean_text:
                        pass_ticket = None
                        consult_upd = True
                        draft_upd = (
                            f"По заявке {state.ticket_id} подойдёт интервал с 10 до 13{note_part}. "
                            "На какой день оформить?"
                        )
                    else:
                        draft_upd = (
                            f"Записала в заявку {state.ticket_id} интервал {f.work_time}{note_part}. "
                            "Нужен паспорт, наличные не нужны. На какой день оформить?"
                        )
                elif f.work_date and not f.work_time:
                    draft_upd = (
                        f"Записала заявку {state.ticket_id} на {day_str}. "
                        "Какой интервал удобнее: с 10 до 13, с 13 до 17 или с 17 до 21? Нужен паспорт, наличные не нужны."
                    )
                else:
                    draft_upd = format_order_closing_reply(state, updated_t, self.catalog)

                reply = await self._finalize_spoken_reply(
                    ctx=ctx,
                    state=state,
                    user_text=clean_text,
                    ext=extracted,
                    draft_reply=draft_upd,
                    objection_topics=objection_topics,
                    address_updated=False,
                    address_reset=False,
                    asked_recorded_address=False,
                    allow_fast_path=False,
                    require_post_promo=False,
                    ticket=pass_ticket,
                    required_action_name="close",
                    is_side_turn=False,
                    is_consultative_branch=consult_upd,
                    existing_ticket=updated_t,
                )
            else:
                draft_upd = (
                    format_order_closing_reply(state, updated_t, self.catalog)
                    if updated_t is not None
                    else f"Обновила данные по обращению {state.ticket_id}."
                )
                reply = await self._finalize_spoken_reply(
                    ctx=ctx,
                    state=state,
                    user_text=clean_text,
                    ext=extracted,
                    draft_reply=draft_upd,
                    objection_topics=objection_topics,
                    address_updated=False,
                    address_reset=False,
                    asked_recorded_address=False,
                    allow_fast_path=False,
                    require_post_promo=False,
                    ticket=updated_t,
                    required_action_name="close",
                    is_side_turn=False,
                    is_consultative_branch=False,
                    existing_ticket=updated_t,
                )
            ctx.add_assistant_turn(reply)
            if deliver_immediately:
                self.mark_reply_delivered(session_id, reply, 1.0)
            audit_upd = self.auditor.audit(ctx, self.catalog, updated_t)
            self._mark_checkpoints_completed(ctx, state.session_id, state.caller_id)
            self._record_analytics(ctx, ticket=updated_t, audit=audit_upd)
            return DialogTurnResult(
                session_id=session_id,
                reply_text=reply,
                state=state,
                ticket=updated_t,
                audit=audit_upd,
                should_end_call=False,
            )

        # Pure post-ticket question (schedule, payment total, equipment, exact confirmation)
        is_schedule_q = bool(
            re.search(
                r"\b(?:мастер\w*|монтажник\w*|когда|время|во\s+сколько|пораньше|попозже|подъед\w*|приед\w*|"
                r"работа\w*|график\w*|слот\w*|интервал\w*|попробу\w*|точно\s+получит\w*|получит\w*)\b",
                low,
            )
        )
        is_payment_q = bool(
            re.search(
                r"\b(?:скольк\w*|цен\w*|стоим\w*|итог\w*|плат\w*|оплат\w*|рубл\w*|тариф|роутер|модул\w*)\b",
                low,
            )
        )
        day_str = (
            f.work_date.lower()
            if f.work_date in ("Сегодня", "Завтра", "Послезавтра", "Выходные", "Будни", "Понедельник", "Вторник", "Среда", "Четверг", "Пятница")
            else f.work_date
        )
        if existing_t is not None and existing_t.ticket_type == TicketType.ORDER and is_schedule_q:
            if f.work_date and f.work_time:
                draft_q = f"По заявке {state.ticket_id} мастер записан {day_str} на интервал {f.work_time}."
            elif f.work_time:
                draft_q = (
                    f"В заявке {state.ticket_id} уже записан интервал {f.work_time}. "
                    "Мастера работают с 10 до 21 часа. На какой день оформить?"
                )
            elif f.work_date:
                draft_q = (
                    f"Заявка {state.ticket_id} оформлена на {day_str}. "
                    "Доступны интервалы с 10 до 13, с 13 до 17 или с 17 до 21. Какой удобнее?"
                )
            else:
                draft_q = (
                    "Монтажники работают с 10 до 21 часа: интервалы с 10 до 13, "
                    "с 13 до 17 или с 17 до 21. Какой день и интервал записать?"
                )
        elif is_payment_q:
            payment = build_payment_summary(state, self.catalog)
            if payment is not None:
                draft_q = f"{payment['spoken_total_summary']} Оплата через личный кабинет, наличные не нужны."
            else:
                draft_q = "Оплата проходит через личный кабинет, наличные мастер не берёт."
        else:
            draft_q = f"Заявка {state.ticket_id} зафиксирована. Подсказать по времени визита мастера или сумме подключения?"

        reply = await self._finalize_spoken_reply(
            ctx=ctx,
            state=state,
            user_text=clean_text,
            ext=extracted,
            draft_reply=draft_q,
            objection_topics=objection_topics,
            address_updated=False,
            address_reset=False,
            asked_recorded_address=False,
            allow_fast_path=False,
            require_post_promo=False,
            ticket=None,
            required_action_name="close",
            is_side_turn=False,
            is_consultative_branch=True,
            existing_ticket=existing_t,
        )
        ctx.add_assistant_turn(reply)
        if deliver_immediately:
            self.mark_reply_delivered(session_id, reply, 1.0)
        audit_q = self.auditor.audit(ctx, self.catalog, existing_t)
        self._record_analytics(ctx, ticket=existing_t, audit=audit_q)
        return DialogTurnResult(
            session_id=session_id,
            reply_text=reply,
            state=state,
            ticket=existing_t,
            audit=audit_q,
            should_end_call=False,
        )

    def _build_current_step_reply(
        self,
        ctx: DialogRuntimeContext,
        state: ConsultState,
        ext: ExtractedTurn,
        objection_topics: list[str],
        *,
        user_text: str = "",
        address_updated: bool = False,
        address_reset: bool = False,
        asked_recorded_address: bool = False,
        ticket: TicketRecord | None = None,
        prev_active_tid: str = "",
        is_soft_decline: bool = False,
        switched_to_unpitched_tariff: bool = False,
    ) -> tuple[str, bool]:
        """Build concise offline deterministic draft reply (1 step per turn) without mutating delivery flags."""
        if ticket is not None:
            return format_order_closing_reply(state, ticket, self.catalog), True

        if asked_recorded_address:
            if state.address.normalized_label:
                return f"Записан адрес {state.address.normalized_label}. Всё верно?", True
            return "Адрес ещё не записала. Назовите улицу и дом.", True

        if address_reset:
            return "Хорошо, какой адрес проверим?", True

        if ctx.declined_non_ready_check:
            return "Хорошо, оформлять не буду. Проверим другой адрес?", True

        if "hesitation_defer" in objection_topics and not is_explicit_submit(ext.reply or "") and not state.conditions_confirmed:
            return STATIC_QUESTIONS["cancel_tentative_booking"], True

        if state.address.street and not state.address.house:
            return f"Записала {state.address.street}. {STATIC_QUESTIONS['ask_house_only']}", True

        if not state.address.street or not state.address.house:
            return STATIC_QUESTIONS["ask_address"], True

        if state.node == DialogNode.CONFIRM_AND_SLOT and state.conditions_confirmed:
            has_order_fields_in_turn = any([
                bool(ext.first_name),
                bool(ext.last_name),
                bool(ext.phone),
                ext.floor is not None,
                bool(ext.flat),
                bool(ext.work_date),
                bool(ext.work_time),
            ])
            missing = missing_order_fields_ru(state)
            fields_str = (
                missing[0]
                if len(missing) == 1
                else ", ".join(missing[:-1]) + " и " + missing[-1]
            ) if missing else ""
            ask_tail = f"Назовите {fields_str}." if fields_str else "Подтвердите оформление заявки."
            if state.address.status == BuildingStatus.READY and not has_order_fields_in_turn:
                if ext.has_own_router is False:
                    pay = build_payment_summary(state, self.catalog)
                    pay_line = f"{pay['spoken_total_summary']} " if pay else ""
                    if "?" in user_text or "router_rent_or_buy" in objection_topics:
                        return (
                            f"Роутер в цену тарифа не входит, наш гигабитный стоит 3500 рублей с бесплатной настройкой, добавила к заявке. "
                            f"{pay_line}{ask_tail}"
                        ).strip(), True
                    return (
                        f"Хорошо, добавила наш гигабитный роутер за 3500 рублей, мастер привезёт и настроит бесплатно. "
                        f"{pay_line}{ask_tail}"
                    ).strip(), True
                if ext.has_own_router is True:
                    warn = (
                        "Для высокой скорости нужен гигабитный роутер, старый урежет до ста мегабит. "
                        if (state.recommendations and state.recommendations.router_warning)
                        else ""
                    )
                    return (
                        f"Хорошо, записала свой роутер, мастер настроит его бесплатно. {warn}{ask_tail}"
                    ).strip(), True
                if ("?" in user_text or objection_topics) and ctx.asked_order_fields:
                    ans = build_objection_reply(objection_topics, state, self.catalog) if objection_topics else ""
                    if not ans:
                        kb = retrieve_skynet_kb_facts(user_text, objection_topics, state, limit=1)
                        ans = kb[0] if kb else ""
                    if ans:
                        return f"{ans} {ask_tail}".strip(), True
            need_router_clarify = bool(
                not ctx.asked_order_fields
                and state.needs.has_own_router is None
                and not state.order_fields.selected_device_ids
            )
            return format_missing_order_prompt(
                state,
                self.catalog,
                include_payment_summary=(not ctx.asked_order_fields),
                ask_router=need_router_clarify,
            ), True

        cov = state.coverage
        if cov and cov.status == BuildingStatus.UNKNOWN:
            prefix = "Адрес обновила. " if address_updated else ""
            return f"{prefix}{STATIC_QUESTIONS['status_unknown']}", True
        if cov and cov.status == BuildingStatus.B2B_ONLY:
            return STATIC_QUESTIONS["status_b2b_only"], True
        if cov and cov.status == BuildingStatus.PLANNED:
            return STATIC_QUESTIONS["status_planned"], True

        if state.node == DialogNode.NEEDS_DISCOVERY or state.recommendations is None:
            return f"Дом {state.address.normalized_label} подключён. {STATIC_QUESTIONS['ask_needs']}", True

        bundle = state.recommendations
        active_tariff = self._active_tariff_for_state(state)
        cheaper = find_cheaper_alternative(bundle, active_tariff)
        faster = find_faster_alternative(bundle, active_tariff)
        non_post_topics = [t for t in objection_topics if t != "post_promo"]

        def _short_tail(
            top_tariff: ScoredTariff | None,
            *,
            compact: bool = False,
            multi_option: bool = False,
        ) -> str:
            if (
                bundle.router_warning
                and "old_router" not in ctx.handled_objections
                and (top_tariff is None or top_tariff.speed_mbps >= 400)
            ):
                return "Старый роутер урежет скорость до сотни, нужен гигабитный. Подойдёт?"
            rec_wifi_large = next(
                (
                    eq
                    for eq in bundle.equipment
                    if eq.needed == "RECOMMENDED"
                    and eq.category.value == "wifi_large_flat"
                    and eq.category.value not in ctx.declined_equipment
                ),
                None,
            )
            rec_wifi = next(
                (
                    eq
                    for eq in bundle.equipment
                    if eq.needed == "RECOMMENDED"
                    and eq.category.value == "wifi"
                    and eq.category.value not in ctx.declined_equipment
                ),
                None,
            )
            if not compact and state.needs.has_own_router is False and rec_wifi_large is not None:
                meta = equipment_spoken_meta(rec_wifi_large.device_id, rec_wifi_large.model_name, rec_wifi_large.price_rub)
                return f"Добавить комплект из {meta['modules_count']} модулей за {rec_wifi_large.price_rub} рублей?"
            if not compact and state.needs.has_own_router is False and rec_wifi is not None:
                return f"Добавить наш гигабитный роутер за {rec_wifi.price_rub} рублей?"
            if (
                top_tariff is not None
                and top_tariff.speed_mbps >= 400
                and state.needs.has_own_router is None
                and not ctx.asked_router_question
            ):
                if not compact and rec_wifi_large is not None:
                    meta = equipment_spoken_meta(rec_wifi_large.device_id, rec_wifi_large.model_name, rec_wifi_large.price_rub)
                    return f"Роутер свой или добавить комплект из {meta['modules_count']} модулей за {rec_wifi_large.price_rub} рублей?"
                return STATIC_QUESTIONS["ask_router_high_speed"]
            if ctx.flat_had_previous_contract and ctx.cable_present is None and not ctx.asked_cable_question:
                return STATIC_QUESTIONS["ask_cable_left"]
            return "Какой вариант подойдёт?" if multi_option else "Подойдёт такой вариант?"

        def _followup_tail() -> str:
            if required_action(state, ctx) == "ask_router":
                return STATIC_QUESTIONS["ask_router_high_speed"]
            if ctx.flat_had_previous_contract and ctx.cable_present is None and not ctx.asked_cable_question:
                return STATIC_QUESTIONS["ask_cable_left"]
            return "Оформляем заявку?"

        # Consultative branches after initial tariff pitch (abonement explain, payment explain, price objection, why-fit, speed switch, Wi-Fi modules)
        accepted_offered_cheaper = bool(
            ctx.offered_cheaper_tariff_id
            and active_tariff is not None
            and active_tariff.tariff_id == ctx.offered_cheaper_tariff_id
            and ctx.explicit_tariff_choice_id == ctx.offered_cheaper_tariff_id
        )
        if accepted_offered_cheaper and active_tariff is not None and not is_soft_decline and not ext.asks_post_promo:
            pitch = format_spoken_tariff_summary(
                active_tariff,
                include_post_promo=True,
                stay_months=state.needs.stay_months,
                needs=state.needs,
            )
            return f"Хорошо, переключаю на {pitch} {_short_tail(active_tariff)}".strip(), True

        if ctx.presented_tariffs and bundle.top_tariffs:
            if is_soft_decline:
                if cheaper is not None and active_tariff is not None and cheaper.tariff_id != active_tariff.tariff_id:
                    return (
                        f"Хорошо, не тороплю. Можем посмотреть {cheaper.name} "
                        "или просто оставить расчёт на полчаса. Как удобнее?",
                        True,
                    )
                return "Хорошо, не тороплю. Смущает цена, скорость или просто нужно время подумать?", True

            if "large_flat_mesh" in objection_topics:
                followup_mesh = "large_flat_mesh" in ctx.handled_objections
                ctx.handled_objections.add("large_flat_mesh")
                if followup_mesh:
                    pay = build_payment_summary(state, self.catalog)
                    if pay and pay.get("equipment_items"):
                        it = pay["equipment_items"][0]
                        return (
                            f"Да, это {it['modules_count']} связанных Wi-Fi модуля за {it['price_rub']} рублей "
                            f"для стабильного сигнала во всех комнатах, итого {pay['total_due_on_connect_rub']} рублей. Добавить?"
                        ), True
                asked_mesh = bool(re.search(r"\b(?:mesh|м[еэ]ш\w*)\b", ext.reply or "", re.I) or "mesh" in ctx.all_objections_seen or "large_flat_mesh" in objection_topics)
                draft = build_equipment_explanation(state, self.catalog, user_asked_mesh=asked_mesh)
                return (draft if "?" in draft else f"{draft} Добавить к заявке?"), True
            if "abonement_explain" in objection_topics and "price_too_high" in objection_topics:
                draft = build_price_objection_reply(
                    state, active_tariff, cheaper, include_abonement_explain=True
                )
                ctx.handled_objections.update({"abonement_explain", "price_too_high"})
                return f"{draft} Какой вариант ближе?".strip(), True

            if "tariff_why_fit" in objection_topics and "price_too_high" in objection_topics:
                draft = build_tariff_fit_reply(
                    state, active_tariff, cheaper, faster, include_price_comparison=True
                )
                ctx.handled_objections.update({"tariff_why_fit", "price_too_high"})
                return (draft if "?" in draft else f"{draft} Какой вариант ближе?"), True

            if "payment_explain" in objection_topics:
                draft = build_payment_explanation(state, active_tariff)
                ctx.handled_objections.add("payment_explain")
                return f"{draft} Понятно объяснила?".strip(), True

            if "tariff_details" in objection_topics:
                draft = build_tariff_details_reply(state, active_tariff)
                ctx.handled_objections.add("tariff_details")
                tail = "Что-то ещё подсказать или проверим роутер?" if required_action(state, ctx) == "ask_router" else "Что-то ещё рассказать или переходим к оформлению?"
                return f"{draft} {tail}".strip(), True

            if "abonement_explain" in objection_topics:
                followup = "abonement_explain" in ctx.handled_objections
                draft = build_abonement_explanation(active_tariff, followup=followup)
                ctx.handled_objections.add("abonement_explain")
                if followup:
                    tail = "Понятно объяснила?"
                elif cheaper is not None:
                    tail = "Рассказать про вариант подешевле или оформим этот?"
                else:
                    tail = "Какой вариант подойдёт?"
                return f"{draft} {tail}".strip(), True

            if "tariff_why_fit" in objection_topics:
                draft = build_tariff_fit_reply(state, active_tariff, cheaper, faster)
                ctx.handled_objections.add("tariff_why_fit")
                if "old_router" in objection_topics and "old_router" not in ctx.handled_objections:
                    ctx.handled_objections.add("old_router")
                    draft = f"{draft} Старый роутер урежет скорость до сотни, наш гигабитный стоит 3500 рублей, а ваш мастер настроит бесплатно."
                tail_fit = "Какой вариант подойдёт?" if (cheaper is not None or faster is not None) else "Подойдёт такой вариант?"
                return (draft if "?" in draft else f"{draft} {tail_fit}"), True

            if "can_switch_tariff" in objection_topics:
                ctx.handled_objections.add("can_switch_tariff")
                return (
                    "Скорость и срок оплаты всегда можно поменять в личном кабинете, "
                    "например начать со ста мегабит и потом поднять до четырёхсот. Какой вариант выберем?",
                    True,
                )

            if "price_too_high" in objection_topics and ext.budget_post_promo_max_rub is None:
                draft = build_price_objection_reply(
                    state, active_tariff, cheaper, include_abonement_explain=False
                )
                ctx.handled_objections.add("price_too_high")
                tail = "Какой вариант ближе?" if cheaper is not None else _followup_tail()
                return f"{draft} {tail}".strip(), True

        # Pure static policy turn when tariffs were already presented
        if (
            non_post_topics
            and ctx.presented_tariffs
            and (not ext.asks_post_promo or "autoprolongation" in non_post_topics)
            and ext.budget_post_promo_max_rub is None
            and ext.requested_tariff_id is None
            and not ext.reject_offer
            and all(t in STATIC_POLICY_TOPICS for t in non_post_topics)
        ):
            obj_text = build_objection_reply(non_post_topics, state, self.catalog)
            ctx.handled_objections.update(non_post_topics)
            return f"{obj_text} {_followup_tail()}".strip(), True

        # Post-promo detailed comparison (1 tariff, abonements on request)
        if ext.asks_post_promo and bundle.top_tariffs:
            target = active_tariff or bundle.top_tariffs[0]
            pitch = format_spoken_tariff_summary(
                target,
                include_post_promo=True,
                detailed_abonements=True,
                stay_months=state.needs.stay_months,
                needs=state.needs,
            )
            return f"{pitch} {_short_tail(target, multi_option=True)}".strip(), True

        # Rejection / budget shift without explicit post-promo question
        if ext.reject_offer and bundle.top_tariffs and "price_too_high" not in non_post_topics:
            cur_id = prev_active_tid or (active_tariff.tariff_id if active_tariff else "")
            alt = (
                cheaper
                if (cheaper is not None and cheaper.tariff_id != cur_id)
                else next(
                    (
                        t
                        for t in (bundle.all_scored_tariffs or bundle.top_tariffs)
                        if t.fit_verdict != FitVerdict.UNAVAILABLE and t.tariff_id != cur_id
                    ),
                    None,
                )
            )
            if alt is not None and alt.tariff_id != cur_id:
                pitch = format_spoken_tariff_summary(
                    alt,
                    include_post_promo=True,
                    detailed_abonements=False,
                    needs=state.needs,
                )
                return f"Есть вариант проще: {pitch} {_short_tail(alt)}".strip(), True
            draft = build_price_objection_reply(state, active_tariff, None, include_abonement_explain=False)
            return f"{draft} {_followup_tail()}".strip(), True

        # Requested tariff check + concise 1-tariff recommendation
        if bundle.requested_tariff_check is not None and not accepted_offered_cheaper and (
            ext.requested_tariff_id or not ctx.presented_tariffs
        ):
            chk = bundle.requested_tariff_check
            if chk.verdict_code == "FITS_WITH_HEADROOM":
                target = active_tariff or (bundle.top_tariffs[0] if bundle.top_tariffs else None)
                if target is not None:
                    pitch = format_spoken_tariff_summary(
                        target,
                        include_post_promo=True,
                        stay_months=state.needs.stay_months,
                        needs=state.needs,
                    )
                    return f"С запасом подойдёт {pitch} {_short_tail(target)}".strip(), True
                return f"{chk.requested_tariff_name} подойдёт с запасом. {_short_tail(target)}".strip(), True
            if chk.verdict_code == "UNAVAILABLE_AT_ADDRESS":
                verdict_line = f"{chk.requested_tariff_name} по адресу недоступен."
            elif chk.verdict_code == "UNDERPOWERED":
                verdict_line = f"{chk.requested_tariff_name} для таких задач слабоват."
            elif chk.verdict_code == "TIGHT_FIT":
                verdict_line = f"{chk.requested_tariff_name} после акции выйдет дороже бюджета."
            else:
                verdict_line = f"{chk.requested_tariff_name} подойдёт с запасом."
            target = chk.better_alternative or active_tariff or (bundle.top_tariffs[0] if bundle.top_tariffs else None)
            parts = [verdict_line]
            if target is not None:
                parts.append(
                    format_spoken_tariff_summary(
                        target,
                        include_post_promo=True,
                        stay_months=state.needs.stay_months,
                        needs=state.needs,
                    )
                )
            parts.append(_short_tail(target, compact=True))
            return " ".join(parts).strip(), True

        # Main recommendation presentation (1 tariff per turn)
        if (
            not ctx.presented_tariffs
            or ext.budget_post_promo_max_rub is not None
            or accepted_offered_cheaper
            or not non_post_topics
        ) and bundle.top_tariffs:
            top = active_tariff or bundle.top_tariffs[0]
            if (
                ctx.presented_tariffs
                and state.post_promo_explained
                and not switched_to_unpitched_tariff
                and ext.budget_post_promo_max_rub is None
                and not accepted_offered_cheaper
                and not non_post_topics
                and not ext.asks_post_promo
                and not ext.reject_offer
            ):
                if user_text and "?" in user_text:
                    kb_ans = retrieve_skynet_kb_facts(user_text, objection_topics, state, limit=1)
                    if kb_ans:
                        return f"{kb_ans[0]} {_followup_tail()}".strip(), True
                if state.needs.has_own_router is True:
                    if bundle.router_warning and top.speed_mbps >= 400 and "old_router" not in ctx.handled_objections:
                        return (
                            "Свой роутер мастер настроит бесплатно, но для высокой скорости понадобится гигабитный, "
                            "старый урежет до ста мегабит. Оформляем заявку?",
                            True,
                        )
                    return f"Свой роутер мастер настроит бесплатно. Переходим к оформлению {top.name}?", True
                if state.needs.has_own_router is False:
                    return f"Добавлю наш гигабитный роутер за 3500 рублей к {top.name}. Оформляем заявку?", True
                return f"Для этих задач оптимально остаётся {top.name}. {_short_tail(top)}".strip(), True
            pitch = format_spoken_tariff_summary(
                top,
                include_post_promo=True,
                stay_months=state.needs.stay_months,
                needs=state.needs,
            )
            return f"Подойдёт {pitch} {_short_tail(top)}".strip(), True

        # Non-static objection after tariffs were already presented (1 topic per turn)
        if non_post_topics:
            obj_text = build_objection_reply(non_post_topics, state, self.catalog)
            if obj_text:
                ctx.handled_objections.update(non_post_topics)
                return f"{obj_text} {_followup_tail()}".strip(), True

        return ("Роутер свой или нужен наш?" if required_action(state, ctx) == "ask_router" else "Если всё подходит, оформляем заявку?"), True

    def _build_reply_grounded_context(
        self,
        state: ConsultState,
        *,
        ctx: DialogRuntimeContext | None = None,
        user_text: str = "",
        ticket: TicketRecord | None,
        objection_topics: list[str],
        address_updated: bool,
        address_reset: bool = False,
        asked_recorded_address: bool = False,
        required_action_name: str | None = None,
        is_consultative_branch: bool = False,
        existing_ticket: TicketRecord | None = None,
    ) -> dict[str, Any]:
        action_val = required_action_name or required_action(state, ctx)
        need_router_on_contacts = bool(
            action_val == "ask_contacts"
            and state.address.status == BuildingStatus.READY
            and state.needs.has_own_router is None
            and not state.order_fields.selected_device_ids
            and not (ctx and ctx.asked_order_fields)
        )
        res: dict[str, Any] = {
            "required_action": action_val,
            "response_mode": "consultative_qa" if is_consultative_branch else "step_flow",
            "address_label": state.address.normalized_label,
            "building_status": state.address.status.value,
            "address_updated": address_updated,
            "address_reset": address_reset,
            "asked_recorded_address": asked_recorded_address,
            "declined_non_ready_check": bool(ctx.declined_non_ready_check) if ctx else False,
            "objection_topics": objection_topics,
            "conditions_confirmed": state.conditions_confirmed,
            "post_promo_already_explained": state.post_promo_explained,
            "router_already_asked": False if need_router_on_contacts else bool((ctx.asked_router_question if ctx else False) or state.needs.has_own_router is not None),
            "already_explained_topics": sorted(ctx.handled_objections) if ctx else [],
            "is_consultative_branch": is_consultative_branch,
            "recent_assistant_replies": (
                [e.text for e in ctx.transcript if e.role == "assistant" and not e.interrupted and e.text][-3:]
                if ctx
                else []
            ),
            "missing_order_fields": (
                missing_order_fields_ru(state)
                if (state.conditions_confirmed or action_val == "ask_contacts")
                else []
            ),
            "needs": state.needs.model_dump(exclude_none=True),
            "order_fields_filled": state.order_fields.model_dump(exclude_none=True),
        }
        if need_router_on_contacts:
            res["ask_router_before_contacts"] = True
        if state.address.status != BuildingStatus.READY and state.coverage is not None and ticket is None:
            if state.conditions_confirmed:
                res["node_hint_override"] = (
                    f"Статус дома {state.address.status.value}: подключение НЕ подтверждено! "
                    "Клиент согласился на запрос проверки/уведомления. Спроси ТОЛЬКО недостающие контакты (имя и телефон) — "
                    "НИКОГДА не спрашивай этаж, квартиру или время визита мастера."
                )
            else:
                res["node_hint_override"] = (
                    f"Статус дома {state.address.status.value}: подключение НЕ подтверждено, поэтому о визите мастера речи нет! "
                    "Не спрашивай этаж, квартиру, имя или время мастера — предложи оформить запрос на проверку адреса или проверить другой адрес."
                )
        if state.recommendations:
            active_tariff = self._active_tariff_for_state(state)
            cheaper = find_cheaper_alternative(state.recommendations, active_tariff)
            faster = find_faster_alternative(state.recommendations, active_tariff)
            if active_tariff is not None:
                res["selected_tariff_name"] = active_tariff.name
                res["selected_tariff_dossier"] = {
                    "name": active_tariff.name,
                    "speed_mbps": active_tariff.speed_mbps,
                    "devices_capacity": tariff_device_capacity(active_tariff.speed_mbps),
                    "plain_guide": tariff_plain_guide(active_tariff.tariff_id, active_tariff.speed_mbps),
                    "promo_monthly_rub": active_tariff.price.promo_monthly_rub,
                    "promo_days": active_tariff.price.promo_days,
                    "activation_deposit_rub": active_tariff.price.activation_deposit_rub,
                    "post_promo_tariff_name": active_tariff.post_promo_tariff_name,
                    "post_promo_monthly_rub": active_tariff.price.post_promo_monthly_rub,
                    "post_promo_90d_monthly_rub": active_tariff.price.post_promo_90d_monthly_rub,
                    "post_promo_180d_monthly_rub": active_tariff.price.post_promo_180d_monthly_rub,
                    "post_promo_365d_monthly_rub": active_tariff.price.post_promo_365d_monthly_rub,
                    "includes_external_ip": active_tariff.includes_external_ip,
                    "included_extras": list(active_tariff.included_extras),
                    "restrictions": list(active_tariff.restrictions[:3]),
                }
            res["top_tariffs"] = [
                {
                    "name": t.name,
                    "speed_mbps": t.speed_mbps,
                    "promo_monthly_rub": t.price.promo_monthly_rub,
                    "promo_days": t.price.promo_days,
                    "activation_deposit_rub": t.price.activation_deposit_rub,
                    "post_promo_monthly_rub": t.price.post_promo_monthly_rub,
                    "post_promo_90d_monthly_rub": t.price.post_promo_90d_monthly_rub,
                    "post_promo_180d_monthly_rub": t.price.post_promo_180d_monthly_rub,
                    "post_promo_365d_monthly_rub": t.price.post_promo_365d_monthly_rub,
                    "annual_savings_with_abonement_rub": t.price.annual_savings_with_abonement_rub,
                    "post_promo_tariff_name": t.post_promo_tariff_name,
                    "human_speed_explainer": t.human_speed_explainer,
                    "human_reasons": t.human_reasons[:2],
                }
                for t in state.recommendations.top_tariffs[:2]
            ]
            if cheaper is not None:
                res["cheaper_alternative"] = {
                    "name": cheaper.name,
                    "speed_mbps": cheaper.speed_mbps,
                    "promo_monthly_rub": cheaper.price.promo_monthly_rub,
                    "promo_days": cheaper.price.promo_days,
                    "post_promo_monthly_rub": cheaper.price.post_promo_monthly_rub,
                    "post_promo_365d_monthly_rub": cheaper.price.post_promo_365d_monthly_rub,
                    "human_speed_explainer": cheaper.human_speed_explainer,
                }
            if faster is not None:
                res["faster_alternative"] = {
                    "name": faster.name,
                    "speed_mbps": faster.speed_mbps,
                    "promo_monthly_rub": faster.price.promo_monthly_rub,
                    "promo_days": faster.price.promo_days,
                    "post_promo_monthly_rub": faster.price.post_promo_monthly_rub,
                    "post_promo_365d_monthly_rub": faster.price.post_promo_365d_monthly_rub,
                    "human_speed_explainer": faster.human_speed_explainer,
                }
            res["abonement_guide"] = ABONEMENT_GUIDE_RU
            res["speed_guide"] = SPEED_GUIDE_RU
            promo_pref = state.coverage.promo_eligible if state.coverage else True
            avail_summary: list[dict[str, Any]] = []
            for t in sorted(
                [x for x in (state.recommendations.all_scored_tariffs or state.recommendations.top_tariffs) if x.fit_verdict != FitVerdict.UNAVAILABLE],
                key=lambda x: (0 if x.is_promo == promo_pref else 1, x.speed_mbps, 1 if x.includes_external_ip else 0),
            ):
                if any(ex["speed_mbps"] == t.speed_mbps and ex["includes_external_ip"] == t.includes_external_ip for ex in avail_summary):
                    continue
                avail_summary.append({
                    "name": t.name,
                    "speed_mbps": t.speed_mbps,
                    "devices_capacity": tariff_device_capacity(t.speed_mbps),
                    "promo_monthly_rub": t.price.promo_monthly_rub,
                    "promo_days": t.price.promo_days,
                    "activation_deposit_rub": t.price.activation_deposit_rub,
                    "post_promo_monthly_rub": t.price.post_promo_monthly_rub,
                    "post_promo_90d_monthly_rub": t.price.post_promo_90d_monthly_rub,
                    "post_promo_180d_monthly_rub": t.price.post_promo_180d_monthly_rub,
                    "post_promo_365d_monthly_rub": t.price.post_promo_365d_monthly_rub,
                    "includes_external_ip": t.includes_external_ip,
                    "included_extras": list(t.included_extras),
                    "plain_guide": tariff_plain_guide(t.tariff_id, t.speed_mbps),
                })
                if len(avail_summary) >= 4:
                    break
            res["available_tariffs"] = avail_summary
            payment = build_payment_summary(state, self.catalog)
            if payment is not None:
                res["payment_summary"] = payment
            res["equipment"] = [
                {
                    **equipment_spoken_meta(eq.device_id, eq.model_name, eq.price_rub, eq.spoken_description),
                    "category": eq.category.value,
                    "needed": eq.needed,
                    "spoken_description": re.sub(r"\bMesh-?", "Wi-Fi ", eq.spoken_description, flags=re.I),
                    "installment_monthly_rub": eq.installment_monthly_rub,
                    "human_reason": eq.human_reason,
                }
                for eq in state.recommendations.equipment
                if eq.needed in ("RECOMMENDED", "OPTIONAL")
            ]
            if state.recommendations.router_warning:
                res["router_warning"] = state.recommendations.router_warning
            if state.recommendations.requested_tariff_check:
                res["requested_tariff_check"] = {
                    "verdict": state.recommendations.requested_tariff_check.verdict_code,
                    "explanation": state.recommendations.requested_tariff_check.spoken_explanation,
                }
        kb_facts = retrieve_skynet_kb_facts(user_text, objection_topics, state)
        if kb_facts:
            res["kb_facts"] = kb_facts
        if (
            state.node in (DialogNode.CONFIRM_AND_SLOT, DialogNode.EXIT)
            or "uk_schedule" in objection_topics
            or state.ticket_id is not None
            or existing_ticket is not None
        ):
            res["installer_schedule_policy"] = INSTALLER_SCHEDULE_POLICY_RU
        if existing_ticket is not None:
            res["existing_ticket"] = {
                "ticket_id": existing_ticket.ticket_id,
                "ticket_type": existing_ticket.ticket_type.value,
                "total_due_on_connect_rub": state.order_fields.total_due_on_connect_rub,
                "work_date": state.order_fields.work_date,
                "work_time": state.order_fields.work_time,
                "comment_for_installer": state.order_fields.comment_for_installer,
            }
        if ticket is not None:
            pay_ticket = build_payment_summary(state, self.catalog)
            res["ticket"] = {
                "ticket_id": ticket.ticket_id,
                "ticket_type": ticket.ticket_type.value,
                "agreement_status": ticket.agreement_status.value,
                "total_due_on_connect_rub": state.order_fields.total_due_on_connect_rub,
                "closing_payment_note": pay_ticket["closing_payment_note"] if pay_ticket else "",
                "work_date": state.order_fields.work_date,
                "work_time": state.order_fields.work_time,
            }
        return res

    def _validate_grounded_reply(
        self,
        reply: str,
        state: ConsultState,
        ticket: TicketRecord | None,
        *,
        ctx: DialogRuntimeContext | None = None,
        ext: ExtractedTurn | None = None,
        address_reset: bool = False,
        asked_recorded_address: bool = False,
        require_post_promo: bool | None = None,
        fast_path: bool = False,
        required_action_name: str | None = None,
        is_side_turn: bool = False,
        is_consultative_branch: bool = False,
        objection_topics: list[str] | None = None,
    ) -> bool:
        ok, _ = self._check_grounded_reply(
            reply,
            state,
            ticket,
            ctx=ctx,
            ext=ext,
            address_reset=address_reset,
            asked_recorded_address=asked_recorded_address,
            require_post_promo=require_post_promo,
            fast_path=fast_path,
            required_action_name=required_action_name,
            is_side_turn=is_side_turn,
            is_consultative_branch=is_consultative_branch,
            objection_topics=objection_topics,
        )
        return ok

    def _check_grounded_reply(
        self,
        reply: str,
        state: ConsultState,
        ticket: TicketRecord | None,
        *,
        ctx: DialogRuntimeContext | None = None,
        ext: ExtractedTurn | None = None,
        address_reset: bool = False,
        asked_recorded_address: bool = False,
        require_post_promo: bool | None = None,
        fast_path: bool = False,
        required_action_name: str | None = None,
        is_side_turn: bool = False,
        is_consultative_branch: bool = False,
        objection_topics: list[str] | None = None,
    ) -> tuple[bool, str]:
        act = required_action_name or required_action(state, ctx)
        must_mention_post = require_post_promo
        if must_mention_post is None:
            must_mention_post = bool(
                ticket is None
                and state.coverage
                and state.coverage.status == BuildingStatus.READY
                and state.recommendations
                and state.recommendations.top_tariffs
                and (
                    act == "present_tariff"
                    or (
                        state.node in (DialogNode.RECOMMEND_COMPARE, DialogNode.REFINE_AND_OBJECTIONS)
                        and (
                            not state.post_promo_explained
                            or (
                                ext is not None
                                and (
                                    ext.asks_post_promo
                                    or ext.budget_post_promo_max_rub is not None
                                    or ext.reject_offer
                                    or ext.requested_tariff_id is not None
                                )
                            )
                        )
                    )
                )
            )

        if ticket is not None:
            reply_kind = "closing"
        elif is_consultative_branch:
            reply_kind = "consult"
        elif act == "present_tariff":
            reply_kind = "tariff_pitch"
        elif state.node == DialogNode.EXIT or act == "close":
            reply_kind = "closing"
        elif (
            act == "ask_contacts"
            and state.address.status == BuildingStatus.READY
            and state.recommendations is not None
            and (ctx is None or not ctx.asked_order_fields)
        ):
            reply_kind = "tariff_pitch"
        elif (
            must_mention_post
            or state.node == DialogNode.RECOMMEND_COMPARE
            or (
                state.node == DialogNode.REFINE_AND_OBJECTIONS
                and ext is not None
                and (
                    ext.asks_post_promo
                    or ext.budget_post_promo_max_rub is not None
                    or ext.requested_tariff_id is not None
                    or ext.reject_offer
                )
            )
        ):
            reply_kind = "tariff_pitch"
        elif (
            address_reset
            or asked_recorded_address
            or (ext is not None and ext.connection_check)
            or (ctx is not None and ctx.declined_non_ready_check and ticket is None)
        ):
            reply_kind = "side"
        else:
            reply_kind = "default"

        budget_ok, budget_reason = spoken_budget_ok(reply, reply_kind)
        if not budget_ok:
            return False, budget_reason

        low = reply.casefold().replace("ё", "е")
        compact_digits = re.sub(r"(?<=\d)[\s\u00a0]+(?=\d)", "", low)
        if TY_FORMAL_RE.search(reply):
            return False, "informal_ty"
        if BANNED_MODEL_CODES_RE.search(reply):
            return False, "banned_model_code"
        if re.search(r"\bmesh\b", reply, re.I):
            return False, "raw_mesh_jargon"
        if any(c in low for c in BANNED_CLICHES):
            return False, "banned_cliche"
        if state.address.status == BuildingStatus.READY and (
            state.ticket_id is not None or state.node in (DialogNode.CONFIRM_AND_SLOT, DialogNode.EXIT)
        ):
            if re.search(r"\b(?:попробую|попробуем|скажут\s+после\s+проверки)\b", low):
                return False, "hedging_on_installer_slot"

        if ctx is not None:
            prev_text = ctx.last_completed_assistant_text()
            if prev_text:
                if " ".join(low.split()) == " ".join(prev_text.casefold().replace("ё", "е").split()):
                    return False, "verbatim_repeat"
                if (
                    is_consultative_branch
                    and not address_reset
                    and act != "present_tariff"
                    and _token_jaccard(reply, prev_text) >= 0.85
                ):
                    return False, "near_verbatim_repeat"

        if (
            ticket is None
            and not address_reset
            and (state.needs.has_own_router is not None or (ctx is not None and ctx.asked_router_question))
            and not (
                act == "ask_contacts"
                and state.address.status == BuildingStatus.READY
                and state.needs.has_own_router is None
                and not state.order_fields.selected_device_ids
                and (ctx is None or not ctx.asked_order_fields)
            )
            and re.search(r"\bроутер\s+свой\b|\bсвой\s+(?:роутер\s+)?или\s+(?:нужен\s+|добавить\s+)?наш\b", low)
        ):
            return False, "repeated_router_question"

        if (
            ticket is None
            and not address_reset
            and state.coverage is not None
            and state.coverage.status == BuildingStatus.READY
            and not state.conditions_confirmed
            and act != "ask_contacts"
            and re.search(
                r"\b(?:имя\s+и\s+фамили|фамили[яю]|назовите\s+(?:ваше\s+)?имя|телефон\s+для\s+связи|этаж\s+и\s+(?:номер\s+)?квартир)\b",
                low,
            )
        ):
            return False, "premature_contact_prompt"

        allowed_prices = collect_allowed_catalog_prices(self.catalog, state)
        spoken_prices = extract_spoken_prices(reply)
        if any(p not in allowed_prices for p in spoken_prices):
            return False, "ungrounded_price"

        if ticket is not None:
            if ticket.ticket_id not in reply:
                return False, "missing_ticket_id"
            if ticket.ticket_type == TicketType.ORDER:
                if "паспорт" not in low or ("наличн" not in low and "личн" not in low):
                    return False, "missing_order_arrival_memo"
                if (
                    any(d in ("deco_m4_2pack", "deco_m4_3pack", "cudy_m3000") for d in state.order_fields.selected_device_ids)
                    and state.order_fields.total_due_on_connect_rub is not None
                ):
                    tot_s = str(state.order_fields.total_due_on_connect_rub)
                    if tot_s not in compact_digits:
                        return False, "missing_total_due_on_connect"

        if state.coverage is not None and state.address.status in (
            BuildingStatus.UNKNOWN,
            BuildingStatus.PLANNED,
            BuildingStatus.B2B_ONLY,
        ):
            if any(bad in low for bad in ("дом подключен", "подключение подтверждено", "тариф оформлен", "уже подключен")):
                return False, "false_connected_claim_on_unknown"
            if ticket is None and re.search(r"\b(?:мастер\w*|монтажник\w*|визит\w*\s+мастер)\b", low):
                return False, "false_master_mention_on_non_ready"

        if must_mention_post:
            post_markers = (
                ("после акции", "абонемент", "без акции", "после промо", "предоплат", "помесячн", "руб", "личный кабинет", "пополн")
                if (is_consultative_branch and state.post_promo_explained and act != "present_tariff")
                else ("после акции", "абонемент", "без акции", "после промо")
            )
            if not any(k in low for k in post_markers):
                return False, "missing_post_promo_disclosure"

        is_hesitation_reply = bool("не тороп" in low or "бронь" in low or "полчаса" in low or "смущает" in low)
        skip_pitch_checks = bool(is_consultative_branch and state.post_promo_explained and require_post_promo is False)
        if not is_side_turn and not is_hesitation_reply and ticket is None:
            if act == "present_tariff" and not skip_pitch_checks and state.recommendations and state.recommendations.top_tariffs:
                cands = list(state.recommendations.all_scored_tariffs or state.recommendations.top_tariffs)
                if state.recommendations.requested_tariff_check and state.recommendations.requested_tariff_check.better_alternative:
                    cands.append(state.recommendations.requested_tariff_check.better_alternative)
                mentioned_ids = _reply_mentions_tariff(reply, cands)
                if not mentioned_ids:
                    return False, "missing_tariff_name"
                sel_tid = state.order_fields.selected_tariff_id
                if (
                    sel_tid
                    and ctx is not None
                    and ctx.offered_cheaper_tariff_id == sel_tid
                    and ctx.explicit_tariff_choice_id == sel_tid
                    and sel_tid not in mentioned_ids
                ):
                    return False, "wrong_tariff_presented"
                if not (ctx and ctx.presented_tariffs and ext and ext.asks_post_promo):
                    mentioned_promos = [t for t in cands if t.tariff_id in mentioned_ids and t.is_promo and t.price.promo_monthly_rub]
                    if mentioned_promos:
                        has_promo_price = any(
                            str(t.price.promo_monthly_rub) in compact_digits
                            or (t.price.activation_deposit_rub is not None and str(t.price.activation_deposit_rub) in compact_digits)
                            or any(w in low for w in ("триста", "пятьсот"))
                            for t in mentioned_promos
                        )
                        if not has_promo_price:
                            return False, "missing_promo_price_disclosure"
                if not any(k in low for k in ("после акции", "абонемент", "без акции", "после промо")):
                    return False, "missing_post_promo_disclosure"
                if "?" not in reply:
                    return False, "missing_question_on_present_tariff"
            elif act == "ask_router":
                if (
                    not is_consultative_branch
                    and (ctx is None or not ctx.asked_router_question)
                    and (not any(k in low for k in ("роутер", "wi-fi", "вай-фай", "маршрутизатор", "модул")) or "?" not in reply)
                ):
                    return False, "missing_router_question"
            elif act == "ask_contacts":
                if not is_consultative_branch and not any(k in low for k in ("имя", "фамил", "зовут", "телефон", "номер", "контакт")):
                    return False, "missing_contacts_prompt"
            elif act == "ask_address":
                if not any(k in low for k in ("адрес", "улиц", "дом", "куда", "подключ")):
                    return False, "missing_address_prompt"
            elif act == "ask_house":
                if not any(k in low for k in ("дом", "номер", "корпус")):
                    return False, "missing_house_prompt"
            elif act == "ask_needs":
                if not any(k in low for k in ("человек", "устройств", "задач", "созвон", "фильм", "игр", "скорост", "работ", "сколько")) or "?" not in reply:
                    return False, "missing_needs_question"
            elif act == "present_check_offer":
                if not any(k in low for k in ("провер", "запрос", "заявк", "контакт", "бизнес", "менеджер", "другой адрес", "уведом")) or (
                    "?" not in reply and not any(k in low for k in ("оформ", "остав", "переда"))
                ):
                    return False, "missing_check_offer"
            elif act == "confirm_offer":
                if (
                    not is_consultative_branch
                    and "?" not in reply
                    and not any(k in low for k in ("оформ", "подход", "устраива", "заявк", "выбира", "подтверд", "переход", "остав", "продолж"))
                ):
                    return False, "missing_confirm_prompt"

        if fast_path:
            if address_reset:
                if any(bad in low for bad in ("нет в базе", "оформляем?", "подключен")):
                    return False, "fast_path_stale_address_reset"
                if "?" not in reply and not any(k in low for k in ("адрес", "улиц", "дом", "куда", "провер")):
                    return False, "fast_path_missing_address_prompt"
            if asked_recorded_address and state.address.street:
                st_tok = state.address.street.casefold().replace("ё", "е").split()[0][:5]
                if st_tok not in low and (state.address.house and state.address.house.casefold() not in low):
                    return False, "fast_path_missing_recorded_address"
            if state.node == DialogNode.CONFIRM_AND_SLOT and state.conditions_confirmed and ticket is None:
                if "?" not in reply and not any(
                    k in low for k in ("имя", "фамил", "телефон", "этаж", "квартир", "время", "день", "оформ", "данные")
                ):
                    return False, "fast_path_missing_order_fields_prompt"

        return True, ""
