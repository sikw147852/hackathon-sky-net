#!/usr/bin/env python3
"""Latency and quality benchmark for OpenAI/xAI LLM models, ElevenLabs TTS, and live WebSocket E2E calls."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
import json
from pathlib import Path
import socket
import statistics
import sys
import tempfile
import threading
import time
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import AppSettings  # noqa: E402
from app.server import create_app  # noqa: E402
from contracts.schemas import (  # noqa: E402
    AddressInfo,
    BuildingStatus,
    ConsultState,
    CustomerNeeds,
    DialogNode,
    ExtractedTurn,
    IntentType,
    OrderFormFields,
)
from dialog.engine import MarinaDialogEngine  # noqa: E402
from dialog.flows import missing_order_fields_ru  # noqa: E402
from dialog.llm_client import (  # noqa: E402
    OpenAICompatibleExtractor,
    _coerce_extracted_payload,
    _extract_json_object,
    extract_complete_sentences,
)
from dialog.prompts import build_extractor_system_prompt, sanitize_spoken_reply  # noqa: E402
from skynet_domain.catalog import SkyNetCatalog  # noqa: E402
from skynet_domain.coverage import CoverageService  # noqa: E402
from skynet_domain.recommender import recommend  # noqa: E402
from skynet_domain.storage import SkyNetStorage  # noqa: E402
from voice_core.tts_elevenlabs import VOICE6_ID, ElevenLabsTTS  # noqa: E402


def _pct(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return round(s[0], 1)
    idx = (pct / 100.0) * (len(s) - 1)
    lo = int(idx)
    hi = min(len(s) - 1, lo + 1)
    frac = idx - lo
    return round(s[lo] + (s[hi] - s[lo]) * frac, 1)


@dataclass(frozen=True)
class BenchExtractCase:
    case_id: str
    node: DialogNode
    user_text: str
    state_factory: Callable[[], ConsultState]
    recent_turns: list[dict[str, str]]
    check: Callable[[ExtractedTurn], bool]


def _make_ready_state(
    *,
    node: DialogNode = DialogNode.NEEDS_DISCOVERY,
    with_needs: bool = False,
    with_recs: bool = False,
    confirmed: bool = False,
) -> ConsultState:
    cov_svc = CoverageService()
    addr, cov = cov_svc.check_address("Комендантский проспект, дом 17 корпус 1")
    needs = CustomerNeeds(people_count=2, work_from_home=True, simultaneous_calls=2) if with_needs else CustomerNeeds()
    recs = recommend(needs, cov, SkyNetCatalog()) if with_recs else None
    of = OrderFormFields(selected_tariff_id=recs.top_tariffs[0].tariff_id) if recs and recs.top_tariffs else OrderFormFields()
    return ConsultState(
        session_id="bench-s",
        intent=IntentType.NEW_CONNECTION,
        node=node,
        address=addr,
        coverage=cov,
        needs=needs,
        recommendations=recs,
        order_fields=of,
        post_promo_explained=bool(recs),
        conditions_confirmed=confirmed,
    )


def _make_parashutnaya_ready() -> ConsultState:
    cov_svc = CoverageService()
    addr, cov = cov_svc.check_address("Парашютная улица, дом 18 корпус 1")
    return ConsultState(
        session_id="bench-p",
        intent=IntentType.NEW_CONNECTION,
        node=DialogNode.NEEDS_DISCOVERY,
        address=addr,
        coverage=cov,
    )


def _build_extract_cases() -> list[BenchExtractCase]:
    return [
        BenchExtractCase(
            case_id="01_tech_support",
            node=DialogNode.GREETING_ROUTER,
            user_text="Здравствуйте, интернет не работает, роутер мигает красным.",
            state_factory=lambda: ConsultState(session_id="b01", node=DialogNode.GREETING_ROUTER),
            recent_turns=[{"role": "assistant", "content": "Здравствуйте, меня зовут Марина, консультант компании СкайНэт. Чем могу вам помочь?"}],
            check=lambda t: t.intent == IntentType.TECH_SUPPORT,
        ),
        BenchExtractCase(
            case_id="02_billing",
            node=DialogNode.GREETING_ROUTER,
            user_text="Добрый день, подскажите по оплате и отложенному платежу.",
            state_factory=lambda: ConsultState(session_id="b02", node=DialogNode.GREETING_ROUTER),
            recent_turns=[],
            check=lambda t: t.intent == IntentType.BILLING,
        ),
        BenchExtractCase(
            case_id="03_b2b",
            node=DialogNode.GREETING_ROUTER,
            user_text="Нужно подключить интернет в офис для юридического лица.",
            state_factory=lambda: ConsultState(session_id="b03", node=DialogNode.GREETING_ROUTER),
            recent_turns=[],
            check=lambda t: t.intent == IntentType.B2B,
        ),
        BenchExtractCase(
            case_id="04_competitor_new_conn",
            node=DialogNode.GREETING_ROUTER,
            user_text="Хочу подключить домашний интернет, сейчас перехожу от Ростелекома.",
            state_factory=lambda: ConsultState(session_id="b04", node=DialogNode.GREETING_ROUTER),
            recent_turns=[],
            check=lambda t: t.intent in (IntentType.NEW_CONNECTION, None),
        ),
        BenchExtractCase(
            case_id="05_full_address",
            node=DialogNode.ADDRESS_CHECK,
            user_text="Комендантский проспект, дом 17 корпус 1, квартира 42.",
            state_factory=lambda: ConsultState(session_id="b05", intent=IntentType.NEW_CONNECTION, node=DialogNode.ADDRESS_CHECK),
            recent_turns=[{"role": "assistant", "content": "Назовите улицу и номер дома."}],
            check=lambda t: ("комендант" in t.raw_address.casefold() and "17" in t.raw_address and t.flat == "42"),
        ),
        BenchExtractCase(
            case_id="06_corpus_switch",
            node=DialogNode.NEEDS_DISCOVERY,
            user_text="Ой, подождите, я переезжаю во второй корпус.",
            state_factory=_make_parashutnaya_ready,
            recent_turns=[],
            check=lambda t: t.corpus_only == "2" or ("2" in t.raw_address and "парашют" in t.raw_address.casefold()),
        ),
        BenchExtractCase(
            case_id="07_address_rejected",
            node=DialogNode.NEEDS_DISCOVERY,
            user_text="У меня другой адрес.",
            state_factory=_make_ready_state,
            recent_turns=[],
            check=lambda t: t.address_rejected is True and not t.raw_address,
        ),
        BenchExtractCase(
            case_id="08_connection_check",
            node=DialogNode.ADDRESS_CHECK,
            user_text="Алло, слышно меня?",
            state_factory=lambda: ConsultState(session_id="b08", intent=IntentType.NEW_CONNECTION, node=DialogNode.ADDRESS_CHECK),
            recent_turns=[],
            check=lambda t: t.connection_check is True,
        ),
        BenchExtractCase(
            case_id="09_suburb_floor",
            node=DialogNode.ADDRESS_CHECK,
            user_text="Кудрово, Европейский проспект, дом 8, этаж 12, квартира 84.",
            state_factory=lambda: ConsultState(session_id="b09", intent=IntentType.NEW_CONNECTION, node=DialogNode.ADDRESS_CHECK),
            recent_turns=[],
            check=lambda t: ("европейск" in t.raw_address.casefold() and t.floor == 12 and t.flat == "84"),
        ),
        BenchExtractCase(
            case_id="10_needs_wfh_calls",
            node=DialogNode.NEEDS_DISCOVERY,
            user_text="Нас двое, работаем из дома, часто одновременные созвоны по видео.",
            state_factory=_make_ready_state,
            recent_turns=[{"role": "assistant", "content": "Сколько человек и устройств обычно в сети? Работа, созвоны, фильмы?"}],
            check=lambda t: t.people_count == 2 and t.work_from_home is True and (t.simultaneous_calls or 0) >= 2,
        ),
        BenchExtractCase(
            case_id="11_needs_solo_notv",
            node=DialogNode.NEEDS_DISCOVERY,
            user_text="Однушка, живу один, фильмы смотрю, ТВ не нужен.",
            state_factory=_make_ready_state,
            recent_turns=[],
            check=lambda t: t.people_count == 1 and t.rooms_count == 1 and t.needs_tv is False,
        ),
        BenchExtractCase(
            case_id="12_needs_family_ip",
            node=DialogNode.NEEDS_DISCOVERY,
            user_text="Трёшка, нас четверо, игры и 4K, нужен белый IP.",
            state_factory=_make_ready_state,
            recent_turns=[],
            check=lambda t: t.rooms_count == 3 and t.people_count == 4 and t.gaming_or_4k is True and t.needs_external_ip is True,
        ),
        BenchExtractCase(
            case_id="13_short_stay_old_router",
            node=DialogNode.NEEDS_DISCOVERY,
            user_text="Снимаем на 4 месяца, роутеру уже 6 лет.",
            state_factory=_make_ready_state,
            recent_turns=[],
            check=lambda t: t.stay_months == 4 and t.has_own_router is True and (t.router_age_years == 6 or t.router_gigabit is False),
        ),
        BenchExtractCase(
            case_id="14_requested_100",
            node=DialogNode.ADDRESS_CHECK,
            user_text="На Садовую 129 хочу тариф на 100 мегабит.",
            state_factory=lambda: ConsultState(session_id="b14", intent=IntentType.NEW_CONNECTION, node=DialogNode.ADDRESS_CHECK),
            recent_turns=[],
            check=lambda t: ("садов" in t.raw_address.casefold() and "129" in t.raw_address and t.requested_tariff_id in ("hochu_100", "t_100")),
        ),
        BenchExtractCase(
            case_id="15_asks_post_promo",
            node=DialogNode.RECOMMEND_COMPARE,
            user_text="А сколько будем платить, когда акция закончится?",
            state_factory=lambda: _make_ready_state(node=DialogNode.RECOMMEND_COMPARE, with_needs=True, with_recs=True),
            recent_turns=[],
            check=lambda t: t.asks_post_promo is True and t.confirm_order is False,
        ),
        BenchExtractCase(
            case_id="16_budget_800",
            node=DialogNode.REFINE_AND_OBJECTIONS,
            user_text="Дорого после акции, хотим уложиться до 800 рублей в месяц.",
            state_factory=lambda: _make_ready_state(node=DialogNode.REFINE_AND_OBJECTIONS, with_needs=True, with_recs=True),
            recent_turns=[],
            check=lambda t: t.budget_post_promo_max_rub == 800 and t.confirm_order is False,
        ),
        BenchExtractCase(
            case_id="17_hesitation",
            node=DialogNode.REFINE_AND_OBJECTIONS,
            user_text="Я подумаю и посоветуюсь с женой, пока не оформляйте.",
            state_factory=lambda: _make_ready_state(node=DialogNode.REFINE_AND_OBJECTIONS, with_needs=True, with_recs=True),
            recent_turns=[],
            check=lambda t: t.confirm_order is False,
        ),
        BenchExtractCase(
            case_id="18_confirm_offer",
            node=DialogNode.REFINE_AND_OBJECTIONS,
            user_text="Да, всё подходит, оформляйте заявку!",
            state_factory=lambda: _make_ready_state(node=DialogNode.REFINE_AND_OBJECTIONS, with_needs=True, with_recs=True),
            recent_turns=[{"role": "assistant", "content": "Подойдёт Хочу СкайНэт 400, 400 мегабит. Оформляем заявку?"}],
            check=lambda t: t.confirm_order is True,
        ),
        BenchExtractCase(
            case_id="19_contacts_slot",
            node=DialogNode.CONFIRM_AND_SLOT,
            user_text="Меня зовут Анна Иванова, 5 этаж, квартира 42, телефон 8 999 111 22 33.",
            state_factory=lambda: _make_ready_state(node=DialogNode.CONFIRM_AND_SLOT, with_needs=True, with_recs=True, confirmed=True),
            recent_turns=[],
            check=lambda t: t.first_name == "Анна" and t.last_name == "Иванова" and t.floor == 5 and t.flat == "42" and t.phone == "+79991112233",
        ),
        BenchExtractCase(
            case_id="20_slot_comment",
            node=DialogNode.CONFIRM_AND_SLOT,
            user_text="Удобно завтра днём, позвонить за час до приезда.",
            state_factory=lambda: _make_ready_state(node=DialogNode.CONFIRM_AND_SLOT, with_needs=True, with_recs=True, confirmed=True),
            recent_turns=[],
            check=lambda t: bool(t.work_date) and bool(t.work_time) and bool(t.comment_for_installer),
        ),
    ]


def _build_reply_cases(engine: MarinaDialogEngine) -> list[dict[str, Any]]:
    ready_state = _make_ready_state(node=DialogNode.NEEDS_DISCOVERY)
    rec_state = _make_ready_state(node=DialogNode.RECOMMEND_COMPARE, with_needs=True, with_recs=True)
    rec_state.post_promo_explained = False
    refine_state = _make_ready_state(node=DialogNode.REFINE_AND_OBJECTIONS, with_needs=True, with_recs=True)
    slot_state = _make_ready_state(node=DialogNode.CONFIRM_AND_SLOT, with_needs=True, with_recs=True, confirmed=True)

    unknown_cov_svc = CoverageService()
    u_addr, u_cov = unknown_cov_svc.check_address("Невский проспект, дом 999")
    unknown_state = ConsultState(
        session_id="r-unk",
        intent=IntentType.NEW_CONNECTION,
        node=DialogNode.CONFIRM_AND_SLOT,
        address=u_addr,
        coverage=u_cov,
    )

    cases = [
        {
            "id": "r01_ask_address",
            "user_text": "Хочу подключить домашний интернет.",
            "state": ConsultState(session_id="r01", intent=IntentType.NEW_CONNECTION, node=DialogNode.ADDRESS_CHECK),
            "draft": "Хорошо, назовите улицу и номер дома.",
            "action": "ask_address",
            "require_post_promo": False,
        },
        {
            "id": "r02_ready_ask_needs",
            "user_text": "Комендантский проспект, дом 17 корпус 1.",
            "state": ready_state,
            "draft": "Дом Комендантский проспект, д. 17, корп. 1 подключён. Сколько человек и устройств обычно в сети?",
            "action": "ask_needs",
            "require_post_promo": False,
        },
        {
            "id": "r03_unknown_check",
            "user_text": "Невский проспект, дом 999.",
            "state": unknown_state,
            "draft": "Этого адреса пока нет в базе. Оформить проверку или посмотрим другой дом?",
            "action": "present_check_offer",
            "require_post_promo": False,
        },
        {
            "id": "r04_present_tariff",
            "user_text": "Нас двое, работаем из дома, созвоны.",
            "state": rec_state,
            "draft": "Подойдёт Хочу СкайНэт 400, 400 мегабит, хватит для созвонов и фильмов. Первые 120 дней по 575 рублей в месяц. После акции 1700 помесячно или от 850 по абонементу. Роутер свой или нужен наш?",
            "action": "present_tariff",
            "require_post_promo": True,
        },
        {
            "id": "r05_old_router",
            "user_text": "А наш старый роутер потянет?",
            "state": refine_state,
            "draft": "Старый роутер урежет скорость до сотни. Мастер настроит ваш бесплатно или привезёт гигабитный за 3500 рублей. Оформляем заявку?",
            "action": "ask_router",
            "require_post_promo": False,
        },
        {
            "id": "r06_ask_contacts",
            "user_text": "Всё подходит, оформляйте!",
            "state": slot_state,
            "draft": "Договорились. Назовите имя, фамилию, этаж, квартиру, телефон и удобное время мастера.",
            "action": "ask_contacts",
            "require_post_promo": False,
        },
    ]
    for c in cases:
        c["grounded_context"] = engine._build_reply_grounded_context(
            c["state"],
            ticket=None,
            objection_topics=[],
            address_updated=False,
            required_action_name=c["action"],
        )
    return cases


async def benchmark_llm_models(
    models: list[tuple[str, str, str, str, str]],
    *,
    api_key: str,
    base_url: str,
) -> list[dict[str, Any]]:
    cases = _build_extract_cases()
    with tempfile.TemporaryDirectory() as td:
        storage = SkyNetStorage(Path(td) / "bench.sqlite3")
        try:
            engine = MarinaDialogEngine(storage=storage)
            reply_cases = _build_reply_cases(engine)
            summaries: list[dict[str, Any]] = []

            for label, model_name, service_tier, override_url, override_key in models:
                url = override_url or base_url
                key = override_key or api_key
                ext = OpenAICompatibleExtractor(
                    api_key=key,
                    base_url=url,
                    model=model_name,
                    service_tier=service_tier,
                    timeout=8.0,
                )
                try:
                    await ext.warmup()
                    ttfts: list[float] = []
                    totals: list[float] = []
                    tiers_seen: set[str] = set()
                    json_ok = 0
                    pydantic_ok = 0
                    sem_ok = 0
                    errors = 0

                    for c in cases:
                        st = c.state_factory()
                        ctx_payload = {
                            "node": st.node.value,
                            "intent": st.intent.value,
                            "address": st.address.model_dump(
                                include={"city", "street", "house", "corpus", "floor", "flat", "normalized_label", "verified", "status"}
                            ),
                            "needs": st.needs.model_dump(exclude_none=True),
                            "order_fields": st.order_fields.model_dump(exclude_none=True),
                            "conditions_confirmed": st.conditions_confirmed,
                            "catalog_context": engine._build_extractor_catalog_context(st),
                        }
                        if st.node == DialogNode.CONFIRM_AND_SLOT:
                            ctx_payload["missing_order_fields"] = missing_order_fields_ru(st)
                        messages = [
                            {
                                "role": "system",
                                "content": (
                                    f"{build_extractor_system_prompt(st.node)}\n"
                                    f"Текущее состояние: {json.dumps(ctx_payload, ensure_ascii=False, separators=(',', ':'))}"
                                ),
                            },
                            *c.recent_turns[-6:],
                            {"role": "user", "content": c.user_text},
                        ]
                        t0 = time.perf_counter()
                        ttft_val: float | None = None
                        parts: list[str] = []

                        def _meta(t_ms: float, tier: str | None) -> None:
                            nonlocal ttft_val
                            ttft_val = t_ms
                            if tier:
                                tiers_seen.add(tier)

                        async for delta in ext._post_chat_completion_stream(
                            messages,
                            json_mode=True,
                            max_tokens=160,
                            temperature=0.15,
                            on_meta=_meta,
                        ):
                            parts.append(delta)
                        total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                        raw = "".join(parts).strip()
                        if ext.last_service_tier:
                            tiers_seen.add(ext.last_service_tier)
                        if ttft_val is not None:
                            ttfts.append(ttft_val)
                        totals.append(total_ms)
                        parsed = _extract_json_object(raw)
                        if parsed is not None:
                            json_ok += 1
                            try:
                                coerced = _coerce_extracted_payload(parsed)
                                obj = ExtractedTurn.model_validate(coerced)
                                pydantic_ok += 1
                                if c.check(obj):
                                    sem_ok += 1
                            except Exception:
                                errors += 1
                        else:
                            errors += 1

                    # Also measure end-to-end merged extractor (__call__) accuracy and HTTP status probe
                    merged_sem_ok = 0
                    for c in cases:
                        m_obj = await ext(c.user_text, c.state_factory(), c.recent_turns)
                        if c.check(m_obj):
                            merged_sem_ok += 1

                    probe_status = None
                    probe_error = ""
                    if json_ok == 0:
                        try:
                            client = ext._ensure_client()
                            probe_payload = ext._build_completion_payload(
                                model_name,
                                [{"role": "user", "content": "{}"}],
                                json_mode=True,
                                max_tokens=16,
                                temperature=0.0,
                                service_tier=ext._effective_service_tier(url),
                            )
                            pr = await client.post(
                                f"{url}/chat/completions",
                                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                                json=probe_payload,
                            )
                            probe_status = pr.status_code
                            if pr.status_code >= 400:
                                probe_error = pr.text[:220]
                        except Exception as exc:
                            probe_error = str(exc)

                    rep_ttfts: list[float] = []
                    rep_totals: list[float] = []
                    rep_first_sent_ms: list[float] = []
                    rep_guard_ok = 0

                    for rc in reply_cases:
                        t0 = time.perf_counter()
                        first_sent_ms: float | None = None
                        buf = ""
                        parts = []
                        async for delta in ext.generate_reply_stream(
                            user_text=rc["user_text"],
                            state=rc["state"],
                            recent_turns=[],
                            grounded_context=rc["grounded_context"],
                            draft_reply=rc["draft"],
                        ):
                            parts.append(delta)
                            buf += delta
                            if first_sent_ms is None:
                                sents, buf = extract_complete_sentences(buf, flush=False)
                                if sents:
                                    first_sent_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                        total_r = round((time.perf_counter() - t0) * 1000.0, 1)
                        if first_sent_ms is None:
                            first_sent_ms = total_r
                        if ext.last_reply_ttft_ms is not None:
                            rep_ttfts.append(ext.last_reply_ttft_ms)
                        rep_totals.append(total_r)
                        rep_first_sent_ms.append(first_sent_ms)
                        full = sanitize_spoken_reply("".join(parts).strip())
                        ok, _ = engine._check_grounded_reply(
                            full,
                            rc["state"],
                            None,
                            require_post_promo=rc["require_post_promo"],
                            required_action_name=rc["action"],
                        )
                        if ok:
                            rep_guard_ok += 1

                    summaries.append({
                        "label": label,
                        "model": model_name,
                        "requested_tier": service_tier or "default",
                        "actual_tiers": sorted(tiers_seen),
                        "n_extract": len(cases),
                        "extract_ttft_p50_ms": _pct(ttfts, 50.0),
                        "extract_ttft_p95_ms": _pct(ttfts, 95.0),
                        "extract_total_p50_ms": _pct(totals, 50.0),
                        "extract_total_p95_ms": _pct(totals, 95.0),
                        "json_valid_pct": round(100.0 * json_ok / len(cases), 1),
                        "pydantic_valid_pct": round(100.0 * pydantic_ok / len(cases), 1),
                        "semantic_acc_pct": round(100.0 * sem_ok / len(cases), 1),
                        "merged_semantic_acc_pct": round(100.0 * merged_sem_ok / len(cases), 1),
                        "n_reply": len(reply_cases),
                        "reply_ttft_p50_ms": _pct(rep_ttfts, 50.0),
                        "reply_first_sentence_p50_ms": _pct(rep_first_sent_ms, 50.0),
                        "reply_total_p50_ms": _pct(rep_totals, 50.0),
                        "reply_total_p95_ms": _pct(rep_totals, 95.0),
                        "reply_guardrail_pct": round(100.0 * rep_guard_ok / len(reply_cases), 1),
                        "errors": errors,
                        "probe_status": probe_status,
                        "probe_error": probe_error or None,
                    })
                finally:
                    await ext.aclose()
            return summaries
        finally:
            storage.close()


async def benchmark_tts(api_key: str, voice_id: str) -> list[dict[str, Any]]:
    phrases = [
        "Хорошо, назовите улицу и номер дома.",
        "Комендантский проспект тридцать один, корпус один подключён. Сколько человек и устройств в сети?",
        "Подойдёт Хочу СкайНэт 400, хватит для созвонов и фильмов. Первые 120 дней по 575 рублей, потом 1700 помесячно или от 850 по абонементу. Роутер свой или нужен наш?",
        "Договорились. Назовите имя, фамилию, этаж, квартиру, телефон и удобное время мастера.",
        "Заявка SKY-2026-0012 оформлена, мастер завтра днём. Понадобится паспорт, наличные не нужны.",
    ]
    configs = [
        ("eleven_turbo_v2_5", None),
        ("eleven_turbo_v2_5", 3),
        ("eleven_flash_v2_5", None),
        ("eleven_flash_v2_5", 3),
    ]
    out: list[dict[str, Any]] = []
    for model_id, opt_lat in configs:
        tts = ElevenLabsTTS(
            api_key=api_key,
            voice_id=voice_id or VOICE6_ID,
            model_id=model_id,
            fallback_model_id="",
            optimize_streaming_latency=opt_lat,
        )
        ttfbs: list[float] = []
        totals: list[float] = []
        try:
            await tts.warmup()
            prev = ""
            for p in phrases:
                t0 = time.perf_counter()
                pcm = await tts.synthesize_pcm16(p, previous_text=prev)
                total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                if tts.last_ttfb_ms is not None and pcm:
                    ttfbs.append(tts.last_ttfb_ms)
                totals.append(total_ms)
                prev = p
        finally:
            await tts.aclose()
        out.append({
            "model_id": model_id,
            "optimize_streaming_latency": opt_lat,
            "ttfb_p50_ms": _pct(ttfbs, 50.0),
            "ttfb_p95_ms": _pct(ttfbs, 95.0),
            "ttfb_all_ms": ttfbs,
            "total_p50_ms": _pct(totals, 50.0),
        })
    return out


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def run_live_e2e(cfg: AppSettings, *, model_override: str = "", service_tier: str = "priority") -> dict[str, Any]:
    import uvicorn
    import websockets

    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        effective_cfg = AppSettings(
            llm_provider=cfg.llm_provider,
            llm_base_url=cfg.llm_base_url,
            llm_api_key=cfg.llm_api_key,
            llm_model=model_override or cfg.llm_model,
            llm_service_tier=service_tier,
            llm_fallback_base_url=cfg.llm_fallback_base_url,
            llm_fallback_api_key=cfg.llm_fallback_api_key,
            llm_fallback_model=cfg.llm_fallback_model,
            elevenlabs_api_key=cfg.elevenlabs_api_key,
            elevenlabs_voice_id=cfg.elevenlabs_voice_id,
            elevenlabs_model_id=cfg.elevenlabs_model_id,
            elevenlabs_stability=cfg.elevenlabs_stability,
            elevenlabs_similarity_boost=cfg.elevenlabs_similarity_boost,
            elevenlabs_speed=cfg.elevenlabs_speed,
            stt_provider="text",
            db_path=tmp_path / "live_e2e.sqlite3",
            skynet_addresses_path=cfg.skynet_addresses_path,
        )
        app = create_app(effective_cfg)
        port = _pick_free_port()
        uv_cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        server = uvicorn.Server(uv_cfg)
        srv_thread = threading.Thread(target=server.run, daemon=True)
        srv_thread.start()

        for _ in range(600):
            if server.started:
                break
            await asyncio.sleep(0.05)
        if not server.started:
            server.should_exit = True
            srv_thread.join(timeout=3.0)
            raise RuntimeError("Live E2E server did not start within 30s")

        turns = [
            ("conversational", "Алло, слышно меня?"),
            ("conversational", "У меня другой адрес."),
            ("address", "Комендантский проспект, дом 17 корпус 1."),
            ("conversational", "Какой адрес вы записали?"),
            ("recommend", "Нас двое, работаем из дома, одновременные созвоны."),
            ("conversational", "Хорошо, роутер нужен ваш, оформляйте заявку!"),
            ("closing", "Анна Иванова, 5 этаж, квартира 42, телефон +79991112233, завтра днём."),
        ]

        try:
            ws_url = f"ws://127.0.0.1:{port}/ws/voice/live-e2e-01"
            async with websockets.connect(ws_url, max_size=4 * 1024 * 1024) as ws:
                # Consume initial ready + greeting
                while True:
                    msg = await ws.recv()
                    if isinstance(msg, str):
                        data = json.loads(msg)
                        if data.get("type") == "agent_reply":
                            break
                # Drain greeting audio frames until 0.30s silence
                while True:
                    try:
                        await asyncio.wait_for(ws.recv(), timeout=0.30)
                    except asyncio.TimeoutError:
                        break

                turn_records: list[dict[str, Any]] = []
                last_address_status = ""
                ticket_id = ""
                for kind, text in turns:
                    # Ensure previous turn trailing audio is fully drained
                    while True:
                        try:
                            await asyncio.wait_for(ws.recv(), timeout=0.10)
                        except asyncio.TimeoutError:
                            break
                    t_send = time.perf_counter()
                    await ws.send(json.dumps({"type": "text_turn", "text": text}))
                    reply_text = ""
                    got_reply = False
                    first_audio_ms: float | None = None
                    while True:
                        timeout_left = 0.35 if (got_reply and (first_audio_ms is not None or not cfg.elevenlabs_api_key)) else 8.0
                        try:
                            pkt = await asyncio.wait_for(ws.recv(), timeout=timeout_left)
                        except asyncio.TimeoutError:
                            break
                        if isinstance(pkt, bytes):
                            if got_reply and first_audio_ms is None:
                                first_audio_ms = round((time.perf_counter() - t_send) * 1000.0, 1)
                        else:
                            ev = json.loads(pkt)
                            ev_type = ev.get("type")
                            if ev_type == "agent_reply":
                                got_reply = True
                                reply_text = str(ev.get("payload", {}).get("text") or "")
                            elif ev_type == "state_update":
                                last_address_status = str(ev.get("payload", {}).get("address", {}).get("status") or last_address_status)
                            elif ev_type == "ticket_created":
                                ticket_id = str(ev.get("payload", {}).get("ticket_id") or ticket_id)
                    turn_records.append({
                        "kind": kind,
                        "user_text": text,
                        "reply_text": reply_text,
                        "ws_first_audio_ms": first_audio_ms,
                    })
                await asyncio.sleep(0.3)
        finally:
            server.should_exit = True
            srv_thread.join(timeout=5.0)

        call_logs_dir = tmp_path / "call_logs"
        call_dirs = sorted(p for p in call_logs_dir.iterdir() if p.is_dir()) if call_logs_dir.is_dir() else []
        analysis: dict[str, Any] = {}
        turn_timings: list[dict[str, Any]] = []
        if call_dirs:
            cdir = call_dirs[-1]
            for _ in range(40):
                if (cdir / "analysis.json").is_file():
                    break
                await asyncio.sleep(0.1)
            ap = cdir / "analysis.json"
            if ap.is_file():
                analysis = json.loads(ap.read_text(encoding="utf-8"))
            ep = cdir / "events.jsonl"
            if ep.is_file():
                for line in ep.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        ev = json.loads(line)
                        if ev.get("type") == "turn_timing":
                            turn_timings.append(ev["payload"])
        conv_e2e = [
            tm["e2e_from_speech_end_ms"]
            for tm in turn_timings
            if tm.get("reply_ms") is None and tm.get("e2e_from_speech_end_ms") is not None
        ]
        fact_e2e = [
            tm["e2e_from_speech_end_ms"]
            for tm in turn_timings
            if tm.get("reply_ms") is not None and tm.get("e2e_from_speech_end_ms") is not None
        ]
        return {
            "model": effective_cfg.llm_model,
            "service_tier": effective_cfg.llm_service_tier,
            "tts_model": effective_cfg.elevenlabs_model_id,
            "address_status": last_address_status,
            "ticket_id": ticket_id or None,
            "turns": turn_records,
            "turn_timings": turn_timings,
            "latency_summary": analysis.get("latency_summary", {}),
            "conversational_1call_p50_ms": _pct(conv_e2e, 50.0),
            "factual_2call_p50_ms": _pct(fact_e2e, 50.0),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark SkyNet LLM, TTS, and live WebSocket E2E latency.")
    parser.add_argument("--bench-tts", action="store_true", help="Benchmark ElevenLabs turbo vs flash TTFB.")
    parser.add_argument("--live-e2e", action="store_true", help="Run live 5-turn WebSocket E2E test with turn_timing.")
    parser.add_argument("--model", type=str, default="", help="Override LLM model for --live-e2e.")
    parser.add_argument("--tier", type=str, default="priority", help="service_tier for --live-e2e.")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional JSON output path.")
    args = parser.parse_args()

    cfg = AppSettings.from_env(env_file=REPO_ROOT / ".env")

    if args.bench_tts:
        if not cfg.elevenlabs_api_key:
            print("ERROR: ELEVENLABS_API_KEY not configured", file=sys.stderr)
            return 1
        tts_res = asyncio.run(benchmark_tts(cfg.elevenlabs_api_key, cfg.elevenlabs_voice_id))
        print(json.dumps({"tts_benchmark": tts_res}, ensure_ascii=False, indent=2))
        if args.json_out:
            args.json_out.write_text(json.dumps(tts_res, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0

    if args.live_e2e:
        if not cfg.llm_api_key:
            print("ERROR: LLM_API_KEY not configured", file=sys.stderr)
            return 1
        live_res = asyncio.run(run_live_e2e(cfg, model_override=args.model, service_tier=args.tier))
        print(json.dumps(live_res, ensure_ascii=False, indent=2))
        if args.json_out:
            args.json_out.write_text(json.dumps(live_res, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0

    if not cfg.llm_api_key:
        print("ERROR: LLM_API_KEY not configured", file=sys.stderr)
        return 1

    models: list[tuple[str, str, str, str, str]] = [
        ("gpt-4.1-mini (default)", "gpt-4.1-mini", "", "", ""),
        ("gpt-4.1-mini (priority)", "gpt-4.1-mini", "priority", "", ""),
        ("gpt-4.1-nano (priority)", "gpt-4.1-nano", "priority", "", ""),
        ("gpt-5.4-mini (priority, none)", "gpt-5.4-mini", "priority", "", ""),
        ("gpt-5.4-nano (priority, none)", "gpt-5.4-nano", "priority", "", ""),
    ]
    xai_key = ""
    if cfg.llm_fallback_api_key and "api.x.ai" in cfg.llm_fallback_base_url:
        xai_key = cfg.llm_fallback_api_key
        models.append((
            f"xai:{cfg.llm_fallback_model or 'grok-3-mini-fast'}",
            cfg.llm_fallback_model or "grok-3-mini-fast",
            "",
            cfg.llm_fallback_base_url,
            xai_key,
        ))
    elif "api.x.ai" in cfg.llm_base_url:
        xai_key = cfg.llm_api_key
    else:
        print("Note: xAI fast skipped (no xAI API key configured in .env).")

    results = asyncio.run(benchmark_llm_models(models, api_key=cfg.llm_api_key, base_url=cfg.llm_base_url))
    print(json.dumps({"llm_benchmark": results}, ensure_ascii=False, indent=2))
    if args.json_out:
        args.json_out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
