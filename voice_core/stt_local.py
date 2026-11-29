"""Local offline Russian STT (Silero VAD + GigaAM-v3 ONNX) with streaming LocalOnnxSttStream."""
from __future__ import annotations

import asyncio
from collections import deque
import inspect
import logging
import math
from pathlib import Path
import re
import struct
import threading
import time
from typing import Any, AsyncIterator, Awaitable, Callable

from contracts.interfaces import SttEvent
from voice_core.audio_dsp import InboundDenoiser, InboundLeveler
from voice_core.turn_bargein import SmartTurnDetector, compute_turn_wait_s

log = logging.getLogger("voice_core.stt")

_DIGIT_INSIDE_CYR_MAP = {"0": "о", "3": "з", "4": "ч", "6": "б"}
_CYR_DIGIT_CYR_RE = re.compile(r"(?<=[А-Яа-яЁё])([0346])(?=[А-Яа-яЁё])")
_NINE_INSIDE_WORD_RE = re.compile(r"(де)9(т)", re.IGNORECASE)

_VALID_SHORT_RU_WORDS = frozenset({
    "да", "нет", "ага", "угу", "ок", "окей", "алло", "алё", "але",
    "дом", "кв", "тв", "tv", "ip", "ип", "ук", "лк", "спб", "ло", "ну", "не",
})


def is_short_noise_artifact(text: str, *, speech_ms: int, rms: float) -> bool:
    """Reject 1-syllable acoustic pops ('Дыв.', 'Ча.', 'Су.') while keeping valid short words ('Да.', 'Нет.')."""
    alnum = re.findall(r"[а-яёa-z0-9]+", str(text or "").casefold().replace("ё", "е"))
    if len(alnum) != 1:
        return False
    tok = alnum[0]
    if any(ch.isdigit() for ch in tok) or tok in _VALID_SHORT_RU_WORDS:
        return False
    return len(tok) <= 3 and (speech_ms < 380 or rms < 950.0)


def clean_stt_text(text: str) -> str:
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return ""
    cleaned = _NINE_INSIDE_WORD_RE.sub(lambda m: f"{m.group(1)}вя{m.group(2)}", cleaned)
    cleaned = _CYR_DIGIT_CYR_RE.sub(lambda m: _DIGIT_INSIDE_CYR_MAP.get(m.group(1), m.group(1)), cleaned)
    return cleaned


class AdaptiveEnergyVad:
    """Fast pure-Python frame VAD using adaptive noise-floor SNR and zero-crossing rate."""

    def __init__(self, *, initial_noise_floor: float = 180.0) -> None:
        self.noise_floor = max(40.0, float(initial_noise_floor))

    def reset(self) -> None:
        self.noise_floor = 180.0

    def score_frame(self, frame_pcm16: bytes) -> float:
        usable = len(frame_pcm16) - (len(frame_pcm16) % 2)
        if usable <= 0:
            return 0.0
        samples = struct.unpack(f"<{usable // 2}h", frame_pcm16[:usable])
        n = len(samples)
        rms = math.sqrt(sum(s * s for s in samples) / max(1, n))
        crossings = 0
        prev = samples[0]
        for s in samples[1:]:
            if (prev >= 0 > s) or (prev < 0 <= s):
                crossings += 1
            prev = s
        zcr = crossings / max(1, n - 1)

        if rms < self.noise_floor * 2.0:
            self.noise_floor = max(40.0, 0.96 * self.noise_floor + 0.04 * rms)

        # Reject near-silence, DC rumble (zcr ~ 0), and broadband hiss (zcr > 0.60)
        if rms < max(240.0, self.noise_floor * 2.4):
            return min(0.30, rms / max(1.0, self.noise_floor * 4.0))
        if zcr < 0.008 or zcr > 0.60:
            return 0.15

        snr = rms / max(1.0, self.noise_floor)
        return max(0.0, min(1.0, (snr - 1.5) / 4.5))


class LocalOnnxSttEngine:
    """Lazy-loading Silero VAD + GigaAM-v3 ONNX engine (0 RUB, runs offline on CPU)."""

    def __init__(
        self,
        *,
        model_name: str = "gigaam-v3-e2e-ctc",
        quantization: str = "int8",
        model_dir: str | Path = "./models/asr",
        transcriber: Callable[[bytes, int], str] | None = None,
        vad_fn: Callable[[bytes, int], float] | None = None,
    ) -> None:
        self.model_name = model_name
        self.quantization = quantization
        self.model_dir = Path(model_dir)
        self._transcriber = transcriber
        self._vad_fn = vad_fn
        self.available = bool(transcriber is not None)
        self.last_error = ""
        self._asr = None
        self._vad = None
        self._asr_lock = threading.Lock()
        self._vad_lock = threading.Lock()
        self._silero_state = None
        self._silero_ctx = None

    def warmup(self) -> bool:
        if self._transcriber is not None:
            self.available = True
            return True
        try:
            import onnx_asr  # type: ignore[import-not-found]
            import onnxruntime as ort  # type: ignore[import-not-found]

            so = ort.SessionOptions()
            so.intra_op_num_threads = 2
            so.inter_op_num_threads = 1
            load_kwargs: dict[str, object] = {
                "quantization": self.quantization,
                "sess_options": so,
                "providers": ["CPUExecutionProvider"],
            }
            if self.model_dir.is_dir() and any(self.model_dir.glob("*.onnx")):
                load_kwargs["path"] = str(self.model_dir)
            self._asr = onnx_asr.load_model(self.model_name, **load_kwargs)
            self._vad = onnx_asr.load_vad("silero")
            self.available = True
            self.last_error = ""
            return True
        except Exception as exc:
            self.available = False
            self.last_error = f"{type(exc).__name__}: {exc}"
            log.info("Local ONNX STT unavailable (%s); text/cloud fallback active.", self.last_error)
            return False

    def transcribe_pcm16(self, pcm16_bytes: bytes, *, sample_rate: int = 16000) -> str:
        usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
        if usable <= 0:
            return ""
        raw = pcm16_bytes[:usable]
        if self._transcriber is not None:
            return clean_stt_text(self._transcriber(raw, sample_rate))
        if self._asr is None:
            return ""
        try:
            import numpy as np  # type: ignore[import-not-found]

            waveform = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            with self._asr_lock:
                res = self._asr.recognize(waveform, sample_rate=sample_rate)
            if isinstance(res, str):
                text = res
            elif hasattr(res, "text"):
                text = str(res.text)
            else:
                parts: list[str] = []
                for item in res:
                    parts.append(str(item.text if hasattr(item, "text") else item))
                text = " ".join(parts)
            return clean_stt_text(text)
        except Exception as exc:
            log.warning("ONNX STT transcription failed: %s", exc)
            return ""

    def vad_has_speech(self, pcm16_bytes: bytes, *, sample_rate: int = 16000) -> bool | None:
        if self._vad is None or not hasattr(self._vad, "segment_batch"):
            return None
        usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
        if usable <= 0:
            return False
        try:
            import numpy as np  # type: ignore[import-not-found]

            waveform = np.frombuffer(pcm16_bytes[:usable], dtype="<i2").astype(np.float32) / 32768.0
            sr = 16000 if sample_rate not in (8000, 16000) else sample_rate
            with self._vad_lock:
                segments = list(
                    self._vad.segment_batch(
                        waveform[np.newaxis, :],
                        np.array([len(waveform)], dtype=np.int64),
                        sr,
                    )
                )
            if not segments:
                return False
            first = list(segments[0])
            return len(first) > 0
        except Exception:
            return None

    def reset_frame_vad(self, state_holder: dict[str, Any] | None = None) -> None:
        if state_holder is not None:
            state_holder.clear()
        else:
            self._silero_state = None
            self._silero_ctx = None

    def score_vad_frame(
        self,
        frame_pcm16: bytes,
        *,
        sample_rate: int = 16000,
        state_holder: dict[str, Any] | None = None,
    ) -> float | None:
        if self._vad_fn is not None:
            return float(self._vad_fn(frame_pcm16, sample_rate))
        if self._vad is None:
            return None
        session = getattr(self._vad, "_model", None) or getattr(self._vad, "session", None)
        if session is None or not hasattr(session, "run"):
            return None
        usable = len(frame_pcm16) - (len(frame_pcm16) % 2)
        if usable <= 0:
            return None
        try:
            import numpy as np  # type: ignore[import-not-found]

            chunk = np.frombuffer(frame_pcm16[:usable], dtype="<i2").astype(np.float32) / 32768.0
            expected_win = 512 if sample_rate == 16000 else 256
            if chunk.shape[0] < expected_win:
                chunk = np.pad(chunk, (0, expected_win - chunk.shape[0]))
            elif chunk.shape[0] > expected_win:
                chunk = chunk[:expected_win]

            if state_holder is not None:
                silero_state = state_holder.get("state")
                silero_ctx = state_holder.get("ctx")
            else:
                silero_state = self._silero_state
                silero_ctx = self._silero_ctx

            if silero_state is None:
                silero_state = np.zeros((2, 1, 128), dtype=np.float32)
            ctx_len = 64 if sample_rate == 16000 else 32
            if silero_ctx is None:
                silero_ctx = np.zeros((1, ctx_len), dtype=np.float32)

            inp = np.concatenate([silero_ctx, chunk[np.newaxis, :]], axis=1)
            silero_ctx = inp[:, -ctx_len:]

            input_names = {i.name: i.shape for i in session.get_inputs()}
            if "state" in input_names:
                state_shape = input_names["state"]
                if len(state_shape) == 3 and isinstance(state_shape[2], int) and silero_state.shape[2] != state_shape[2]:
                    silero_state = np.zeros((state_shape[0], 1, state_shape[2]), dtype=np.float32)
                ort_inputs = {
                    "input": inp if len(input_names.get("input", ())) == 2 else chunk[np.newaxis, :],
                    "state": silero_state,
                    "sr": np.array(sample_rate, dtype=np.int64),
                }
                with self._vad_lock:
                    out, silero_state = session.run(None, ort_inputs)
                if state_holder is not None:
                    state_holder["state"] = silero_state
                    state_holder["ctx"] = silero_ctx
                else:
                    self._silero_state = silero_state
                    self._silero_ctx = silero_ctx
                return float(out[0][0])
        except Exception:
            return None
        return None


class LocalOnnxSttStream:
    """Streaming 16 kHz PCM16 STT stream combining Silero/adaptive VAD, 350ms pre-roll, and Smart Turn."""

    def __init__(
        self,
        engine: LocalOnnxSttEngine,
        *,
        sample_rate: int = 16000,
        pre_roll_ms: int = 350,
        frame_ms: int = 32,
        vad_threshold: float = 0.50,
        vad_release_threshold: float = 0.35,
        onset_ms: int = 96,
        min_speech_ms: int = 220,
        partial_interval_ms: int = 650,
        endpoint_silence_ms: int = 600,
        max_utterance_ms: int = 18000,
        smart_turn: SmartTurnDetector | None = None,
        denoiser: InboundDenoiser | None = None,
        leveler: InboundLeveler | None = None,
        gate_abs_floor_rms: float = 500.0,
        gate_rel_db: float = -14.0,
        user_level_init_rms: float = 1000.0,
        user_level_min_rms: float = 800.0,
        user_level_max_rms: float = 12000.0,
        user_level_ema_alpha: float = 0.015,
        post_asr_min_ratio: float = 0.30,
        echo_duck_db: float = 6.0,
        agent_speaking: bool = False,
        on_speech_activity: Callable[[int], Awaitable[None] | None] | None = None,
        on_debug_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.engine = engine
        self.sample_rate = sample_rate
        self.frame_ms = max(16, int(frame_ms))
        self.frame_samples = int(self.sample_rate * self.frame_ms / 1000)
        self.frame_bytes = self.frame_samples * 2
        self.pre_roll_frames = max(1, math.ceil(pre_roll_ms / self.frame_ms))
        self.vad_threshold = vad_threshold
        self.vad_release_threshold = vad_release_threshold
        self.onset_frames = max(1, math.ceil(onset_ms / self.frame_ms))
        self.min_speech_ms = min_speech_ms
        self.partial_interval_ms = partial_interval_ms
        self.endpoint_silence_ms = endpoint_silence_ms
        self.max_utterance_ms = max_utterance_ms
        self.smart_turn = smart_turn or SmartTurnDetector()
        self.denoiser = denoiser or InboundDenoiser(enabled=True)
        self.leveler = leveler or InboundLeveler(sample_rate=sample_rate, enabled=True)
        self.gate_abs_floor_rms = max(0.0, float(gate_abs_floor_rms))
        self.gate_rel_db = float(gate_rel_db)
        self._gate_rel_linear = 10.0 ** (self.gate_rel_db / 20.0)
        self.user_level_min_rms = max(1.0, float(user_level_min_rms))
        self.user_level_max_rms = max(self.user_level_min_rms, float(user_level_max_rms))
        self.user_level_init_rms = max(
            self.user_level_min_rms,
            min(self.user_level_max_rms, float(user_level_init_rms)),
        )
        self.user_level_ema_alpha = max(0.0, min(1.0, float(user_level_ema_alpha)))
        self.post_asr_min_ratio = max(0.0, float(post_asr_min_ratio))
        self.echo_duck_db = max(0.0, float(echo_duck_db))
        self._echo_duck_linear = 10.0 ** (self.echo_duck_db / 20.0)
        self.on_speech_activity = on_speech_activity
        self.on_debug_event = on_debug_event
        self._vad_state_holder: dict[str, Any] = {}

        self._energy_vad = AdaptiveEnergyVad()
        self._queue: asyncio.Queue[SttEvent | None] = asyncio.Queue()
        self._pending_pcm = bytearray()
        self._pre_roll: deque[bytes] = deque(maxlen=self.pre_roll_frames)
        self._onset_buf: list[bytes] = []
        self._onset_rms: list[float] = []
        self._speech_buf = bytearray()
        self._utt_speech_frame_rms: list[float] = []
        self._user_level_rms = self.user_level_init_rms
        self._user_level_known = False
        self._agent_speaking = bool(agent_speaking)
        self._speaking = False
        self._speech_ms = 0
        self._silence_ms = 0
        self._since_partial_ms = 0
        self._target_silence_ms = self.endpoint_silence_ms
        self._held_partial_emitted = False
        self._last_partial_text = ""
        self._utterance_id = 0
        self._speech_resumed_during_finalize = False
        self._partial_task: asyncio.Task[None] | None = None
        self._finalize_task: asyncio.Task[None] | None = None
        self._closed = False
        self._connected = False

    @property
    def user_level_rms(self) -> float:
        return self._user_level_rms

    @property
    def user_level_known(self) -> bool:
        return self._user_level_known

    @property
    def agent_speaking(self) -> bool:
        return self._agent_speaking

    def set_agent_speaking(self, speaking: bool) -> None:
        """Raise the energy gate while the agent audio is playing to suppress residual speaker echo."""
        self._agent_speaking = bool(speaking)

    def current_gate_rms(self, *, is_release: bool = False) -> float:
        """Return the adaptive frame RMS gate threshold for onset or release."""
        ref = self._user_level_rms
        if is_release and len(self._utt_speech_frame_rms) >= 3:
            utt_mean = sum(self._utt_speech_frame_rms) / len(self._utt_speech_frame_rms)
            ref = max(ref, utt_mean)
        thr = max(self.gate_abs_floor_rms, ref * self._gate_rel_linear)
        if self._agent_speaking:
            thr *= self._echo_duck_linear
        return thr

    def _update_user_level(self, frame_rms_values: list[float]) -> None:
        if not frame_rms_values:
            return
        utt_mean = sum(frame_rms_values) / len(frame_rms_values)
        if not self._user_level_known:
            self._user_level_rms = max(self.user_level_min_rms, min(self.user_level_max_rms, utt_mean))
            self._user_level_known = True
            return
        w = min(0.35, 1.0 - (1.0 - self.user_level_ema_alpha) ** len(frame_rms_values))
        updated = (1.0 - w) * self._user_level_rms + w * utt_mean
        self._user_level_rms = max(self.user_level_min_rms, min(self.user_level_max_rms, updated))

    async def connect(self) -> None:
        self._closed = False
        self._connected = True
        self._user_level_rms = self.user_level_init_rms
        self._user_level_known = False
        self._reset_utterance()
        self._pending_pcm.clear()
        self._pre_roll.clear()
        self.denoiser.reset()
        self._energy_vad.reset()
        self.engine.reset_frame_vad(self._vad_state_holder)

    def _emit_debug(self, kind: str, payload: dict[str, Any]) -> None:
        if self.on_debug_event is not None:
            try:
                self.on_debug_event(kind, payload)
            except Exception:
                pass

    @staticmethod
    def _pcm16_rms(pcm16: bytes) -> float:
        usable = len(pcm16) - (len(pcm16) % 2)
        if usable <= 0:
            return 0.0
        samples = struct.unpack(f"<{usable // 2}h", pcm16[:usable])
        return round(math.sqrt(sum(s * s for s in samples) / max(1, len(samples))), 1)

    def _reset_utterance(self) -> None:
        self._speaking = False
        self._onset_buf.clear()
        self._onset_rms.clear()
        self._speech_buf.clear()
        self._utt_speech_frame_rms.clear()
        self._speech_ms = 0
        self._silence_ms = 0
        self._since_partial_ms = 0
        self._target_silence_ms = self.endpoint_silence_ms
        self._held_partial_emitted = False
        self._last_partial_text = ""
        self._speech_resumed_during_finalize = False
        self._utterance_id += 1

    def _frame_speech_prob(self, frame: bytes) -> float:
        prob = self.engine.score_vad_frame(frame, sample_rate=self.sample_rate, state_holder=self._vad_state_holder)
        if prob is not None:
            return prob
        return self._energy_vad.score_frame(frame)

    def _level_and_transcribe(self, pcm16_bytes: bytes) -> str:
        leveled = self.leveler.process_pcm16(pcm16_bytes)
        return self.engine.transcribe_pcm16(leveled, sample_rate=self.sample_rate)

    def _schedule_partial(self) -> None:
        if self._partial_task is not None and not self._partial_task.done():
            return
        if not self.engine.available or not self._speech_buf:
            return
        snapshot = bytes(self._speech_buf)
        utt_id = self._utterance_id
        speech_ms = self._speech_ms

        async def _run_partial() -> None:
            t0 = time.perf_counter()
            text = await asyncio.to_thread(self._level_and_transcribe, snapshot)
            asr_ms = round((time.perf_counter() - t0) * 1000, 1)
            if (
                not self._closed
                and self._speaking
                and utt_id == self._utterance_id
                and text
                and text != self._last_partial_text
            ):
                self._last_partial_text = text
                self._emit_debug("stt_partial", {
                    "text": text,
                    "speech_ms": speech_ms,
                    "rms": self._pcm16_rms(snapshot),
                    "asr_ms": asr_ms,
                })
                await self._queue.put(SttEvent(text=text, is_final=False, speech_final=False))

        self._partial_task = asyncio.create_task(_run_partial())

    def _trigger_finalize(self, *, force_final: bool = False) -> None:
        if not self._speech_buf:
            self._reset_utterance()
            return
        if not force_final and self._speech_ms < self.min_speech_ms:
            self._reset_utterance()
            return
        if self._finalize_task is not None and not self._finalize_task.done():
            return

        snapshot = bytes(self._speech_buf)
        utt_frame_rms = list(self._utt_speech_frame_rms)
        frame_rms_count = len(utt_frame_rms)
        utt_id = self._utterance_id
        sil_ms = self._silence_ms
        speech_ms = self._speech_ms
        self._speech_resumed_during_finalize = False

        async def _run_finalize() -> None:
            # Confirm utterance contains real speech via Silero VAD segmenter if available & not forced
            if not force_final:
                vad_ok = await asyncio.to_thread(
                    self.engine.vad_has_speech,
                    snapshot,
                    sample_rate=self.sample_rate,
                )
                if vad_ok is False:
                    if utt_id == self._utterance_id:
                        self._reset_utterance()
                    return

            t0 = time.perf_counter()
            text = await asyncio.to_thread(self._level_and_transcribe, snapshot)
            asr_ms = round((time.perf_counter() - t0) * 1000, 1)
            if self._closed or utt_id != self._utterance_id:
                return
            if not text:
                del self._speech_buf[: len(snapshot)]
                del self._utt_speech_frame_rms[:frame_rms_count]
                if not self._speech_buf:
                    self._reset_utterance()
                return

            rms = self._pcm16_rms(snapshot)
            mean_rms = (sum(utt_frame_rms) / len(utt_frame_rms)) if utt_frame_rms else rms
            if self._user_level_known and self.post_asr_min_ratio > 0.0:
                min_post_rms = self.post_asr_min_ratio * self._user_level_rms
                if mean_rms < min_post_rms:
                    self._emit_debug("stt_rejected_far_field", {
                        "text": text,
                        "speech_ms": speech_ms,
                        "silence_ms": sil_ms,
                        "rms": rms,
                        "mean_rms": round(mean_rms, 1),
                        "user_level_rms": round(self._user_level_rms, 1),
                        "threshold_rms": round(min_post_rms, 1),
                        "asr_ms": asr_ms,
                    })
                    if utt_id == self._utterance_id:
                        self._reset_utterance()
                    return

            if not force_final and is_short_noise_artifact(text, speech_ms=speech_ms, rms=rms):
                self._emit_debug("stt_noise_ignored", {
                    "text": text,
                    "speech_ms": speech_ms,
                    "rms": rms,
                    "asr_ms": asr_ms,
                })
                if utt_id == self._utterance_id:
                    self._reset_utterance()
                return

            if not force_final and speech_ms < self.max_utterance_ms:
                wait_s = compute_turn_wait_s(text, speech_final=False)
                hold_ms = max(self.endpoint_silence_ms, int(wait_s * 1000))
                if wait_s > 0.40 and sil_ms < hold_ms and not self._held_partial_emitted:
                    self._held_partial_emitted = True
                    self._target_silence_ms = hold_ms
                    self._last_partial_text = text
                    self._emit_debug("stt_partial", {
                        "text": text,
                        "speech_ms": speech_ms,
                        "silence_ms": sil_ms,
                        "rms": rms,
                        "asr_ms": asr_ms,
                        "held_for_turn": True,
                    })
                    await self._queue.put(SttEvent(text=text, is_final=True, speech_final=False))
                    return

            self._emit_debug("stt_final", {
                "text": text,
                "speech_ms": speech_ms,
                "silence_ms": sil_ms,
                "rms": rms,
                "mean_rms": round(mean_rms, 1),
                "user_level_rms": round(self._user_level_rms, 1),
                "asr_ms": asr_ms,
                "speech_final": True,
            })
            self._update_user_level(utt_frame_rms)
            await self._queue.put(SttEvent(text=text, is_final=True, speech_final=True))
            if self._speech_resumed_during_finalize and len(self._speech_buf) > len(snapshot):
                del self._speech_buf[: len(snapshot)]
                del self._utt_speech_frame_rms[:frame_rms_count]
                self._speech_ms = (len(self._speech_buf) // 2) * 1000 // self.sample_rate
                self._silence_ms = 0
                self._since_partial_ms = 0
                self._target_silence_ms = self.endpoint_silence_ms
                self._held_partial_emitted = False
                self._last_partial_text = ""
                self._speech_resumed_during_finalize = False
                self._utterance_id += 1
            else:
                self._reset_utterance()

        self._finalize_task = asyncio.create_task(_run_finalize())

    async def send_pcm16(self, pcm_bytes: bytes) -> None:
        if self._closed or not pcm_bytes:
            return
        if not self._connected:
            await self.connect()
        cleaned = self.denoiser.process_pcm16(pcm_bytes)
        self._pending_pcm.extend(cleaned)

        while len(self._pending_pcm) >= self.frame_bytes:
            frame = bytes(self._pending_pcm[: self.frame_bytes])
            del self._pending_pcm[: self.frame_bytes]
            frame_rms = self._pcm16_rms(frame)
            prob = self._frame_speech_prob(frame)

            if not self._speaking:
                gate_rms = self.current_gate_rms(is_release=False)
                if prob >= self.vad_threshold and frame_rms >= gate_rms:
                    self._onset_buf.append(frame)
                    self._onset_rms.append(frame_rms)
                    if len(self._onset_buf) >= self.onset_frames:
                        self._speaking = True
                        for pre in self._pre_roll:
                            self._speech_buf.extend(pre)
                        self._pre_roll.clear()
                        for on_fr, on_rms in zip(self._onset_buf, self._onset_rms):
                            self._speech_buf.extend(on_fr)
                            self._utt_speech_frame_rms.append(on_rms)
                            self._speech_ms += self.frame_ms
                        self._onset_buf.clear()
                        self._onset_rms.clear()
                        self._silence_ms = 0
                        self._since_partial_ms = self._speech_ms
                        if self.on_speech_activity is not None:
                            res = self.on_speech_activity(self._speech_ms)
                            if inspect.isawaitable(res):
                                await res
                else:
                    for on_fr in self._onset_buf:
                        self._pre_roll.append(on_fr)
                    self._onset_buf.clear()
                    self._onset_rms.clear()
                    self._pre_roll.append(frame)
            else:
                self._speech_buf.extend(frame)
                self._speech_ms += self.frame_ms
                self._since_partial_ms += self.frame_ms
                gate_rms = self.current_gate_rms(is_release=True)
                if prob >= self.vad_release_threshold and frame_rms >= gate_rms:
                    self._silence_ms = 0
                    self._target_silence_ms = self.endpoint_silence_ms
                    self._utt_speech_frame_rms.append(frame_rms)
                    if self._finalize_task is not None and not self._finalize_task.done():
                        self._speech_resumed_during_finalize = True
                    if self.on_speech_activity is not None:
                        res = self.on_speech_activity(self._speech_ms)
                        if inspect.isawaitable(res):
                            await res
                else:
                    self._silence_ms += self.frame_ms

                if self._silence_ms >= self._target_silence_ms or self._speech_ms >= self.max_utterance_ms:
                    self._trigger_finalize(force_final=self._speech_ms >= self.max_utterance_ms)
                elif self._since_partial_ms >= self.partial_interval_ms and self._silence_ms == 0:
                    self._since_partial_ms = 0
                    self._schedule_partial()

    async def flush(self) -> None:
        """Finalize any buffered speech immediately (e.g. on mic stop or end_of_speech)."""
        if self._closed:
            return
        if self._finalize_task is not None and not self._finalize_task.done():
            await self._finalize_task
        if self._pending_pcm:
            rem = bytes(self._pending_pcm)
            self._pending_pcm.clear()
            if self._speaking:
                self._speech_buf.extend(rem[: len(rem) - (len(rem) % 2)])
        if self._speaking and self._speech_buf:
            self._trigger_finalize(force_final=True)
            if self._finalize_task is not None:
                await self._finalize_task

    async def inject_text(self, text: str, *, speech_final: bool = True) -> None:
        clean = clean_stt_text(text)
        if clean and not self._closed:
            await self._queue.put(SttEvent(text=clean, is_final=True, speech_final=speech_final))

    async def events(self) -> AsyncIterator[SttEvent]:
        while True:
            ev = await self._queue.get()
            if ev is None:
                return
            yield ev

    async def close(self) -> None:
        if self._closed:
            return
        if self._finalize_task is not None and not self._finalize_task.done():
            try:
                await self._finalize_task
            except Exception:
                pass
        self._closed = True
        if self._partial_task is not None and not self._partial_task.done():
            self._partial_task.cancel()
            try:
                await self._partial_task
            except BaseException:
                pass
        await self._queue.put(None)


class TextInjectSttStream:
    """Lightweight STT stream accepting injected utterances (for browser text mode & Arena)."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[SttEvent | None] = asyncio.Queue()

    def set_agent_speaking(self, speaking: bool) -> None:
        return None

    async def connect(self) -> None:
        return None

    async def send_pcm16(self, pcm_bytes: bytes) -> None:
        return None

    async def inject_text(self, text: str, *, speech_final: bool = True) -> None:
        clean = clean_stt_text(text)
        if clean:
            await self._queue.put(SttEvent(text=clean, is_final=True, speech_final=speech_final))

    async def events(self) -> AsyncIterator[SttEvent]:
        while True:
            ev = await self._queue.get()
            if ev is None:
                return
            yield ev

    async def close(self) -> None:
        await self._queue.put(None)
