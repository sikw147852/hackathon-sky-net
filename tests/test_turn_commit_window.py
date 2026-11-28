"""Tests for turn commit window, Smart Turn v3 ONNX/heuristic fallback, speculative extract, and transactional turn rollback."""
from __future__ import annotations

import asyncio
import copy
import json
import math
from pathlib import Path
import struct
import time
from typing import Any

from fastapi.testclient import TestClient
import httpx

from app.config import AppSettings
from app.server import create_app
from contracts.interfaces import SttEvent
from contracts.schemas import ConsultState, DialogNode, DialogTurnResult, ExtractedTurn
from dialog.engine import MarinaDialogEngine
from dialog.llm_client import OpenAICompatibleExtractor
from dialog.state import DialogRuntimeContext
from scripts.download_smart_turn import download_model
from skynet_domain.storage import SkyNetStorage
import voice_core.ws_bridge as ws_bridge
from voice_core.smart_turn import (
    RollingPcmBuffer,
    SmartTurnV3Detector,
    compute_whisper_log_mel_features,
    resample_to_16k_float32,
)
from voice_core.turn_bargein import compute_turn_wait_s
from voice_core.ws_bridge import VoiceSessionOrchestrator


class _MemoryWebSocket:
    """In-memory FastAPI WebSocket stand-in for deterministic single-loop VoiceSessionOrchestrator tests."""

    def __init__(self) -> None:
        self.accepted = False
        self.inbound: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.sent_events: list[dict[str, Any]] = []
        self.sent_bytes: list[bytes] = []
        self.reply_event = asyncio.Event()

    async def accept(self) -> None:
        self.accepted = True

    async def send_text(self, data: str) -> None:
        ev = json.loads(data)
        self.sent_events.append(ev)
        if ev.get("type") == "agent_reply":
            self.reply_event.set()

    async def send_bytes(self, data: bytes) -> None:
        self.sent_bytes.append(data)

    async def receive(self) -> dict[str, Any]:
        return await self.inbound.get()

    def push_bytes(self, pcm: bytes) -> None:
        self.inbound.put_nowait({"type": "websocket.receive", "bytes": pcm})

    def push_text(self, payload: dict[str, Any]) -> None:
        self.inbound.put_nowait({"type": "websocket.receive", "text": json.dumps(payload)})

    def disconnect(self, code: int = 1000) -> None:
        self.inbound.put_nowait({"type": "websocket.disconnect", "code": code})


class _FakeSttStream:
    """Scriptable async STT stream matching LocalOnnxSttStream's constructor & async interface."""

    instances: list[_FakeSttStream] = []

    def __init__(
        self,
        engine: Any,
        *,
        smart_turn: Any = None,
        denoiser: Any = None,
        endpoint_silence_ms: int = 600,
        on_speech_activity: Any = None,
        on_debug_event: Any = None,
        **_kwargs: Any,
    ) -> None:
        self.engine = engine
        self.smart_turn = smart_turn
        self.denoiser = denoiser
        self.endpoint_silence_ms = endpoint_silence_ms
        self.on_speech_activity = on_speech_activity
        self.on_debug_event = on_debug_event
        self._queue: asyncio.Queue[SttEvent | None] = asyncio.Queue()
        self._closed = False
        _FakeSttStream.instances.append(self)

    async def connect(self) -> None:
        return None

    async def send_pcm16(self, pcm_bytes: bytes) -> None:
        return None

    async def flush(self) -> None:
        return None

    async def trigger_speech_activity(self, speech_ms: int = 96) -> None:
        if self.on_speech_activity is not None:
            res = self.on_speech_activity(speech_ms)
            if asyncio.iscoroutine(res):
                await res

    def emit(self, text: str, *, is_final: bool = True, speech_final: bool = True, confidence: float = 0.95) -> None:
        self._queue.put_nowait(
            SttEvent(text=text, is_final=is_final, speech_final=speech_final, confidence=confidence)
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


def _read_call_events(call_logs_dir: Path) -> list[dict[str, Any]]:
    files = list(call_logs_dir.glob("*/events.jsonl"))
    assert len(files) == 1, f"Expected 1 events.jsonl under {call_logs_dir}, found {files}"
    return [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines() if line.strip()]


def _synth_pcm(duration_ms: int = 1000, *, sample_rate: int = 16000) -> bytes:
    n = int(sample_rate * duration_ms / 1000)
    return struct.pack(
        f"<{n}h",
        *[int(6000 * math.sin(2.0 * math.pi * 220.0 * i / sample_rate)) for i in range(n)],
    )


def test_compute_turn_wait_heuristics():
    # Short confirmations and direct questions commit quickly (0.35-0.50 s)
    for phrase in ("Да.", "Нет.", "Ага.", "Окей.", "Сколько стоит после акции?", "А сколько после акции"):
        w = compute_turn_wait_s(phrase, speech_final=True)
        assert 0.35 <= w <= 0.50, f"{phrase!r} wait={w}"

    # Narration & multi-clause statements wait longer (0.90-1.40 s)
    for phrase in (
        "Я работаю дома.",
        "У меня обычно два человека, я и девушка.",
        "Ну, у меня обычно два человека: я и девушка. Я дома работаю, там, я айтишник там.",
    ):
        w = compute_turn_wait_s(phrase, speech_final=True)
        assert 0.90 <= w <= 1.40, f"{phrase!r} wait={w}"

    # Expanded dangling tails (including trailing period inserted by GigaAM) get long wait
    for tail in ("там.", "вот.", "ну.", "типа.", "короче.", "значит.", "это.", "…я айтишник там."):
        w = compute_turn_wait_s(tail, speech_final=True)
        assert w >= 1.25, f"{tail!r} wait={w}"

    # Compatibility with LocalOnnxSttStream pre-final checks (speech_final=False)
    assert compute_turn_wait_s("Подключите меня пожалуйста.", speech_final=False) <= 0.40
    assert compute_turn_wait_s("Дом восемнадцать корпус.", speech_final=False) > 1.0


def test_smart_turn_v3_features_rolling_buffer_and_missing_model_fallback(tmp_path):
    ring = RollingPcmBuffer(max_seconds=2.0, sample_rate=8000)
    pcm_1s_8k = _synth_pcm(1000, sample_rate=8000)
    ring.append(pcm_1s_8k * 3)
    assert len(ring.read_bytes()) == 2 * 8000 * 2  # 32000 bytes, PCM16-aligned

    arr16 = resample_to_16k_float32(pcm_1s_8k, 8000)
    assert arr16.size == 16000
    feats = compute_whisper_log_mel_features(arr16, do_normalize=True)
    assert feats.shape == (80, 800)

    # Missing model falls back cleanly to heuristic_ru
    missing_det = SmartTurnV3Detector(tmp_path / "does_not_exist.onnx", enabled=True)
    assert missing_det.available is False
    assert missing_det.mode == "heuristic_ru"
    assert missing_det.warmup() is None
    fallback_res = missing_det.predict_pcm16(_synth_pcm(500, sample_rate=16000), sample_rate=16000)
    assert fallback_res.used_model is False

    app_off = create_app(
        AppSettings(
            db_path=tmp_path / "off.sqlite3",
            elevenlabs_api_key="",
            llm_api_key="",
            smart_turn_model_path=str(tmp_path / "does_not_exist.onnx"),
        )
    )
    client = TestClient(app_off)
    assert client.get("/health").json()["smart_turn_mode"] == "heuristic_ru"

    # Injected ONNX session exposes mode="onnx" and runs inference on (1, 80, 800)
    class _FakeOrtSession:
        def __init__(self, prob: float) -> None:
            self.prob = prob
            self.last_shape: tuple[int, ...] | None = None

        def run(self, _outputs: Any, feeds: dict[str, Any]) -> list[Any]:
            self.last_shape = tuple(feeds["input_features"].shape)
            return [[[self.prob]]]

    fake_sess = _FakeOrtSession(0.84)
    onnx_det = SmartTurnV3Detector(enabled=True, session=fake_sess)
    assert onnx_det.available is True
    assert onnx_det.mode == "onnx"
    assert isinstance(onnx_det.warmup(), float)
    res_on = onnx_det.predict_pcm16(_synth_pcm(500, sample_rate=16000), sample_rate=16000)
    assert fake_sess.last_shape == (1, 80, 800)
    assert res_on.used_model is True
    assert res_on.complete is True
    assert abs(res_on.probability - 0.84) < 1e-6

    app_off.state.orchestrator.smart_turn = onnx_det
    assert client.get("/health").json()["smart_turn_mode"] == "onnx"


def test_finals_with_085s_pause_merge_into_single_turn(monkeypatch, tmp_path):
    monkeypatch.setattr(ws_bridge, "LocalOnnxSttStream", _FakeSttStream)
    _FakeSttStream.instances.clear()

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "merge.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        process_calls: list[tuple[str, Any]] = []
        orig_process = engine.process_turn

        async def spy_process(session_id: str, user_text: str, *, on_filler=None, pre_extracted=None, **kwargs):
            process_calls.append((user_text, pre_extracted))
            return await orig_process(
                session_id,
                user_text,
                on_filler=on_filler,
                pre_extracted=pre_extracted,
                **kwargs,
            )

        engine.process_turn = spy_process  # type: ignore[method-assign]
        call_logs_dir = tmp_path / "logs"
        orch = VoiceSessionOrchestrator(
            engine=engine,
            smart_turn=SmartTurnV3Detector(tmp_path / "missing.onnx"),
            pace_outbound=False,
            call_logs_dir=call_logs_dir,
        )
        ws = _MemoryWebSocket()
        task = asyncio.create_task(orch.handle_websocket("s-merge", ws))  # type: ignore[arg-type]
        try:
            await asyncio.wait_for(ws.reply_event.wait(), timeout=2.0)  # greeting
            ws.reply_event.clear()
            stream = _FakeSttStream.instances[-1]
            assert stream.endpoint_silence_ms == 520

            stream.emit("Я дома работаю, там, я айтишник там.", is_final=True, speech_final=True)
            await asyncio.sleep(0.85)
            assert len(process_calls) == 0

            await stream.trigger_speech_activity(96)
            stream.emit("Вот.", is_final=False, speech_final=False)
            await asyncio.sleep(0.10)
            stream.emit("Вот. Ну, фильмы иногда смотрим.", is_final=True, speech_final=True)

            await asyncio.wait_for(ws.reply_event.wait(), timeout=3.0)
            assert len(process_calls) == 1
            merged_text, used_pre = process_calls[0]
            assert merged_text == "Я дома работаю, там, я айтишник там. Вот. Ну, фильмы иногда смотрим."
            assert used_pre is None  # Stale speculative extract on part 1 was cancelled cleanly
        finally:
            ws.disconnect()
            await asyncio.wait_for(task, timeout=2.0)
            storage.close()

        events = _read_call_events(call_logs_dir)
        commits = [e for e in events if e["type"] == "turn_commit"]
        assert len(commits) == 1
        assert commits[0]["payload"]["merged_parts"] == 2
        assert commits[0]["payload"]["smart_turn_prob"] is None
        assert [e for e in events if e["type"] == "turn_superseded"] == []
        assert [e for e in events if e["type"] == "suppressed_overlap"] == []

    asyncio.run(_run())


def test_short_da_commits_within_05s_and_uses_speculative_extract(monkeypatch, tmp_path):
    monkeypatch.setattr(ws_bridge, "LocalOnnxSttStream", _FakeSttStream)
    _FakeSttStream.instances.clear()

    async def _run() -> None:
        storage = SkyNetStorage(tmp_path / "da.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        extractor_calls: list[tuple[str, bool]] = []
        process_calls: list[tuple[str, Any]] = []

        class _FakeSpecExtractor(OpenAICompatibleExtractor):
            def __init__(self) -> None:
                super().__init__(api_key="", model="offline")

            async def __call__(
                self,
                user_text: str,
                state: ConsultState,
                recent_turns: list[dict[str, str]],
                **_kwargs: Any,
            ) -> ExtractedTurn:
                extractor_calls.append((user_text, state.conditions_confirmed))
                # Mutate the passed copy to prove live ctx.state is never affected by speculative run
                state.conditions_confirmed = True
                return ExtractedTurn(confirm_order=True)

        engine.extractor = _FakeSpecExtractor()
        orig_process = engine.process_turn

        async def spy_process(session_id: str, user_text: str, *, on_filler=None, pre_extracted=None, **kwargs):
            # Live state must still have conditions_confirmed=False before process_turn merges pre_extracted
            live_ctx = engine.get_context(session_id)
            assert live_ctx is not None
            assert live_ctx.state.conditions_confirmed is False
            process_calls.append((user_text, pre_extracted))
            return await orig_process(
                session_id,
                user_text,
                on_filler=on_filler,
                pre_extracted=pre_extracted,
                **kwargs,
            )

        engine.process_turn = spy_process  # type: ignore[method-assign]
        call_logs_dir = tmp_path / "logs"
        orch = VoiceSessionOrchestrator(
            engine=engine,
            smart_turn=SmartTurnV3Detector(tmp_path / "missing.onnx"),
            pace_outbound=False,
            call_logs_dir=call_logs_dir,
        )
        ws = _MemoryWebSocket()
        task = asyncio.create_task(orch.handle_websocket("s-da", ws))  # type: ignore[arg-type]
        try:
            await asyncio.wait_for(ws.reply_event.wait(), timeout=2.0)
            ws.reply_event.clear()
            stream = _FakeSttStream.instances[-1]

            t0 = time.monotonic()
            stream.emit("Да.", is_final=True, speech_final=True)
            await asyncio.wait_for(ws.reply_event.wait(), timeout=1.5)
            elapsed = time.monotonic() - t0

            assert elapsed <= 0.65
            assert len(extractor_calls) == 1
            assert len(process_calls) == 1
            assert process_calls[0][0] == "Да."
            assert isinstance(process_calls[0][1], ExtractedTurn)
            assert process_calls[0][1].confirm_order is True
        finally:
            ws.disconnect()
            await asyncio.wait_for(task, timeout=2.0)
            storage.close()

        events = _read_call_events(call_logs_dir)
        commits = [e for e in events if e["type"] == "turn_commit"]
        assert len(commits) == 1
        assert commits[0]["payload"]["wait_s"] <= 0.50
        assert commits[0]["payload"]["merged_parts"] == 1

    asyncio.run(_run())


def test_text_turn_not_delayed_by_commit_window(tmp_path):
    app = create_app(
        AppSettings(
            db_path=tmp_path / "text_ws.sqlite3",
            elevenlabs_api_key="",
            llm_api_key="",
            smart_turn_model_path=str(tmp_path / "missing.onnx"),
        )
    )
    client = TestClient(app)
    with client.websocket_connect("/ws/voice/text-fast") as ws:
        assert ws.receive_json()["type"] == "ready"
        assert ws.receive_json()["type"] == "agent_reply"
        assert ws.receive_json()["type"] == "state_update"

        t0 = time.monotonic()
        ws.send_json({"type": "text_turn", "text": "Я дома работаю, там, я айтишник там."})
        types_seen: list[str] = []
        while "agent_reply" not in types_seen:
            ev = ws.receive_json()
            types_seen.append(ev["type"])
        elapsed = time.monotonic() - t0
        assert elapsed < 0.35
        assert "transcript" in types_seen


def test_superseded_turn_restores_snapshot_and_reprocesses_combined(monkeypatch, tmp_path):
    monkeypatch.setattr(ws_bridge, "LocalOnnxSttStream", _FakeSttStream)

    class _TxMockEngine:
        def __init__(self) -> None:
            self.sessions: dict[str, dict[str, Any]] = {}
            self.restores: list[dict[str, Any]] = []
            self.process_calls: list[tuple[str, int, list[str]]] = []

        def get_context(self, session_id: str) -> DialogRuntimeContext | None:
            data = self.sessions.get(session_id)
            return data["ctx"] if data else None

        def snapshot_session(self, session_id: str) -> object:
            return copy.deepcopy(self.sessions[session_id])

        def restore_session(self, session_id: str, snap: object) -> None:
            restored = copy.deepcopy(snap)
            self.sessions[session_id] = restored
            self.restores.append({"step": restored["step"], "history": list(restored["history"])})

        async def start_session(self, session_id: str, *, caller_id: str = "") -> DialogTurnResult:
            st = ConsultState(session_id=session_id, caller_id=caller_id, node=DialogNode.GREETING_ROUTER)
            ctx = DialogRuntimeContext(state=st)
            self.sessions[session_id] = {"ctx": ctx, "step": 0, "history": []}
            return DialogTurnResult(session_id=session_id, reply_text="Здравствуйте, я Марина.", state=st)

        async def process_turn(
            self,
            session_id: str,
            user_text: str,
            *,
            on_filler=None,
            pre_extracted=None,
        ) -> DialogTurnResult:
            sess = self.sessions[session_id]
            self.process_calls.append((user_text, sess["step"], list(sess["history"])))
            sess["step"] += 1
            sess["history"].append(user_text)
            if len(self.process_calls) == 1:
                await asyncio.sleep(0.20)
                return DialogTurnResult(
                    session_id=session_id,
                    reply_text="СУПРЕССЕД: тариф за 575 рублей.",
                    state=sess["ctx"].state,
                )
            return DialogTurnResult(
                session_id=session_id,
                reply_text=f"ПРИНЯТО: {user_text}",
                state=sess["ctx"].state,
            )

        def mark_interrupted(self, session_id: str, heard_ratio: float) -> None:
            return None

        async def simulate_drop(self, session_id: str) -> None:
            return None

    async def _run_tx() -> None:
        _FakeSttStream.instances.clear()
        engine = _TxMockEngine()
        call_logs_dir = tmp_path / "logs_tx"
        orch = VoiceSessionOrchestrator(
            engine=engine,  # type: ignore[arg-type]
            smart_turn=SmartTurnV3Detector(tmp_path / "missing.onnx"),
            pace_outbound=False,
            call_logs_dir=call_logs_dir,
        )
        ws = _MemoryWebSocket()
        task = asyncio.create_task(orch.handle_websocket("s-tx", ws))  # type: ignore[arg-type]
        try:
            await asyncio.wait_for(ws.reply_event.wait(), timeout=2.0)
            ws.reply_event.clear()
            stream = _FakeSttStream.instances[-1]

            stream.emit("Да.", is_final=True, speech_final=True)
            await asyncio.sleep(0.45)  # Turn 1 has entered process_turn and is sleeping 0.20s
            await stream.trigger_speech_activity(96)
            stream.emit("Нет, лучше подешевле.", is_final=True, speech_final=True)

            await asyncio.wait_for(ws.reply_event.wait(), timeout=3.0)
            assert len(engine.restores) == 1
            assert engine.restores[0] == {"step": 0, "history": []}
            assert len(engine.process_calls) == 2
            assert engine.process_calls[0] == ("Да.", 0, [])
            assert engine.process_calls[1] == ("Да. Нет, лучше подешевле.", 0, [])

            replies = [e["payload"]["text"] for e in ws.sent_events if e["type"] == "agent_reply"]
            assert not any("СУПРЕССЕД" in r for r in replies)
            assert any("ПРИНЯТО: Да. Нет, лучше подешевле." in r for r in replies)
        finally:
            ws.disconnect()
            await asyncio.wait_for(task, timeout=2.0)

        events = _read_call_events(call_logs_dir)
        sup = [e for e in events if e["type"] == "turn_superseded"]
        assert len(sup) == 1
        assert sup[0]["payload"]["restored_snapshot"] is True

    asyncio.run(_run_tx())

    # Legacy fallback when engine does NOT expose snapshot_session/restore_session
    class _LegacyMockEngine:
        def __init__(self) -> None:
            self.rollbacks: list[str] = []
            self.st = ConsultState(session_id="s-leg", node=DialogNode.GREETING_ROUTER)
            self.ctx = DialogRuntimeContext(state=self.st)

        def get_context(self, _sid: str) -> DialogRuntimeContext:
            return self.ctx

        async def start_session(self, session_id: str, *, caller_id: str = "") -> DialogTurnResult:
            return DialogTurnResult(session_id=session_id, reply_text="Привет!", state=self.st)

        async def process_turn(self, session_id: str, user_text: str, *, on_filler=None) -> DialogTurnResult:
            if user_text == "Да.":
                await asyncio.sleep(0.20)
                return DialogTurnResult(session_id=session_id, reply_text="Старый ответ.", state=self.st)
            return DialogTurnResult(session_id=session_id, reply_text=f"Ок: {user_text}", state=self.st)

        def rollback_unspoken_reply(self, _sid: str, reply_text: str) -> bool:
            self.rollbacks.append(reply_text)
            return True

        def mark_interrupted(self, _sid: str, _ratio: float) -> None:
            return None

        async def simulate_drop(self, _sid: str) -> None:
            return None

    async def _run_legacy() -> None:
        _FakeSttStream.instances.clear()
        engine = _LegacyMockEngine()
        call_logs_dir = tmp_path / "logs_legacy"
        orch = VoiceSessionOrchestrator(
            engine=engine,  # type: ignore[arg-type]
            smart_turn=SmartTurnV3Detector(tmp_path / "missing.onnx"),
            pace_outbound=False,
            call_logs_dir=call_logs_dir,
        )
        ws = _MemoryWebSocket()
        task = asyncio.create_task(orch.handle_websocket("s-leg", ws))  # type: ignore[arg-type]
        try:
            await asyncio.wait_for(ws.reply_event.wait(), timeout=2.0)
            ws.reply_event.clear()
            stream = _FakeSttStream.instances[-1]

            stream.emit("Да.", is_final=True, speech_final=True)
            await asyncio.sleep(0.45)
            await stream.trigger_speech_activity(96)
            stream.emit("А сколько стоит?", is_final=True, speech_final=True)

            await asyncio.wait_for(ws.reply_event.wait(), timeout=3.0)
            assert engine.rollbacks == ["Старый ответ."]
        finally:
            ws.disconnect()
            await asyncio.wait_for(task, timeout=2.0)

        events = _read_call_events(call_logs_dir)
        sup = [e for e in events if e["type"] == "turn_superseded"]
        assert len(sup) == 1
        assert sup[0]["payload"]["restored_snapshot"] is False

    asyncio.run(_run_legacy())


def test_smart_turn_onnx_shortens_complete_and_extends_incomplete_at_most_once(monkeypatch, tmp_path):
    monkeypatch.setattr(ws_bridge, "LocalOnnxSttStream", _FakeSttStream)

    class _FakeOrtSession:
        def __init__(self, prob: float) -> None:
            self.prob = prob

        def run(self, _outputs: Any, _feeds: dict[str, Any]) -> list[Any]:
            return [[[self.prob]]]

    async def _run_case(prob: float, two_parts: bool) -> list[dict[str, Any]]:
        _FakeSttStream.instances.clear()
        storage = SkyNetStorage(tmp_path / f"st_{prob}.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        call_logs_dir = tmp_path / f"logs_{prob}"
        det = SmartTurnV3Detector(enabled=True, session=_FakeOrtSession(prob))
        orch = VoiceSessionOrchestrator(
            engine=engine,
            smart_turn=det,
            pace_outbound=False,
            call_logs_dir=call_logs_dir,
        )
        ws = _MemoryWebSocket()
        task = asyncio.create_task(orch.handle_websocket(f"s-{prob}", ws))  # type: ignore[arg-type]
        try:
            await asyncio.wait_for(ws.reply_event.wait(), timeout=2.0)
            ws.reply_event.clear()
            stream = _FakeSttStream.instances[-1]
            assert stream.endpoint_silence_ms == 460

            ws.push_bytes(_synth_pcm(500, sample_rate=16000))
            await asyncio.sleep(0.05)
            stream.emit("У меня обычно два человека.", is_final=True, speech_final=True)
            if two_parts:
                await asyncio.sleep(0.20)
                stream.emit("И девушка смотрит фильмы.", is_final=True, speech_final=True)
            await asyncio.wait_for(ws.reply_event.wait(), timeout=4.0)
        finally:
            ws.disconnect()
            await asyncio.wait_for(task, timeout=2.0)
            storage.close()
        return _read_call_events(call_logs_dir)

    ev_complete = asyncio.run(_run_case(0.88, two_parts=False))
    st_complete = [e["payload"] for e in ev_complete if e["type"] == "smart_turn"]
    commit_complete = [e["payload"] for e in ev_complete if e["type"] == "turn_commit"]
    assert len(st_complete) == 1
    assert st_complete[0]["complete"] is True
    assert 0.25 <= commit_complete[0]["wait_s"] <= 0.35
    assert abs(commit_complete[0]["smart_turn_prob"] - 0.88) < 1e-3

    ev_incomplete = asyncio.run(_run_case(0.19, two_parts=True))
    st_incomplete = [e["payload"] for e in ev_incomplete if e["type"] == "smart_turn"]
    assert len(st_incomplete) == 2
    assert st_incomplete[0]["extended"] is True
    assert abs(st_incomplete[0]["wait_s"] - (0.95 + 0.65)) < 1e-3
    assert st_incomplete[1]["extended"] is False
    assert st_incomplete[1]["wait_s"] <= 1.15


def test_download_smart_turn_script_with_mock_transport(tmp_path):
    calls = 0
    payload = b"ONNX" * 512

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert "pipecat-ai/smart-turn-v3/resolve/main/smart-turn-v3.2-cpu.onnx" in str(request.url)
        return httpx.Response(200, content=payload)

    transport = httpx.MockTransport(_handler)
    dest = tmp_path / "models" / "smart-turn" / "smart-turn-v3.2-cpu.onnx"

    out1 = download_model(dest, transport=transport)
    assert out1 == dest
    assert dest.read_bytes() == payload
    assert calls == 1

    # Existing file is skipped unless force=True
    out2 = download_model(dest, transport=transport)
    assert out2 == dest
    assert calls == 1
