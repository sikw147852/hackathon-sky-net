"""Tests for latency instrumentation (turn_timing), micro-fillers with <=80ms fade, LLM/TTS transport, and SSE streaming."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import struct
import time
from typing import Any

import httpx

from contracts.interfaces import SttEvent
from contracts.schemas import AddressInfo, BuildingStatus, ConsultState, DialogNode, DialogTurnResult, IntentType
from dialog.engine import MarinaDialogEngine
from dialog.flows import FILLER_PHRASES, GREETING_PHRASE
from dialog.llm_client import (
    OpenAICompatibleExtractor,
    extract_complete_sentences,
    stream_validated_reply_sentences,
)
from skynet_domain.storage import SkyNetStorage
from voice_core.audio_dsp import AudioPhraseCache, BrowserOutboundDSP
from voice_core.call_recorder import CallSessionRecorder
from voice_core.tts_elevenlabs import ElevenLabsTTS
import voice_core.ws_bridge as ws_bridge
from voice_core.ws_bridge import VoiceSessionOrchestrator


class _MemoryWs:
    def __init__(self) -> None:
        self.accepted = False
        self.inbound: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.events: list[dict[str, Any]] = []
        self.outbound_bytes: list[bytes] = []
        self.reply_event = asyncio.Event()

    async def accept(self) -> None:
        self.accepted = True

    async def send_text(self, data: str) -> None:
        ev = json.loads(data)
        self.events.append(ev)
        if ev.get("type") == "agent_reply":
            self.reply_event.set()

    async def send_bytes(self, data: bytes) -> None:
        self.outbound_bytes.append(data)

    async def receive(self) -> dict[str, Any]:
        return await self.inbound.get()

    def push_text(self, payload: dict[str, Any]) -> None:
        self.inbound.put_nowait({"type": "websocket.receive", "text": json.dumps(payload)})

    def disconnect(self, code: int = 1000) -> None:
        self.inbound.put_nowait({"type": "websocket.disconnect", "code": code})


class _StubSttStream:
    instances: list[_StubSttStream] = []

    def __init__(self, engine: Any, **kwargs: Any) -> None:
        self.engine = engine
        self._queue: asyncio.Queue[SttEvent | None] = asyncio.Queue()
        self._closed = False
        _StubSttStream.instances.append(self)

    async def connect(self) -> None:
        return None

    async def send_pcm16(self, pcm_bytes: bytes) -> None:
        return None

    async def flush(self) -> None:
        return None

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


def test_call_recorder_turn_timing_and_percentiles(tmp_path):
    rec = CallSessionRecorder(session_id="lat-rec", caller_id="+79990001122", base_dir=tmp_path)
    rec.log_event("stt_final", {"text": "Первый", "silence_ms": 500.0, "asr_ms": 80.0, "speech_final": True})
    rec.log_event("user_turn", {"text": "Первый", "source": "stt"})
    sp1, cm1 = rec.current_turn_timing_base()
    assert sp1 is not None and cm1 is not None
    rec.log_event("turn_timing", {
        "speech_end_ts": sp1,
        "commit_ts": cm1,
        "extract_ms": 620.0,
        "reply_ms": None,
        "llm_ttft_ms": 410.0,
        "tts_ttfb_ms": 340.0,
        "first_audio_ts": sp1 + 1100.0,
        "e2e_from_speech_end_ms": 1100.0,
    })
    rec.log_event("turn_timing", {
        "speech_end_ts": 5000.0,
        "commit_ts": 5500,
        "extract_ms": 880.0,
        "reply_ms": 790.0,
        "llm_ttft_ms": 520.0,
        "tts_ttfb_ms": 420.0,
        "first_audio_ts": 7050.0,
        "e2e_from_speech_end_ms": 2050.0,
    })
    analysis = rec.finalize()
    lat = analysis["latency_summary"]
    assert lat["turns"] == 2
    assert lat["p50_e2e_ms"] == 1575.0
    assert lat["p95_e2e_ms"] == 2002.5
    assert lat["extract_ms"]["count"] == 2
    assert lat["reply_ms"]["count"] == 1
    assert lat["llm_ttft_ms"]["p50_ms"] == 465.0
    assert lat["tts_ttfb_ms"]["p50_ms"] == 380.0
    assert analysis["tts_summary"]["avg_ttfb_ms"] == 380.0


def test_micro_fillers_catalog_and_fade_interrupt_and_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(ws_bridge, "LocalOnnxSttStream", _StubSttStream)
    _StubSttStream.instances.clear()

    expected_cats = {"check_address", "recommend_tariffs", "recalc_post_promo", "create_ticket"}
    assert set(FILLER_PHRASES.keys()) == expected_cats
    all_phrases = [p for group in FILLER_PHRASES.values() for p in group]
    assert len(all_phrases) == 12
    assert len(set(all_phrases)) == 12
    assert all(len(p.split()) <= 3 and len(p) <= 24 for p in all_phrases)

    # Precache count remains 13 (greeting + 12 micro-fillers)
    cache = AudioPhraseCache()
    dsp = BrowserOutboundDSP(sample_rate=16000)
    # 16000 Hz * 2B * 1.2s = 38400 bytes (~60 frames of 20ms) so fade truncation is verifiable
    long_filler_pcm = struct.pack("<19200h", *([2000, -2000] * 9600))
    cache.put("greeting", long_filler_pcm[:3200], rms=1500.0)
    for cat, phrases in FILLER_PHRASES.items():
        for p in phrases:
            cache.put(f"{cat}:{p}", long_filler_pcm, rms=1500.0)
    assert len(cache) == 13

    class _FakeSlowTts(ElevenLabsTTS):
        def __init__(self) -> None:
            super().__init__(api_key="fake-tts-key")

        async def warmup(self) -> None:
            return None

        async def stream_pcm16(self, text: str, *, previous_text: str = ""):
            await asyncio.sleep(0.03)
            self.last_ttfb_ms = 30.0
            yield struct.pack("<640h", *([4500, -4500] * 320))

    class _SlowEngine:
        def __init__(self) -> None:
            self.st = ConsultState(session_id="s-fade", node=DialogNode.ADDRESS_CHECK)
            self.extractor = OpenAICompatibleExtractor(api_key="", model="offline")

        def get_context(self, _sid: str) -> None:
            return None

        async def start_session(self, session_id: str, *, caller_id: str = "") -> DialogTurnResult:
            return DialogTurnResult(session_id=session_id, reply_text=GREETING_PHRASE, state=self.st)

        async def process_turn(self, session_id: str, user_text: str, *, on_filler=None, **_kwargs) -> DialogTurnResult:
            if on_filler is not None:
                await on_filler("check_address")
            if "быстро" in user_text.casefold():
                await asyncio.sleep(0.02)
            else:
                await asyncio.sleep(0.18)
            self.extractor.extract_call_seq += 1
            self.extractor.last_extract_ms = 180.0
            self.extractor.last_extract_ttft_ms = 90.0
            return DialogTurnResult(
                session_id=session_id,
                reply_text="Хорошо, назовите улицу и дом.",
                state=self.st,
            )

        def mark_interrupted(self, _sid: str, _ratio: float) -> None:
            return None

        async def simulate_drop(self, _sid: str) -> None:
            return None

    async def _run() -> None:
        call_logs_dir = tmp_path / "call_logs"
        orch = VoiceSessionOrchestrator(
            engine=_SlowEngine(),  # type: ignore[arg-type]
            tts=_FakeSlowTts(),
            phrase_cache=cache,
            dsp=dsp,
            pace_outbound=True,
            filler_delay_s=0.10,
            call_logs_dir=call_logs_dir,
        )
        assert VoiceSessionOrchestrator(engine=_SlowEngine()).filler_delay_s > 1.3  # type: ignore[arg-type]

        ws = _MemoryWs()
        task = asyncio.create_task(orch.handle_websocket("s-fade", ws))  # type: ignore[arg-type]
        try:
            await asyncio.wait_for(ws.reply_event.wait(), timeout=2.0)  # greeting
            ws.reply_event.clear()
            await asyncio.sleep(0.15)

            # Turn 1 (fast): < filler_delay_s -> NO filler
            ws.push_text({"type": "text_turn", "text": "быстро"})
            await asyncio.wait_for(ws.reply_event.wait(), timeout=2.0)
            ws.reply_event.clear()
            await asyncio.sleep(0.12)
            assert sum(1 for e in ws.events if e["type"] == "filler_start") == 0

            # Turns 2, 3, 4 (slow): filler plays on turns 2 & 3, suppressed on turn 4 (cap 2/call)
            # With pace_outbound=True, 1.2s filler (60 frames = 38400B) is faded in <=80ms (4 frames)
            # instead of waiting/sending all 60 frames (~38400B).
            for idx in range(3):
                bytes_before = sum(len(b) for b in ws.outbound_bytes)
                t0 = time.monotonic()
                ws.push_text({"type": "text_turn", "text": f"медленно {idx}"})
                await asyncio.wait_for(ws.reply_event.wait(), timeout=2.0)
                ws.reply_event.clear()
                await asyncio.sleep(0.25)
                sent_this_turn = sum(len(b) for b in ws.outbound_bytes) - bytes_before
                assert sent_this_turn <= 16000, f"Filler was not faded/truncated early: sent {sent_this_turn}B"
                assert (time.monotonic() - t0) < 0.8

            fillers = [e for e in ws.events if e["type"] == "filler_start"]
            assert len(fillers) == 2
        finally:
            ws.disconnect()
            await asyncio.wait_for(task, timeout=2.0)

        call_dirs = [p for p in call_logs_dir.iterdir() if p.is_dir()]
        assert len(call_dirs) == 1
        events = [json.loads(line) for line in (call_dirs[0] / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        timings = [e["payload"] for e in events if e["type"] == "turn_timing"]
        assert len(timings) == 4
        for tm in timings:
            assert set(tm.keys()) == {
                "speech_end_ts",
                "commit_ts",
                "extract_ms",
                "reply_ms",
                "llm_ttft_ms",
                "tts_ttfb_ms",
                "first_audio_ts",
                "e2e_from_speech_end_ms",
            }
            assert tm["first_audio_ts"] is not None
            assert tm["e2e_from_speech_end_ms"] is not None
        analysis = json.loads((call_dirs[0] / "analysis.json").read_text(encoding="utf-8"))
        assert analysis["latency_summary"]["turns"] == 4
        assert analysis["latency_summary"]["p50_e2e_ms"] is not None
        assert analysis["latency_summary"]["p95_e2e_ms"] is not None

    asyncio.run(_run())


def test_llm_transport_400_cache_sse_streaming_and_sentence_guardrails(tmp_path):
    seen_payloads: list[dict[str, Any]] = []
    call_count = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": []})
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        call_count += 1
        # Simulate HTTP 400 rejecting service_tier on first attempt
        if "service_tier" in body and call_count == 1:
            return httpx.Response(
                400,
                json={"error": {"message": "Unsupported parameter: 'service_tier'"}},
            )
        if body.get("stream") and body.get("response_format"):
            sse = (
                'data: {"service_tier":"default","choices":[{"delta":{"content":"{\\"raw_address\\":"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"\\"Садовая 129\\"}"}}]}\n\n'
                "data: [DONE]\n\n"
            ).encode("utf-8")
            return httpx.Response(200, content=sse, headers={"Content-Type": "text/event-stream"})
        if body.get("stream"):
            # First sentence has banned WR3000; second sentence is valid; omits question on ask_needs
            sse = (
                'data: {"choices":[{"delta":{"content":"Возьмите WR3000 за 9999 рублей. "}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"Садовая улица дом 129 подключена."}}]}\n\n'
                "data: [DONE]\n\n"
            ).encode("utf-8")
            return httpx.Response(200, content=sse, headers={"Content-Type": "text/event-stream"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ок"}}]})

    async def _run() -> None:
        ext = OpenAICompatibleExtractor(
            api_key="test-key",
            base_url="https://api.openai.com/v1",
            model="gpt-5.4-mini",
            service_tier="priority",
        )
        ext._client = httpx.AsyncClient(
            transport=httpx.MockTransport(_handler),
            http2=True,
            trust_env=False,
        )
        try:
            # 1) Warmup triggers 400 on service_tier and caches it as unsupported for (base_url, model)
            await ext.warmup()
            assert "service_tier" in ext._unsupported_params[("https://api.openai.com/v1", "gpt-5.4-mini")]
            assert seen_payloads[0]["service_tier"] == "priority"
            assert seen_payloads[0]["reasoning_effort"] == "none"
            assert "service_tier" not in seen_payloads[1]

            # 2) Extractor call uses max_completion_tokens=160 and skips cached unsupported service_tier
            st = ConsultState(session_id="s-tr", intent=IntentType.NEW_CONNECTION, node=DialogNode.ADDRESS_CHECK)
            parsed = await ext("Садовая 129", st, [])
            assert "129" in parsed.raw_address
            assert seen_payloads[2]["max_completion_tokens"] == 160
            assert "service_tier" not in seen_payloads[2]
            assert ext.last_extract_ttft_ms is not None

            # 3) Sentence splitter respects abbreviations ("д.", "корп.", "1.5")
            sents, rem = extract_complete_sentences("ул. Садовая, д. 129, корп. 1 подключён. Скорость 1.5 Гбит/с. Сколько ", flush=False)
            assert sents == ["ул. Садовая, д. 129, корп. 1 подключён.", "Скорость 1.5 Гбит/с."]
            assert rem == "Сколько "

            # 4) stream_validated_reply_sentences filters bad 1st sentence, emits valid 2nd, and appends fallback question
            storage = SkyNetStorage(tmp_path / "stream.sqlite3")
            try:
                engine = MarinaDialogEngine(storage=storage, extractor=ext)
                st_needs = ConsultState(
                    session_id="s-needs",
                    intent=IntentType.NEW_CONNECTION,
                    node=DialogNode.NEEDS_DISCOVERY,
                    address=AddressInfo(street="Садовая улица", house="129", status=BuildingStatus.READY, verified=True),
                )
                emitted: list[str] = []
                async for sent in stream_validated_reply_sentences(
                    engine,
                    ext,
                    user_text="Садовая 129",
                    state=st_needs,
                    recent_turns=[],
                    grounded_context={"required_action": "ask_needs"},
                    draft_reply="Садовая сто двадцать девять подключена. Сколько человек и устройств обычно в сети?",
                    required_action_name="ask_needs",
                ):
                    emitted.append(sent)
                full_out = " ".join(emitted)
                assert "WR3000" not in full_out
                assert "9999" not in full_out
                assert "подключена" in full_out.casefold()
                assert "?" in full_out
                assert ext.last_reply_ttft_ms is not None
                assert seen_payloads[3]["max_completion_tokens"] == 140
            finally:
                storage.close()

            # 5) Keepalive loop pings and cancels cleanly on aclose
            assert await ext.ping_keepalive() is True
            task = ext.start_keepalive_loop(idle_interval_s=60.0)
            assert task is not None and not task.done()
        finally:
            await ext.aclose()
        assert ext._keepalive_task is None

    asyncio.run(_run())


def test_tts_transport_optimize_streaming_latency_400_fallback_and_default():
    urls: list[str] = []

    def _tts_handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if "optimize_streaming_latency=" in str(request.url):
            return httpx.Response(400, json={"detail": "optimize_streaming_latency unsupported"})
        return httpx.Response(200, content=b"\x01\x00" * 320)

    async def _run() -> None:
        default_tts = ElevenLabsTTS(api_key="fake-tts-key")
        assert default_tts.model_id == "eleven_turbo_v2_5"
        assert default_tts.optimize_streaming_latency is None
        default_tts._client = httpx.AsyncClient(
            transport=httpx.MockTransport(_tts_handler),
            http2=True,
            trust_env=False,
        )
        try:
            pcm0 = await default_tts.synthesize_pcm16("Хорошо, назовите улицу и дом.")
            assert len(pcm0) == 640
            assert "optimize_streaming_latency=" not in urls[0]
        finally:
            await default_tts.aclose()

        tts = ElevenLabsTTS(api_key="fake-tts-key", optimize_streaming_latency=3)
        assert tts.optimize_streaming_latency == 3
        tts._client = httpx.AsyncClient(
            transport=httpx.MockTransport(_tts_handler),
            http2=True,
            trust_env=False,
        )
        try:
            pcm1 = await tts.synthesize_pcm16("Хорошо, назовите улицу и дом.")
            assert len(pcm1) == 640
            assert tts.last_ttfb_ms is not None
            assert "eleven_turbo_v2_5" in tts._no_opt_latency_models
            assert "optimize_streaming_latency=3" in urls[1]
            assert "optimize_streaming_latency=" not in urls[2]

            # Next call skips optimize_streaming_latency directly (no 400 roundtrip)
            pcm2 = await tts.synthesize_pcm16("Спасибо.")
            assert len(pcm2) == 640
            assert len(urls) == 4
            assert "optimize_streaming_latency=" not in urls[3]
        finally:
            await tts.aclose()

    asyncio.run(_run())


def test_extractor_clears_spurious_corpus_only_on_empty_or_full_address(tmp_path):
    from skynet_domain.coverage import CoverageService

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_msg = body["messages"][-1]["content"]
        if "Комендантский проспект" in user_msg:
            content = '{"corpus_only": "1", "raw_address": "Комендантский проспект, 17"}'
        else:
            content = '{"corpus_only": "2"}'
        sse = (
            f'data: {{"choices":[{{"delta":{{"content":{json.dumps(content)}}}}}]}}\n\n'
            "data: [DONE]\n\n"
        ).encode("utf-8")
        return httpx.Response(200, content=sse, headers={"Content-Type": "text/event-stream"})

    async def _run() -> None:
        ext = OpenAICompatibleExtractor(
            api_key="test-key",
            base_url="https://api.openai.com/v1",
            model="gpt-5.4-mini",
        )
        ext._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler), trust_env=False)
        try:
            empty_state = ConsultState(session_id="s-c1", intent=IntentType.NEW_CONNECTION, node=DialogNode.ADDRESS_CHECK)
            t1 = await ext("Комендантский проспект, дом 17 корпус 1.", empty_state, [])
            assert t1.corpus_only == ""
            assert "Комендантский" in t1.raw_address
            addr, cov = CoverageService().check_address(t1.raw_address)
            assert addr.corpus == "1"
            assert cov.status == BuildingStatus.READY

            # Existing verified street+house + corpus switch preserves corpus_only="2"
            ready_state = ConsultState(
                session_id="s-c2",
                intent=IntentType.NEW_CONNECTION,
                node=DialogNode.NEEDS_DISCOVERY,
                address=AddressInfo(street="Парашютная улица", house="18", corpus="1", status=BuildingStatus.READY, verified=True),
            )
            t2 = await ext("Переезжаю во второй корпус!", ready_state, [])
            assert t2.corpus_only == "2"
        finally:
            await ext.aclose()

    asyncio.run(_run())
