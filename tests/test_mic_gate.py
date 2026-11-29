"""Synthetic tests for adaptive near-field mic gate, post-ASR rejection, echo-duck, and InboundLeveler."""
from __future__ import annotations

import asyncio
import math
from pathlib import Path
import struct

from voice_core.audio_dsp import InboundLeveler
from voice_core.call_recorder import compute_pcm16_metrics
from voice_core.stt_local import LocalOnnxSttEngine, LocalOnnxSttStream


def _synth_speech_pcm(
    duration_ms: int,
    *,
    rms_target: float,
    sample_rate: int = 16000,
    base_hz: float = 185.0,
) -> bytes:
    """Generate deterministic multi-harmonic modulated synthetic speech PCM16 at exact target RMS."""
    n = max(1, int(sample_rate * duration_ms / 1000))
    raw: list[float] = []
    for i in range(n):
        t = i / float(sample_rate)
        env = 0.65 + 0.35 * math.sin(2.0 * math.pi * 4.0 * t)
        carrier = (
            0.75 * math.sin(2.0 * math.pi * base_hz * t)
            + 0.18 * math.sin(2.0 * math.pi * (base_hz * 2.0) * t)
            + 0.07 * math.sin(2.0 * math.pi * (base_hz * 3.0) * t)
        )
        raw.append(env * carrier)
    cur_rms = math.sqrt(sum(v * v for v in raw) / n) or 1.0
    scale = rms_target / cur_rms
    ints = [max(-32768, min(32767, int(round(v * scale)))) for v in raw]
    return struct.pack(f"<{n}h", *ints)


def _silence_pcm(duration_ms: int, *, sample_rate: int = 16000) -> bytes:
    n = max(1, int(sample_rate * duration_ms / 1000))
    return b"\x00\x00" * n


async def _feed_pcm_chunks(stream: LocalOnnxSttStream, pcm_bytes: bytes, *, chunk_ms: int = 32) -> None:
    chunk_bytes = int(stream.sample_rate * chunk_ms / 1000) * 2
    for offset in range(0, len(pcm_bytes), chunk_bytes):
        await stream.send_pcm16(pcm_bytes[offset : offset + chunk_bytes])
        if stream._finalize_task is not None and not stream._finalize_task.done():
            await stream._finalize_task
        if stream._partial_task is not None and not stream._partial_task.done():
            await stream._partial_task


async def _drain_events(stream: LocalOnnxSttStream) -> list:
    events = []
    while not stream._queue.empty():
        ev = stream._queue.get_nowait()
        if ev is not None:
            events.append(ev)
    return events


def test_near_field_opens_and_far_field_minus_26db_rejected():
    async def _run() -> None:
        activities: list[int] = []
        debug_events: list[tuple[str, dict]] = []

        def vad_fn(frame: bytes, _sr: int) -> float:
            samples = struct.unpack(f"<{len(frame) // 2}h", frame)
            rms = math.sqrt(sum(s * s for s in samples) / max(1, len(samples)))
            return 0.92 if rms > 50.0 else 0.02

        engine = LocalOnnxSttEngine(
            transcriber=lambda _pcm, _sr: "Хочу подключить интернет.",
            vad_fn=vad_fn,
        )
        stream = LocalOnnxSttStream(
            engine,
            on_speech_activity=lambda ms: activities.append(ms),
            on_debug_event=lambda kind, payload: debug_events.append((kind, payload)),
        )
        await stream.connect()

        # Far-field (-26 dB relative to 5000 RMS -> ~250 RMS) even with high Silero VAD prob must NOT open
        far_field = _synth_speech_pcm(1500, rms_target=5000.0 * (10.0 ** (-26.0 / 20.0)))
        await _feed_pcm_chunks(stream, far_field + _silence_pcm(800))
        assert activities == []
        assert await _drain_events(stream) == []

        # Near-field (RMS ~ 5000) opens, fires activity, emits final, and calibrates user_level_rms
        near_field = _synth_speech_pcm(640, rms_target=5000.0)
        await _feed_pcm_chunks(stream, near_field + _silence_pcm(800))
        assert len(activities) > 0
        evs = [ev for ev in await _drain_events(stream) if ev.speech_final]
        assert len(evs) == 1
        assert stream.user_level_known is True
        assert stream.user_level_rms > 4000.0

        # Once calibrated at ~5000 RMS, even a louder far-field speaker at 700 RMS (> abs_floor=500)
        # stays below adaptive gate (5000 * 10^(-14/20) ≈ 998) and never triggers activity
        activities.clear()
        medium_far = _synth_speech_pcm(1500, rms_target=700.0)
        await _feed_pcm_chunks(stream, medium_far + _silence_pcm(800))
        assert activities == []
        assert await _drain_events(stream) == []
        await stream.close()

    asyncio.run(_run())


def test_background_minus_20db_does_not_hold_utterance_past_endpoint():
    async def _run() -> None:
        debug_events: list[tuple[str, dict]] = []

        def vad_fn(frame: bytes, _sr: int) -> float:
            samples = struct.unpack(f"<{len(frame) // 2}h", frame)
            rms = math.sqrt(sum(s * s for s in samples) / max(1, len(samples)))
            # Worst-case: background speech keeps VAD probability = 0.85 >= 0.35
            return 0.85 if rms > 100.0 else 0.02

        engine = LocalOnnxSttEngine(
            transcriber=lambda _pcm, _sr: "Подключите меня пожалуйста.",
            vad_fn=vad_fn,
        )
        stream = LocalOnnxSttStream(
            engine,
            endpoint_silence_ms=600,
            on_debug_event=lambda kind, payload: debug_events.append((kind, payload)),
        )
        await stream.connect()

        # Even on the FIRST utterance (before prior user_level_known), 512 ms near-field (6000 RMS)
        # followed by 3000 ms of -20 dB background (600 RMS > abs_floor=500) must close near ~600 ms
        near = _synth_speech_pcm(512, rms_target=6000.0)
        bg_minus_20db = _synth_speech_pcm(3000, rms_target=600.0)
        await _feed_pcm_chunks(stream, near + bg_minus_20db + _silence_pcm(700))

        finals = [p for k, p in debug_events if k == "stt_final"]
        assert len(finals) == 1
        assert finals[0]["speech_ms"] <= 1250
        evs = await _drain_events(stream)
        assert len(evs) == 1
        await stream.close()

    asyncio.run(_run())


def test_post_asr_rejects_far_field_below_30pct_with_debug_event():
    async def _run() -> None:
        debug_events: list[tuple[str, dict]] = []
        turns = iter(["Хочу интернет.", "Посторонний голос в комнате."])

        def vad_fn(frame: bytes, _sr: int) -> float:
            samples = struct.unpack(f"<{len(frame) // 2}h", frame)
            rms = math.sqrt(sum(s * s for s in samples) / max(1, len(samples)))
            return 0.90 if rms > 50.0 else 0.02

        engine = LocalOnnxSttEngine(
            transcriber=lambda _pcm, _sr: next(turns, "Фон."),
            vad_fn=vad_fn,
        )
        stream = LocalOnnxSttStream(
            engine,
            on_debug_event=lambda kind, payload: debug_events.append((kind, payload)),
        )
        await stream.connect()

        # Calibrate user_level_rms ≈ 6000
        await _feed_pcm_chunks(stream, _synth_speech_pcm(640, rms_target=6000.0) + _silence_pcm(800))
        evs1 = await _drain_events(stream)
        assert len(evs1) == 1
        calibrated_level = stream.user_level_rms
        assert calibrated_level > 5000.0

        # Send utterance at 1450 RMS: passes frame gate (~1197) yet < 0.30 * 6000 (~1800)
        await _feed_pcm_chunks(stream, _synth_speech_pcm(640, rms_target=1450.0) + _silence_pcm(800))
        evs2 = await _drain_events(stream)
        assert evs2 == []
        rejected = [p for k, p in debug_events if k == "stt_rejected_far_field"]
        assert len(rejected) == 1
        assert rejected[0]["text"] == "Посторонний голос в комнате."
        assert rejected[0]["mean_rms"] < 0.30 * calibrated_level
        # Rejected utterance must NOT drag down calibrated user_level_rms
        assert abs(stream.user_level_rms - calibrated_level) < 1e-6
        await stream.close()

    asyncio.run(_run())


def test_short_confirmations_da_and_net_pass():
    async def _run() -> None:
        def vad_fn(frame: bytes, _sr: int) -> float:
            samples = struct.unpack(f"<{len(frame) // 2}h", frame)
            rms = math.sqrt(sum(s * s for s in samples) / max(1, len(samples)))
            return 0.95 if rms > 100.0 else 0.02

        def freq_transcriber(pcm: bytes, _sr: int) -> str:
            samples = struct.unpack(f"<{len(pcm) // 2}h", pcm)
            active = [s for s in samples if abs(s) > 400]
            if len(active) < 10:
                return ""
            crossings = sum(
                1 for a, b in zip(active, active[1:]) if (a >= 0 > b) or (a < 0 <= b)
            )
            zcr = crossings / float(len(active) - 1)
            if zcr < 0.042:
                return "Комендантский проспект семнадцать."
            if zcr < 0.080:
                return "Да."
            return "Нет."

        engine = LocalOnnxSttEngine(
            transcriber=freq_transcriber,
            vad_fn=vad_fn,
        )
        stream = LocalOnnxSttStream(engine)
        await stream.connect()

        await _feed_pcm_chunks(
            stream, _synth_speech_pcm(800, rms_target=4500.0, base_hz=185.0) + _silence_pcm(800)
        )
        await _feed_pcm_chunks(
            stream, _synth_speech_pcm(288, rms_target=2800.0, base_hz=450.0) + _silence_pcm(800)
        )
        await _feed_pcm_chunks(
            stream, _synth_speech_pcm(288, rms_target=2800.0, base_hz=850.0) + _silence_pcm(800)
        )

        evs = await _drain_events(stream)
        assert [ev.text for ev in evs if ev.speech_final] == [
            "Комендантский проспект семнадцать.",
            "Да.",
            "Нет.",
        ]
        await stream.close()

    asyncio.run(_run())


def test_echo_duck_raises_gate_during_agent_speaking():
    async def _run() -> None:
        activities: list[int] = []

        def vad_fn(frame: bytes, _sr: int) -> float:
            samples = struct.unpack(f"<{len(frame) // 2}h", frame)
            rms = math.sqrt(sum(s * s for s in samples) / max(1, len(samples)))
            return 0.90 if rms > 50.0 else 0.02

        engine = LocalOnnxSttEngine(
            transcriber=lambda _pcm, _sr: "Подождите секунду.",
            vad_fn=vad_fn,
        )
        stream = LocalOnnxSttStream(
            engine,
            echo_duck_db=6.0,
            on_speech_activity=lambda ms: activities.append(ms),
        )
        await stream.connect()
        base_gate = stream.current_gate_rms()
        assert base_gate == 500.0

        stream.set_agent_speaking(True)
        assert stream.agent_speaking is True
        ducked_gate = stream.current_gate_rms()
        assert ducked_gate > 990.0

        # Echo leak at 750 RMS must be suppressed while Marina is speaking
        await _feed_pcm_chunks(stream, _synth_speech_pcm(640, rms_target=750.0) + _silence_pcm(800))
        assert activities == []
        assert await _drain_events(stream) == []

        # Loud near-field barge-in (4500 RMS) still interrupts cleanly
        await _feed_pcm_chunks(stream, _synth_speech_pcm(640, rms_target=4500.0) + _silence_pcm(800))
        assert len(activities) > 0
        evs = await _drain_events(stream)
        assert len(evs) == 1 and evs[0].text == "Подождите секунду."

        stream.set_agent_speaking(False)
        assert stream.agent_speaking is False
        assert stream.current_gate_rms() < ducked_gate
        await stream.close()

    asyncio.run(_run())


def test_inbound_leveler_normalizes_without_clipping_and_runs_after_gate():
    leveler = InboundLeveler(sample_rate=16000, enabled=True)

    for src_rms in (650.0, 16400.0):  # ~-34 dBFS and ~-6 dBFS
        raw = _synth_speech_pcm(600, rms_target=src_rms)
        out = leveler.process_pcm16(raw)
        assert len(out) == len(raw)
        metrics = compute_pcm16_metrics(out)
        assert -23.5 <= metrics["rms_dbfs"] <= -17.5
        assert metrics["clipping_pct"] == 0.0
        assert metrics["static_suspected"] is False

    # Dynamic quiet + huge spike must be limited cleanly below limiter_ceiling without hard clipping
    dynamic = _synth_speech_pcm(500, rms_target=800.0) + _synth_speech_pcm(120, rms_target=23000.0)
    out_dyn = leveler.process_pcm16(dynamic)
    dyn_samples = struct.unpack(f"<{len(out_dyn) // 2}h", out_dyn)
    assert max(abs(s) for s in dyn_samples) <= int(0.92 * 32767) + 1
    assert compute_pcm16_metrics(out_dyn)["clipping_pct"] == 0.0

    # Pure-Python fallback also stays bounded and normalized
    py_out = leveler._process_pcm16_python(_synth_speech_pcm(400, rms_target=700.0))
    py_metrics = compute_pcm16_metrics(py_out)
    assert -23.5 <= py_metrics["rms_dbfs"] <= -17.5
    assert py_metrics["clipping_pct"] == 0.0

    # Digital silence stays silent
    zeros = _silence_pcm(200)
    assert leveler.process_pcm16(zeros) == zeros

    # Stream runs leveler strictly AFTER gate (gated-out far-field never reaches transcriber)
    async def _run_stream() -> None:
        transcribed_rms: list[float] = []
        debug_events: list[tuple[str, dict]] = []

        def vad_fn(frame: bytes, _sr: int) -> float:
            samples = struct.unpack(f"<{len(frame) // 2}h", frame)
            rms = math.sqrt(sum(s * s for s in samples) / max(1, len(samples)))
            return 0.90 if rms > 50.0 else 0.02

        def capture_transcribe(pcm: bytes, _sr: int) -> str:
            transcribed_rms.append(compute_pcm16_metrics(pcm)["rms"])
            return "Тихая ближняя речь."

        engine = LocalOnnxSttEngine(transcriber=capture_transcribe, vad_fn=vad_fn)
        stream = LocalOnnxSttStream(
            engine,
            on_debug_event=lambda kind, payload: debug_events.append((kind, payload)),
        )
        await stream.connect()

        await _feed_pcm_chunks(stream, _synth_speech_pcm(640, rms_target=250.0) + _silence_pcm(800))
        assert transcribed_rms == []

        await _feed_pcm_chunks(stream, _synth_speech_pcm(640, rms_target=850.0) + _silence_pcm(800))
        assert len(transcribed_rms) == 1
        assert transcribed_rms[0] > 2000.0  # Leveled up toward -20 dBFS (~3277 active RMS)
        finals = [p for k, p in debug_events if k == "stt_final"]
        assert len(finals) == 1
        assert finals[0]["rms"] < 1200.0  # Debug RMS reports physical pre-leveler mic level
        await stream.close()

    asyncio.run(_run_stream())


def test_voice_audio_js_disables_agc_keeps_aec_and_ns():
    js_path = Path(__file__).resolve().parent.parent / "web_ui" / "static" / "voice-audio.js"
    text = js_path.read_text(encoding="utf-8")
    assert "autoGainControl: false" in text
    assert "autoGainControl: true" not in text
    assert "echoCancellation: true" in text
    assert "noiseSuppression: true" in text
