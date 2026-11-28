"""Tests for voice_core normalizer, DSP, barge-in controller, and FastAPI endpoints."""
from __future__ import annotations

import struct

from fastapi.testclient import TestClient

from app.config import AppSettings
from app.server import create_app
from voice_core.audio_dsp import AudioPhraseCache, BrowserOutboundDSP
from voice_core.normalizer import normalize_for_tts
from voice_core.turn_bargein import BargeInController, compute_turn_wait_s


def test_tts_normalizer_telecom_and_no_model_codes():
    raw = "По ул. Комендантский д. 17 к. 1 подойдёт тариф 400 Мбит/с за 575 ₽/мес. Нужен Cudy WR3000 или TVIP S-705 по Wi-Fi."
    spoken = normalize_for_tts(raw, add_stress=True, toponyms_only=True)
    assert "улица" in spoken
    assert "дом 17" in spoken
    assert "корпус 1" in spoken
    assert "мегабит в секунду" in spoken
    assert "575 рублей в месяц" in spoken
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

    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 200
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
    tid = t2.json()["ticket"]["ticket_id"]
    assert tid.startswith("SKY-")
    assert client.get(f"/api/tickets/{tid}").status_code == 200
