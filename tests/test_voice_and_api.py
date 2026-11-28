"""Tests for voice_core normalizer, DSP, barge-in controller, and FastAPI endpoints."""
from __future__ import annotations

import asyncio
import math
import struct

from fastapi.testclient import TestClient

from app.config import AppSettings
from app.server import create_app
from voice_core.audio_dsp import AudioPhraseCache, BrowserOutboundDSP
from voice_core.call_recorder import CallSessionRecorder, compute_pcm16_metrics
from voice_core.normalizer import normalize_for_tts
from voice_core.tts_elevenlabs import ElevenLabsTTS
from voice_core.turn_bargein import BargeInController, compute_turn_wait_s


def test_tts_normalizer_telecom_and_no_model_codes():
    raw = "По ул. Комендантский д. 17 к. 1 подойдёт тариф Хочу СкайНэт 400 Мбит/с за 575 ₽/мес. Нужен Cudy WR3000 или TVIP S-705 по Wi-Fi."
    spoken = normalize_for_tts(raw, add_stress=True, toponyms_only=True)
    assert "ул." not in spoken
    assert "д." not in spoken
    assert "семна\u0301дцать" not in spoken  # toponyms_only=True keeps numerals unstressed
    assert "семнадцать, корпус один" in spoken
    assert "четыреста мегабит в секунду" in spoken
    assert "пятьсот семьдесят пять рублей в месяц" in spoken
    assert "Вай-Фай" in spoken
    assert "WR3000" not in spoken
    assert "S-705" not in spoken
    assert "Коменда\u0301нтский" in spoken


def test_barge_in_and_dsp_flat_and_streaming():
    ctrl = BargeInController()
    assert ctrl.classify_mid_speech(agent_speaking=True, heard_ratio=0.35, text="угу", confidence=0.95) == "ignore_backchannel"
    assert ctrl.classify_mid_speech(agent_speaking=True, heard_ratio=0.35, text="второй корпус", confidence=0.95) == "interrupt"
    assert ctrl.classify_mid_speech(agent_speaking=True, heard_ratio=0.35, text="подождите", confidence=0.95) == "interrupt"
    assert compute_turn_wait_s("Дом восемнадцать корпус", speech_final=False) > 1.0

    dsp = BrowserOutboundDSP(sample_rate=16000)
    raw_pcm = struct.pack("<320h", *([1200, -1200] * 160))
    flat = dsp.process_utterance_flat(raw_pcm)
    streamed = dsp.process_pcm16(raw_pcm)
    assert len(flat) == len(raw_pcm)
    assert len(streamed) == len(raw_pcm)

    cache = AudioPhraseCache()
    phrase, pcm = cache.next_in_group("check_address", ("a", "b"))
    assert phrase == "a"
    assert pcm is None


def test_fastapi_endpoints_and_websocket_flow(tmp_path):
    app = create_app(AppSettings(db_path=tmp_path / "api.sqlite3", elevenlabs_api_key="", llm_api_key=""))
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    h_json = health.json()
    assert "stt_error" in h_json
    assert "llm_model" in h_json

    root_page = client.get("/")
    assert root_page.status_code == 200
    for marker in ("orbCanvas", "flagsList", "tariffBody", "managerTable", "/static/tokens.css", "/static/live-app.js"):
        assert marker in root_page.text

    assert client.get("/classic").status_code == 200
    for asset in ("/static/tokens.css", "/static/snapshot-adapter.js", "/static/live-app.js"):
        assert client.get(asset).status_code == 200
    cat = client.get("/api/catalog")
    assert cat.status_code == 200
    assert len(cat.json()["tariffs"]) >= 7

    cov = client.post("/api/coverage/check", json={"address": "Комендантский проспект 17 корпус 1"})
    assert cov.status_code == 200
    assert cov.json()["coverage"]["status"] == "READY"

    start = client.post("/api/chat/start", json={"session_id": "api-s1", "caller_id": "api-c1"})
    assert start.status_code == 200
    assert "Марина" in start.json()["reply_text"]

    t1 = client.post(
        "/api/chat/turn",
        json={
            "session_id": "api-s1",
            "text": "Хочу интернет на Садовую 129, работаем вдвоём из дома на созвонах.",
        },
    )
    assert t1.status_code == 200
    assert t1.json()["state"]["address"]["verified"] is True

    t2 = client.post("/api/chat/turn", json={"session_id": "api-s1", "text": "Да, всё верно, оформляйте заявку!"})
    assert t2.status_code == 200
    assert t2.json()["ticket"] is None
    assert t2.json()["state"]["conditions_confirmed"] is True

    t3 = client.post(
        "/api/chat/turn",
        json={"session_id": "api-s1", "text": "Меня зовут Анна Иванова, телефон +79991112233."},
    )
    assert t3.status_code == 200
    tid = t3.json()["ticket"]["ticket_id"]
    assert tid.startswith("SKY-")
    assert client.get(f"/api/tickets/{tid}").status_code == 200


def test_precache_static_fillers_disk_cache_hit(tmp_path):
    calls: list[str] = []

    class FakeTTS(ElevenLabsTTS):
        async def synthesize_pcm16(self, text: str, *, previous_text: str = "") -> bytes:
            calls.append(text)
            return struct.pack("<320h", *([1200, -1200] * 160))

    dsp = BrowserOutboundDSP(sample_rate=16000)
    tts = FakeTTS(api_key="test-key")
    cache1 = AudioPhraseCache()
    count1 = asyncio.run(tts.precache_static_fillers(cache1, dsp, cache_dir=tmp_path))
    assert count1 == 13
    assert len(calls) == 13

    calls.clear()
    cache2 = AudioPhraseCache()
    count2 = asyncio.run(tts.precache_static_fillers(cache2, dsp, cache_dir=tmp_path))
    assert count2 == 13
    assert len(calls) == 0


def test_odd_byte_chunk_alignment_prevents_static():
    # Clean 300 Hz 16 kHz sine tone sliced into odd-byte HTTP chunks like ElevenLabs streaming
    total_samples = 8000
    pcm = struct.pack(
        f"<{total_samples}h",
        *[int(9000 * math.sin(2.0 * math.pi * 300.0 * i / 16000.0)) for i in range(total_samples)],
    )
    chunk_lens = [1213, 1372, 945, 1209, 1373, 777, 1378]
    dsp = BrowserOutboundDSP(sample_rate=16000)
    out = bytearray()
    pos = 0
    idx = 0
    while pos < len(pcm):
        step = chunk_lens[idx % len(chunk_lens)]
        idx += 1
        out.extend(dsp.process_pcm16(pcm[pos : pos + step]))
        pos += step

    metrics = compute_pcm16_metrics(bytes(out))
    assert metrics["static_suspected"] is False
    assert metrics["diff_ratio"] < 0.35


def test_call_recorder_and_calls_api(tmp_path):
    app = create_app(AppSettings(db_path=tmp_path / "api.sqlite3", elevenlabs_api_key="", llm_api_key=""))
    client = TestClient(app)

    tone = struct.pack(
        "<8000h",
        *[int(7000 * math.sin(2.0 * math.pi * 260.0 * i / 16000.0)) for i in range(8000)],
    )
    rec = CallSessionRecorder(session_id="rec-test", caller_id="+79990001122", base_dir=tmp_path / "call_logs")
    rec.log_event("session_start", {"session_id": "rec-test"})
    rec.record_inbound(tone)
    rec.record_outbound(tone)
    rec.log_event("stt_final", {"text": "Комендантский проспект 17", "asr_ms": 42.0, "rms": 4950.0})
    rec.log_event("agent_reply", {"text": "Проверяю адрес", "from_cache": True, "tts_ttfb_ms": None})
    analysis = rec.finalize()
    assert analysis["mic_metrics"]["static_suspected"] is False
    assert analysis["agent_metrics"]["static_suspected"] is False
    assert analysis["audio_file"] in ("call.mp3", "call.wav")

    listed = client.get("/api/calls?limit=5")
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert len(items) == 1
    cid = items[0]["call_id"]

    detail = client.get(f"/api/calls/{cid}")
    assert detail.status_code == 200
    assert len(detail.json()["events"]) == 3

    audio_resp = client.get(f"/api/calls/{cid}/audio")
    assert audio_resp.status_code == 200
    assert len(audio_resp.content) > 500


def test_barge_in_single_fire_and_filler_never_swallows_yes():
    from starlette.websockets import WebSocketState
    from voice_core.stt_local import is_short_noise_artifact
    from voice_core.ws_bridge import BrowserAudioSession

    ctrl = BargeInController()
    # Filler playing must NEVER swallow "Да." as ignore_backchannel
    assert ctrl.classify_mid_speech(
        agent_speaking=True,
        heard_ratio=0.15,
        text="Да.",
        confidence=0.95,
        is_filler=True,
    ) == "interrupt"
    # Question tail confirmation must be processed, not swallowed
    assert ctrl.classify_mid_speech(
        agent_speaking=True,
        heard_ratio=0.60,
        text="Да.",
        confidence=0.95,
        awaiting_short_answer=True,
    ) == "process"
    # GigaAM trailing-period dangling address still waits
    assert compute_turn_wait_s("Парашютная дом 18 корпус.", speech_final=False) > 1.0

    # Short acoustic noise pop vs genuine short Russian confirmation
    assert is_short_noise_artifact("Дыв.", speech_ms=256, rms=718.0) is True
    assert is_short_noise_artifact("Да.", speech_ms=256, rms=718.0) is False
    assert is_short_noise_artifact("Нет.", speech_ms=256, rms=718.0) is False

    # BrowserAudioSession soft_flush_outbound clears is_speaking immediately to stop 8x spam
    class _DummyWs:
        client_state = WebSocketState.CONNECTED

    sess = BrowserAudioSession("barge-test", _DummyWs(), pace_outbound=False)  # type: ignore[arg-type]
    sess.begin_utterance(is_filler=False)
    asyncio.run(sess.enqueue_pcm16(b"\x00\x01" * 6400))  # 20 frames (400 ms)
    assert sess.is_speaking is True
    sess.soft_flush_outbound(keep_frames=12, fade_frames=4)
    assert sess.is_speaking is False
