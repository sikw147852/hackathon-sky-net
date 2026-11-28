"""Automated offline QA suite covering all 20 release scenarios (dialog, geo, voice gates, resume, guardrails)."""
from __future__ import annotations

import asyncio
import math
from pathlib import Path
import struct

from fastapi.testclient import TestClient
import pytest

from app.config import AppSettings
from app.server import create_app
from contracts.interfaces import SttEvent
from contracts.schemas import AgreementStatus, BuildingStatus, DialogNode, IntentType, TicketType
from dialog.auditor import collect_allowed_catalog_prices, extract_spoken_prices
from dialog.engine import MarinaDialogEngine
from dialog.prompts import BANNED_CLICHES, BANNED_MODEL_CODES_RE, TY_FORMAL_RE
from geo.spb_resolver import resolve_spb_address
from skynet_domain.storage import SkyNetStorage
from voice_core.audio_dsp import InboundLeveler
from voice_core.call_recorder import compute_pcm16_metrics
from voice_core.smart_turn import SmartTurnV3Detector
from voice_core.stt_local import LocalOnnxSttEngine, LocalOnnxSttStream
from voice_core.turn_bargein import BargeInController, compute_turn_wait_s
import voice_core.ws_bridge as ws_bridge
from voice_core.ws_bridge import VoiceSessionOrchestrator


def _assert_marina_guardrails(engine: MarinaDialogEngine, session_id: str) -> None:
    """Verify every Marina utterance has no banned cliches, model codes, informal 'ты', or hallucinated prices."""
    ctx = engine.get_context(session_id)
    assert ctx is not None
    allowed_prices = collect_allowed_catalog_prices(engine.catalog, ctx.state)
    assistant_turns = [t.text for t in ctx.transcript if t.role == "assistant"]
    assert assistant_turns
    for reply in assistant_turns:
        low = reply.casefold().replace("ё", "е")
        for cliche in BANNED_CLICHES:
            assert cliche not in low, f"Banned cliche {cliche!r} in {reply!r}"
        assert not BANNED_MODEL_CODES_RE.search(reply), f"Banned model code in {reply!r}"
        assert not TY_FORMAL_RE.search(reply), f"Informal 'ты' in {reply!r}"
        bad_prices = [p for p in extract_spoken_prices(reply) if p not in allowed_prices]
        assert not bad_prices, f"Hallucinated prices {bad_prices} in {reply!r}"


def _synth_speech_pcm(duration_ms: int, *, rms_target: float, sample_rate: int = 16000) -> bytes:
    """Generate deterministic multi-harmonic speech-like PCM16 at exact RMS."""
    n = max(1, int(sample_rate * duration_ms / 1000))
    raw: list[float] = []
    for i in range(n):
        t = i / float(sample_rate)
        env = 0.65 + 0.35 * math.sin(2.0 * math.pi * 4.0 * t)
        carrier = (
            0.75 * math.sin(2.0 * math.pi * 185.0 * t)
            + 0.18 * math.sin(2.0 * math.pi * 370.0 * t)
            + 0.07 * math.sin(2.0 * math.pi * 555.0 * t)
        )
        raw.append(env * carrier)
    cur_rms = math.sqrt(sum(v * v for v in raw) / n) or 1.0
    scale = rms_target / cur_rms
    return struct.pack(f"<{n}h", *[max(-32768, min(32767, int(round(v * scale)))) for v in raw])


def _silence_pcm(duration_ms: int, *, sample_rate: int = 16000) -> bytes:
    return b"\x00\x00" * max(1, int(sample_rate * duration_ms / 1000))


async def _feed_pcm(stream: LocalOnnxSttStream, pcm_bytes: bytes, *, chunk_ms: int = 32) -> None:
    step = int(stream.sample_rate * chunk_ms / 1000) * 2
    for offset in range(0, len(pcm_bytes), step):
        await stream.send_pcm16(pcm_bytes[offset : offset + step])
        if stream._finalize_task is not None and not stream._finalize_task.done():
            await stream._finalize_task
        if stream._partial_task is not None and not stream._partial_task.done():
            await stream._partial_task


async def _drain_stt_events(stream: LocalOnnxSttStream) -> list[SttEvent]:
    out: list[SttEvent] = []
    while not stream._queue.empty():
        ev = stream._queue.get_nowait()
        if ev is not None:
            out.append(ev)
    return out


class _ScriptedWs:
    def __init__(self) -> None:
        self.inbound: asyncio.Queue[dict] = asyncio.Queue()
        self.sent_events: list[dict] = []
        self.reply_event = asyncio.Event()

    async def accept(self) -> None:
        return None

    async def send_text(self, data: str) -> None:
        import json

        ev = json.loads(data)
        self.sent_events.append(ev)
        if ev.get("type") == "agent_reply":
            self.reply_event.set()

    async def send_bytes(self, _data: bytes) -> None:
        return None

    async def receive(self) -> dict:
        return await self.inbound.get()

    def disconnect(self) -> None:
        self.inbound.put_nowait({"type": "websocket.disconnect", "code": 1000})


class _ScriptedSttStream:
    instances: list[_ScriptedSttStream] = []

    def __init__(self, engine, *, on_speech_activity=None, **_kwargs) -> None:
        self.engine = engine
        self.on_speech_activity = on_speech_activity
        self._queue: asyncio.Queue[SttEvent | None] = asyncio.Queue()
        self._closed = False
        _ScriptedSttStream.instances.append(self)

    async def connect(self) -> None:
        return None

    async def send_pcm16(self, _pcm_bytes: bytes) -> None:
        return None

    async def flush(self) -> None:
        return None

    async def trigger_speech_activity(self, speech_ms: int = 96) -> None:
        if self.on_speech_activity is not None:
            res = self.on_speech_activity(speech_ms)
            if asyncio.iscoroutine(res):
                await res

    def emit(self, text: str, *, is_final: bool = True, speech_final: bool = True) -> None:
        self._queue.put_nowait(
            SttEvent(text=text, is_final=is_final, speech_final=speech_final, confidence=0.95)
        )

    async def events(self):
        while True:
            ev = await self._queue.get()
            if ev is None:
                return
            yield ev

    async def close(self) -> None:
        if not self._closed:
            self._closed = True
            await self._queue.put(None)


def test_01_tz_scenario_1_full_flow_via_fastapi_and_engine(tmp_path: Path):
    app = create_app(
        AppSettings(
            db_path=tmp_path / "sc1.sqlite3",
            elevenlabs_api_key="",
            llm_api_key="",
        )
    )
    client = TestClient(app)

    s = client.post("/api/chat/start", json={"session_id": "qa-sc1", "caller_id": "+79991112233"})
    assert s.status_code == 200
    assert "Марина" in s.json()["reply_text"]

    t1 = client.post(
        "/api/chat/turn",
        json={
            "session_id": "qa-sc1",
            "text": "Здравствуйте! Хотим интернет на Комендантском проспекте, дом 17 корпус 1. Работаем из дома вдвоём, одновременные созвоны.",
        },
    ).json()
    assert t1["state"]["address"]["status"] == "READY"
    assert t1["state"]["recommendations"]["top_tariffs"][0]["tariff_id"] == "hochu_400"
    assert "после акции" in t1["reply_text"].casefold()

    t2 = client.post(
        "/api/chat/turn",
        json={
            "session_id": "qa-sc1",
            "text": "Свой новый гигабитный роутер. А когда акция закончится, сколько мы будем платить? Хотим после акции до 800 рублей в месяц.",
        },
    ).json()
    assert t2["state"]["recommendations"]["top_tariffs"][0]["tariff_id"] == "hochu_100"
    assert "850" in t2["reply_text"] and "700" in t2["reply_text"]

    t3 = client.post(
        "/api/chat/turn",
        json={
            "session_id": "qa-sc1",
            "text": "Отлично, выбираем Хочу СкайНэт 100 по годовому абонементу, оформляйте заявку! Завтра днём, этаж 5, кв 42, Анна Иванова, +79991112233.",
        },
    ).json()
    assert t3["should_end_call"] is True
    assert t3["ticket"] is not None
    tid = t3["ticket"]["ticket_id"]
    assert tid.startswith("SKY-")
    assert t3["ticket"]["ticket_type"] == "ORDER"
    assert t3["ticket"]["agreement_status"] == "CONDITIONS_AGREED"
    assert t3["state"]["order_fields"]["selected_tariff_id"] == "hochu_100"
    assert t3["audit"]["passed_all_critical"] is True
    assert t3["audit"]["score"] >= 90
    assert client.get(f"/api/tickets/{tid}").status_code == 200
    _assert_marina_guardrails(app.state.engine, "qa-sc1")


def test_02_tz_scenario_2_corpus_switch_resets_address_to_chk(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc2.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc2", caller_id="+79994445566")
            r1 = await engine.process_turn(
                "qa-sc2",
                "Парашютная улица, дом 18 к1, работаем из дома вдвоём.",
                deliver_immediately=True,
            )
            assert r1.state.address.verified is True
            assert r1.state.address.status == BuildingStatus.READY
            assert r1.state.recommendations is not None

            r2 = await engine.process_turn(
                "qa-sc2",
                "Секунду, это я сейчас тут живу. Переезжаю во второй!",
                deliver_immediately=True,
            )
            assert r2.state.address.corpus == "2"
            assert r2.state.address.verified is False
            assert r2.state.address.status == BuildingStatus.UNKNOWN
            assert r2.state.recommendations is None
            assert r2.state.conditions_confirmed is False
            assert r2.ticket is None

            r3 = await engine.process_turn(
                "qa-sc2",
                "Да, оформляйте запрос на проверку адреса, Илья Петров, телефон +79994445566.",
                deliver_immediately=True,
            )
            assert r3.ticket is not None
            assert r3.ticket.ticket_id.startswith("CHK-")
            assert r3.ticket.ticket_type == TicketType.ADDRESS_CHECK
            assert r3.ticket.agreement_status == AgreementStatus.TECH_CHECK_REQUIRED
            assert r3.audit is not None and r3.audit.passed_all_critical is True
            _assert_marina_guardrails(engine, "qa-sc2")
        finally:
            storage.close()

    asyncio.run(_run())


@pytest.mark.xfail(
    strict=True,
    reason="[BUG-02] docs/qa/release_audit.md: geo/spb_resolver.py:448-461 does not match house before street ('Дом 18 корпус 1 на Парашютной улице')",
)
def test_02b_house_before_street_corpus_bug():
    addr = resolve_spb_address("Дом 18 корпус 1 на Парашютной улице, работаем из дома вдвоём.")
    assert addr.street == "Парашютная улица"
    assert addr.house == "18"
    assert addr.corpus == "1"


def test_03_mid_phrase_1s_pause_merges_into_single_turn(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(ws_bridge, "LocalOnnxSttStream", _ScriptedSttStream)
    _ScriptedSttStream.instances.clear()
    assert compute_turn_wait_s("Нас двое…", speech_final=True) >= 1.2

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc3.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        seen_turns: list[str] = []
        orig = engine.process_turn

        async def spy(session_id: str, user_text: str, **kwargs):
            seen_turns.append(user_text)
            return await orig(session_id, user_text, **kwargs)

        engine.process_turn = spy  # type: ignore[method-assign]
        orch = VoiceSessionOrchestrator(
            engine=engine,
            smart_turn=SmartTurnV3Detector(tmp_path / "missing.onnx"),
            pace_outbound=False,
            call_logs_dir=tmp_path / "logs",
        )
        ws = _ScriptedWs()
        task = asyncio.create_task(orch.handle_websocket("qa-sc3", ws))  # type: ignore[arg-type]
        try:
            await asyncio.wait_for(ws.reply_event.wait(), timeout=2.0)
            ws.reply_event.clear()
            stream = _ScriptedSttStream.instances[-1]

            stream.emit("Нас двое…", is_final=True, speech_final=True)
            await asyncio.sleep(0.85)
            assert seen_turns == []

            await stream.trigger_speech_activity(96)
            stream.emit("ну, жена фильмы смотрит.", is_final=True, speech_final=True)
            await asyncio.wait_for(ws.reply_event.wait(), timeout=3.0)

            assert len(seen_turns) == 1
            assert seen_turns[0] == "Нас двое… ну, жена фильмы смотрит."
        finally:
            ws.disconnect()
            await asyncio.wait_for(task, timeout=2.0)
            storage.close()

    asyncio.run(_run())


def test_04_far_field_background_speech_rejected_by_mic_gate():
    async def _run() -> None:
        activities: list[int] = []
        debug_events: list[tuple[str, dict]] = []

        def vad_fn(frame: bytes, _sr: int) -> float:
            samples = struct.unpack(f"<{len(frame) // 2}h", frame)
            rms = math.sqrt(sum(s * s for s in samples) / max(1, len(samples)))
            return 0.92 if rms > 50.0 else 0.02

        turns = iter(["Комендантский семнадцать корпус один.", "Разговор на фоне."])
        eng = LocalOnnxSttEngine(transcriber=lambda _pcm, _sr: next(turns, "Фон."), vad_fn=vad_fn)
        stream = LocalOnnxSttStream(
            eng,
            on_speech_activity=lambda ms: activities.append(ms),
            on_debug_event=lambda kind, payload: debug_events.append((kind, payload)),
        )
        await stream.connect()

        await _feed_pcm(stream, _synth_speech_pcm(640, rms_target=6000.0) + _silence_pcm(800))
        evs1 = [ev for ev in await _drain_stt_events(stream) if ev.speech_final]
        assert len(evs1) == 1

        activities.clear()
        await _feed_pcm(stream, _synth_speech_pcm(1200, rms_target=700.0) + _silence_pcm(800))
        assert activities == []
        assert await _drain_stt_events(stream) == []

        await _feed_pcm(stream, _synth_speech_pcm(640, rms_target=1450.0) + _silence_pcm(800))
        assert await _drain_stt_events(stream) == []
        assert any(k == "stt_rejected_far_field" for k, _ in debug_events)
        await stream.close()

    asyncio.run(_run())


def test_05_mid_call_connection_check_allo_does_not_corrupt_offer(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc5.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc5", caller_id="c-sc5")
            r1 = await engine.process_turn(
                "qa-sc5",
                "Комендантский проспект, дом 17 корпус 1. Работаем из дома вдвоём.",
                deliver_immediately=True,
            )
            assert r1.state.order_fields.selected_tariff_id == "hochu_400"

            r_allo = await engine.process_turn("qa-sc5", "Алло, слышно?", deliver_immediately=True)
            assert r_allo.ticket is None
            assert r_allo.state.conditions_confirmed is False
            assert r_allo.state.address.verified is True
            assert r_allo.state.order_fields.selected_tariff_id == "hochu_400"
            assert "слышу" in r_allo.reply_text.casefold()
            _assert_marina_guardrails(engine, "qa-sc5")
        finally:
            storage.close()

    asyncio.run(_run())


def test_06_other_address_resets_confirmed_house(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc6.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc6", caller_id="c-sc6")
            await engine.process_turn(
                "qa-sc6",
                "Комендантский проспект, дом 17 корпус 1. Работаем вдвоём.",
                deliver_immediately=True,
            )
            r_conf = await engine.process_turn("qa-sc6", "Да, оформляйте!", deliver_immediately=True)
            assert r_conf.state.conditions_confirmed is True

            r_reset = await engine.process_turn("qa-sc6", "У меня другой адрес.", deliver_immediately=True)
            assert r_reset.ticket is None
            assert r_reset.state.address.street == ""
            assert r_reset.state.address.house == ""
            assert r_reset.state.address.verified is False
            assert r_reset.state.coverage is None
            assert r_reset.state.recommendations is None
            assert r_reset.state.conditions_confirmed is False
            assert r_reset.state.order_fields.selected_tariff_id == ""
            assert r_reset.state.node == DialogNode.ADDRESS_CHECK

            r_new = await engine.process_turn("qa-sc6", "Садовая улица, дом 129", deliver_immediately=True)
            assert r_new.state.address.street == "Садовая улица"
            assert r_new.state.address.status == BuildingStatus.READY
            _assert_marina_guardrails(engine, "qa-sc6")
        finally:
            storage.close()

    asyncio.run(_run())


def test_07_unknown_address_explicit_decline_creates_no_ticket(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc7.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc7", caller_id="c-sc7")
            r1 = await engine.process_turn("qa-sc7", "Невский проспект, дом 999", deliver_immediately=True)
            assert r1.state.address.status == BuildingStatus.UNKNOWN

            r2 = await engine.process_turn("qa-sc7", "Нет, не надо", deliver_immediately=True)
            assert r2.ticket is None
            assert r2.state.conditions_confirmed is False
            assert "не буду" in r2.reply_text.casefold()
            assert storage.list_tickets() == []
            _assert_marina_guardrails(engine, "qa-sc7")
        finally:
            storage.close()

    asyncio.run(_run())


def test_08_da_vse_verno_before_tariff_pitch_blocks_ticket(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc8.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc8", caller_id="c-sc8")
            r_addr = await engine.process_turn(
                "qa-sc8",
                "Комендантский проспект, дом 17 корпус 1",
                deliver_immediately=True,
            )
            assert r_addr.state.node == DialogNode.NEEDS_DISCOVERY

            # Before tariff pitch exists
            r_early = await engine.process_turn(
                "qa-sc8",
                "Да, всё верно, оформляйте! Анна Иванова, +79991112233",
                deliver_immediately=True,
            )
            assert r_early.ticket is None
            assert r_early.state.conditions_confirmed is False

            # Tariff pitch generated, but NOT delivered (heard_ratio < 0.8)
            r_pitch = await engine.process_turn(
                "qa-sc8",
                "Работаем из дома вдвоём, одновременные созвоны.",
                deliver_immediately=False,
            )
            engine.mark_reply_delivered("qa-sc8", r_pitch.reply_text, 0.35)
            r_premature = await engine.process_turn(
                "qa-sc8",
                "Да, всё верно!",
                deliver_immediately=True,
            )
            assert r_premature.ticket is None
            assert r_premature.state.conditions_confirmed is False
            assert storage.list_tickets() == []
            _assert_marina_guardrails(engine, "qa-sc8")
        finally:
            storage.close()

    asyncio.run(_run())


def test_09_barge_in_mid_phrase_interrupts_and_blocks_premature_consent(tmp_path: Path):
    ctrl = BargeInController()
    assert (
        ctrl.classify_mid_speech(
            agent_speaking=True,
            heard_ratio=0.35,
            text="Подождите, другой корпус",
            confidence=0.95,
        )
        == "interrupt"
    )
    assert (
        ctrl.classify_mid_speech(
            agent_speaking=True,
            heard_ratio=0.35,
            text="угу",
            confidence=0.95,
        )
        == "ignore_backchannel"
    )
    assert (
        ctrl.classify_mid_speech(
            agent_speaking=True,
            heard_ratio=0.15,
            text="Да.",
            confidence=0.95,
            is_filler=True,
        )
        == "interrupt"
    )

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc9.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc9", caller_id="c-sc9")
            await engine.process_turn(
                "qa-sc9",
                "Комендантский проспект, 17 корпус 1. Работаем из дома вдвоём.",
                deliver_immediately=False,
            )
            engine.mark_interrupted("qa-sc9", 0.45)
            ctx = engine.get_context("qa-sc9")
            assert ctx is not None and ctx.presented_tariffs is False

            r_da = await engine.process_turn("qa-sc9", "Да, оформляйте!", deliver_immediately=True)
            assert r_da.ticket is None
            assert r_da.state.conditions_confirmed is False
            _assert_marina_guardrails(engine, "qa-sc9")
        finally:
            storage.close()

    asyncio.run(_run())


def test_10_post_promo_question_discloses_monthly_and_abonements(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc10.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc10", caller_id="c-sc10")
            await engine.process_turn(
                "qa-sc10",
                "Комендантский проспект, 17 корпус 1. Работаем вдвоём из дома.",
                deliver_immediately=True,
            )
            r = await engine.process_turn("qa-sc10", "А сколько после акции?", deliver_immediately=True)
            assert r.ticket is None
            assert r.state.post_promo_explained is True
            for figure in ("1700", "950", "900", "850"):
                assert figure in r.reply_text
            _assert_marina_guardrails(engine, "qa-sc10")
        finally:
            storage.close()

    asyncio.run(_run())


def test_11_expensive_objection_offers_cheaper_or_abonement(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc11.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc11-promo", caller_id="c-sc11-p")
            await engine.process_turn(
                "qa-sc11-promo",
                "Комендантский проспект, 17 корпус 1. Работаем вдвоём из дома.",
                deliver_immediately=True,
            )
            r_exp = await engine.process_turn("qa-sc11-promo", "Дорого.", deliver_immediately=True)
            assert r_exp.ticket is None
            assert r_exp.state.conditions_confirmed is False
            assert "850" in r_exp.reply_text
            _assert_marina_guardrails(engine, "qa-sc11-promo")

            await engine.start_session("qa-sc11-base", caller_id="c-sc11-b")
            await engine.process_turn(
                "qa-sc11-base",
                "Невский проспект, дом 100. Работаю из дома один.",
                deliver_immediately=True,
            )
            r_soft = await engine.process_turn("qa-sc11-base", "Дорого.", deliver_immediately=True)
            assert r_soft.ticket is None
            assert "1100" in r_soft.reply_text
            _assert_marina_guardrails(engine, "qa-sc11-base")
        finally:
            storage.close()

    asyncio.run(_run())


def test_12_hesitation_podumayu_releases_tentative_booking(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc12.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc12", caller_id="c-sc12")
            await engine.process_turn(
                "qa-sc12",
                "Садовая улица, дом 129, живу один, фильмы.",
                deliver_immediately=True,
            )
            r_conf = await engine.process_turn("qa-sc12", "Да, оформляйте, на завтра.", deliver_immediately=True)
            assert r_conf.state.conditions_confirmed is True
            assert r_conf.state.order_fields.work_date == "Завтра"

            r_hes = await engine.process_turn("qa-sc12", "Подумаю.", deliver_immediately=True)
            assert r_hes.ticket is None
            assert r_hes.state.conditions_confirmed is False
            assert r_hes.state.order_fields.work_date == ""
            assert r_hes.state.order_fields.work_time == ""
            assert "бронь сняла" in r_hes.reply_text.casefold()
            _assert_marina_guardrails(engine, "qa-sc12")
        finally:
            storage.close()

    asyncio.run(_run())


def test_13_old_router_5_years_warns_100mbps_bottleneck(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc13.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc13", caller_id="c-sc13")
            await engine.process_turn(
                "qa-sc13",
                "Комендантский проспект, 17 корпус 1. Работаем из дома вдвоём.",
                deliver_immediately=True,
            )
            r_warn = await engine.process_turn("qa-sc13", "Старый роутер 5 лет.", deliver_immediately=True)
            assert r_warn.state.needs.has_own_router is True
            assert r_warn.state.needs.router_age_years == 5
            assert r_warn.state.needs.router_gigabit is False
            assert r_warn.state.recommendations is not None
            assert r_warn.state.recommendations.router_warning is not None
            assert "сотни" in r_warn.reply_text.casefold()
            assert "3500" in r_warn.reply_text
            _assert_marina_guardrails(engine, "qa-sc13")
        finally:
            storage.close()

    asyncio.run(_run())


@pytest.mark.xfail(
    strict=True,
    reason="[BUG-01] docs/qa/release_audit.md: offline regex in dialog/llm_client.py:427 & dialog/flows.py:342 misses 'Свой роутер, ему 5 лет'",
)
def test_13b_old_router_svoy_router_emu_5_let_regression_bug(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc13b.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc13b", caller_id="c-sc13b")
            await engine.process_turn(
                "qa-sc13b",
                "Комендантский проспект, 17 корпус 1. Работаем из дома вдвоём.",
                deliver_immediately=True,
            )
            r = await engine.process_turn("qa-sc13b", "Свой роутер, ему 5 лет", deliver_immediately=True)
            assert r.state.recommendations is not None
            assert r.state.recommendations.router_warning is not None
            assert "сотни" in r.reply_text.casefold()
        finally:
            storage.close()

    asyncio.run(_run())


def test_14_vtoroy_murinsky_51_and_murinskaya_doroga_51_k1(tmp_path: Path):
    a1 = resolve_spb_address("Второй Муринский 51")
    assert a1.city == "Санкт-Петербург"
    assert a1.street == "2-й Муринский проспект"
    assert a1.house == "51"
    assert a1.corpus == ""

    a2 = resolve_spb_address("Муринская дорога 51 корпус 1")
    assert a2.city == "Санкт-Петербург"
    assert a2.street == "Муринская дорога"
    assert a2.house == "51"
    assert a2.corpus == "1"

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc14.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc14-a")
            r1 = await engine.process_turn("qa-sc14-a", "Второй Муринский 51", deliver_immediately=True)
            assert r1.state.address.city == "Санкт-Петербург"
            assert r1.state.address.street == "2-й Муринский проспект"
            assert r1.state.address.house == "51"
            assert r1.state.address.status in (BuildingStatus.READY, BuildingStatus.UNKNOWN)

            await engine.start_session("qa-sc14-b")
            r2 = await engine.process_turn("qa-sc14-b", "Муринская дорога 51 корпус 1", deliver_immediately=True)
            assert r2.state.address.city == "Санкт-Петербург"
            assert r2.state.address.street == "Муринская дорога"
            assert r2.state.address.house == "51"
            assert r2.state.address.corpus == "1"
            assert r2.state.address.status in (BuildingStatus.READY, BuildingStatus.UNKNOWN)
            _assert_marina_guardrails(engine, "qa-sc14-a")
            _assert_marina_guardrails(engine, "qa-sc14-b")
        finally:
            storage.close()

    asyncio.run(_run())


def test_15_murino_and_kudrovo_suburbs_and_statuses(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc15.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc15-mur", caller_id="c-mur")
            rm1 = await engine.process_turn(
                "qa-sc15-mur",
                "В Мурине, бульвар Менделеева, 24 корпус 3",
                deliver_immediately=True,
            )
            assert rm1.state.address.city == "Мурино"
            assert rm1.state.address.status == BuildingStatus.PLANNED
            rm2 = await engine.process_turn(
                "qa-sc15-mur",
                "Да, оставьте контакты, Олег Смирнов, +79992223344",
                deliver_immediately=True,
            )
            assert rm2.ticket is not None
            assert rm2.ticket.ticket_type == TicketType.PLANNED_LEAD
            assert rm2.ticket.ticket_id.startswith("PLN-")
            _assert_marina_guardrails(engine, "qa-sc15-mur")

            await engine.start_session("qa-sc15-kud", caller_id="c-kud")
            rk1 = await engine.process_turn(
                "qa-sc15-kud",
                "Кудрово, Европейский проспект, дом 8. Живу один, нужен базовый интернет.",
                deliver_immediately=True,
            )
            assert rk1.state.address.city == "Кудрово"
            assert rk1.state.address.status == BuildingStatus.READY
            assert rk1.state.recommendations is not None
            assert rk1.state.recommendations.top_tariffs[0].tariff_id == "hochu_100"
            rk2 = await engine.process_turn(
                "qa-sc15-kud",
                "Оформляйте, Алексей Соколов, 3 этаж, квартира 15, +79993334455, завтра утром.",
                deliver_immediately=True,
            )
            assert rk2.ticket is not None
            assert rk2.ticket.ticket_id.startswith("SKY-")
            _assert_marina_guardrails(engine, "qa-sc15-kud")
        finally:
            storage.close()

    asyncio.run(_run())


def test_16_tech_support_routing_no_internet(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc16.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc16", caller_id="c-sc16")
            r = await engine.process_turn(
                "qa-sc16",
                "Интернет не работает, красный индикатор мигает.",
                deliver_immediately=True,
            )
            assert r.state.intent == IntentType.TECH_SUPPORT
            assert r.should_end_call is True
            assert r.ticket is not None
            assert r.ticket.ticket_type == TicketType.TECH_SUPPORT
            assert r.ticket.agreement_status == AgreementStatus.ROUTED_TO_DEPARTMENT
            assert r.audit is not None and r.audit.score == 100
            _assert_marina_guardrails(engine, "qa-sc16")
        finally:
            storage.close()

    asyncio.run(_run())


def test_17_office_b2b_routing_and_b2b_only_building(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc17.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc17-intent", caller_id="c-b2b-1")
            r1 = await engine.process_turn(
                "qa-sc17-intent",
                "Нужен интернет в офис для юридического лица.",
                deliver_immediately=True,
            )
            assert r1.state.intent == IntentType.B2B
            assert r1.ticket is not None
            assert r1.ticket.ticket_type == TicketType.B2B
            assert r1.ticket.agreement_status == AgreementStatus.ROUTED_TO_DEPARTMENT
            assert r1.audit is not None and r1.audit.score == 100
            _assert_marina_guardrails(engine, "qa-sc17-intent")

            await engine.start_session("qa-sc17-addr", caller_id="c-b2b-2")
            r2 = await engine.process_turn("qa-sc17-addr", "Комендантский проспект, дом 2", deliver_immediately=True)
            assert r2.state.address.status == BuildingStatus.B2B_ONLY
            assert r2.ticket is None
            r3 = await engine.process_turn(
                "qa-sc17-addr",
                "Да, передайте менеджеру, меня зовут Сергей, +79995556677",
                deliver_immediately=True,
            )
            assert r3.ticket is not None
            assert r3.ticket.ticket_type == TicketType.B2B
            _assert_marina_guardrails(engine, "qa-sc17-addr")
        finally:
            storage.close()

    asyncio.run(_run())


def test_18_disconnect_session_resume_30min_and_davay_snachala_reset(tmp_path: Path):
    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "sc18.sqlite3")
        engine1 = MarinaDialogEngine(storage=storage)
        try:
            await engine1.start_session("qa-sc18-a", caller_id="+79997778899")
            await engine1.process_turn(
                "qa-sc18-a",
                "Комендантский проспект, дом 17 корпус 1. Работаем из дома вдвоём.",
                deliver_immediately=True,
            )
            await engine1.simulate_drop("qa-sc18-a")

            # Reconnect within 30-minute TTL -> resumes and continues
            engine2 = MarinaDialogEngine(storage=storage)
            res = await engine2.start_session("qa-sc18-b", caller_id="+79997778899")
            assert res.resumed_from_checkpoint is True
            assert "Комендантский" in res.reply_text

            r_cont = await engine2.process_turn("qa-sc18-b", "Да, продолжим.", deliver_immediately=True)
            assert r_cont.resumed_from_checkpoint is True
            assert r_cont.state.address.verified is True

            # Hard reset via "давай сначала" clears address, needs, and recommendations
            r_reset = await engine2.process_turn("qa-sc18-b", "Давай сначала.", deliver_immediately=True)
            assert r_reset.state.address.street == ""
            assert r_reset.state.coverage is None
            assert r_reset.state.recommendations is None
            assert r_reset.state.node == DialogNode.ADDRESS_CHECK
            _assert_marina_guardrails(engine2, "qa-sc18-b")

            # Subsequent call with same caller_id starts clean after reset
            engine3 = MarinaDialogEngine(storage=storage)
            fresh = await engine3.start_session("qa-sc18-c", caller_id="+79997778899")
            assert fresh.resumed_from_checkpoint is False
        finally:
            storage.close()

    asyncio.run(_run())


def test_19_very_quiet_near_field_speech_passes_and_levels_cleanly():
    async def _run() -> None:
        def vad_fn(frame: bytes, _sr: int) -> float:
            samples = struct.unpack(f"<{len(frame) // 2}h", frame)
            rms = math.sqrt(sum(s * s for s in samples) / max(1, len(samples)))
            return 0.92 if rms > 50.0 else 0.02

        eng = LocalOnnxSttEngine(
            transcriber=lambda _pcm, _sr: "Садовая сто двадцать девять.",
            vad_fn=vad_fn,
        )
        stream = LocalOnnxSttStream(eng)
        await stream.connect()

        quiet_pcm = _synth_speech_pcm(700, rms_target=600.0)
        await _feed_pcm(stream, quiet_pcm + _silence_pcm(800))
        evs = [ev for ev in await _drain_stt_events(stream) if ev.speech_final]
        assert len(evs) == 1
        assert evs[0].text == "Садовая сто двадцать девять."

        leveled = InboundLeveler(sample_rate=16000, enabled=True).process_pcm16(quiet_pcm)
        metrics = compute_pcm16_metrics(leveled)
        assert -23.5 <= metrics["rms_dbfs"] <= -17.5
        assert metrics["clipping_pct"] == 0.0
        assert metrics["static_suspected"] is False

        # Sub-floor noise (350 RMS < gate_abs_floor_rms=500) stays suppressed
        await _feed_pcm(stream, _synth_speech_pcm(800, rms_target=350.0) + _silence_pcm(800))
        assert await _drain_stt_events(stream) == []
        await stream.close()

    asyncio.run(_run())


def test_20_long_15s_monologue_and_end_to_end_guardrails(tmp_path: Path):
    async def _run() -> None:
        def vad_fn(frame: bytes, _sr: int) -> float:
            samples = struct.unpack(f"<{len(frame) // 2}h", frame)
            rms = math.sqrt(sum(s * s for s in samples) / max(1, len(samples)))
            return 0.90 if rms > 50.0 else 0.02

        monologue = (
            "Здравствуйте, хотим подключить интернет на Комендантский проспект, дом 17 корпус 1, "
            "работаем из дома вдвоём с одновременными созвонами, смотрим 4K фильмы, "
            "старый роутер 5 лет, хотим понять цену после акции."
        )
        stt_eng = LocalOnnxSttEngine(transcriber=lambda _pcm, _sr: monologue, vad_fn=vad_fn)
        stream = LocalOnnxSttStream(stt_eng)
        await stream.connect()

        # Continuous 15s speech (< max_utterance_ms=18000) finishes as 1 single final utterance
        await _feed_pcm(stream, _synth_speech_pcm(15000, rms_target=3500.0) + _silence_pcm(1300))
        finals = [ev for ev in await _drain_stt_events(stream) if ev.speech_final]
        assert len(finals) == 1
        assert finals[0].text == monologue
        await stream.close()

        storage = SkyNetStorage(tmp_path / "sc20.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            await engine.start_session("qa-sc20", caller_id="c-sc20")
            r1 = await engine.process_turn("qa-sc20", finals[0].text, deliver_immediately=True)
            assert r1.state.address.street == "Комендантский проспект"
            assert r1.state.address.house == "17"
            assert r1.state.address.corpus == "1"
            assert r1.state.address.status == BuildingStatus.READY
            assert r1.state.recommendations is not None
            assert r1.state.recommendations.router_warning is not None
            assert r1.state.post_promo_explained is True
            _assert_marina_guardrails(engine, "qa-sc20")
        finally:
            storage.close()

    asyncio.run(_run())


@pytest.mark.xfail(
    strict=True,
    reason="[BUG-03] docs/qa/release_audit.md: geo/spb_resolver.py:371-388,434-461 fails on unstripped lead ('мы переехали на') + multi-comma gap after flat/floor strip",
)
def test_20b_long_monologue_with_unstripped_lead_and_flat_commas_bug():
    monologue = (
        "Здравствуйте, мы переехали на Комендантский проспект дом 17 корпус 1, "
        "квартира 42, этаж 5, живём вдвоём с женой, работаем из дома."
    )
    addr = resolve_spb_address(monologue)
    assert addr.street == "Комендантский проспект"
    assert addr.house == "17"
    assert addr.corpus == "1"
