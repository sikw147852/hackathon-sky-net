"""Comprehensive tests for SkyNet Signal 6-block Product & Pilot Analytics."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import struct

from fastapi.testclient import TestClient

from app.config import AppSettings
from app.server import create_app
from contracts.schemas import (
    AddressInfo,
    AgreementStatus,
    BuildingStatus,
    ConsultState,
    DialogNode,
    IntentType,
    OrderFormFields,
    TicketType,
)
from dialog.engine import MarinaDialogEngine
from dialog.llm_client import OpenAICompatibleExtractor
from skynet_domain.analytics import (
    build_analytics_summary,
    export_analytics_csv,
    resolve_district_and_metro,
    seed_demo_analytics,
)
from skynet_domain.catalog import SkyNetCatalog
from skynet_domain.coverage import CoverageService
from skynet_domain.storage import SkyNetStorage
from voice_core.call_recorder import CallSessionRecorder


def test_resolve_district_and_metro_spb_and_suburbs():
    d_kom, m_kom = resolve_district_and_metro("Санкт-Петербург", "Комендантский проспект")
    assert d_kom == "Приморский район"
    assert m_kom == "Комендантский проспект"

    d_par, m_par = resolve_district_and_metro("Санкт-Петербург", "Парашютная улица")
    assert d_par == "Приморский район"
    assert m_par

    d_nev, _ = resolve_district_and_metro("Санкт-Петербург", "Невский проспект")
    assert d_nev == "Центральный район"

    d_vet, _ = resolve_district_and_metro("Санкт-Петербург", "Проспект Ветеранов")
    assert d_vet == "Кировский / Красносельский"

    d_mur, m_mur = resolve_district_and_metro("Мурино", "Бульвар Менделеева")
    assert d_mur == "Мурино (ЛО)"
    assert m_mur == "Девяткино"

    d_kud, m_kud = resolve_district_and_metro("Кудрово", "Европейский проспект")
    assert d_kud == "Кудрово (ЛО)"
    assert m_kud == "Улица Дыбенко"

    d_shu, m_shu = resolve_district_and_metro("Шушары", "Первомайская улица")
    assert d_shu == "Пушкинский (Шушары)"
    assert m_shu == "Шушары"

    d_parg, m_parg = resolve_district_and_metro("Парголово", "Заречная улица")
    assert d_parg == "Выборгский (Парголово)"
    assert m_parg == "Парнас"


def test_analytics_funnel_denominator_and_chk_never_pollutes_order_revenue(tmp_path):
    """Greeting drop-offs & non-connection calls enter denominator; CHK/PLN never count as ORDER revenue."""
    storage = SkyNetStorage(tmp_path / "analytics_denom.sqlite3")
    catalog = SkyNetCatalog()
    coverage = CoverageService(enable_public_addresses=False)
    engine = MarinaDialogEngine(
        catalog=catalog,
        coverage=coverage,
        storage=storage,
        extractor=OpenAICompatibleExtractor(api_key=""),
    )

    async def _run() -> None:
        # 1. Greeting-only drop-off (caller dropped before first turn)
        await engine.start_session("s-drop-greet", caller_id="+79990001001")

        # 2. Non-connection routing (tech support)
        await engine.start_session("s-sup", caller_id="+79990001002")
        await engine.process_turn("s-sup", "У меня интернет не работает, мигает красный индикатор!", deliver_immediately=True)

        # 3. Scenario 2 corpus switch: READY -> UNKNOWN (CHK) with stale tariff before switch
        await engine.start_session("s-chk", caller_id="+79990001003")
        await engine.process_turn(
            "s-chk",
            "Парашютная улица, дом 18 корпус 1, работаем из дома вдвоём, одновременные созвоны.",
            deliver_immediately=True,
        )
        await engine.process_turn("s-chk", "Ой, секунду, переезжаю во второй корпус!", deliver_immediately=True)
        await engine.process_turn(
            "s-chk",
            "Да, оформите запрос на проверку адреса, меня зовут Илья Петров, телефон +79994445566.",
            deliver_immediately=True,
        )

        # 4. Real ORDER with old router -> Cudy WR3000 + post-promo objection + budget tariff switch
        await engine.start_session("s-ord", caller_id="+79990001004")
        await engine.process_turn(
            "s-ord",
            "Комендантский проспект, дом 17 корпус 1, квартира 42, этаж 5. Работаем из дома вдвоём, одновременные созвоны, у нас старый роутер 5 лет.",
            deliver_immediately=True,
        )
        await engine.process_turn(
            "s-ord",
            "А сколько будет после акции? Нам бы до 800 рублей в месяц по бюджету.",
            deliver_immediately=True,
        )
        await engine.process_turn(
            "s-ord",
            "Хорошо, оформляйте заявку на завтра днём, меня зовут Анна Иванова, телефон +79991112233.",
            deliver_immediately=True,
        )

        # 5. Legacy CHK ticket with stale total_due_on_connect_rub & selected_tariff_id (no session_analytics row)
        storage.create_ticket(
            ticket_type=TicketType.ADDRESS_CHECK,
            agreement_status=AgreementStatus.TECH_CHECK_REQUIRED,
            session_id="legacy-chk-only",
            caller_id="+79998887766",
            address=AddressInfo(
                city="Санкт-Петербург",
                street="Улица Маршала Говорова",
                house="18",
                corpus="2",
                flat="99",
                verified=False,
                status=BuildingStatus.UNKNOWN,
                normalized_label="Улица Маршала Говорова, д. 18, корп. 2",
            ),
            needs_summary="2 чел., созвоны",
            order_fields=OrderFormFields(
                first_name="Олег",
                last_name="Смирнов",
                phone="+79998887766",
                flat="99",
                selected_tariff_id="hochu_400",
                selected_payment_period="promo",
                selected_device_ids=["cudy_wr3000"],
                total_due_on_connect_rub=5800,
            ),
        )

        # 6. Legacy abandoned checkpoint (stopped at RECOMMEND_COMPARE)
        storage.save_session_checkpoint(
            ConsultState(
                session_id="legacy-cp-drop",
                caller_id="+79997776655",
                intent=IntentType.NEW_CONNECTION,
                node=DialogNode.RECOMMEND_COMPARE,
                address=AddressInfo(
                    city="Санкт-Петербург",
                    street="Садовая улица",
                    house="129",
                    verified=True,
                    status=BuildingStatus.READY,
                ),
            ),
            completed=False,
        )

    try:
        asyncio.run(_run())
        summary = build_analytics_summary(storage, catalog, source="all")

        ov = summary["overview"]
        assert ov["total_sessions"] == 6
        assert ov["routed_other_dept"] == 1
        assert ov["target_new_connection"] == 4
        assert ov["orders_count"] == 1
        assert ov["address_checks_count"] == 2
        assert ov["abandoned_count"] == 2
        assert ov["conversion_to_order_pct"] == 25.0
        # Only the real ORDER (hochu_100 = 1300 RUB) enters revenue; legacy CHK 5800 RUB & s-chk 2300 RUB MUST NOT!
        assert ov["total_connect_revenue_rub"] == 1300
        assert ov["avg_connect_check_rub"] == 1300

        tm = summary["tariff_mix"]
        assert tm["orders_total"] == 1
        assert [t["tariff_id"] for t in tm["tariffs"]] == ["hochu_100"]
        assert tm["consultant_impact"]["tariff_switched_count"] >= 1
        assert tm["consultant_impact"]["router_warnings_issued"] >= 1

        dc = summary["demand_and_coverage"]
        assert dc["saved_truck_rolls"]["address_switches_caught"] >= 1
        assert dc["saved_truck_rolls"]["old_routers_caught"] >= 1
        uncovered_addrs = [u["address"] for u in dc["top_uncovered_addresses"]]
        assert any("Парашютная" in a and "корп. 2" in a for a in uncovered_addrs)
        assert any("Маршала Говорова" in a and "корп. 2" in a for a in uncovered_addrs)

        ci = summary["customer_insights"]
        obj_codes = {o["code"] for o in ci["top_objections"]}
        assert "post_promo" in obj_codes
        assert "old_router" in obj_codes

        qa = summary["quality_audit"]
        assert qa["audited_sessions"] >= 2
        assert qa["price_hallucinations_count"] == 0
        assert len(qa["checks"]) == 7

        # Strict PII check across serialized summary and CSV
        summary_blob = json.dumps(summary, ensure_ascii=False)
        csv_blob = export_analytics_csv(storage, catalog, source="all")
        for forbidden in ("Анна", "Иванова", "Илья", "Петров", "Олег", "Смирнов", "+7999", "кв. 42", "кв. 99"):
            assert forbidden not in summary_blob
            assert forbidden not in csv_blob
    finally:
        storage.close()


def test_fastapi_analytics_endpoints_seed_filter_export_clear_and_voice_ops(tmp_path):
    call_logs_dir = tmp_path / "call_logs"
    tone = struct.pack("<8000h", *([4000, -4000] * 4000))
    rec = CallSessionRecorder(session_id="voice-live-1", caller_id="+79990001111", base_dir=call_logs_dir)
    rec.log_event("session_start", {"session_id": "voice-live-1"})
    rec.record_inbound(tone)
    rec.record_outbound(tone)
    rec.log_event("stt_final", {"text": "Комендантский проспект 17", "asr_ms": 95.0, "silence_ms": 400.0})
    rec.log_event("user_turn", {"source": "stt", "text": "Комендантский проспект 17"})
    rec.log_event("agent_reply", {"text": "Проверяю адрес", "from_cache": True, "tts_ttfb_ms": None})
    rec.log_event("turn_timing", {"e2e_from_speech_end_ms": 640.0, "tts_ttfb_ms": None})
    rec.log_event("agent_reply", {"text": "Дом подключён.", "from_cache": False, "tts_ttfb_ms": 380.0})
    rec.finalize()

    app = create_app(AppSettings(db_path=tmp_path / "api_analytics.sqlite3", elevenlabs_api_key="", llm_api_key=""))
    client = TestClient(app)

    # Create 1 real live ORDER via /api/chat/*
    start = client.post("/api/chat/start", json={"session_id": "live-chat-1", "caller_id": "+79995550001"})
    assert start.status_code == 200
    assert (
        client.post(
            "/api/chat/turn",
            json={
                "session_id": "live-chat-1",
                "text": "Комендантский проспект, 17 корпус 1, работаем из дома вдвоём, созвоны, нужен ваш роутер.",
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/chat/turn",
            json={
                "session_id": "live-chat-1",
                "text": "Да, всё подходит, оформляйте заявку! Завтра днём, Анна Сидорова, +79995550001.",
            },
        ).status_code
        == 200
    )

    # Invalid source returns 400
    assert client.get("/api/analytics/summary?source=bogus").status_code == 400
    assert client.get("/api/analytics/export.csv?source=bogus").status_code == 400

    # Seed demo twice -> must be idempotent and keep live-chat-1 intact!
    seed1 = client.post("/api/analytics/seed-demo")
    assert seed1.status_code == 200
    s1 = seed1.json()
    assert s1["seeded_sessions"] >= 40

    seed2 = client.post("/api/analytics/seed-demo")
    assert seed2.status_code == 200
    s2 = seed2.json()
    assert s2["seeded_sessions"] == s1["seeded_sessions"]
    assert s2["summary"]["counts_by_source"]["live"] == 1
    assert s2["summary"]["counts_by_source"]["arena_demo"] == s1["seeded_sessions"]

    # Source filtering works
    live_sum = client.get("/api/analytics/summary?source=live").json()
    assert live_sum["overview"]["total_sessions"] == 1
    assert live_sum["overview"]["orders_count"] == 1
    assert live_sum["overview"]["router_attach_count"] == 1
    assert live_sum["overview"]["router_attach_rate_pct"] == 100.0
    assert live_sum["tariff_mix"]["equipment"][0]["device_id"] == "cudy_wr3000"

    demo_sum = client.get("/api/analytics/summary?source=arena_demo").json()
    assert demo_sum["overview"]["total_sessions"] == s1["seeded_sessions"]
    assert demo_sum["overview"]["resumed_sessions_count"] >= 1
    assert demo_sum["overview"]["resumed_converted_count"] >= 1
    assert demo_sum["quality_audit"]["price_hallucinations_count"] == 0
    assert demo_sum["voice_ops"]["recorded_calls"] == 0

    # Export CSV (UTF-8 BOM + expected rows, no PII)
    csv_resp = client.get("/api/analytics/export.csv?source=all")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert "Анна" not in csv_text
    assert "Сидорова" not in csv_text
    assert "+7999" not in csv_text
    parsed_rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(parsed_rows) == 1 + s1["seeded_sessions"]

    # Delete demo -> keeps live order untouched
    cleared = client.delete("/api/analytics/demo")
    assert cleared.status_code == 200
    assert cleared.json()["deleted"]["analytics"] == s1["seeded_sessions"]

    after_clear = client.get("/api/analytics/summary?source=all").json()
    assert after_clear["counts_by_source"]["arena_demo"] == 0
    assert after_clear["counts_by_source"]["live"] == 1
    assert after_clear["overview"]["orders_count"] == 1

    # Voice ops aggregation directly on recorded call_logs_dir
    vo_summary = build_analytics_summary(app.state.storage, SkyNetCatalog(), call_logs_dir, source="all")
    vo = vo_summary["voice_ops"]
    assert vo["recorded_calls"] == 1
    assert vo["latency_p50_e2e_ms"] == 640.0
    assert vo["avg_asr_ms"] == 95.0
    assert vo["avg_tts_ttfb_ms"] == 380.0
    assert vo["cache_hit_pct"] == 50.0
    assert vo["stt_cost_per_min_rub"] == 0
