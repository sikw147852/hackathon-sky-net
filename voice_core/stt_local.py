"""Local offline Russian STT (Silero VAD + GigaAM-v3 ONNX) with safe text-inject fallback."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import re
from typing import AsyncIterator

from contracts.interfaces import SttEvent

log = logging.getLogger("voice_core.stt")

_DIGIT_INSIDE_CYR_MAP = {"0": "о", "3": "з", "4": "ч", "6": "б"}
_CYR_DIGIT_CYR_RE = re.compile(r"(?<=[А-Яа-яЁё])([0346])(?=[А-Яа-яЁё])")
_NINE_INSIDE_WORD_RE = re.compile(r"(де)9(т)", re.IGNORECASE)


def clean_stt_text(text: str) -> str:
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return ""
    cleaned = _NINE_INSIDE_WORD_RE.sub(lambda m: f"{m.group(1)}вя{m.group(2)}", cleaned)
    cleaned = _CYR_DIGIT_CYR_RE.sub(lambda m: _DIGIT_INSIDE_CYR_MAP.get(m.group(1), m.group(1)), cleaned)
    return cleaned


class LocalOnnxSttEngine:
    """Lazy-loading Silero VAD + GigaAM-v3 ONNX engine (0 RUB, runs offline on CPU)."""

    def __init__(
        self,
        *,
        model_name: str = "gigaam-v3-e2e-ctc",
        quantization: str = "int8",
        model_dir: str | Path = "./models/asr",
    ) -> None:
        self.model_name = model_name
        self.quantization = quantization
        self.model_dir = Path(model_dir)
        self.available = False
        self.last_error = ""
        self._asr = None
        self._vad = None

    def warmup(self) -> bool:
        try:
            import onnx_asr  # type: ignore[import-not-found]
            import onnxruntime as ort  # type: ignore[import-not-found]

            so = ort.SessionOptions()
            so.intra_op_num_threads = 2
            so.inter_op_num_threads = 1
            self._asr = onnx_asr.load_model(
                self.model_name,
                quantization=self.quantization,
                sess_options=so,
                providers=["CPUExecutionProvider"],
            )
            self._vad = onnx_asr.load_vad("silero")
            self.available = True
            return True
        except Exception as exc:
            self.available = False
            self.last_error = f"{type(exc).__name__}: {exc}"
            log.info("Local ONNX STT unavailable (%s); text/cloud fallback active.", self.last_error)
            return False


class TextInjectSttStream:
    """Lightweight STT stream accepting injected utterances (for browser text mode & Arena)."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[SttEvent | None] = asyncio.Queue()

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
