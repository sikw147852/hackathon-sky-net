"""Integration tests for MarinaDialogEngine, Session Resume, non-connection routing, and PostCallAuditor."""
from __future__ import annotations

import asyncio

from contracts.schemas import (
    AgreementStatus,
    BuildingStatus,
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
            )
            assert r1.state.address.status == BuildingStatus.READY
            assert r1.state.recommendations is not None
            assert r1.state.recommendations.top_tariffs[0].tariff_id == "hochu_400"
            assert "после акции" in r1.reply_text.casefold()

            r2 = await engine.process_turn(
                "s1",
                "А когда акция закончится, сколько мы будем платить? Хотим после акции до 800 рублей в месяц.",
            )
            assert r2.state.recommendations is not None
            assert r2.state.recommendations.top_tariffs[0].tariff_id == "hochu_100"

            r3 = await engine.process_turn(
                "s1",
                "Хорошо, подходит за 700 по абонементу, оформляйте! Завтра днём, меня зовут Анна Иванова.",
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
            )
            assert r1.state.address.verified is True
            await engine.simulate_drop("s2-a")

            # Caller reconnects within 30 minutes -> resumes instead of restarting from scratch
            engine2 = MarinaDialogEngine(storage=storage)
            resumed = await engine2.start_session("s2-b", caller_id="caller-resume")
            assert resumed.resumed_from_checkpoint is True
            assert "Парашютная" in resumed.reply_text

            r_yes = await engine2.process_turn("s2-b", "Да, продолжим.")
            assert r_yes.resumed_from_checkpoint is True

            # Corpus switch -> must reset verified & route to ADDRESS_CHECK
            r_switch = await engine2.process_turn("s2-b", "Секунду, это я сейчас тут живу. Переезжаю во второй корпус!")
            assert r_switch.state.address.corpus == "2"
            assert r_switch.state.address.verified is False
            assert r_switch.state.address.status == BuildingStatus.UNKNOWN

            r_fin = await engine2.process_turn("s2-b", "Да, оформляйте запрос на проверку адреса.")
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
