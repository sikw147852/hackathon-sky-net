"""Integration tests for MarinaDialogEngine, Session Resume, non-connection routing, and PostCallAuditor."""
from __future__ import annotations

import asyncio

from contracts.schemas import (
    AgreementStatus,
    BuildingStatus,
    IntentType,
    TicketType,
)
from dialog.auditor import PostCallAuditor
from dialog.engine import MarinaDialogEngine
from dialog.state import DialogRuntimeContext
from skynet_domain.catalog import SkyNetCatalog
from skynet_domain.storage import SkyNetStorage


def test_full_scenario_1_and_auditor_100(tmp_path):
    async def _run():
        storage = SkyNetStorage(tmp_path / "dialog1.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            start = await engine.start_session("s1", caller_id="c1")
            assert "Марина" in start.reply_text

            r1 = await engine.process_turn(
                "s1",
                "Здравствуйте! Хотим интернет на Комендантском проспекте, дом 17 корпус 1. Работаем из дома вдвоём, одновременные созвоны.",
                deliver_immediately=True,
            )
            assert r1.state.address.status == BuildingStatus.READY
            assert r1.state.recommendations is not None
            assert r1.state.recommendations.top_tariffs[0].tariff_id == "hochu_400"
            assert "после акции" in r1.reply_text.casefold()

            r2 = await engine.process_turn(
                "s1",
                "А когда акция закончится, сколько мы будем платить? Хотим после акции до 800 рублей в месяц.",
                deliver_immediately=True,
            )
            assert r2.state.recommendations is not None
            assert r2.state.recommendations.top_tariffs[0].tariff_id == "hochu_100"

            r3 = await engine.process_turn(
                "s1",
                "Хорошо, подходит за 700 по абонементу, оформляйте! Завтра днём, меня зовут Анна Иванова, телефон +79991112233.",
                deliver_immediately=True,
            )
            assert r3.should_end_call is True
            assert r3.ticket is not None
            assert r3.ticket.ticket_type == TicketType.ORDER
            assert r3.ticket.agreement_status == AgreementStatus.CONDITIONS_AGREED
            assert r3.audit is not None
            assert r3.audit.passed_all_critical is True
            assert r3.audit.score >= 90
        finally:
            storage.close()

    asyncio.run(_run())


def test_full_scenario_2_corpus_switch_and_session_resume(tmp_path):
    async def _run():
        storage = SkyNetStorage(tmp_path / "dialog2.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("s2-a", caller_id="caller-resume")
            r1 = await engine.process_turn(
                "s2-a",
                "Хотим интернет на Парашютную улицу, дом восемнадцать корпус один, работаем из дома вдвоём.",
                deliver_immediately=True,
            )
            assert r1.state.address.verified is True
            await engine.simulate_drop("s2-a")

            # Caller reconnects within 30 minutes -> resumes instead of restarting from scratch
            engine2 = MarinaDialogEngine(storage=storage)
            resumed = await engine2.start_session("s2-b", caller_id="caller-resume")
            assert resumed.resumed_from_checkpoint is True
            assert "Парашютная" in resumed.reply_text

            r_yes = await engine2.process_turn("s2-b", "Да, продолжим.", deliver_immediately=True)
            assert r_yes.resumed_from_checkpoint is True

            # Corpus switch -> must reset verified & route to ADDRESS_CHECK
            r_switch = await engine2.process_turn(
                "s2-b",
                "Секунду, это я сейчас тут живу. Переезжаю во второй корпус!",
                deliver_immediately=True,
            )
            assert r_switch.state.address.corpus == "2"
            assert r_switch.state.address.verified is False
            assert r_switch.state.address.status == BuildingStatus.UNKNOWN

            r_fin = await engine2.process_turn(
                "s2-b",
                "Да, оформляйте запрос на проверку адреса, меня зовут Илья Петров, телефон +79994445566.",
                deliver_immediately=True,
            )
            assert r_fin.ticket is not None
            assert r_fin.ticket.ticket_type == TicketType.ADDRESS_CHECK
            assert r_fin.ticket.agreement_status == AgreementStatus.TECH_CHECK_REQUIRED
            assert r_fin.audit is not None and r_fin.audit.passed_all_critical is True
        finally:
            storage.close()

    asyncio.run(_run())


def test_auditor_catches_hallucinated_price_and_jargon(tmp_path):
    from contracts.schemas import AddressInfo, ConsultState

    catalog = SkyNetCatalog()
    auditor = PostCallAuditor()
    ctx = DialogRuntimeContext(
        state=ConsultState(
            session_id="bad-call",
            address=AddressInfo(street="Садовая улица", house="129", status=BuildingStatus.READY, verified=True),
        )
    )
    ctx.add_assistant_turn("Возьмите Cudy WR3000 за 9999 рублей в месяц.")
    report = auditor.audit(ctx, catalog, ticket=None)
    assert report.passed_all_critical is False
    assert report.score < 80
    codes = {c.code: c.passed for c in report.checks}
    assert codes["NO_HALLUCINATED_PRICES"] is False
    assert codes["NO_TECH_JARGON_OR_CLICHES"] is False
    assert codes["POST_PROMO_DISCLOSED"] is False


def test_address_change_after_unknown_and_decline(tmp_path):
    async def _run():
        storage = SkyNetStorage(tmp_path / "addr_change.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("s-addr", caller_id="c-addr")
            r1 = await engine.process_turn("s-addr", "Парашютная улица, дом 1")
            assert r1.state.address.status == BuildingStatus.UNKNOWN

            r2 = await engine.process_turn("s-addr", "Нет, не надо")
            assert r2.ticket is None
            assert "не буду" in r2.reply_text.casefold()

            r3 = await engine.process_turn("s-addr", "У меня другой адрес.")
            assert r3.state.address.street == ""
            assert r3.state.coverage is None
            assert r3.state.node.value == "ADDRESS_CHECK"

            r4 = await engine.process_turn("s-addr", "Комендантский проспект 17 корпус 1")
            assert r4.state.address.status == BuildingStatus.READY
            assert r4.state.address.verified is True
        finally:
            storage.close()

    asyncio.run(_run())


def test_live_llm_used_on_all_post_greeting_turns_and_guardrails(tmp_path):
    from contracts.schemas import ExtractedTurn
    from dialog.flows import is_static_phrase
    from dialog.llm_client import OpenAICompatibleExtractor, heuristic_extract

    class FakeLiveExtractor(OpenAICompatibleExtractor):
        def __init__(self):
            super().__init__(api_key="fake-key", model="fake-gpt")
            self.extract_calls = 0
            self.reply_calls = 0

        async def __call__(self, user_text, state, recent_turns, **kwargs):
            self.extract_calls += 1
            ext = heuristic_extract(user_text, state)
            low = user_text.casefold()
            if "другой адрес" in low:
                ext.address_rejected = True
                ext.reply = "Конечно, давайте проверим другой адрес — назовите улицу и дом."
            elif "какой адрес" in low:
                ext.reply = "У меня записан Комендантский проспект, дом 17, корпус 1. Всё верно?"
            elif "роутер" in low:
                ext.reply = "Если роутеру около пяти лет, он может не вытянуть 400 мегабит — наш гигабитный стоит 3500 рублей или техник настроит ваш бесплатно."
            elif "плохой цены" in low:
                ext.reply = "Возьмите тариф за 9999 рублей или WR3000."
            return ext

        async def generate_reply(self, *, user_text, state, recent_turns, grounded_context, draft_reply, avoid_opener="", last_assistant_reply=""):
            self.reply_calls += 1
            if "другой тест ты" in user_text.casefold():
                return "Назови ты адрес для подключения."
            if state.ticket_id and grounded_context.get("ticket"):
                tid = grounded_context["ticket"]["ticket_id"]
                return f"Всё оформила, номер заявки {tid}. Мастеру потребуется ваш паспорт и пополнение кабинета, наличные он не берёт."
            if grounded_context.get("required_action") == "ask_contacts":
                return "Отлично, вариант фиксирую. Назовите, пожалуйста, ваше имя и контактный телефон для заявки?"
            if "роутер" in user_text.casefold():
                return "Старый пятилетний роутер может урезать скорость 400 мегабит. Можете взять наш универсальный гигабитный за 3500 рублей — он останется у вас навсегда."
            if state.recommendations and state.recommendations.top_tariffs:
                t = state.recommendations.top_tariffs[0]
                return (
                    f"По вашим задачам отлично встанет «{t.name}» за {t.price.promo_monthly_rub} рублей на старте. "
                    f"После акции стоимость составит {t.price.post_promo_monthly_rub} рублей помесячно или от {t.price.post_promo_365d_monthly_rub} рублей по абонементу. "
                    "Роутер у вас свой или нужен от нас?"
                )
            if state.address.status == BuildingStatus.UNKNOWN:
                return f"Проверила {state.address.normalized_label} — в текущей базе его пока нет. Могу передать запрос на техпроверку или посмотрим другой дом?"
            if state.address.status == BuildingStatus.READY:
                return f"Дом {state.address.normalized_label} подключён. Сколько человек и устройств обычно в сети?"
            return f"Подскажите улицу и номер дома, чтобы я проверила возможность подключения."

    async def _run():
        storage = SkyNetStorage(tmp_path / "live_llm.sqlite3")
        ext = FakeLiveExtractor()
        engine = MarinaDialogEngine(storage=storage, extractor=ext)
        try:
            start = await engine.start_session("s-llm", caller_id="c-llm")
            assert "Марина" in start.reply_text

            # 1) UNKNOWN address uses live LLM reply, not static script
            r1 = await engine.process_turn("s-llm", "Парашютная улица, дом 1", deliver_immediately=True)
            assert not is_static_phrase(r1.reply_text)
            assert engine.get_context("s-llm").last_reply_source == "reply_generator"

            # 2) Address reset uses 1-call fast path (no 2nd generate_reply call!)
            prev_reply_calls = ext.reply_calls
            r2 = await engine.process_turn("s-llm", "У меня другой адрес.", deliver_immediately=True)
            assert r2.state.address.street == ""
            assert ext.reply_calls == prev_reply_calls
            assert engine.get_context("s-llm").last_reply_source == "extractor_fast_path"

            # 3) READY address uses live LLM reply
            r3 = await engine.process_turn("s-llm", "Комендантский проспект 17 корпус 1", deliver_immediately=True)
            assert r3.state.address.status == BuildingStatus.READY
            assert "подключён" in r3.reply_text.casefold()
            assert not is_static_phrase(r3.reply_text)

            # 4) Tariff pitch uses live LLM reply with post-promo
            r4 = await engine.process_turn("s-llm", "Работаем вдвоём из дома на созвонах", deliver_immediately=True)
            assert "после акции" in r4.reply_text.casefold()
            assert r4.state.post_promo_explained is True

            # 5) Follow-up router question answers via 1-call fast path WITHOUT repeating full post-promo text
            r5 = await engine.process_turn("s-llm", "А свой роутер подойдёт? Ему 5 лет.", deliver_immediately=True)
            assert "3500" in r5.reply_text
            assert engine.get_context("s-llm").last_reply_source == "extractor_fast_path"

            # 5b) Pure conversational question ("Какой адрес вы записали?") uses 1-call fast path
            prev_reply_calls = ext.reply_calls
            r5b = await engine.process_turn("s-llm", "Какой адрес вы записали?", deliver_immediately=True)
            assert "комендантский" in r5b.reply_text.casefold()
            assert ext.reply_calls == prev_reply_calls
            assert engine.get_context("s-llm").last_reply_source == "extractor_fast_path"

            # 6) Guardrail rejects ungrounded price / WR3000 and falls back safely
            ctx = engine.get_context("s-llm")
            ok_bad, reason = engine._check_grounded_reply(
                "Возьмите Cudy WR3000 за 9999 рублей.",
                r5.state,
                None,
                ctx=ctx,
            )
            assert ok_bad is False
            assert reason in ("banned_model_code", "ungrounded_price")

            ok_ty, reason_ty = engine._check_grounded_reply(
                "Назови ты свой номер квартиры.",
                r5.state,
                None,
                ctx=ctx,
            )
            assert ok_ty is False
            assert reason_ty == "informal_ty"

            # 7) Explicit submit without contacts confirms offer and asks contacts instead of creating empty ticket
            r6 = await engine.process_turn(
                "s-llm",
                "Да, подходит, оформляйте!",
                deliver_immediately=True,
            )
            assert r6.ticket is None
            assert r6.state.conditions_confirmed is True
            assert "телефон" in r6.reply_text.casefold()

            # 8) Providing contacts creates ticket via live LLM reply with ticket_id + arrival memo
            r7 = await engine.process_turn(
                "s-llm",
                "Анна Иванова, 5 этаж, кв 42, +79991112233, завтра днём.",
                deliver_immediately=True,
            )
            assert r7.ticket is not None
            assert r7.ticket.ticket_id in r7.reply_text
            assert engine.get_context("s-llm").last_reply_source == "reply_generator"
            assert r7.audit is not None and r7.audit.score == 100

            # 9) Follow-up installer details update the SAME ticket without creating a duplicate!
            r8 = await engine.process_turn(
                "s-llm",
                "Позвонить за час до приезда.",
                deliver_immediately=True,
            )
            assert r8.ticket is not None
            assert r8.ticket.ticket_id == r7.ticket.ticket_id
            assert r8.ticket.order_fields.first_name == "Анна"
            assert r8.ticket.order_fields.phone == "+79991112233"
        finally:
            storage.close()

    asyncio.run(_run())


def test_connection_check_allo_and_resume_grammar_and_empty_checkpoint(tmp_path):
    from contracts.schemas import ConsultState
    from dialog.flows import build_resume_greeting

    # Empty address resume greeting never says "по адресу вашему адресу"
    empty_state = ConsultState(session_id="empty-res")
    greeting = build_resume_greeting(empty_state)
    assert "вашему адресу" not in greeting.casefold()

    async def _run():
        storage = SkyNetStorage(tmp_path / "resume_guard.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            # Drop immediately without address or needs -> must NOT create resumable checkpoint
            await engine.start_session("s-empty-drop", caller_id="+79990009988")
            await engine.simulate_drop("s-empty-drop")
            engine2 = MarinaDialogEngine(storage=storage)
            fresh = await engine2.start_session("s-next", caller_id="+79990009988")
            assert fresh.resumed_from_checkpoint is False

            # Mid-call connection check does not mutate address or create ticket
            r1 = await engine2.process_turn("s-next", "Комендантский проспект 17 корпус 1")
            assert r1.state.address.verified is True
            r_allo = await engine2.process_turn("s-next", "Алло, слышно меня?")
            assert r_allo.ticket is None
            assert r_allo.state.address.verified is True
            assert "слышу" in r_allo.reply_text.casefold()
        finally:
            storage.close()

    asyncio.run(_run())


def test_regression_call_undelivered_tariff_and_da_vse_verno(tmp_path):
    """Reproduce call 20261128_192819_6bd864d2d6: suppressed tariff + fast-path leak + 'Да-да, всё верно'."""
    from dialog.llm_client import OpenAICompatibleExtractor, heuristic_extract

    class BadFastPathExtractor(OpenAICompatibleExtractor):
        def __init__(self):
            super().__init__(api_key="fake-key", model="fake-gpt")

        async def __call__(self, user_text, state, recent_turns, **kwargs):
            ext = heuristic_extract(user_text, state)
            low = user_text.casefold()
            if "фильмы иногда смотрим" in low:
                ext.reply = "У вас двое, вы работаете из дома, и иногда смотрите фильмы. Это поможет подобрать подходящий тариф."
            elif "всё верно" in low or "все верно" in low:
                ext.confirm_order = True
            return ext

        async def generate_reply(self, *, user_text, state, recent_turns, grounded_context, draft_reply, avoid_opener="", last_assistant_reply=""):
            return draft_reply

    async def _run():
        storage = SkyNetStorage(tmp_path / "regress.sqlite3")
        engine = MarinaDialogEngine(storage=storage, extractor=BadFastPathExtractor())
        try:
            await engine.start_session("s-reg", caller_id="c-reg")
            r_addr = await engine.process_turn("s-reg", "Комендантский проспект, 31, корпус 1, квартира 56.")
            assert r_addr.state.address.status == BuildingStatus.READY
            engine.mark_reply_delivered("s-reg", r_addr.reply_text, 1.0)

            # Needs turn generates tariff pitch, then browser overlap suppresses it before TTS
            r_needs = await engine.process_turn(
                "s-reg",
                "Ну, у меня обычно два человека: я и девушка. Я дома работаю, я айтишник.",
            )
            ctx = engine.get_context("s-reg")
            assert ctx is not None
            assert ctx.pending_offer is not None and ctx.pending_offer.delivered is False
            assert engine.rollback_unspoken_reply("s-reg", r_needs.reply_text) is True
            assert ctx.presented_tariffs is False
            assert r_needs.state.post_promo_explained is False

            # Follow-up without new facts MUST NOT take fast path; must pitch tariff + post-promo + '?'
            r_follow = await engine.process_turn("s-reg", "Вот. Ну, фильмы иногда смотрим.")
            assert ctx.last_reply_source != "extractor_fast_path"
            assert r_follow.ticket is None
            assert "400" in r_follow.reply_text
            assert "после акции" in r_follow.reply_text.casefold()
            assert "?" in r_follow.reply_text
            assert ctx.pending_offer is not None and ctx.pending_offer.delivered is False

            # Even if THAT tariff reply wasn't delivered yet, "Да-да, всё верно" MUST NOT create a ticket!
            r_verno = await engine.process_turn(
                "s-reg",
                "Да-да, всё верно. У меня столько людей дома, и я это делаю.",
            )
            assert r_verno.ticket is None
            assert r_verno.state.conditions_confirmed is False
            assert "400" in r_verno.reply_text
            assert "после акции" in r_verno.reply_text.casefold()

            # Once tariff reply IS delivered (heard_ratio >= 0.8), explicit submit asks contacts first
            engine.mark_reply_delivered("s-reg", r_verno.reply_text, 0.9)
            r_sub = await engine.process_turn("s-reg", "Хорошо, оформляйте!")
            assert r_sub.ticket is None
            assert r_sub.state.conditions_confirmed is True
            engine.mark_reply_delivered("s-reg", r_sub.reply_text, 1.0)

            # Contacts complete the ORDER with audit=100
            r_done = await engine.process_turn("s-reg", "Ростислав, +79991112233", deliver_immediately=True)
            assert r_done.ticket is not None
            assert r_done.ticket.ticket_type == TicketType.ORDER
            assert r_done.audit is not None and r_done.audit.score == 100
        finally:
            storage.close()

    asyncio.run(_run())


def test_explicit_submit_without_phone_asks_contacts_and_heard_ratio_gate(tmp_path):
    async def _run():
        storage = SkyNetStorage(tmp_path / "contacts_gate.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("s-cg", caller_id="c-cg")
            r1 = await engine.process_turn(
                "s-cg",
                "Комендантский проспект, 17 корпус 1, живу 1 человек, фильмы и работа.",
            )
            # Low heard_ratio (< 0.8) does NOT mark offer delivered -> blocks confirmation even with contacts
            engine.mark_reply_delivered("s-cg", r1.reply_text, 0.5)
            ctx = engine.get_context("s-cg")
            assert ctx is not None and ctx.pending_offer is not None
            assert ctx.pending_offer.delivered is False

            r_blocked = await engine.process_turn("s-cg", "Оформляйте, пожалуйста!")
            assert r_blocked.ticket is None
            assert r_blocked.state.conditions_confirmed is False

            # Deliver with heard_ratio >= 0.8
            engine.mark_reply_delivered("s-cg", r_blocked.reply_text, 0.85)
            assert ctx.pending_offer is not None and ctx.pending_offer.delivered is True

            # Explicit submit with name only (no phone) -> asks for phone, does not create ticket
            r_no_phone = await engine.process_turn(
                "s-cg",
                "Оформляйте, меня зовут Иван",
                deliver_immediately=True,
            )
            assert r_no_phone.ticket is None
            assert r_no_phone.state.conditions_confirmed is True
            assert "телефон" in r_no_phone.reply_text.casefold()

            r_ok = await engine.process_turn("s-cg", "+79991112233", deliver_immediately=True)
            assert r_ok.ticket is not None
            assert r_ok.ticket.ticket_type == TicketType.ORDER

            # ADDRESS_CHECK also requires name + phone
            await engine.start_session("s-chk", caller_id="c-chk")
            await engine.process_turn("s-chk", "Невский проспект, дом 999", deliver_immediately=True)
            r_chk_no_name = await engine.process_turn(
                "s-chk",
                "Да, оформляйте проверку, +79991112233",
                deliver_immediately=True,
            )
            assert r_chk_no_name.ticket is None
            assert r_chk_no_name.state.conditions_confirmed is True
            assert "имя" in r_chk_no_name.reply_text.casefold()

            r_chk_ok = await engine.process_turn("s-chk", "Меня зовут Елена", deliver_immediately=True)
            assert r_chk_ok.ticket is not None
            assert r_chk_ok.ticket.ticket_type == TicketType.ADDRESS_CHECK
        finally:
            storage.close()

    asyncio.run(_run())


def test_resume_noisy_answer_reprompts_and_davay_snachala_resets(tmp_path):
    from contracts.schemas import DialogNode

    async def _run():
        storage = SkyNetStorage(tmp_path / "resume_noise.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("s-old", caller_id="+79995550000")
            await engine.process_turn(
                "s-old",
                "Комендантский проспект, 17 корпус 1, работаем из дома вдвоём.",
                deliver_immediately=True,
            )
            await engine.simulate_drop("s-old")

            engine2 = MarinaDialogEngine(storage=storage)
            res = await engine2.start_session("s-new", caller_id="+79995550000")
            assert res.resumed_from_checkpoint is True
            ctx2 = engine2.get_context("s-new")
            assert ctx2 is not None and ctx2.awaiting_resume_confirmation is True

            # Noisy/unrecognized STT -> keeps awaiting_resume_confirmation=True and reprompts
            r_noise = await engine2.process_turn("s-new", "лопты.")
            assert r_noise.ticket is None
            assert ctx2.awaiting_resume_confirmation is True
            assert r_noise.state.address.street == "Комендантский проспект"
            assert "продолжим" in r_noise.reply_text.casefold()

            # "Не-не, давай сначала." -> full clean reset & marks checkpoint completed
            r_reset = await engine2.process_turn("s-new", "Не-не, давай сначала.", deliver_immediately=True)
            assert ctx2.awaiting_resume_confirmation is False
            assert r_reset.resumed_from_checkpoint is False
            assert r_reset.state.address.street == ""
            assert r_reset.state.coverage is None
            assert r_reset.state.recommendations is None
            assert r_reset.state.node == DialogNode.ADDRESS_CHECK

            # Subsequent call with same caller_id does NOT resurrect old checkpoint
            engine3 = MarinaDialogEngine(storage=storage)
            fresh = await engine3.start_session("s-third", caller_id="+79995550000")
            assert fresh.resumed_from_checkpoint is False

            # Mid-conversation "Давайте заново" outside resume also resets cleanly
            await engine3.process_turn("s-third", "Садовая улица, дом 129", deliver_immediately=True)
            r_mid_reset = await engine3.process_turn("s-third", "Давайте заново", deliver_immediately=True)
            assert r_mid_reset.state.address.street == ""
            assert r_mid_reset.state.coverage is None
            assert r_mid_reset.state.node == DialogNode.ADDRESS_CHECK
        finally:
            storage.close()

    asyncio.run(_run())


def test_engine_snapshot_restore_and_pre_extracted(tmp_path):
    from contracts.schemas import ExtractedTurn
    from dialog.llm_client import OpenAICompatibleExtractor, heuristic_extract

    class CountingExtractor(OpenAICompatibleExtractor):
        def __init__(self):
            super().__init__(api_key="", model="offline")
            self.calls = 0

        async def __call__(self, user_text, state, recent_turns, **kwargs):
            self.calls += 1
            return heuristic_extract(user_text, state)

    async def _run():
        storage = SkyNetStorage(tmp_path / "snap.sqlite3")
        ext = CountingExtractor()
        engine = MarinaDialogEngine(storage=storage, extractor=ext)
        try:
            await engine.start_session("s-snap", caller_id="c-snap")
            pre = ExtractedTurn(
                raw_address="Комендантский проспект, 17 корпус 1",
                people_count=2,
                work_from_home=True,
            )
            r1 = await engine.process_turn("s-snap", "любой текст", pre_extracted=pre)
            assert ext.calls == 0
            assert r1.state.address.verified is True
            assert r1.state.recommendations is not None

            snap = engine.snapshot_session("s-snap")
            assert snap is not None

            # Mutate live session, then restore snapshot
            await engine.process_turn("s-snap", "У меня другой адрес.")
            assert engine.get_context("s-snap").state.address.street == ""

            engine.restore_session("s-snap", snap)
            restored_ctx = engine.get_context("s-snap")
            assert restored_ctx is not None
            assert restored_ctx.state.address.street == "Комендантский проспект"
            assert restored_ctx.pending_offer is not None
        finally:
            storage.close()

    asyncio.run(_run())


def test_spoken_word_budgets_and_node_scoped_extractor_prompt(tmp_path):
    from contracts.schemas import AddressInfo, ConsultState, DialogNode
    from dialog.prompts import EXTRACTOR_SYSTEM_PROMPT, build_extractor_system_prompt, spoken_budget_ok

    assert spoken_budget_ok("Хорошо, назовите улицу и номер дома.", "default") == (True, "")
    assert spoken_budget_ok(" ".join(["слово"] * 23), "default")[0] is False
    assert spoken_budget_ok(" ".join(["слово"] * 40), "tariff_pitch") == (True, "")
    assert spoken_budget_ok(" ".join(["слово"] * 41), "tariff_pitch")[0] is False
    assert spoken_budget_ok(" ".join(["слово"] * 30), "closing") == (True, "")
    assert spoken_budget_ok(" ".join(["слово"] * 31), "closing")[0] is False
    assert spoken_budget_ok(" ".join(["слово"] * 18), "side") == (True, "")
    assert spoken_budget_ok(" ".join(["слово"] * 19), "side")[0] is False

    # Node-scoped extractor prompt stays compact across all dialog nodes
    for node in DialogNode:
        prompt = build_extractor_system_prompt(node)
        assert len(prompt) < 3500
        assert "reply" in prompt
    assert len(EXTRACTOR_SYSTEM_PROMPT) < 1500

    storage = SkyNetStorage(tmp_path / "budget_check.sqlite3")
    try:
        engine = MarinaDialogEngine(storage=storage)
        state = ConsultState(
            session_id="s-budget",
            node=DialogNode.ADDRESS_CHECK,
            address=AddressInfo(street="Садовая улица", house="129", status=BuildingStatus.READY, verified=True),
        )
        ok_short, _ = engine._check_grounded_reply(
            "Садовая сто двадцать девять подключена. Сколько человек в сети?",
            state,
            None,
        )
        assert ok_short is True
        ok_long, reason_long = engine._check_grounded_reply(
            " ".join(["слово"] * 26),
            state,
            None,
        )
        assert ok_long is False
        assert reason_long.startswith("over_word_budget:default:")
    finally:
        storage.close()


def test_floor_and_flat_not_parsed_as_corpus_and_post_promo_clears_on_switch(tmp_path):
    from geo.spb_resolver import extract_corpus_only_update

    assert extract_corpus_only_update(
        "Давайте, подходит, оформляйте. Завтра днём, меня зовут Анна Иванова, этаж 5, квартира 42, телефон +79991112233."
    ) is None
    assert extract_corpus_only_update("Переезжаю во второй!") == "2"

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "floor_safe.sqlite3")
        try:
            engine = MarinaDialogEngine(storage=storage)
            await engine.start_session("s-floor", caller_id="c-floor")
            await engine.process_turn(
                "s-floor",
                "Комендантский проспект, д. 17, корп. 1, работаем из дома вдвоём.",
                deliver_immediately=True,
            )
            r_conf = await engine.process_turn(
                "s-floor",
                "Давайте, подходит, оформляйте. Завтра днём, меня зовут Анна Иванова, этаж 5, квартира 42, телефон +79991112233.",
                deliver_immediately=True,
            )
            assert r_conf.state.address.corpus == "1"
            assert r_conf.state.address.floor == 5
            assert r_conf.state.address.flat == "42"
            assert r_conf.ticket is not None and r_conf.ticket.ticket_id.startswith("SKY-")

            await engine.start_session("s-switch-clear", caller_id="c-switch-clear")
            await engine.process_turn(
                "s-switch-clear",
                "Парашютная 18 корпус 1, работаем из дома вдвоём.",
                deliver_immediately=True,
            )
            await engine.process_turn("s-switch-clear", "Подходит, оформляем.", deliver_immediately=True)
            assert engine.get_context("s-switch-clear").state.order_fields.post_promo_summary != ""
            r_moved = await engine.process_turn(
                "s-switch-clear",
                "Секунду, переезжаю во второй корпус.",
                deliver_immediately=True,
            )
            assert r_moved.state.address.corpus == "2"
            assert r_moved.state.order_fields.post_promo_summary == ""
            assert r_moved.state.post_promo_explained is False
        finally:
            storage.close()

    asyncio.run(_run())


def test_required_action_does_not_repeat_ask_router_after_asked(tmp_path):
    from dialog.flows import required_action

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "req_action.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("s-ra", caller_id="c-ra")
            r1 = await engine.process_turn(
                "s-ra",
                "Комендантский проспект, 17 корпус 1. Работаем из дома вдвоём.",
                deliver_immediately=True,
            )
            ctx = engine.get_context("s-ra")
            assert ctx is not None
            assert r1.state.order_fields.selected_tariff_id == "hochu_400"
            assert ctx.asked_router_question is True
            assert required_action(r1.state, ctx) == "confirm_offer"

            ctx.asked_router_question = False
            assert required_action(r1.state, ctx) == "ask_router"
        finally:
            storage.close()

    asyncio.run(_run())


def test_regression_call_abonement_and_expensive_objection_no_repeat(tmp_path):
    import re
    from dialog.llm_client import OpenAICompatibleExtractor, heuristic_extract
    from voice_core.normalizer import normalize_for_tts

    class FakeLiveAbonementExtractor(OpenAICompatibleExtractor):
        def __init__(self):
            super().__init__(api_key="fake-key", model="fake-gpt")
            self.seen_contexts: list[dict] = []

        async def __call__(self, user_text, state, recent_turns, **kwargs):
            ext = heuristic_extract(user_text, state)
            low = user_text.casefold()
            if "что за абонемент" in low and "дорого" in low:
                ext.asks_post_promo = True
                ext.reject_offer = True
                ext.reply = ""
            elif "что такое абонемент" in low:
                ext.asks_post_promo = True
                ext.reply = ""
            return ext

        async def generate_reply(
            self,
            *,
            user_text,
            state,
            recent_turns,
            grounded_context,
            draft_reply,
            avoid_opener="",
            last_assistant_reply="",
        ):
            self.seen_contexts.append(grounded_context)
            low = user_text.casefold()
            if "что за абонемент" in low and "дорого" in low:
                return (
                    "По абонементу вы оплачиваете сразу 3 месяца, полгода или год, тогда выходит от 850 рублей вместо 1700. "
                    "Либо есть Хочу СкайНэт 100: 325 рублей по акции и от 700 потом, хватит до 8 устройств. Какой вариант ближе?"
                )
            if "что такое абонемент" in low:
                return (
                    "Абонемент работает так: вы вносите оплату сразу за весь период в личном кабинете, "
                    "и за счёт этого месяц стоит почти вдвое дешевле. Срок потом можно поменять. Понятно объяснила?"
                )
            return draft_reply

    async def _run() -> None:
        # (a) Live LLM extractor path (must NOT fall back to missing_router_question and must NOT repeat)
        storage_live = SkyNetStorage(tmp_path / "abon_live.sqlite3")
        ext = FakeLiveAbonementExtractor()
        engine_live = MarinaDialogEngine(storage=storage_live, extractor=ext)
        try:
            await engine_live.start_session("s-ab-live", caller_id="c-ab-live")
            await engine_live.process_turn("s-ab-live", "Здравствуйте, девушка. Хочу интернет себе подключить.", deliver_immediately=True)
            await engine_live.process_turn("s-ab-live", "Комендантский проспект, дом 17 корпус 1.", deliver_immediately=True)
            r3 = await engine_live.process_turn(
                "s-ab-live",
                "Слушайте, вот мы живём вдвоём с девушкой, нам интернет нужен. Я работаю из дома, фильмы смотрим.",
                deliver_immediately=True,
            )
            assert "400" in r3.reply_text
            ctx = engine_live.get_context("s-ab-live")
            assert ctx is not None and ctx.asked_router_question is True

            r4 = await engine_live.process_turn(
                "s-ab-live",
                "Слушайте, а что за абонемент? И как-то 1 700 довольно дорого.",
                deliver_immediately=True,
            )
            assert ctx.last_reply_source == "reply_generator"
            assert ctx.last_reply_fallback_reason == ""
            assert "850" in r4.reply_text and "100" in r4.reply_text
            assert ctx.offered_cheaper_tariff_id == "hochu_100"
            gctx4 = ext.seen_contexts[-1]
            assert gctx4.get("cheaper_alternative", {}).get("name") == "Хочу СкайНэт 100"
            assert gctx4.get("router_already_asked") is True
            assert gctx4.get("is_consultative_branch") is True
            assert "abonement_guide" in gctx4

            r5 = await engine_live.process_turn(
                "s-ab-live",
                "А-а-а, слушайте, а расскажите, что такое абонемент?",
                deliver_immediately=True,
            )
            assert ctx.last_reply_source == "reply_generator"
            assert ctx.last_reply_fallback_reason == ""
            assert r5.reply_text != r4.reply_text
            assert "роутер" not in r5.reply_text.casefold()
        finally:
            storage_live.close()

        # (b) Offline deterministic path (must explain abonement + cheaper tariff + never repeat + pass TTS & Auditor)
        storage_off = SkyNetStorage(tmp_path / "abon_off.sqlite3")
        engine_off = MarinaDialogEngine(storage=storage_off)
        try:
            await engine_off.start_session("s-ab-off", caller_id="c-ab-off")
            await engine_off.process_turn("s-ab-off", "Здравствуйте, хочу интернет подключить.", deliver_immediately=True)
            await engine_off.process_turn("s-ab-off", "Комендантский проспект, дом 17 корпус 1.", deliver_immediately=True)
            r3_off = await engine_off.process_turn(
                "s-ab-off",
                "Живём вдвоём с девушкой, я работаю из дома, фильмы смотрим.",
                deliver_immediately=True,
            )
            r4_off = await engine_off.process_turn(
                "s-ab-off",
                "Слушайте, а что за абонемент? И как-то 1 700 довольно дорого.",
                deliver_immediately=True,
            )
            assert "850" in r4_off.reply_text
            assert "хочу скайнэт 100" in r4_off.reply_text.casefold()
            assert "325" in r4_off.reply_text and "700" in r4_off.reply_text

            r5_off = await engine_off.process_turn(
                "s-ab-off",
                "А расскажите, что такое абонемент?",
                deliver_immediately=True,
            )
            assert r5_off.reply_text != r4_off.reply_text
            assert "абонемент" in r5_off.reply_text.casefold() or "оплачиваете" in r5_off.reply_text.casefold()
            assert "роутер" not in r5_off.reply_text.casefold()

            r6_off = await engine_off.process_turn(
                "s-ab-off",
                "А расскажите подробнее, что такое абонемент?",
                deliver_immediately=True,
            )
            assert r6_off.reply_text != r5_off.reply_text

            for txt in (r3_off.reply_text, r4_off.reply_text, r5_off.reply_text, r6_off.reply_text):
                spoken = normalize_for_tts(txt, add_stress=False, tune_pauses=True)
                assert not re.search(r"\d", spoken), f"Unexpanded digit in {spoken!r}"

            ctx_off = engine_off.get_context("s-ab-off")
            assert ctx_off is not None
            audit = engine_off.auditor.audit(ctx_off, engine_off.catalog, ticket=None)
            assert audit.score == 100
        finally:
            storage_off.close()

    asyncio.run(_run())


def test_accepting_offered_cheaper_tariff_switches_without_pushback(tmp_path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "cheap_accept.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            # Variant A: caller picks "вариант подешевле" and submits immediately
            await engine.start_session("s-cw", caller_id="c-cw")
            await engine.process_turn(
                "s-cw",
                "Комендантский проспект, дом 17 корпус 1. Живём вдвоём с девушкой, я работаю из дома, смотрим кино.",
                deliver_immediately=True,
            )
            r_exp = await engine.process_turn(
                "s-cw",
                "Слушайте, а что за абонемент? И как-то 1 700 довольно дорого.",
                deliver_immediately=True,
            )
            assert engine.get_context("s-cw").offered_cheaper_tariff_id == "hochu_100"
            assert "100" in r_exp.reply_text

            r_done = await engine.process_turn(
                "s-cw",
                "Давайте тогда вариант подешевле, оформляем! Анна Иванова, +79991112233",
                deliver_immediately=True,
            )
            assert r_done.ticket is not None
            assert r_done.ticket.ticket_type == TicketType.ORDER
            assert r_done.state.order_fields.selected_tariff_id == "hochu_100"
            assert r_done.audit is not None and r_done.audit.score == 100

            # Variant B: caller names "Хочу СкайНэт 100" after it was offered -> no pushback "слабоват"
            await engine.start_session("s-cn", caller_id="c-cn")
            await engine.process_turn(
                "s-cn",
                "Комендантский проспект, дом 17 корпус 1. Живём вдвоём с девушкой, работаю из дома.",
                deliver_immediately=True,
            )
            await engine.process_turn(
                "s-cn",
                "Как-то 1 700 довольно дорого.",
                deliver_immediately=True,
            )
            r_pick = await engine.process_turn(
                "s-cn",
                "Давайте Хочу СкайНэт 100",
                deliver_immediately=True,
            )
            assert r_pick.state.order_fields.selected_tariff_id == "hochu_100"
            assert "слабоват" not in r_pick.reply_text.casefold()
            assert "хочу скайнэт 100" in r_pick.reply_text.casefold()

            r_fin = await engine.process_turn(
                "s-cn",
                "Да, оформляйте! Анна Иванова, +79991112233",
                deliver_immediately=True,
            )
            assert r_fin.ticket is not None
            assert r_fin.state.order_fields.selected_tariff_id == "hochu_100"
            assert r_fin.audit is not None and r_fin.audit.score == 100
        finally:
            storage.close()

    asyncio.run(_run())


def test_consultative_why_fit_and_can_switch_branches(tmp_path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "why_fit.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("s-wf", caller_id="c-wf")
            r1 = await engine.process_turn(
                "s-wf",
                "Комендантский проспект, дом 17 корпус 1. Работаем вдвоём из дома, смотрим фильмы.",
                deliver_immediately=True,
            )
            assert r1.state.order_fields.selected_tariff_id == "hochu_400"

            r2 = await engine.process_turn(
                "s-wf",
                "А почему именно 400? 100 мегабит нам не хватит?",
                deliver_immediately=True,
            )
            assert r2.state.order_fields.selected_tariff_id == "hochu_400"
            assert "8 устройств" in r2.reply_text
            assert "созвон" in r2.reply_text.casefold()
            assert "?" in r2.reply_text
            assert engine.get_context("s-wf").offered_cheaper_tariff_id == "hochu_100"

            r3 = await engine.process_turn(
                "s-wf",
                "А потом можно поменять скорость?",
                deliver_immediately=True,
            )
            assert "личном кабинете" in r3.reply_text.casefold()
            assert r3.state.order_fields.selected_tariff_id == "hochu_400"
            assert r3.reply_text != r2.reply_text

            r4 = await engine.process_turn(
                "s-wf",
                "Хорошо, берём 400, оформляйте. Анна Иванова, +79991112233",
                deliver_immediately=True,
            )
            assert r4.ticket is not None
            assert r4.state.order_fields.selected_tariff_id == "hochu_400"
            assert r4.audit is not None and r4.audit.score == 100
        finally:
            storage.close()

    asyncio.run(_run())


def test_regression_house_only_correction_updates_coverage(tmp_path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "house_corr.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("s-hc", caller_id="c-hc")
            r1 = await engine.process_turn("s-hc", "Комендантский проспект, дом 111.", deliver_immediately=True)
            assert r1.state.address.house == "111"
            assert r1.state.address.status == BuildingStatus.UNKNOWN

            # House-only correction ("Дом 17 корпус 1.") must inherit street and resolve coverage
            r2 = await engine.process_turn("s-hc", "Дом 17 корпус 1.", deliver_immediately=True)
            assert r2.state.address.street == "Комендантский проспект"
            assert r2.state.address.house == "17"
            assert r2.state.address.corpus == "1"
            assert r2.state.address.status == BuildingStatus.READY
            assert "подключён" in r2.reply_text.casefold()
        finally:
            storage.close()

    asyncio.run(_run())


def test_regression_4rooms_wifi_modules_price_and_grand_total(tmp_path):
    import re
    from dialog.llm_client import OpenAICompatibleExtractor, heuristic_extract

    class FakeLiveMeshExtractor(OpenAICompatibleExtractor):
        def __init__(self):
            super().__init__(api_key="fake-key", model="fake-gpt")

        async def __call__(self, user_text, state, recent_turns, **kwargs):
            ext = heuristic_extract(user_text, state)
            if "мэш" in user_text.casefold():
                ext.reply = "Так, Mesh расширяет Wi-Fi по квартире."
            return ext

        async def generate_reply(self, *, user_text, state, recent_turns, grounded_context, draft_reply, avoid_opener="", last_assistant_reply=""):
            return draft_reply

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "mesh_total.sqlite3")
        ext = FakeLiveMeshExtractor()
        engine = MarinaDialogEngine(storage=storage, extractor=ext)
        try:
            await engine.start_session("s-m4", caller_id="c-m4")
            await engine.process_turn("s-m4", "Комендантский проспект, дом 17 корпус 1.", deliver_immediately=True)

            r_needs = await engine.process_turn(
                "s-m4",
                "Нас трое, я с женой работаю дома, ребёнок играет в игры, 4 комнаты, хотим Хочу СкайНэт 1000.",
                deliver_immediately=True,
            )
            assert r_needs.state.order_fields.selected_tariff_id == "hochu_1000"
            assert "deco_m4_3pack" in r_needs.state.order_fields.selected_device_ids
            assert r_needs.state.order_fields.total_due_on_connect_rub == 17800
            assert "540" in r_needs.reply_text
            assert "3 модул" in r_needs.reply_text.casefold()
            assert "16000" in r_needs.reply_text
            assert not re.search(r"\bmesh\b", r_needs.reply_text, re.I)

            r_mesh1 = await engine.process_turn("s-m4", "А-а, что такое мэш?", deliver_immediately=True)
            ctx = engine.get_context("s-m4")
            assert ctx is not None and ctx.last_reply_source != "extractor_fast_path"
            assert "3 модул" in r_mesh1.reply_text.casefold()
            assert "16000" in r_mesh1.reply_text
            assert "17800" in r_mesh1.reply_text
            assert not re.search(r"\bmesh\b", r_mesh1.reply_text, re.I)

            r_mesh2 = await engine.process_turn("s-m4", "А это какие-то дополнительные роутеры?", deliver_immediately=True)
            assert r_mesh2.reply_text != r_mesh1.reply_text
            assert "16000" in r_mesh2.reply_text
            assert "17800" in r_mesh2.reply_text
            assert not re.search(r"\bmesh\b", r_mesh2.reply_text, re.I)

            r_yes = await engine.process_turn("s-m4", "Слушайте, да, давайте, оформляем!", deliver_immediately=True)
            assert r_yes.ticket is None
            assert r_yes.state.conditions_confirmed is True
            assert "17800" in r_yes.reply_text
            assert "1800" in r_yes.reply_text
            assert "16000" in r_yes.reply_text

            r_done = await engine.process_turn(
                "s-m4",
                "Меня зовут Курский Ростислав, четвёртый этаж, квартира 13, 89211111111.",
                deliver_immediately=True,
            )
            assert r_done.ticket is not None
            assert r_done.ticket.ticket_type == TicketType.ORDER
            assert r_done.ticket.order_fields.total_due_on_connect_rub == 17800
            assert "17800" in r_done.reply_text
            assert "1800" in r_done.reply_text and "16000" in r_done.reply_text
            assert "3 модул" in r_done.reply_text.casefold()
            assert "завтра" not in r_done.reply_text.casefold()
            assert r_done.audit is not None and r_done.audit.score == 100
        finally:
            storage.close()

    asyncio.run(_run())


def test_regression_post_ticket_installer_time_no_hedging_or_junk_date(tmp_path):
    from dialog.llm_client import sanitize_work_date, sanitize_work_time

    assert sanitize_work_date("удобный день мастера") == ""
    assert sanitize_work_date("Завтра") == "Завтра"
    assert sanitize_work_time("с 11:00") == "10:00–13:00"

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "post_slot.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("s-slot", caller_id="c-slot")
            await engine.process_turn("s-slot", "Комендантский проспект, дом 17 корпус 1. Живём вдвоём, работаем из дома.", deliver_immediately=True)
            r_ord = await engine.process_turn(
                "s-slot",
                "Подходит, оформляйте. Курский Ростислав, 4 этаж, кв 13, +79211111111.",
                deliver_immediately=True,
            )
            assert r_ord.ticket is not None
            tid = r_ord.ticket.ticket_id
            assert r_ord.ticket.order_fields.work_date == ""
            assert r_ord.ticket.order_fields.work_time == ""

            r_q1 = await engine.process_turn("s-slot", "А когда подъедет мастер?", deliver_immediately=True)
            assert "10 до 21" in r_q1.reply_text
            assert "попробую" not in r_q1.reply_text.casefold()
            assert "после проверки" not in r_q1.reply_text.casefold()

            r_q2 = await engine.process_turn("s-slot", "Я бы хотел пораньше. Как получится с 11:00?", deliver_immediately=True)
            assert "попробую" not in r_q2.reply_text.casefold()
            assert "после проверки" not in r_q2.reply_text.casefold()
            assert r_q2.state.order_fields.work_time == "10:00–13:00"
            assert "прийти с 11:00" in r_q2.state.order_fields.comment_for_installer

            r_q3 = await engine.process_turn("s-slot", "Хмм, а с какого времени вы точно работаете?", deliver_immediately=True)
            assert "10 до 21" in r_q3.reply_text
            assert r_q3.reply_text != r_q2.reply_text

            r_q4 = await engine.process_turn("s-slot", "Завтра подойдёт, спасибо.", deliver_immediately=True)
            assert r_q4.ticket is not None and r_q4.ticket.ticket_id == tid
            assert r_q4.state.order_fields.work_date == "Завтра"
            assert r_q4.state.order_fields.work_time == "10:00–13:00"
            assert "удобн" not in r_q4.reply_text.casefold()
            assert storage._conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 1
        finally:
            storage.close()

    asyncio.run(_run())


def test_regression_b2b_followup_does_not_create_duplicate_ticket(tmp_path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "b2b_nodup.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("s-b2b", caller_id="c-b2b")
            r1 = await engine.process_turn(
                "s-b2b",
                "Здравствуйте, Марина. Я бы хотел подключить интернет в офисе для своей компании.",
                deliver_immediately=True,
            )
            assert r1.ticket is not None
            assert r1.ticket.ticket_type == TicketType.B2B
            tid1 = r1.ticket.ticket_id

            r2 = await engine.process_turn(
                "s-b2b",
                "А вы можете меня проконсультировать?",
                deliver_immediately=True,
            )
            assert storage._conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 1
            assert tid1 in r2.reply_text
            assert r2.should_end_call is False

            # Switching to residential internet opens NEW_CONNECTION flow cleanly
            r3 = await engine.process_turn(
                "s-b2b",
                "Тогда давайте домой, Комендантский проспект, дом 17 корпус 1.",
                deliver_immediately=True,
            )
            assert r3.state.intent == IntentType.NEW_CONNECTION
            assert r3.state.address.status == BuildingStatus.READY
            assert "подключён" in r3.reply_text.casefold()
        finally:
            storage.close()

    asyncio.run(_run())


def test_regression_stt_dom_n_glitch_inherits_street(tmp_path):
    from contracts.schemas import AddressInfo, ConsultState
    from dialog.llm_client import heuristic_extract
    from geo.spb_resolver import resolve_spb_address

    parsed_only = resolve_spb_address("ДомN 11.")
    assert parsed_only.street == ""
    assert parsed_only.house == "11"

    st = ConsultState(
        session_id="s-domn",
        address=AddressInfo(city="Санкт-Петербург", street="Комендантский проспект", house="111"),
    )
    ext = heuristic_extract("ДомN 11.", st)
    resolved = resolve_spb_address(ext.raw_address)
    assert resolved.street == "Комендантский проспект"
    assert resolved.house == "11"

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "domn.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("s-domn-live", caller_id="c-domn")
            await engine.process_turn("s-domn-live", "Комендантский проспект, дом 111.", deliver_immediately=True)
            r2 = await engine.process_turn("s-domn-live", "ДомN 17 корпус 1.", deliver_immediately=True)
            assert r2.state.address.street == "Комендантский проспект"
            assert r2.state.address.house == "17"
            assert r2.state.address.corpus == "1"
            assert r2.state.address.status == BuildingStatus.READY
        finally:
            storage.close()

    asyncio.run(_run())


def test_regression_consultative_qa_plain_guides_stepdown_and_no_router_loop(tmp_path):
    import re
    from contracts.schemas import AddressInfo, ConsultState, CustomerNeeds, RecommendationBundle
    from dialog.flows import find_cheaper_alternative
    from dialog.llm_client import OpenAICompatibleExtractor, heuristic_extract
    from voice_core.normalizer import normalize_for_tts

    # 1) Old router & short "Да, свой." recognition
    st_rec = ConsultState(
        session_id="s-r",
        address=AddressInfo(street="Комендантский проспект", house="17", corpus="1", status=BuildingStatus.READY, verified=True),
        needs=CustomerNeeds(people_count=2, work_from_home=True),
        recommendations=RecommendationBundle(estimated_bandwidth_mbps=120, recommended_min_mbps=400),
    )
    ext_old = heuristic_extract("А-а, да, роутер есть у меня, но вот он старенький довольно. 1 000 Мбит немного будет?", st_rec)
    assert ext_old.has_own_router is True
    assert ext_old.router_gigabit is False
    assert ext_old.requested_tariff_id is None

    ext_own = heuristic_extract("Да, свой.", st_rec)
    assert ext_own.has_own_router is True

    ext_cmp = heuristic_extract(
        "Смотрите, я не очень хочу тратить много денег и не очень понимаю пока что разницу. Вот это хочу 1сячу, хочу четыреста. Объясните простым языком. В чём разница?",
        st_rec,
    )
    assert ext_cmp.requested_tariff_id is None
    assert ext_cmp.reject_offer is True

    # 2) Step-down from 1000 picks 400 first (never skips straight to 100)
    from skynet_domain.catalog import SkyNetCatalog
    from skynet_domain.coverage import CoverageService
    from skynet_domain.recommender import recommend

    cov = CoverageService()
    _, cov_rec = cov.check_address("Комендантский проспект, 17 корпус 1")
    bundle = recommend(CustomerNeeds(people_count=3, work_from_home=True, simultaneous_calls=2, gaming_or_4k=True), cov_rec, SkyNetCatalog())
    t1000 = next(t for t in bundle.all_scored_tariffs if t.tariff_id == "hochu_1000")
    t400 = next(t for t in bundle.all_scored_tariffs if t.tariff_id == "hochu_400")
    assert find_cheaper_alternative(bundle, t1000).tariff_id == "hochu_400"
    assert find_cheaper_alternative(bundle, t400).tariff_id == "hochu_100"

    # 3) Live LLM consultative flow: zero false missing_post_promo_disclosure & zero repeated router prompts
    class FakeHumanConsultExtractor(OpenAICompatibleExtractor):
        def __init__(self):
            super().__init__(api_key="fake-key", model="fake-gpt")
            self.seen_contexts: list[dict] = []

        async def __call__(self, user_text, state, recent_turns, **kwargs):
            ext = heuristic_extract(user_text, state)
            ext.reply = ""
            return ext

        async def generate_reply(self, *, user_text, state, recent_turns, grounded_context, draft_reply, avoid_opener="", last_assistant_reply=""):
            self.seen_contexts.append(grounded_context)
            low = user_text.casefold()
            if "немного будет" in low:
                return (
                    "Тысяча мегабит это один гигабит, максимальный тариф с запасом для 4K, параллельной работы и быстрой загрузки больших игр. "
                    "Для ваших задач уверенно хватит и четырёхсот мегабит, а старый роутер скорость выше ста урежет. Оставим 400 или 1000?"
                )
            if "в чём разница" in low:
                return (
                    "Хочу СкайНэт 1000 это один гигабит, максимум для скачивания тяжёлых файлов за минуты, стоит 540 рублей по акции и от 1000 по абонементу. "
                    "Хочу СкайНэт 400 подойдёт семье с созвонами и играми без переплаты: 575 рублей по акции и от 850 потом. Что ближе?"
                )
            if "по оплате" in low:
                return (
                    "Оплата работает просто: при подключении один раз пополняете счёт в личном кабинете на 2300 рублей за первые 120 дней, само подключение бесплатное. "
                    "Потом платите помесячно или берёте абонемент на полгода или год со скидкой, наличные мастеру не нужны. Понятно объяснила?"
                )
            if "думаю, нет" in low:
                return (
                    "Хорошо, не тороплю. Можем ещё снизить цену и посмотреть базовый тариф Хочу СкайНэт 100 или оставить расчёт на полчаса. Как удобнее?"
                )
            return draft_reply

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "human_qa.sqlite3")
        ext = FakeHumanConsultExtractor()
        engine = MarinaDialogEngine(storage=storage, extractor=ext)
        try:
            await engine.start_session("s-hqa", caller_id="c-hqa")
            await engine.process_turn("s-hqa", "Комендантский проспект, дом 17 корпус 1.", deliver_immediately=True)
            r_init = await engine.process_turn(
                "s-hqa",
                "Мы вдвоём с женой работаем из дома, ребёнок играет на приставке, хотим Хочу СкайНэт 1000.",
                deliver_immediately=True,
            )
            assert r_init.state.order_fields.selected_tariff_id == "hochu_1000"
            ctx = engine.get_context("s-hqa")
            assert ctx is not None and ctx.asked_router_question is True

            # Guardrail blocks re-asking router once already asked
            ok_rep, reason_rep = engine._check_grounded_reply(
                "Понятно. Роутер свой или наш?",
                r_init.state,
                None,
                ctx=ctx,
                is_consultative_branch=True,
                require_post_promo=False,
            )
            assert ok_rep is False and reason_rep == "repeated_router_question"

            # Consultative doubt on 1000 Mbps + old router (note: no repeating prices/router loop)
            r_q1 = await engine.process_turn(
                "s-hqa",
                "А-а, да, роутер есть у меня, но вот он старенький довольно. Слушайте, 1 000 Мбит немного будет?",
                deliver_immediately=True,
            )
            assert ctx.last_reply_source == "reply_generator"
            assert ctx.last_reply_fallback_reason == ""
            assert r_q1.state.needs.has_own_router is True
            assert r_q1.state.needs.router_gigabit is False
            g1 = ext.seen_contexts[-1]
            assert g1["response_mode"] == "consultative_qa"
            assert g1["router_already_asked"] is True
            assert len(g1.get("available_tariffs", [])) >= 3
            assert all("plain_guide" in t for t in g1["available_tariffs"])

            # Price objection + plain-language comparison -> steps down to hochu_400
            r_cmp = await engine.process_turn(
                "s-hqa",
                "Смотрите, я не очень хочу тратить много денег и не очень понимаю пока что разницу. Вот это хочу 1сячу, хочу четыреста. Объясните простым языком. В чём разница?",
                deliver_immediately=True,
            )
            assert ctx.last_reply_source == "reply_generator"
            assert ctx.last_reply_fallback_reason == ""
            assert r_cmp.state.order_fields.selected_tariff_id == "hochu_400"
            assert "есть вариант проще: хочу скайнэт 1000" not in r_cmp.reply_text.casefold()

            # Freeform payment confusion with "Да-да, давайте сделаем" lead -> must NOT prematurely confirm
            r_pay = await engine.process_turn(
                "s-hqa",
                "Да-да, давайте сделаем. А-а, но я не понимаю конкретно по оплате ещё раз. Можете другим языком объяснить?",
                deliver_immediately=True,
            )
            assert ctx.last_reply_source == "reply_generator"
            assert ctx.last_reply_fallback_reason == ""
            assert r_pay.state.conditions_confirmed is False
            assert "роутер свой" not in r_pay.reply_text.casefold()

            # Soft decline -> calm response, never parroting pitch or "Есть вариант проще: 1000"
            r_soft = await engine.process_turn("s-hqa", "Хмм, нет, думаю, нет.", deliver_immediately=True)
            assert ctx.last_reply_source == "reply_generator"
            assert ctx.last_reply_fallback_reason == ""
            assert r_soft.state.conditions_confirmed is False
            assert "не тороп" in r_soft.reply_text.casefold()

            for txt in (r_q1.reply_text, r_cmp.reply_text, r_pay.reply_text, r_soft.reply_text):
                spoken = normalize_for_tts(txt, add_stress=False, tune_pauses=True)
                assert not re.search(r"\d", spoken), f"Unexpanded digit in {spoken!r}"

            audit = engine.auditor.audit(ctx, engine.catalog, ticket=None)
            assert audit.score == 100
        finally:
            storage.close()

    asyncio.run(_run())


def test_regression_tariff_details_and_kb_qa_never_uses_fast_path(tmp_path):
    import re
    from dialog.llm_client import OpenAICompatibleExtractor, heuristic_extract
    from voice_core.normalizer import normalize_for_tts

    class FakeKBExtractor(OpenAICompatibleExtractor):
        def __init__(self):
            super().__init__(api_key="fake-key", model="fake-gpt")
            self.seen_contexts: list[dict] = []

        async def __call__(self, user_text, state, recent_turns, **kwargs):
            ext = heuristic_extract(user_text, state)
            # Even if extractor mistakenly fills ext.reply with a shallow guess, engine MUST NOT take extractor_fast_path for KB/tariff questions
            ext.reply = "У него 400 мегабит. В тариф входит только интернет."
            return ext

        async def generate_reply(self, *, user_text, state, recent_turns, grounded_context, draft_reply, avoid_opener="", last_assistant_reply=""):
            self.seen_contexts.append(grounded_context)
            low = user_text.casefold()
            if "подробнее" in low:
                return (
                    "Хочу СкайНэт 400 даёт скорость 400 мегабит в секунду и спокойно тянет 10–15 устройств одновременно. "
                    "Можно параллельно вести видеосозвоны, смотреть фильмы, быстро качать файлы и играть. "
                    "В тариф уже включены внешний IP, бесплатное подключение за 0 рублей, ТВ Медиа и подписка Иви на 30 дней. Что ещё подсказать?"
                )
            if "какая скорость" in low:
                return (
                    "Скорость 400 мегабит в секунду, этого хватит 10–15 устройствам одновременно на созвоны, фильмы и быстрые загрузки. "
                    "В личном кабинете скорость всегда можно поменять. Подойдёт такой вариант?"
                )
            if "сколько устройств" in low:
                return (
                    "Он спокойно тянет 10–15 устройств одновременно без просадок. "
                    "Кроме интернета уже включены внешний IP, бесплатное подключение, ТВ Медиа на 30 дней и подписка Иви. Подходит?"
                )
            if "заморозить" in low:
                return (
                    "Да, паузу можно включить в личном кабинете, а при отрицательном балансе более 10 дней договор замораживается автоматически. "
                    "Ещё есть отложенный платёж на 1 день бесплатно за 0 рублей или на 5 дней за 30 рублей. Помочь с оформлением?"
                )
            if "происходит подключение" in low:
                return (
                    "Мастер приезжает обычно через 1–2 дня, сам заводит 8-жильный кабель и бесплатно настраивает ваш роутер. "
                    "При встрече нужен паспорт, наличные не требуются. Удобнее оформить заявку?"
                )
            return draft_reply

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "kb_qa.sqlite3")
        ext = FakeKBExtractor()
        engine = MarinaDialogEngine(storage=storage, extractor=ext)
        try:
            await engine.start_session("s-kb", caller_id="c-kb")
            await engine.process_turn("s-kb", "Комендантский проспект, дом 17 корпус 1.", deliver_immediately=True)
            await engine.process_turn(
                "s-kb",
                "Мы вдвоём с женой работаем из дома, созвоны, плюс племянники играют в PlayStation.",
                deliver_immediately=True,
            )
            ctx = engine.get_context("s-kb")
            assert ctx is not None

            qa_turns = [
                ("А-а, подскажите, пожалуйста, можете поподробнее рассказать вот про тариф этот? Что там, где?", "10–15", True),
                ("Какая скорость у него?", "400 мегабит", False),
                ("А сколько устройств одновременно он потянет и что в него ещё входит?", "иви", True),
                ("А если уеду в отпуск, можно интернет заморозить?", "10 дней", True),
                ("А как происходит подключение, мастер кабель сам проведёт?", "8-жильный", True),
            ]
            for ut, expected_substr, require_kb in qa_turns:
                r = await engine.process_turn("s-kb", ut, deliver_immediately=True)
                assert ctx.last_reply_source == "reply_generator", (ut, ctx.last_reply_source)
                assert ctx.last_reply_fallback_reason == "", (ut, ctx.last_reply_fallback_reason)
                assert expected_substr in r.reply_text.casefold(), r.reply_text
                gctx = ext.seen_contexts[-1]
                assert gctx["response_mode"] == "consultative_qa"
                assert "selected_tariff_dossier" in gctx
                assert gctx["selected_tariff_dossier"]["included_extras"]
                assert gctx["selected_tariff_dossier"]["devices_capacity"]
                if require_kb:
                    assert gctx.get("kb_facts"), f"Missing kb_facts for {ut!r}"
                else:
                    assert "400" in str(gctx["selected_tariff_dossier"]["speed_mbps"])
                    assert gctx.get("speed_guide")
                spoken = normalize_for_tts(r.reply_text, add_stress=False, tune_pauses=True)
                assert not re.search(r"\d", spoken), f"Unexpanded digit in {spoken!r}"

            audit = engine.auditor.audit(ctx, engine.catalog, ticket=None)
            assert audit.score == 100
        finally:
            storage.close()

    asyncio.run(_run())


def test_regression_call_06a4f19f16_multi_option_router_in_confirm_and_clean_comment(tmp_path):
    from contracts.schemas import ConsultState
    from dialog.llm_client import OpenAICompatibleExtractor, heuristic_extract

    class FakeConfirmRouterExtractor(OpenAICompatibleExtractor):
        def __init__(self):
            super().__init__(api_key="fake-key", model="fake-gpt")
            self.seen_contexts: list[dict] = []

        async def __call__(self, user_text, state, recent_turns, **kwargs):
            return heuristic_extract(user_text, state)

        async def generate_reply(self, *, user_text, state, recent_turns, grounded_context, draft_reply, avoid_opener="", last_assistant_reply=""):
            self.seen_contexts.append(grounded_context)
            low = user_text.casefold()
            if "роутер входит" in low:
                return (
                    "Роутер в цену тарифа не входит, наш гигабитный стоит 3500 рублей с бесплатной настройкой, добавила к заявке. "
                    "Итого к оплате 5800 рублей: 2300 за тариф и 3500 за роутер. Назовите имя, фамилию, этаж, квартиру, телефон и время мастера."
                )
            if "нету роутера" in low:
                return (
                    "Записала наш гигабитный роутер за 3500 рублей, итого к оплате 5800 рублей при подключении. "
                    "Назовите имя, фамилию, этаж, квартиру, телефон и удобное время мастера."
                )
            return draft_reply

    async def _run() -> None:
        # 1) Heuristic extraction catches colloquial "нету" and only genuine caller installer notes
        state0 = ConsultState(session_id="h-ext")
        ext_no_router = heuristic_extract("А-а, роутер входит в стоимость? у меня просто нету.", state0)
        assert ext_no_router.has_own_router is False
        ext_no_router2 = heuristic_extract("У меня нету роутера.", state0)
        assert ext_no_router2.has_own_router is False
        ext_baby = heuristic_extract("Только не звоните в дверь, у меня спит ребёнок.", state0)
        assert "спит ребёнок" in ext_baby.comment_for_installer
        assert "не звонить в дверь" in ext_baby.comment_for_installer

        # 2) Multi-option prompt asks "Какой вариант подойдёт?" and confirmation clarifies unanswered router
        storage = SkyNetStorage(tmp_path / "call_06a4.sqlite3")
        ext = FakeConfirmRouterExtractor()
        engine = MarinaDialogEngine(storage=storage, extractor=ext)
        try:
            await engine.start_session("s-06a4", caller_id="c-06a4")
            await engine.process_turn(
                "s-06a4",
                "Комендантский проспект, 32, корпус 1. Нас двое с женой, работаем из дома, созвоны.",
                deliver_immediately=True,
            )
            r_abon = await engine.process_turn("s-06a4", "А сколько после акции по абонементам?", deliver_immediately=True)
            assert "какой вариант подойдёт?" in r_abon.reply_text.casefold(), r_abon.reply_text
            assert "подойдёт такой вариант?" not in r_abon.reply_text.casefold(), r_abon.reply_text

            r_conf = await engine.process_turn("s-06a4", "А-а, да, давайте.", deliver_immediately=True)
            assert r_conf.ticket is None
            assert r_conf.state.conditions_confirmed is True
            assert "роутер" in r_conf.reply_text.casefold()
            assert "3500" in r_conf.reply_text
            assert "телефон" in r_conf.reply_text.casefold()
            assert ext.seen_contexts[-1].get("ask_router_before_contacts") is True

            # 3) Router question + "нету" inside CONFIRM_AND_SLOT updates state & equipment & total without missing_contacts fallback
            r_nq = await engine.process_turn(
                "s-06a4",
                "А-а, роутер входит в стоимость? у меня просто нету.",
                deliver_immediately=True,
            )
            ctx = engine.get_context("s-06a4")
            assert ctx is not None
            assert ctx.last_reply_source == "reply_generator"
            assert ctx.last_reply_fallback_reason == ""
            assert r_nq.state.needs.has_own_router is False
            assert r_nq.state.order_fields.selected_device_ids == ["cudy_wr3000"]
            assert r_nq.state.order_fields.total_due_on_connect_rub == 5800
            assert "5800" in r_nq.reply_text

            r_nq2 = await engine.process_turn(
                "s-06a4",
                "У меня нету роутера.",
                deliver_immediately=True,
            )
            assert ctx.last_reply_source == "reply_generator"
            assert ctx.last_reply_fallback_reason == ""
            assert r_nq2.state.needs.has_own_router is False
            assert r_nq2.state.order_fields.selected_device_ids == ["cudy_wr3000"]
            assert r_nq2.state.order_fields.total_due_on_connect_rub == 5800

            # 4) Explicit special note goes into comment_for_installer without technical boilerplate
            r_done = await engine.process_turn(
                "s-06a4",
                "Анна Иванова, этаж 4, квартира 13, +79991112233, завтра днём. Только не звоните в дверь, у меня спит ребёнок.",
                deliver_immediately=True,
            )
            assert r_done.ticket is not None
            assert r_done.ticket.order_fields.total_due_on_connect_rub == 5800
            assert r_done.ticket.order_fields.comment_for_installer == "не звонить в дверь, спит ребёнок"
            assert "проверить 8-жильный" not in r_done.ticket.order_fields.comment_for_installer.casefold()
            assert "привезти оборудование" not in r_done.ticket.order_fields.comment_for_installer.casefold()
            assert r_done.audit is not None and r_done.audit.score == 100

            # 5) Clean call without special installer instructions leaves comment_for_installer empty
            await engine.start_session("s-clean-cmt", caller_id="c-clean-cmt")
            await engine.process_turn("s-clean-cmt", "Комендантский проспект, 32, корпус 1.", deliver_immediately=True)
            await engine.process_turn(
                "s-clean-cmt",
                "Вдвоём, созвоны, роутер свой.",
                deliver_immediately=True,
            )
            await engine.process_turn("s-clean-cmt", "Да, подходит, оформляйте.", deliver_immediately=True)
            r_clean_ticket = await engine.process_turn(
                "s-clean-cmt",
                "Иван Петров, этаж 2, кв 5, +79992223344, завтра утром.",
                deliver_immediately=True,
            )
            assert r_clean_ticket.ticket is not None
            assert r_clean_ticket.ticket.order_fields.comment_for_installer == ""
        finally:
            storage.close()

    asyncio.run(_run())


def test_regression_call_27a282b506_post_ticket_time_k_2_chasam_not_corpus(tmp_path):
    from contracts.schemas import AddressInfo, BuildingStatus, ConsultState, DialogNode
    from dialog.llm_client import heuristic_extract
    from geo.spb_resolver import extract_corpus_only_update

    # 1) Clock phrases ("к 2 часам дня", "к двум часам дня") never mimic corpus_only, while real corpus switches still work
    sample_utterance = "А-а, четвёртый этаж, 161-я квартира. А встретиться мне было бы удобно в понедельник к 2 часам дня."
    assert extract_corpus_only_update(sample_utterance) is None
    assert extract_corpus_only_update("К двум часам дня удобно") is None
    assert extract_corpus_only_update("К 11 часам утра") is None
    assert extract_corpus_only_update("Переезжаю во второй!") == "2"
    assert extract_corpus_only_update("Корпус 2") == "2"

    # 2) Heuristic extractor parses floor=4, flat="161", work_date="Понедельник", work_time="13:00–17:00", note="прийти к 14:00"
    st_exit = ConsultState(
        session_id="h-exit-slot",
        node=DialogNode.EXIT,
        ticket_id="SKY-2026-0043",
        address=AddressInfo(street="Комендантский проспект", house="32", corpus="1", status=BuildingStatus.READY),
    )
    ext = heuristic_extract(sample_utterance, st_exit)
    assert ext.corpus_only == ""
    assert ext.floor == 4
    assert ext.flat == "161"
    assert ext.work_date == "Понедельник"
    assert ext.work_time == "13:00–17:00"
    assert "прийти к 14:00" in ext.comment_for_installer

    # 3) Exact call 27a282b506 flow keeps same ticket & corpus='1' and persists Monday 13:00-17:00 + floor/flat
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "call_27a2.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("s-27a2", caller_id="c-27a2")
            await engine.process_turn("s-27a2", "Комендантский проспект, 32, корпус 1.", deliver_immediately=True)
            await engine.process_turn(
                "s-27a2",
                "Три человека, работаем из дома, созвоны, игры и фильмы, гигабитный роутер свой.",
                deliver_immediately=True,
            )
            await engine.process_turn("s-27a2", "Давайте оформим.", deliver_immediately=True)
            r_ticket = await engine.process_turn(
                "s-27a2",
                "Курский Ростислав, +79211111111.",
                deliver_immediately=True,
            )
            assert r_ticket.ticket is not None
            tid = r_ticket.ticket.ticket_id

            r_slot = await engine.process_turn("s-27a2", sample_utterance, deliver_immediately=True)
            assert r_slot.ticket is not None and r_slot.ticket.ticket_id == tid
            assert r_slot.state.ticket_id == tid
            assert r_slot.state.address.corpus == "1"
            assert r_slot.state.order_fields.floor == 4
            assert r_slot.state.order_fields.flat == "161"
            assert r_slot.state.order_fields.work_date == "Понедельник"
            assert r_slot.state.order_fields.work_time == "13:00–17:00"
            assert "прийти к 14:00" in r_slot.state.order_fields.comment_for_installer
            assert tid in r_slot.reply_text
            assert "понедельник" in r_slot.reply_text.casefold()
            assert "13:00" in r_slot.reply_text
            assert "подойдёт хочу скайнэт" not in r_slot.reply_text.casefold()
            assert storage._conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 1
            persisted = storage.get_ticket(tid)
            assert persisted is not None
            assert persisted.order_fields.floor == 4
            assert persisted.order_fields.flat == "161"
            assert persisted.order_fields.work_date == "Понедельник"
            assert persisted.order_fields.work_time == "13:00–17:00"
            assert r_slot.audit is not None and r_slot.audit.score == 100
        finally:
            storage.close()

    asyncio.run(_run())
