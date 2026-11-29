"""Browser 16 kHz audio DSP, RAM pre-cached static bridge phrases, and inbound DC denoiser."""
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
        self._pending_byte: bytes = b""
        self._rng = random.Random(2026)

    def reset(self) -> None:
        self._rms_env = self._target_rms
        self._pending_byte = b""

    def seed_rms_env(self, rms: float) -> None:
        if rms > 100.0:
            self._rms_env = rms

    def estimate_active_rms(self, pcm16_bytes: bytes) -> float:
        """Estimate active-speech RMS across 20 ms frames above the -42 dBFS gate."""
        usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
        if usable <= 0:
            return 0.0
        samples = struct.unpack(f"<{usable // 2}h", pcm16_bytes[:usable])
        win = max(1, self.sample_rate // 50)
        active_sqs: list[float] = []
        for i in range(0, len(samples) - win + 1, win):
            fr = samples[i : i + win]
            msq = sum(v * v for v in fr) / win
            if msq > self._active_gate_sq:
                active_sqs.append(msq)
        if active_sqs:
            return math.sqrt(sum(active_sqs) / len(active_sqs))
        return math.sqrt(sum(v * v for v in samples) / max(1, len(samples)))

    def process_utterance_flat(self, pcm16_bytes: bytes) -> bytes:
        """Apply single scalar RMS normalization + soft peak limiter without pumping."""
        if not pcm16_bytes or not self.enabled:
            return pcm16_bytes
        usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
        if usable <= 0:
            return b""
        samples = [float(s) for s in struct.unpack(f"<{usable // 2}h", pcm16_bytes[:usable])]
        phrase_rms = self.estimate_active_rms(pcm16_bytes[:usable])
        gain = max(0.32, min(3.16, self._target_rms / max(phrase_rms, 1.0)))
        out = []
        for s in samples:
            norm = (s * gain) / 32768.0
            warm = math.tanh(norm) if abs(norm) > 0.88 else norm
            out.append(max(-32768, min(32767, int(round(warm * 32767.0)))))
        return struct.pack(f"<{len(out)}h", *out)

    def process_pcm16(self, pcm16_bytes: bytes) -> bytes:
        """Soft streaming RMS leveling for live ElevenLabs chunks with odd-byte carry alignment."""
        if not pcm16_bytes:
            return b""
        data = self._pending_byte + pcm16_bytes
        if len(data) % 2 == 1:
            self._pending_byte = data[-1:]
            data = data[:-1]
        else:
            self._pending_byte = b""
        if not data:
            return b""
        if not self.enabled:
            return data
        samples = [float(s) for s in struct.unpack(f"<{len(data) // 2}h", data)]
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
        self._rms: dict[str, float] = {}
        self._group_idx: dict[str, int] = {}

    def put(self, key: str, pcm16_bytes: bytes, *, rms: float | None = None) -> None:
        if pcm16_bytes:
            self._items[key] = pcm16_bytes
            if rms is not None:
                self._rms[key] = rms

    def get(self, key: str) -> bytes | None:
        return self._items.get(key)

    def get_rms(self, key: str) -> float | None:
        return self._rms.get(key)

    def has(self, key: str) -> bool:
        return key in self._items

    def keys(self) -> tuple[str, ...]:
        return tuple(self._items.keys())

    def __len__(self) -> int:
        return len(self._items)

    @property
    def is_warm(self) -> bool:
        return bool(self._items)

    def next_in_group(self, group: str, phrases: tuple[str, ...]) -> tuple[str, bytes | None]:
        idx = self._group_idx.get(group, 0)
        self._group_idx[group] = idx + 1
        phrase = phrases[idx % len(phrases)]
        return phrase, self._items.get(f"{group}:{phrase}")


class InboundDenoiser:
    """Pure-Python inbound microphone DC-offset & sub-bass rumble blocker."""

    def __init__(self, *, enabled: bool = True, pole: float = 0.995) -> None:
        self.enabled = enabled
        self._pole = pole
        self._prev_x = 0.0
        self._prev_y = 0.0

    def reset(self) -> None:
        self._prev_x = 0.0
        self._prev_y = 0.0

    def process_pcm16(self, pcm16_bytes: bytes) -> bytes:
        if not self.enabled or not pcm16_bytes:
            return pcm16_bytes
        usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
        if usable <= 0:
            return pcm16_bytes
        samples = struct.unpack(f"<{usable // 2}h", pcm16_bytes[:usable])
        px = self._prev_x
        py = self._prev_y
        pole = self._pole
        out: list[int] = []
        for s in samples:
            x = float(s)
            y = x - px + pole * py
            px = x
            py = y
            out.append(max(-32768, min(32767, int(round(y)))))
        self._prev_x = px
        self._prev_y = py
        result = struct.pack(f"<{len(out)}h", *out)
        if usable < len(pcm16_bytes):
            return result + pcm16_bytes[usable:]
        return result


class InboundLeveler:
    """Post-gate utterance leveler: active-speech normalization to -20 dBFS, soft compressor, and peak limiter."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        enabled: bool = True,
        target_dbfs: float = -20.0,
        max_gain_db: float = 18.0,
        min_gain_db: float = -18.0,
        comp_threshold_dbfs: float = -16.0,
        comp_ratio: float = 3.0,
        attack_ms: float = 10.0,
        release_ms: float = 80.0,
        limiter_ceiling: float = 0.92,
        active_floor_dbfs: float = -42.0,
    ) -> None:
        self.sample_rate = max(8000, int(sample_rate))
        self.enabled = enabled
        self.target_dbfs = float(target_dbfs)
        self.limiter_ceiling = min(0.99, max(0.5, float(limiter_ceiling)))
        self._target_rms = 10.0 ** (self.target_dbfs / 20.0)
        self._max_gain = 10.0 ** (float(max_gain_db) / 20.0)
        self._min_gain = 10.0 ** (float(min_gain_db) / 20.0)
        self._comp_thresh = 10.0 ** (float(comp_threshold_dbfs) / 20.0)
        self._comp_ratio = max(1.0, float(comp_ratio))
        self._attack_s = max(0.001, float(attack_ms) / 1000.0)
        self._release_s = max(0.005, float(release_ms) / 1000.0)
        self._active_floor_sq = (10.0 ** (float(active_floor_dbfs) / 20.0)) ** 2

    def _soft_limit_scalar(self, val: float) -> float:
        knee = 0.75 * self.limiter_ceiling
        mag = abs(val)
        if mag <= knee:
            return val
        headroom = max(1e-5, self.limiter_ceiling - knee)
        limited = knee + headroom * math.tanh((mag - knee) / headroom)
        return limited if val >= 0.0 else -limited

    def _process_pcm16_python(self, pcm16_even: bytes) -> bytes:
        samples = [s / 32768.0 for s in struct.unpack(f"<{len(pcm16_even) // 2}h", pcm16_even)]
        n = len(samples)
        win = max(1, self.sample_rate // 50)
        active_sqs = [
            sum(v * v for v in samples[i : i + win]) / win
            for i in range(0, n - win + 1, win)
        ]
        above = [sq for sq in active_sqs if sq > self._active_floor_sq]
        est_rms = math.sqrt(sum(above) / len(above)) if above else math.sqrt(sum(v * v for v in samples) / max(1, n))
        if est_rms < 1e-5:
            return pcm16_even

        gain = max(self._min_gain, min(self._max_gain, self._target_rms / est_rms))
        y = [v * gain for v in samples]

        blk = max(1, self.sample_rate // 200)
        blk_dt = blk / float(self.sample_rate)
        att = 1.0 - math.exp(-blk_dt / self._attack_s)
        rel = 1.0 - math.exp(-blk_dt / self._release_s)
        ratio_exp = (1.0 / self._comp_ratio) - 1.0
        n_blk = (n + blk - 1) // blk
        gr_list: list[float] = []
        env = 0.0
        for b in range(n_blk):
            seg = y[b * blk : (b + 1) * blk]
            b_rms = math.sqrt(sum(v * v for v in seg) / max(1, len(seg)) + 1e-12)
            env = b_rms if b == 0 else env + (att if b_rms > env else rel) * (b_rms - env)
            gr_list.append((env / self._comp_thresh) ** ratio_exp if env > self._comp_thresh else 1.0)

        out: list[int] = []
        for idx, val in enumerate(y):
            b_pos = (idx * max(1, n_blk - 1)) / max(1, n - 1)
            b0 = int(b_pos)
            b1 = min(n_blk - 1, b0 + 1)
            frac = b_pos - b0
            gr = gr_list[b0] + (gr_list[b1] - gr_list[b0]) * frac
            limited = self._soft_limit_scalar(val * gr)
            out.append(max(-32768, min(32767, int(round(limited * 32767.0)))))
        return struct.pack(f"<{len(out)}h", *out)

    def process_pcm16(self, pcm16_bytes: bytes) -> bytes:
        """Normalize utterance active speech to target dBFS, softly compress peaks, and prevent clipping."""
        if not self.enabled or not pcm16_bytes:
            return pcm16_bytes
        usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
        if usable <= 0:
            return b""
        raw = pcm16_bytes[:usable]
        try:
            import numpy as np  # type: ignore[import-not-found]
        except ImportError:
            return self._process_pcm16_python(raw)

        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        win = max(1, self.sample_rate // 50)
        n_win = len(x) // win
        if n_win > 0:
            frames = x[: n_win * win].reshape(n_win, win)
            msq = np.mean(frames * frames, axis=1)
            active = msq[msq > self._active_floor_sq]
            est_rms = float(np.sqrt(np.mean(active))) if len(active) > 0 else float(np.sqrt(np.mean(x * x)))
        else:
            est_rms = float(np.sqrt(np.mean(x * x)))
        if est_rms < 1e-5:
            return raw

        gain = max(self._min_gain, min(self._max_gain, self._target_rms / est_rms))
        y = x * gain

        blk = max(1, self.sample_rate // 200)
        blk_dt = blk / float(self.sample_rate)
        n_blk = (len(y) + blk - 1) // blk
        pad = n_blk * blk - len(y)
        yp = np.pad(y, (0, pad)) if pad else y
        blk_rms = np.sqrt(np.mean(yp.reshape(n_blk, blk) ** 2, axis=1) + 1e-12)
        att = 1.0 - math.exp(-blk_dt / self._attack_s)
        rel = 1.0 - math.exp(-blk_dt / self._release_s)
        env = np.empty(n_blk, dtype=np.float32)
        e = float(blk_rms[0])
        for idx in range(n_blk):
            val = float(blk_rms[idx])
            e += (att if val > e else rel) * (val - e)
            env[idx] = e

        gr = np.ones(n_blk, dtype=np.float32)
        over = env > self._comp_thresh
        if np.any(over):
            ratio_exp = (1.0 / self._comp_ratio) - 1.0
            gr[over] = (env[over] / self._comp_thresh) ** ratio_exp

        if n_blk > 1 and len(y) > 1:
            sample_idx = np.linspace(0.0, float(n_blk - 1), len(y), dtype=np.float32)
            gr_samples = np.interp(sample_idx, np.arange(n_blk, dtype=np.float32), gr).astype(np.float32)
            y = y * gr_samples
        else:
            y = y * float(gr[0])

        knee = 0.75 * self.limiter_ceiling
        headroom = max(1e-5, self.limiter_ceiling - knee)
        mag = np.abs(y)
        excess = mag - knee
        mask = excess > 0.0
        if np.any(mask):
            y[mask] = np.sign(y[mask]) * (knee + headroom * np.tanh(excess[mask] / headroom))

        out = np.clip(np.rint(y * 32767.0), -32768.0, 32767.0).astype("<i2")
        return out.tobytes()
