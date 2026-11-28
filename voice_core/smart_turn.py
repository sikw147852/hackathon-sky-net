"""Local ONNX intonation end-of-turn detector using Pipecat Smart Turn v3 (8-second 16kHz log-mel)."""
from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import time
from typing import Any

try:
    import numpy as np
    from numpy.lib.stride_tricks import sliding_window_view
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]
    sliding_window_view = None  # type: ignore[assignment]

log = logging.getLogger("voice_core.smart_turn")

_MODEL_SAMPLE_RATE = 16000
_MAX_SECONDS = 8
_N_SAMPLES_16K = _MODEL_SAMPLE_RATE * _MAX_SECONDS  # 128000
_N_FFT = 400
_HOP_LENGTH = 160
_N_MELS = 80
_MEL_FLOOR = 1e-10
_NORM_VARIANCE_EPS = 1e-7


@dataclass(frozen=True)
class SmartTurnResult:
    complete: bool
    probability: float
    inference_ms: float = 0.0
    used_model: bool = True


def _hertz_to_mel_slaney(freq: Any) -> Any:
    min_log_hertz = 1000.0
    min_log_mel = 15.0
    logstep = 27.0 / np.log(6.4)
    freq = np.atleast_1d(np.asarray(freq, dtype=np.float64))
    mels = 3.0 * freq / 200.0
    log_region = freq >= min_log_hertz
    mels[log_region] = min_log_mel + np.log(freq[log_region] / min_log_hertz) * logstep
    return mels


def _mel_to_hertz_slaney(mels: Any) -> Any:
    min_log_hertz = 1000.0
    min_log_mel = 15.0
    logstep = np.log(6.4) / 27.0
    mels = np.atleast_1d(np.asarray(mels, dtype=np.float64))
    freq = 200.0 * mels / 3.0
    log_region = mels >= min_log_mel
    freq[log_region] = min_log_hertz * np.exp(logstep * (mels[log_region] - min_log_mel))
    return freq


def _build_mel_filterbank() -> Any:
    mel_min = float(_hertz_to_mel_slaney(np.array([0.0], dtype=np.float64))[0])
    mel_max = float(_hertz_to_mel_slaney(np.array([_MODEL_SAMPLE_RATE / 2.0], dtype=np.float64))[0])
    mel_freqs = np.linspace(mel_min, mel_max, _N_MELS + 2)
    filter_freqs = _mel_to_hertz_slaney(mel_freqs)
    fft_freqs = np.linspace(0, _MODEL_SAMPLE_RATE // 2, _N_FFT // 2 + 1)
    filter_diff = np.diff(filter_freqs)
    slopes = np.expand_dims(filter_freqs, 0) - np.expand_dims(fft_freqs, 1)
    down_slopes = -slopes[:, :-2] / filter_diff[:-1]
    up_slopes = slopes[:, 2:] / filter_diff[1:]
    mel_filters = np.maximum(np.zeros(1), np.minimum(down_slopes, up_slopes))
    enorm = 2.0 / (filter_freqs[2 : _N_MELS + 2] - filter_freqs[:_N_MELS])
    mel_filters *= np.expand_dims(enorm, 0)
    return mel_filters


_HANN_WINDOW = np.hanning(_N_FFT + 1)[:-1] if np is not None else None
_MEL_FILTERS = _build_mel_filterbank() if np is not None else None


def compute_whisper_log_mel_features(audio_16k: Any, *, do_normalize: bool = True) -> Any:
    """Pure-NumPy Whisper log-mel features matching Smart Turn v3: shape (80, 800) float32."""
    if np is None or sliding_window_view is None or _HANN_WINDOW is None or _MEL_FILTERS is None:
        raise RuntimeError("numpy is required for Smart Turn v3 feature extraction")
    x = np.asarray(audio_16k, dtype=np.float32).reshape(-1)
    if x.size > _N_SAMPLES_16K:
        x = x[-_N_SAMPLES_16K:]
    elif x.size < _N_SAMPLES_16K:
        # Left-pad so active speech ends right at the 8s boundary (matches Smart Turn v3 training)
        x = np.pad(x, (_N_SAMPLES_16K - x.size, 0), mode="constant", constant_values=0.0)
    if do_normalize:
        x = (x - x.mean()) / np.sqrt(x.var() + _NORM_VARIANCE_EPS)

    pad = _N_FFT // 2
    padded = np.pad(x.astype(np.float64), (pad, pad), mode="reflect")
    win = _HANN_WINDOW.astype(np.float64)
    windows = sliding_window_view(padded, _N_FFT)[::_HOP_LENGTH]
    spec = np.fft.rfft(windows * win, axis=-1)
    magnitudes = (np.abs(spec) ** 2).T
    mel_spec = np.maximum(_MEL_FLOOR, _MEL_FILTERS.T @ magnitudes)
    log_spec = np.log10(mel_spec)[:, :-1]
    log_spec = np.maximum(log_spec, log_spec.max() - 8.0)
    log_spec = (log_spec + 4.0) / 4.0
    return log_spec.astype(np.float32)


def resample_to_16k_float32(pcm16_bytes: bytes, sample_rate: int) -> Any:
    """Convert raw mono PCM16 bytes at 8/16 kHz into normalized float32 [-1, 1] at 16 kHz."""
    if np is None:
        raise RuntimeError("numpy is required")
    usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
    if usable <= 0:
        return np.zeros(0, dtype=np.float32)
    samples = np.frombuffer(pcm16_bytes[:usable], dtype="<i2").astype(np.float32) / 32768.0
    if sample_rate == _MODEL_SAMPLE_RATE or samples.size == 0:
        return samples
    try:
        import soxr  # type: ignore[import-not-found]

        return soxr.resample(samples, int(sample_rate), _MODEL_SAMPLE_RATE, quality="LQ").astype(np.float32)
    except Exception:
        target_len = max(1, int(round(samples.size * (_MODEL_SAMPLE_RATE / float(sample_rate)))))
        src_x = np.arange(samples.size, dtype=np.float64)
        dst_x = np.linspace(0.0, max(0, samples.size - 1), target_len, dtype=np.float64)
        return np.interp(dst_x, src_x, samples).astype(np.float32)


class RollingPcmBuffer:
    """Fixed-horizon rolling PCM16 ring buffer holding the last max_seconds of inbound audio."""

    def __init__(self, *, max_seconds: float = 8.0, sample_rate: int = 16000) -> None:
        raw_max = max(320, int(round(max_seconds * sample_rate * 2)))
        self._max_bytes = raw_max - (raw_max % 2)
        self._buf = bytearray()

    def append(self, pcm16_bytes: bytes) -> None:
        if not pcm16_bytes:
            return
        self._buf.extend(pcm16_bytes)
        excess = len(self._buf) - self._max_bytes
        if excess > 0:
            # Keep 2-byte PCM16 alignment
            excess += excess % 2
            del self._buf[:excess]

    def read_bytes(self) -> bytes:
        return bytes(self._buf)

    def clear(self) -> None:
        self._buf.clear()

    def __len__(self) -> int:
        return len(self._buf)


class SmartTurnV3Detector:
    """Local CPU ONNX intonation end-of-turn detector (Pipecat Smart Turn v3)."""

    def __init__(
        self,
        model_path: str | Path = "",
        *,
        threshold: float = 0.50,
        enabled: bool = True,
        cpu_count: int = 2,
        session: Any = None,
    ) -> None:
        self.model_path = str(model_path or "").strip()
        self.threshold = float(threshold)
        self.enabled = bool(enabled)
        self._session = session
        self.available = False

        if not self.enabled or np is None:
            return
        if self._session is not None:
            self.available = True
            return
        if not self.model_path or not Path(self.model_path).is_file():
            return
        try:
            import onnxruntime as ort  # type: ignore[import-not-found]

            so = ort.SessionOptions()
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            so.inter_op_num_threads = 1
            so.intra_op_num_threads = max(1, int(cpu_count))
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            self._session = ort.InferenceSession(
                self.model_path,
                sess_options=so,
                providers=["CPUExecutionProvider"],
            )
            self.available = True
        except Exception as exc:
            log.warning("Smart Turn v3 failed to initialize (%r); falling back to heuristic_ru", exc)
            self._session = None
            self.available = False

    @property
    def mode(self) -> str:
        return "onnx" if self.available else "heuristic_ru"

    def warmup(self) -> float | None:
        """Run one dummy inference at startup so live turns avoid cold ONNX graph overhead."""
        if not self.available or self._session is None or np is None:
            return None
        t0 = time.perf_counter()
        dummy = np.zeros((1, _N_MELS, 800), dtype=np.float32)
        self._session.run(None, {"input_features": dummy})
        return round((time.perf_counter() - t0) * 1000.0, 2)

    def predict_pcm16(self, pcm16_bytes: bytes, *, sample_rate: int = 16000) -> SmartTurnResult:
        if not self.available or self._session is None or np is None or len(pcm16_bytes) < 320:
            return SmartTurnResult(complete=True, probability=1.0, inference_ms=0.0, used_model=False)
        t0 = time.perf_counter()
        audio_16k = resample_to_16k_float32(pcm16_bytes, sample_rate)
        if audio_16k.size < 1600:
            return SmartTurnResult(complete=True, probability=1.0, inference_ms=0.0, used_model=False)
        feats = compute_whisper_log_mel_features(audio_16k, do_normalize=True)
        batch = np.expand_dims(feats, axis=0)
        outputs = self._session.run(None, {"input_features": batch})
        prob = float(np.asarray(outputs[0]).reshape(-1)[0])
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return SmartTurnResult(
            complete=prob >= self.threshold,
            probability=prob,
            inference_ms=ms,
            used_model=True,
        )
