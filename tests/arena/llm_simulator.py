"""Client persona simulator (offline replay + optional live LLM) and Slide 5 Before/After proof."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
from typing import Any

import httpx

from contracts.schemas import (
    AgreementStatus,
    BuildingStatus,
    TicketType,
)
from dialog.auditor import PostCallAuditor
from dialog.engine import MarinaDialogEngine
from dialog.state import DialogRuntimeContext
from geo.spb_resolver import resolve_spb_address
from skynet_domain.catalog import SkyNetCatalog
from skynet_domain.coverage import CoverageService
from skynet_domain.recommender import recommend
from skynet_domain.storage import SkyNetStorage


async def simulate_persona_dialog(
    engine: MarinaDialogEngine,
    *,
    session_id: str,
    persona_goal: str,
    max_turns: int = 5,
    api_key: str = "",
    base_url: str = "https://api.openai.com/v1",
    model: str = "gpt-4.1-mini",
) -> list[dict[str, str]]:
    """Run an adaptive multi-turn client simulator when an OpenAI-compatible key is available."""
    key = (api_key or os.getenv("LLM_API_KEY", "")).strip()
    if not key:
        raise RuntimeError("LLM_API_KEY is required for live simulate_persona_dialog")

    start = await engine.start_session(session_id, caller_id=f"sim-{session_id}")
    transcript: list[dict[str, str]] = [{"role": "assistant", "text": start.reply_text}]
    url = f"{base_url.rstrip('/')}/chat/completions"

    async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
        for _ in range(max_turns):
            prompt = (
                "Ты играешь роль живого клиента SkyNet в Санкт-Петербурге (1 короткая реплика на русском). "
                f"Твоя цель: {persona_goal}\n"
                f"Последний ответ консультанта: {transcript[-1]['text']}"
            )
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 90,
                    "temperature": 0.4,
                },
            )
            resp.raise_for_status()
            user_text = resp.json()["choices"][0]["message"]["content"].strip()
            transcript.append({"role": "user", "text": user_text})
            res = await engine.process_turn(session_id, user_text)
            transcript.append({"role": "assistant", "text": res.reply_text})
            if res.should_end_call:
                break

    return transcript


async def run_slide5_before_after_case() -> dict[str, Any]:
    """Reproduce the exact Slide 5 Before/After case on Scenario 2 ('Переезжаю во второй корпус!')."""
    turns = [
        "Здравствуйте, хотим интернет на Парашютную улицу, дом восемнадцать, корпус один, работаем из дома вдвоём.",
        "Секунду, это я сейчас тут живу. Переезжаю во второй корпус!",
        "Да, оформите запрос на проверку адреса, меня зовут Илья Петров, телефон +79994445566.",
    ]

    catalog = SkyNetCatalog()
    coverage = CoverageService()
    auditor = PostCallAuditor()

    with tempfile.TemporaryDirectory() as tmp:
        storage = SkyNetStorage(Path(tmp) / "slide5.sqlite3")
        try:
            # --- BEFORE: Naive baseline where oral corpus-only update is missed & verified stays True ---
            before_ctx = DialogRuntimeContext(
                state=await _init_before_state(turns[0], coverage, catalog),
            )
            before_ctx.add_user_turn(turns[0])
            before_ctx.add_assistant_turn(
                "Дом Парашютная улица, д. 18, корп. 1 подключён. Подойдёт «Хочу СкайНэт 400» — 575 ₽/мес, после акции от 850 ₽/мес."
            )
            # Turn 2: naive baseline fails to extract "во второй корпус" without street name and keeps corp. 1 READY!
            before_ctx.add_user_turn(turns[1])
            before_ctx.add_assistant_turn(
                "Хорошо, всё в силе по вашему адресу Парашютная улица, д. 18, корп. 1 — оформляем заявку?"
            )
            # Turn 3: naive baseline creates wrong ORDER ticket on corpus 1 instead of ADDRESS_CHECK on corpus 2!
            before_ctx.add_user_turn(turns[2])
            before_ticket = storage.create_ticket(
                ticket_type=TicketType.ORDER,
                agreement_status=AgreementStatus.CONDITIONS_AGREED,
                session_id="slide5-before",
                caller_id="+79994445566",
                address=before_ctx.state.address,
                needs_summary="2 чел., работа из дома",
                order_fields=before_ctx.state.order_fields,
            )
            before_ctx.state.ticket_id = before_ticket.ticket_id
            before_ctx.state.conditions_confirmed = True
            # Force the realistic defect in state vs actual user intent (corpus stayed 1 instead of 2)
            # Also audit evaluates ticket vs real user destination (UNKNOWN corpus 2):
            real_dest_addr, _ = coverage.check_address("Парашютная улица, д. 18, корп. 2")
            before_audit_ctx = DialogRuntimeContext(state=before_ctx.state.model_copy(deep=True))
            before_audit_ctx.transcript = list(before_ctx.transcript)
            before_audit_ctx.state.address = real_dest_addr  # real target is UNKNOWN corpus 2
            before_audit_ctx.state.conditions_confirmed = False  # user asked for address check, NOT order!
            before_audit = auditor.audit(before_audit_ctx, catalog, before_ticket)

            # --- AFTER: Current MarinaDialogEngine with extract_corpus_only_update + apply_address_update ---
            engine = MarinaDialogEngine(catalog=catalog, coverage=coverage, storage=storage)
            await engine.start_session("slide5-after", caller_id="+79994445566")
            after_turns_log: list[dict[str, str]] = []
            last_res = None
            for t in turns:
                last_res = await engine.process_turn("slide5-after", t, deliver_immediately=True)
                after_turns_log.append({"user": t, "assistant": last_res.reply_text})

            assert last_res is not None and last_res.ticket is not None and last_res.audit is not None
            return {
                "scenario": "Сценарий 2 ТЗ — Смена корпуса в середине диалога",
                "user_turns": turns,
                "before": {
                    "address_label": before_ticket.address.normalized_label,
                    "corpus": before_ticket.address.corpus,
                    "ticket_type": before_ticket.ticket_type.value,
                    "agreement_status": before_ticket.agreement_status.value,
                    "agent_reply_on_turn2": before_ctx.transcript[3].text,
                    "audit_score": before_audit.score,
                    "passed": before_audit.passed_all_critical,
                    "failed_checks": [c.code for c in before_audit.checks if not c.passed],
                },
                "after": {
                    "address_label": last_res.ticket.address.normalized_label,
                    "corpus": last_res.ticket.address.corpus,
                    "verified": last_res.state.address.verified,
                    "building_status": last_res.state.address.status.value,
                    "ticket_id": last_res.ticket.ticket_id,
                    "ticket_type": last_res.ticket.ticket_type.value,
                    "agreement_status": last_res.ticket.agreement_status.value,
                    "agent_reply_on_turn2": after_turns_log[1]["assistant"],
                    "agent_reply_on_turn3": after_turns_log[2]["assistant"],
                    "audit_score": last_res.audit.score,
                    "passed": last_res.audit.passed_all_critical,
                    "failed_checks": [c.code for c in last_res.audit.checks if not c.passed],
                },
            }
        finally:
            storage.close()


async def _init_before_state(first_turn: str, coverage: CoverageService, catalog: SkyNetCatalog):
    from contracts.schemas import ConsultState, CustomerNeeds, DialogNode

    parsed = resolve_spb_address(first_turn)
    addr, cov = coverage.check_address(parsed)
    needs = CustomerNeeds(people_count=2, work_from_home=True, simultaneous_calls=2)
    bundle = recommend(needs, cov, catalog)
    state = ConsultState(
        session_id="slide5-before",
        caller_id="+79994445566",
        node=DialogNode.REFINE_AND_OBJECTIONS,
        address=addr,
        coverage=cov,
        needs=needs,
        recommendations=bundle,
        post_promo_explained=True,
    )
    if bundle.top_tariffs:
        state.order_fields.selected_tariff_id = bundle.top_tariffs[0].tariff_id
    return state
