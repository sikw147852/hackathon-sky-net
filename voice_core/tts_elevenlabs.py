"""Streaming ElevenLabs TTS client configured for Voice #6 (Jana, 16 kHz browser audio)."""
from __future__ import annotations

import asyncio
from contextlib import suppress
import hashlib
import importlib.util
import logging
from pathlib import Path
import time
from typing import Any, AsyncIterator

import httpx

from dialog.flows import FILLER_PHRASES, GREETING_PHRASE
from voice_core.audio_dsp import AudioPhraseCache, BrowserOutboundDSP
from voice_core.normalizer import normalize_for_tts

log = logging.getLogger("voice_core.tts")

VOICE6_ID = "bF7C2fCv7Zf30iT84wZ1"
MARINA_VOICE_ID = "tHvkdDYIKRZSsD8v6JWR"


def _http2_supported() -> bool:
    return importlib.util.find_spec("h2") is not None

_FILLER_TEXT_SET: frozenset[str] = frozenset(
    " ".join(phrase.split()).casefold()
    for phrases in FILLER_PHRASES.values()
    for phrase in phrases
)


def _is_filler_text(text: str) -> bool:
    norm = " ".join(str(text or "").split()).casefold()
    return bool(norm and norm in _FILLER_TEXT_SET)


def _snap_v3_stability(val: float) -> float:
    return min((0.0, 0.5, 1.0), key=lambda x: abs(x - val))


class ElevenLabsTTS:
    """Async streaming TTS client with warm TLS pool and RAM pre-cache for static bridge phrases."""

    def __init__(
        self,
        api_key: str,
        voice_id: str = MARINA_VOICE_ID,
        *,
        model_id: str = "eleven_v4_turbo",
        fallback_model_id: str = "eleven_turbo_v2_5",
        stability: float = 0.45,
        similarity_boost: float = 0.85,
        speed: float = 0.95,
        toponyms_only: bool = True,
        voice6_tuning: bool = False,
        stress_mode: str | None = None,
        pronunciation_dictionary_locators: list[dict[str, str]] | None = None,
        apply_text_normalization: str = "off",
        output_format: str = "pcm_16000",
        optimize_streaming_latency: int | None = None,
        first_chunk_timeout_s: float = 3.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.voice_id = voice_id.strip() or MARINA_VOICE_ID
        self.model_id = model_id
        self.fallback_model_id = fallback_model_id
        self.stability = stability
        self.similarity_boost = similarity_boost
        self.speed = speed
        self.toponyms_only = toponyms_only
        self.voice6_tuning = bool(voice6_tuning)
        if stress_mode is None:
            resolved_stress = "toponyms" if toponyms_only else "all"
        else:
            cand = str(stress_mode).strip().lower()
            resolved_stress = cand if cand in ("off", "toponyms", "all") else "toponyms"
        self.stress_mode = resolved_stress
        self.pronunciation_dictionary_locators = list(pronunciation_dictionary_locators or [])
        self.apply_text_normalization = apply_text_normalization
        self.output_format = output_format
        self.optimize_streaming_latency = optimize_streaming_latency
        self.first_chunk_timeout_s = first_chunk_timeout_s
        self.last_ttfb_ms: float | None = None
        self._last_non_filler_text: str = ""
        self._no_opt_latency_models: set[str] = set()
        self._no_text_norm_models: set[str] = set()
        self._no_speed_models: set[str] = set()
        self._last_activity_mono: float = 0.0
        self._keepalive_task: asyncio.Task[None] | None = None
        self._client: httpx.AsyncClient | None = None

    def resolve_previous_text(self, previous_text: str) -> str:
        """Never pass cached filler text as TTS previous_text; use Marina's last real reply instead."""
        cleaned = " ".join(str(previous_text or "").split())
        if not cleaned:
            return ""
        if _is_filler_text(cleaned):
            return self._last_non_filler_text or GREETING_PHRASE
        return cleaned

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                http2=_http2_supported(),
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=75.0),
                timeout=httpx.Timeout(connect=3.5, read=15.0, write=5.0, pool=3.5),
                headers={"xi-api-key": self.api_key, "Content-Type": "application/json"},
                trust_env=False,
            )
        return self._client

    async def warmup(self) -> None:
        if not self.api_key:
            return
        try:
            client = self._ensure_client()
            url = (
                f"https://api.elevenlabs.io/v1/voices/{self.voice_id}"
                if self.voice_id
                else "https://api.elevenlabs.io/v1/voices"
            )
            await client.get(url, timeout=3.0)
            self._last_activity_mono = time.monotonic()
        except Exception:
            pass

    def start_keepalive_loop(self, idle_interval_s: float = 60.0) -> asyncio.Task[None] | None:
        if not self.api_key:
            return None
        if self._keepalive_task is not None and not self._keepalive_task.done():
            return self._keepalive_task
        interval = max(1.0, float(idle_interval_s))
        if self._last_activity_mono <= 0.0:
            self._last_activity_mono = time.monotonic()

        async def _loop() -> None:
            try:
                while True:
                    await asyncio.sleep(interval)
                    if (time.monotonic() - self._last_activity_mono) >= interval:
                        await self.warmup()
            except asyncio.CancelledError:
                return

        self._keepalive_task = asyncio.create_task(_loop())
        return self._keepalive_task

    async def aclose(self) -> None:
        if self._keepalive_task is not None and not self._keepalive_task.done():
            self._keepalive_task.cancel()
            with suppress(BaseException):
                await self._keepalive_task
        self._keepalive_task = None
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _build_stream_url(self, model_id: str, *, include_opt_latency: bool) -> str:
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}/stream?output_format={self.output_format}"
        if (
            include_opt_latency
            and self.optimize_streaming_latency is not None
            and not model_id.startswith("eleven_v3")
            and model_id not in self._no_opt_latency_models
        ):
            url += f"&optimize_streaming_latency={int(self.optimize_streaming_latency)}"
        return url

    def _build_request_body(self, model_id: str, spoken: str, previous_text: str) -> dict[str, Any]:
        is_v3 = model_id.startswith("eleven_v3")
        voice_settings: dict[str, Any] = {
            "stability": _snap_v3_stability(self.stability) if is_v3 else self.stability,
            "similarity_boost": self.similarity_boost,
        }
        if model_id not in self._no_speed_models:
            voice_settings["speed"] = self.speed
        body: dict[str, Any] = {
            "text": spoken,
            "model_id": model_id,
            "language_code": "ru",
            "voice_settings": voice_settings,
        }
        if self.apply_text_normalization and model_id not in self._no_text_norm_models:
            body["apply_text_normalization"] = self.apply_text_normalization
        if previous_text and not is_v3:
            body["previous_text"] = previous_text
        if self.pronunciation_dictionary_locators:
            body["pronunciation_dictionary_locators"] = self.pronunciation_dictionary_locators
        return body

    async def _stream_model(self, model_id: str, spoken: str, previous_text: str) -> AsyncIterator[bytes]:
        client = self._ensure_client()
        self.last_ttfb_ms = None

        for _attempt in range(3):
            url = self._build_stream_url(model_id, include_opt_latency=True)
            body = self._build_request_body(model_id, spoken, previous_text)
            t0 = time.perf_counter()
            got_first = False
            async with client.stream("POST", url, json=body) as resp:
                if resp.status_code in (400, 422):
                    detail = (await resp.aread()).decode("utf-8", errors="ignore")
                    low = detail.lower()
                    retried = False
                    if "optimize_streaming_latency" in low and "optimize_streaming_latency=" in url:
                        self._no_opt_latency_models.add(model_id)
                        retried = True
                    if "apply_text_normalization" in low and model_id not in self._no_text_norm_models:
                        self._no_text_norm_models.add(model_id)
                        retried = True
                    if "speed" in low and model_id not in self._no_speed_models:
                        self._no_speed_models.add(model_id)
                        retried = True
                    if retried:
                        continue
                    raise RuntimeError(f"ElevenLabs HTTP {resp.status_code}: {detail[:200]}")
                if resp.status_code >= 400:
                    detail = (await resp.aread()).decode("utf-8", errors="ignore")[:200]
                    raise RuntimeError(f"ElevenLabs HTTP {resp.status_code}: {detail}")
                it = resp.aiter_bytes()
                pending = b""
                while True:
                    try:
                        chunk = await (
                            asyncio.wait_for(it.__anext__(), timeout=self.first_chunk_timeout_s)
                            if not got_first
                            else it.__anext__()
                        )
                    except StopAsyncIteration:
                        self._last_activity_mono = time.monotonic()
                        return
                    if not chunk:
                        continue
                    data = pending + chunk
                    if len(data) % 2 == 1:
                        pending = data[-1:]
                        data = data[:-1]
                    else:
                        pending = b""
                    if not data:
                        continue
                    if not got_first:
                        got_first = True
                        self.last_ttfb_ms = round((time.perf_counter() - t0) * 1000, 1)
                    self._last_activity_mono = time.monotonic()
                    yield data

    async def stream_pcm16(
        self,
        text: str,
        *,
        previous_text: str = "",
    ) -> AsyncIterator[bytes]:
        if not self.api_key:
            return
        add_stress = self.stress_mode != "off"
        toponyms_only = self.stress_mode == "toponyms"
        voice6_tuning = bool(self.voice6_tuning) and add_stress
        spoken = normalize_for_tts(
            text,
            add_stress=add_stress,
            toponyms_only=toponyms_only,
            voice6_tuning=voice6_tuning,
            tune_pauses=True,
        )
        if not spoken:
            return
        resolved_prev = self.resolve_previous_text(previous_text)
        prev = normalize_for_tts(resolved_prev, add_stress=False, tune_pauses=True) if resolved_prev else ""
        if not _is_filler_text(text):
            self._last_non_filler_text = " ".join(str(text or "").split())
        try:
            async for chunk in self._stream_model(self.model_id, spoken, prev):
                yield chunk
        except Exception:
            if self.fallback_model_id and self.fallback_model_id != self.model_id:
                async for chunk in self._stream_model(self.fallback_model_id, spoken, prev):
                    yield chunk
                return
            raise

    async def synthesize_pcm16(
        self,
        text: str,
        *,
        previous_text: str = "",
    ) -> bytes:
        buf = bytearray()
        async for chunk in self.stream_pcm16(text, previous_text=previous_text):
            buf.extend(chunk)
        return bytes(buf)

    async def precache_static_fillers(
        self,
        cache: AudioPhraseCache,
        dsp: BrowserOutboundDSP,
        *,
        max_concurrency: int = 4,
        cache_dir: Path | str | None = None,
    ) -> int:
        """Pre-synthesize Marina's greeting and static 2-3s bridge fillers into RAM (and optional disk cache)."""
        targets: list[tuple[str, str]] = [("greeting", GREETING_PHRASE)]
        for group, phrases in FILLER_PHRASES.items():
            for phrase in phrases:
                targets.append((f"{group}:{phrase}", phrase))

        missing = [(k, p) for k, p in targets if not cache.has(k)]
        if not missing:
            return 0

        disk_dir = Path(cache_dir) if cache_dir is not None else None
        if disk_dir is not None:
            disk_dir.mkdir(parents=True, exist_ok=True)

        def _disk_path(phrase: str) -> Path | None:
            if disk_dir is None:
                return None
            sig = "|".join([
                self.voice_id,
                self.model_id,
                f"{self.speed:.3f}",
                f"{self.stability:.3f}",
                f"{self.similarity_boost:.3f}",
                str(self.voice6_tuning),
                self.stress_mode,
                str(self.optimize_streaming_latency),
                phrase,
            ])
            digest = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:20]
            return disk_dir / f"{digest}.pcm"

        sem = asyncio.Semaphore(max(1, max_concurrency))

        async def _synth_one(key: str, phrase: str) -> bool:
            disk_file = _disk_path(phrase)
            if disk_file is not None and disk_file.is_file():
                flat = disk_file.read_bytes()
                if flat:
                    rms = dsp.estimate_active_rms(flat)
                    cache.put(key, flat, rms=rms)
                    return True
            if not self.api_key:
                return False
            async with sem:
                pcm = await self.synthesize_pcm16(phrase)
            if not pcm:
                return False
            flat = dsp.process_utterance_flat(pcm)
            rms = dsp.estimate_active_rms(flat)
            cache.put(key, flat, rms=rms)
            if disk_file is not None and flat:
                disk_file.write_bytes(flat)
            return True

        prev_hist = getattr(self, "_last_non_filler_text", "")
        try:
            results = await asyncio.gather(*(_synth_one(k, p) for k, p in missing), return_exceptions=True)
        finally:
            self._last_non_filler_text = prev_hist
        cached_count = 0
        for (key, _), res in zip(missing, results):
            if isinstance(res, Exception):
                log.warning("Failed to precache phrase %r: %s", key, res)
            elif res:
                cached_count += 1
        return cached_count
