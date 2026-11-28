"""Streaming ElevenLabs TTS client configured for Voice #6 (Jana, 16 kHz browser audio)."""
from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncIterator

import httpx

from dialog.flows import FILLER_PHRASES, GREETING_PHRASE
from voice_core.audio_dsp import AudioPhraseCache, BrowserOutboundDSP
from voice_core.normalizer import normalize_for_tts


class ElevenLabsTTS:
    """Async streaming TTS client with warm TLS pool and RAM pre-cache for static bridge phrases."""

    def __init__(
        self,
        api_key: str,
        voice_id: str = "bF7C2fCv7Zf30iT84wZ1",
        *,
        model_id: str = "eleven_turbo_v2_5",
        fallback_model_id: str = "eleven_flash_v2_5",
        stability: float = 0.25,
        similarity_boost: float = 0.70,
        speed: float = 1.10,
        toponyms_only: bool = True,
        apply_text_normalization: str = "off",
        output_format: str = "pcm_16000",
        first_chunk_timeout_s: float = 3.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.voice_id = voice_id.strip() or "bF7C2fCv7Zf30iT84wZ1"
        self.model_id = model_id
        self.fallback_model_id = fallback_model_id
        self.stability = stability
        self.similarity_boost = similarity_boost
        self.speed = speed
        self.toponyms_only = toponyms_only
        self.apply_text_normalization = apply_text_normalization
        self.output_format = output_format
        self.first_chunk_timeout_s = first_chunk_timeout_s
        self.last_ttfb_ms: float | None = None
        self._client: httpx.AsyncClient | None = None

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(connect=5.0, read=15.0, write=5.0, pool=5.0),
                headers={"xi-api-key": self.api_key, "Content-Type": "application/json"},
                trust_env=False,
            )
        return self._client

    async def warmup(self) -> None:
        if not self.api_key:
            return
        try:
            client = self._ensure_client()
            await client.get("https://api.elevenlabs.io/v1/voices", timeout=3.0)
        except Exception:
            pass

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _stream_model(self, model_id: str, spoken: str, previous_text: str) -> AsyncIterator[bytes]:
        client = self._ensure_client()
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}/stream?output_format={self.output_format}"
        body: dict[str, Any] = {
            "text": spoken,
            "model_id": model_id,
            "language_code": "ru",
            "apply_text_normalization": self.apply_text_normalization,
            "voice_settings": {
                "stability": self.stability,
                "similarity_boost": self.similarity_boost,
                "speed": self.speed,
            },
        }
        if previous_text and not model_id.startswith("eleven_v3"):
            body["previous_text"] = previous_text

        t0 = time.perf_counter()
        got_first = False
        async with client.stream("POST", url, json=body) as resp:
            if resp.status_code >= 400:
                detail = (await resp.aread()).decode("utf-8", errors="ignore")[:200]
                raise RuntimeError(f"ElevenLabs HTTP {resp.status_code}: {detail}")
            it = resp.aiter_bytes()
            while True:
                try:
                    chunk = await (
                        asyncio.wait_for(it.__anext__(), timeout=self.first_chunk_timeout_s)
                        if not got_first
                        else it.__anext__()
                    )
                except StopAsyncIteration:
                    return
                if not chunk:
                    continue
                if not got_first:
                    got_first = True
                    self.last_ttfb_ms = round((time.perf_counter() - t0) * 1000, 1)
                yield chunk

    async def stream_pcm16(self, text: str, *, previous_text: str = "") -> AsyncIterator[bytes]:
        if not self.api_key:
            return
        spoken = normalize_for_tts(text, add_stress=True, toponyms_only=self.toponyms_only)
        if not spoken:
            return
        prev = normalize_for_tts(previous_text, add_stress=False) if previous_text else ""
        try:
            async for chunk in self._stream_model(self.model_id, spoken, prev):
                yield chunk
        except Exception:
            if self.fallback_model_id and self.fallback_model_id != self.model_id:
                async for chunk in self._stream_model(self.fallback_model_id, spoken, prev):
                    yield chunk
                return
            raise

    async def synthesize_pcm16(self, text: str, *, previous_text: str = "") -> bytes:
        buf = bytearray()
        async for chunk in self.stream_pcm16(text, previous_text=previous_text):
            buf.extend(chunk)
        return bytes(buf)

    async def precache_static_fillers(self, cache: AudioPhraseCache, dsp: BrowserOutboundDSP) -> int:
        """Pre-synthesize Marina's greeting and static 2-3s bridge fillers into RAM."""
        if not self.api_key:
            return 0
        count = 0
        greeting_pcm = await self.synthesize_pcm16(GREETING_PHRASE)
        if greeting_pcm:
            cache.put("greeting", dsp.process_utterance_flat(greeting_pcm))
            count += 1
        for group, phrases in FILLER_PHRASES.items():
            for phrase in phrases:
                pcm = await self.synthesize_pcm16(phrase)
                if pcm:
                    cache.put(f"{group}:{phrase}", dsp.process_utterance_flat(pcm))
                    count += 1
        return count
