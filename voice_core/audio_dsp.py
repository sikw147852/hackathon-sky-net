"""Browser 16 kHz audio DSP, RAM pre-cached static bridge phrases, and optional inbound denoiser."""
from __future__ import annotations

import math
import random
import struct


class BrowserOutboundDSP:
    """Clean 16 kHz PCM16 outbound leveling: flat per-phrase gain on cached clips + soft 400ms stream leveling."""

    def __init__(
        self,
        sample_rate: int = 16000,
        *,
        enabled: bool = True,
        target_rms_dbfs: float = -19.0,
        comfort_noise_dbfs: float = -65.0,
        level_tau_s: float = 0.40,
    ) -> None:
        self.sample_rate = sample_rate
        self.enabled = enabled
        self._target_rms = 32768.0 * (10.0 ** (target_rms_dbfs / 20.0))
        self._noise_amp = 32767.0 * (10.0 ** (comfort_noise_dbfs / 20.0))
        self._level_tau_s = max(0.05, float(level_tau_s))
        self._active_gate_sq = (32768.0 * (10.0 ** (-42.0 / 20.0))) ** 2
        self._rms_env = self._target_rms
        self._rng = random.Random(2026)

    def reset(self) -> None:
        self._rms_env = self._target_rms

    def seed_rms_env(self, rms: float) -> None:
        if rms > 100.0:
            self._rms_env = rms

    def process_utterance_flat(self, pcm16_bytes: bytes) -> bytes:
        """Apply single scalar RMS normalization + soft peak limiter without pumping."""
        if not pcm16_bytes or not self.enabled:
            return pcm16_bytes
        usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
        if usable <= 0:
            return b""
        samples = [float(s) for s in struct.unpack(f"<{usable // 2}h", pcm16_bytes[:usable])]
        win = max(1, self.sample_rate // 50)
        active_sqs = []
        for i in range(0, len(samples) - win + 1, win):
            fr = samples[i : i + win]
            msq = sum(v * v for v in fr) / win
            if msq > self._active_gate_sq:
                active_sqs.append(msq)
        phrase_rms = (
            math.sqrt(sum(active_sqs) / len(active_sqs))
            if active_sqs
            else math.sqrt(sum(v * v for v in samples) / max(1, len(samples)))
        )
        gain = max(0.32, min(3.16, self._target_rms / max(phrase_rms, 1.0)))
        out = []
        for s in samples:
            norm = (s * gain) / 32768.0
            warm = math.tanh(norm) if abs(norm) > 0.88 else norm
            out.append(max(-32768, min(32767, int(round(warm * 32767.0)))))
        return struct.pack(f"<{len(out)}h", *out)

    def process_pcm16(self, pcm16_bytes: bytes) -> bytes:
        """Soft streaming RMS leveling for live ElevenLabs chunks."""
        if not pcm16_bytes or not self.enabled:
            return pcm16_bytes
        usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
        if usable <= 0:
            return b""
        samples = [float(s) for s in struct.unpack(f"<{usable // 2}h", pcm16_bytes[:usable])]
        dt = len(samples) / float(self.sample_rate)
        alpha = 1.0 - math.exp(-dt / self._level_tau_s)
        chunk_rms = math.sqrt(sum(v * v for v in samples) / max(1, len(samples)))
        if chunk_rms > 150.0:
            self._rms_env = (1.0 - alpha) * self._rms_env + alpha * chunk_rms
        gain = max(0.35, min(2.8, self._target_rms / max(self._rms_env, 1.0)))
        out = []
        for s in samples:
            norm = (s * gain) / 32768.0
            warm = math.tanh(norm) if abs(norm) > 0.88 else norm
            out.append(max(-32768, min(32767, int(round(warm * 32767.0)))))
        return struct.pack(f"<{len(out)}h", *out)


class AudioPhraseCache:
    """In-memory PCM16 cache for zero-latency greeting and static 2-3s bridge fillers."""

    def __init__(self) -> None:
        self._items: dict[str, bytes] = {}
        self._group_idx: dict[str, int] = {}

    def put(self, key: str, pcm16_bytes: bytes) -> None:
        if pcm16_bytes:
            self._items[key] = pcm16_bytes

    def get(self, key: str) -> bytes | None:
        return self._items.get(key)

    def next_in_group(self, group: str, phrases: tuple[str, ...]) -> tuple[str, bytes | None]:
        idx = self._group_idx.get(group, 0)
        self._group_idx[group] = idx + 1
        phrase = phrases[idx % len(phrases)]
        return phrase, self._items.get(f"{group}:{phrase}")


class InboundDenoiser:
    """Pluggable inbound microphone denoiser (passthrough when optional ONNX denoiser is disabled)."""

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled

    def process_pcm16(self, pcm16_bytes: bytes) -> bytes:
        return pcm16_bytes
