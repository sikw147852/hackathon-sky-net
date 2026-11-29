"""Browser WebSocket audio session + VoiceSessionOrchestrator wiring mic/STT/TTS/fillers/dialog."""
from __future__ import annotations

import asyncio
from contextlib import suppress
import copy
import inspect
import json
import logging
from pathlib import Path
import struct
import time
from typing import Any, Callable

from fastapi import WebSocket, WebSocketDisconnect

from contracts.schemas import (
    AuditReport,
    BuildingStatus,
    ConsultState,
    DialogNode,
    DialogTurnResult,
    TicketRecord,
    WsServerEvent,
)
from dialog.engine import MarinaDialogEngine
from dialog.flows import FILLER_PHRASES, GREETING_PHRASE, missing_order_fields_ru
from voice_core.audio_dsp import AudioPhraseCache, BrowserOutboundDSP, InboundDenoiser
from voice_core.call_recorder import CallSessionRecorder, build_call_outcome
from voice_core.smart_turn import RollingPcmBuffer, SmartTurnV3Detector
from voice_core.stt_local import LocalOnnxSttEngine, LocalOnnxSttStream
from voice_core.tts_elevenlabs import ElevenLabsTTS
from voice_core.turn_bargein import BargeInController, SmartTurnDetector, compute_turn_wait_s

log = logging.getLogger("voice_core.ws")


def _engine_supports_pre_extracted(engine: Any) -> bool:
    proc = getattr(engine, "process_turn", None)
    if proc is None:
        return False
    try:
        params = inspect.signature(proc).parameters
    except (TypeError, ValueError):
        return False
    return "pre_extracted" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def _engine_supports_start_channel(engine: Any) -> bool:
    start_fn = getattr(engine, "start_session", None)
    if start_fn is None:
        return False
    try:
        params = inspect.signature(start_fn).parameters
    except (TypeError, ValueError):
        return False
    return "channel" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def _engine_supports_snapshot(engine: Any) -> bool:
    return callable(getattr(engine, "snapshot_session", None)) and callable(
        getattr(engine, "restore_session", None)
    )


def _build_speculative_extract_coro(engine: Any, session_id: str, text: str) -> Any:
    """Build a pure, zero-mutation coroutine calling engine.extractor on a deep copy of session state."""
    get_ctx = getattr(engine, "get_context", None)
    ctx = get_ctx(session_id) if callable(get_ctx) else None
    if ctx is None or getattr(ctx, "awaiting_resume_confirmation", False):
        return None
    extractor = getattr(engine, "extractor", None)
    if not callable(extractor):
        return None
    state_obj = getattr(ctx, "state", None)
    if state_obj is None:
        return None
    state_copy = state_obj.model_copy(deep=True) if hasattr(state_obj, "model_copy") else copy.deepcopy(state_obj)
    recent = list(ctx.recent_turns_for_llm()) if hasattr(ctx, "recent_turns_for_llm") else []

    try:
        params = inspect.signature(extractor).parameters
        accepts_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        params = {}
        accepts_kw = False

    kwargs: dict[str, Any] = {}
    if ("catalog_context" in params or accepts_kw) and hasattr(engine, "_build_extractor_catalog_context"):
        kwargs["catalog_context"] = engine._build_extractor_catalog_context(state_copy)
    if ("last_assistant_reply" in params or accepts_kw) and hasattr(ctx, "last_completed_assistant_text"):
        kwargs["last_assistant_reply"] = ctx.last_completed_assistant_text()
    if ("avoid_opener" in params or accepts_kw) and hasattr(ctx, "last_assistant_opener"):
        kwargs["avoid_opener"] = ctx.last_assistant_opener()
    if "missing_order_fields" in params or accepts_kw:
        kwargs["missing_order_fields"] = missing_order_fields_ru(state_copy)

    async def _run() -> Any:
        res = extractor(text, state_copy, recent, **kwargs)
        if inspect.isawaitable(res):
            return await res
        return res

    return _run()


class BrowserAudioSession:
    """Manages bidirectional 16 kHz PCM16 streaming & soft barge-in over a single FastAPI WebSocket."""

    def __init__(
        self,
        session_id: str,
        websocket: WebSocket,
        *,
        sample_rate: int = 16000,
        pace_outbound: bool = True,
        frame_interval_s: float = 0.020,
        burst_frames: int = 8,
        on_frame_sent: Callable[[bytes], None] | None = None,
        on_speaking_change: Callable[[bool], None] | None = None,
        on_utterance_complete: Callable[[float], None] | None = None,
    ) -> None:
        self.session_id = session_id
        self.websocket = websocket
        self.sample_rate = sample_rate
        self.pace_outbound = pace_outbound
        self.frame_interval_s = frame_interval_s
        self.burst_frames = max(0, burst_frames)
        self.on_frame_sent = on_frame_sent
        self.on_speaking_change = on_speaking_change
        self.on_utterance_complete = on_utterance_complete
        self._out_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=1500)
        self._pcm_buf = bytearray()
        self._ws_send_lock = asyncio.Lock()
        self.utterance_enqueued_frames = 0
        self.utterance_sent_frames = 0
        self.utterance_streaming_done = True
        self._barge_in_flushed = False
        self.speaking_is_filler = False
        self._notified_speaking = False
        self._completion_fired = False
        self._closed = False

    def _notify_speaking(self, speaking: bool) -> None:
        if speaking != self._notified_speaking:
            self._notified_speaking = speaking
            if self.on_speaking_change is not None:
                with suppress(Exception):
                    self.on_speaking_change(speaking)

    def _maybe_complete_utterance(self) -> None:
        if self.utterance_streaming_done and self._out_queue.empty() and not self._completion_fired:
            self._completion_fired = True
            self._notify_speaking(False)
            if not self._barge_in_flushed and self.on_utterance_complete is not None:
                ratio = self.current_heard_ratio() if self.utterance_enqueued_frames else 1.0
                with suppress(Exception):
                    self.on_utterance_complete(ratio)

    @property
    def is_speaking(self) -> bool:
        return (
            not self._closed
            and not self._barge_in_flushed
            and (not self.utterance_streaming_done or not self._out_queue.empty())
        )

    def current_heard_ratio(self) -> float:
        total = max(1, self.utterance_enqueued_frames)
        ratio = self.utterance_sent_frames / float(total)
        if not self.utterance_streaming_done:
            return round(min(0.75, ratio), 3)
        return round(min(1.0, ratio), 3)

    def begin_utterance(self, *, is_filler: bool = False) -> None:
        self._pcm_buf.clear()
        self.utterance_enqueued_frames = 0
        self.utterance_sent_frames = 0
        self.utterance_streaming_done = False
        self._barge_in_flushed = False
        self._completion_fired = False
        self.speaking_is_filler = is_filler
        self._notify_speaking(True)

    def mark_utterance_enqueued_complete(self) -> None:
        self.utterance_streaming_done = True
        self._maybe_complete_utterance()

    async def enqueue_pcm16(self, pcm_bytes: bytes) -> None:
        if self._closed or not pcm_bytes:
            return
        frame_bytes = int(self.sample_rate * 2 * 0.020)  # 640B at 16 kHz
        self._pcm_buf.extend(pcm_bytes)
        while len(self._pcm_buf) >= frame_bytes:
            frame = bytes(self._pcm_buf[:frame_bytes])
            del self._pcm_buf[:frame_bytes]
            await self._out_queue.put(frame)
            self.utterance_enqueued_frames += 1

    async def flush_phrase_tail(self) -> None:
        if self._closed or not self._pcm_buf:
            return
        frame_bytes = int(self.sample_rate * 2 * 0.020)
        tail = bytes(self._pcm_buf).ljust(frame_bytes, b"\x00")
        self._pcm_buf.clear()
        await self._out_queue.put(tail)
        self.utterance_enqueued_frames += 1

    def soft_flush_outbound(self, *, keep_frames: int = 12, fade_frames: int = 4) -> tuple[int, float]:
        """Graceful barge-in: finish ~240ms with fade-out, drop rest, return (dropped_frames, heard_ratio)."""
        self._pcm_buf.clear()
        self.utterance_streaming_done = True
        self._barge_in_flushed = True
        self._completion_fired = True
        self.speaking_is_filler = False
        self._notify_speaking(False)
        frames: list[bytes] = []
        while not self._out_queue.empty():
            try:
                item = self._out_queue.get_nowait()
                if item:
                    frames.append(item)
            except asyncio.QueueEmpty:
                break
        total = max(1, self.utterance_enqueued_frames)
        heard_ratio = min(1.0, (self.utterance_sent_frames + min(keep_frames, len(frames))) / float(total))
        if len(frames) <= keep_frames:
            for f in frames:
                self._out_queue.put_nowait(f)
            return 0, round(heard_ratio, 3)

        kept = list(frames[:keep_frames])
        dropped = len(frames) - keep_frames
        nf = min(fade_frames, len(kept))
        for i in range(nf):
            idx = len(kept) - nf + i
            raw = kept[idx]
            cnt = len(raw) // 2
            if cnt:
                samples = struct.unpack(f"<{cnt}h", raw[: cnt * 2])
                scaled = [
                    int(round(s * max(0.0, 1.0 - (i * cnt + j) / max(1, nf * cnt))))
                    for j, s in enumerate(samples)
                ]
                kept[idx] = struct.pack(f"<{cnt}h", *scaled)
        for f in kept:
            self._out_queue.put_nowait(f)
        return dropped, round(heard_ratio, 3)

    async def send_event(self, event: WsServerEvent) -> None:
        if not self._closed:
            payload = event.model_dump_json()
            async with self._ws_send_lock:
                if not self._closed:
                    await self.websocket.send_text(payload)

    async def drain_outbound_once(self) -> None:
        while not self._out_queue.empty() and not self._closed:
            frame = self._out_queue.get_nowait()
            if not frame:
                continue
            async with self._ws_send_lock:
                if not self._closed:
                    await self.websocket.send_bytes(frame)
                    self.utterance_sent_frames += 1
                    if self.on_frame_sent is not None:
                        self.on_frame_sent(frame)
        if self._out_queue.empty():
            self._maybe_complete_utterance()

    async def run_outbound_loop(self) -> None:
        burst_count = 0
        next_deadline = time.monotonic()
        try:
            while not self._closed:
                frame = await self._out_queue.get()
                if not frame or self._closed:
                    break
                async with self._ws_send_lock:
                    if self._closed:
                        break
                    await self.websocket.send_bytes(frame)
                    self.utterance_sent_frames += 1
                    if self.on_frame_sent is not None:
                        self.on_frame_sent(frame)
                burst_count += 1
                if self._out_queue.empty():
                    burst_count = 0
                    next_deadline = time.monotonic()
                    self._maybe_complete_utterance()
                elif self.pace_outbound and burst_count >= self.burst_frames:
                    if burst_count == self.burst_frames:
                        next_deadline = time.monotonic() + self.frame_interval_s
                    else:
                        next_deadline += self.frame_interval_s
                    delay = next_deadline - time.monotonic()
                    if delay > 0.001:
                        await asyncio.sleep(delay)
                    elif delay < -0.10:
                        next_deadline = time.monotonic()
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            pass

    def close(self) -> None:
        self._closed = True
        self._notify_speaking(False)
        self._pcm_buf.clear()
        with suppress(asyncio.QueueFull):
            self._out_queue.put_nowait(b"")


class VoiceSessionOrchestrator:
    """Coordinates WebSocket turn lifecycle, >250ms RAM fillers, streaming STT, barge-in, and live UI."""

    def __init__(
        self,
        engine: MarinaDialogEngine,
        *,
        tts: ElevenLabsTTS | None = None,
        phrase_cache: AudioPhraseCache | None = None,
        dsp: BrowserOutboundDSP | None = None,
        stt_engine: LocalOnnxSttEngine | None = None,
        smart_turn: SmartTurnV3Detector | SmartTurnDetector | None = None,
        barge_in: BargeInController | None = None,
        denoiser: InboundDenoiser | None = None,
        filler_delay_s: float = 1.35,
        pace_outbound: bool = True,
        tts_cache_dir: Path | str | None = None,
        call_logs_dir: Path | str | None = None,
    ) -> None:
        self.engine = engine
        self.tts = tts
        self.phrase_cache = phrase_cache or AudioPhraseCache()
        self.dsp = dsp or BrowserOutboundDSP(sample_rate=16000)
        self.stt_engine = stt_engine or LocalOnnxSttEngine()
        self.smart_turn = smart_turn or SmartTurnDetector()
        self.barge_in = barge_in or BargeInController()
        self.denoiser = denoiser or InboundDenoiser(enabled=True)
        self.filler_delay_s = max(0.05, float(filler_delay_s))
        self.pace_outbound = pace_outbound
        self.tts_cache_dir = Path(tts_cache_dir) if tts_cache_dir is not None else None
        self.call_logs_dir = Path(call_logs_dir) if call_logs_dir is not None else None
        self._stt_warmup_task: asyncio.Task[bool] | None = None

    async def startup(self, *, warmup_stt: bool = True, precache_timeout_s: float = 20.0) -> dict[str, Any]:
        """Warm TTS TLS pool, pre-cache static 2-3s fillers in RAM, and launch non-blocking STT warmup."""
        if self.tts and (self.tts.api_key or self.tts_cache_dir is not None):
            if self.tts.api_key:
                try:
                    await self.tts.warmup()
                except Exception as exc:
                    log.warning("TTS warmup skipped: %s", exc)
            try:
                await asyncio.wait_for(
                    self.tts.precache_static_fillers(
                        self.phrase_cache,
                        self.dsp,
                        cache_dir=self.tts_cache_dir,
                    ),
                    timeout=precache_timeout_s,
                )
            except Exception as exc:
                log.warning("Static filler pre-caching incomplete: %s", exc)

        stt_started = False
        if warmup_stt and not self.stt_engine.available:
            if self._stt_warmup_task is None or self._stt_warmup_task.done():
                self._stt_warmup_task = asyncio.create_task(asyncio.to_thread(self.stt_engine.warmup))
                stt_started = True

        if getattr(self.smart_turn, "available", False) and hasattr(self.smart_turn, "warmup"):
            try:
                await asyncio.to_thread(self.smart_turn.warmup)
            except Exception as exc:
                log.warning("Smart Turn warmup skipped: %s", exc)

        return {
            "cached_phrases": len(self.phrase_cache),
            "stt_warmup_started": stt_started,
        }

    async def shutdown(self) -> None:
        if self._stt_warmup_task is not None and not self._stt_warmup_task.done():
            self._stt_warmup_task.cancel()
            with suppress(BaseException):
                await self._stt_warmup_task
        if self.tts is not None:
            await self.tts.aclose()

    def _predict_filler_category(self, session_id: str) -> str:
        ctx = self.engine.get_context(session_id)
        if ctx is None:
            return ""
        st = ctx.state
        if not st.address.street or not st.address.house or st.coverage is None:
            return "check_address"
        if st.coverage.status != BuildingStatus.READY:
            return ""
        if st.recommendations is None:
            return "recommend_tariffs"
        if st.conditions_confirmed or st.node == DialogNode.CONFIRM_AND_SLOT:
            return "create_ticket"
        return "recalc_post_promo"

    async def _play_cached_pcm(
        self,
        session: BrowserAudioSession,
        pcm: bytes,
        *,
        rms: float | None = None,
        begin: bool = True,
        is_filler: bool = False,
        dsp: BrowserOutboundDSP | None = None,
    ) -> None:
        if not pcm:
            return
        active_dsp = dsp or self.dsp
        if rms:
            active_dsp.seed_rms_env(rms)
        if begin:
            session.begin_utterance(is_filler=is_filler)
        else:
            session._barge_in_flushed = False
            session._completion_fired = False
            session.speaking_is_filler = is_filler
            session._notify_speaking(True)
        await session.enqueue_pcm16(pcm)
        await session.flush_phrase_tail()
        session.mark_utterance_enqueued_complete()

    async def _speak_text(
        self,
        session: BrowserAudioSession,
        text: str,
        *,
        previous_text: str = "",
        begin: bool = True,
        fade_filler: bool = False,
        on_first_audio: Callable[[float | None, bool], None] | None = None,
        dsp: BrowserOutboundDSP | None = None,
    ) -> None:
        if not self.tts or not self.tts.api_key:
            if fade_filler and session.speaking_is_filler:
                session.soft_flush_outbound(keep_frames=4, fade_frames=4)
            if on_first_audio is not None:
                with suppress(Exception):
                    on_first_audio(None, False)
            return
        active_dsp = dsp or self.dsp
        waiting_filler_fade = bool(fade_filler and session.speaking_is_filler)
        if waiting_filler_fade:
            session.utterance_streaming_done = False
            session._barge_in_flushed = False
        elif begin:
            session.begin_utterance(is_filler=False)
        else:
            session._barge_in_flushed = False
            session._completion_fired = False
            session.speaking_is_filler = False
            session._notify_speaking(True)

        got_first = False
        notified = False
        cancelled = False
        try:
            async for chunk in self.tts.stream_pcm16(text, previous_text=previous_text):
                if not chunk:
                    continue
                if not got_first:
                    got_first = True
                    if waiting_filler_fade and session.speaking_is_filler:
                        session.soft_flush_outbound(keep_frames=4, fade_frames=4)
                        session.begin_utterance(is_filler=False)
                    if not notified:
                        notified = True
                        if on_first_audio is not None:
                            with suppress(Exception):
                                on_first_audio(self.tts.last_ttfb_ms, True)
                processed = active_dsp.process_pcm16(chunk)
                await session.enqueue_pcm16(processed)
            await session.flush_phrase_tail()
            session.mark_utterance_enqueued_complete()
        except asyncio.CancelledError:
            cancelled = True
            session.mark_utterance_enqueued_complete()
            raise
        except Exception as exc:
            log.warning("TTS stream error on session %s: %s", session.session_id, exc)
            session.mark_utterance_enqueued_complete()
        finally:
            if not got_first:
                if waiting_filler_fade and session.speaking_is_filler:
                    session.soft_flush_outbound(keep_frames=4, fade_frames=4)
                session.speaking_is_filler = False
                session.mark_utterance_enqueued_complete()
                if not cancelled and not notified and on_first_audio is not None:
                    with suppress(Exception):
                        on_first_audio(None, False)

    async def handle_websocket(self, session_id: str, websocket: WebSocket, *, caller_id: str = "") -> None:
        await websocket.accept()
        recorder = (
            CallSessionRecorder(
                session_id=session_id,
                caller_id=caller_id,
                base_dir=self.call_logs_dir,
                metadata={
                    "stt_model": self.stt_engine.model_name,
                    "tts_model": self.tts.model_id if self.tts else "",
                    "voice_id": self.tts.voice_id if self.tts else "",
                    "llm_configured": bool(getattr(getattr(self.engine, "extractor", None), "is_configured", False)),
                },
            )
            if self.call_logs_dir is not None
            else None
        )
        stt_stream: Any = None
        speak_task: asyncio.Task[None] | None = None
        last_agent_reply = ""
        active_reply_for_delivery = ""
        last_ticket: TicketRecord | None = None
        last_audit: AuditReport | None = None
        last_state: ConsultState | None = None
        explicit_end_call = False
        had_user_turn = False
        user_activity_seq = 0
        last_user_activity_mono = 0.0
        inbound_ring = RollingPcmBuffer(max_seconds=8.0, sample_rate=16000)
        pending_utterance_parts: list[str] = []
        commit_timer: asyncio.Task[None] | None = None
        activity_guard_task: asyncio.Task[None] | None = None
        spec_task: asyncio.Task[Any] | None = None
        spec_text = ""
        smart_turn_extensions = 0
        last_smart_turn_prob: float | None = None
        saw_held_partial = False
        endpoint_ms = 460 if getattr(self.smart_turn, "available", False) else 520

        def _set_agent_speaking(speaking: bool) -> None:
            if stt_stream is not None and hasattr(stt_stream, "set_agent_speaking"):
                with suppress(Exception):
                    stt_stream.set_agent_speaking(bool(speaking))

        def _consume_delivered_reply(heard_ratio: float) -> None:
            nonlocal active_reply_for_delivery
            pending_text = active_reply_for_delivery
            if not pending_text:
                return
            active_reply_for_delivery = ""
            if hasattr(self.engine, "mark_reply_delivered"):
                with suppress(Exception):
                    self.engine.mark_reply_delivered(session_id, pending_text, heard_ratio)

        def _on_utterance_complete(heard_ratio: float) -> None:
            if session.speaking_is_filler:
                return
            _consume_delivered_reply(heard_ratio)

        session = BrowserAudioSession(
            session_id,
            websocket,
            pace_outbound=self.pace_outbound,
            on_frame_sent=recorder.record_outbound if recorder else None,
            on_speaking_change=_set_agent_speaking,
            on_utterance_complete=_on_utterance_complete,
        )
        session_dsp = BrowserOutboundDSP(sample_rate=self.dsp.sample_rate, enabled=self.dsp.enabled)
        outbound_task = asyncio.create_task(session.run_outbound_loop())
        turn_lock = asyncio.Lock()
        turn_queue: asyncio.Queue[tuple[str, str, int, asyncio.Task[Any] | None, str]] = asyncio.Queue()

        def _log_rec(kind: str, payload: dict[str, Any]) -> None:
            if recorder is not None:
                recorder.log_event(kind, payload)

        def _cancel_speaking_task() -> None:
            nonlocal speak_task
            if speak_task is not None and not speak_task.done():
                speak_task.cancel()

        async def _stop_speaking_for_barge_in(*, mark_interrupted: bool = True, reason: str = "voice") -> None:
            nonlocal active_reply_for_delivery
            if not session.is_speaking:
                return
            was_filler = session.speaking_is_filler
            had_pending_reply = bool(active_reply_for_delivery)
            if not was_filler or had_pending_reply:
                active_reply_for_delivery = ""
            _cancel_speaking_task()
            dropped, heard_ratio = session.soft_flush_outbound()
            _log_rec("barge_in", {
                "reason": reason,
                "dropped_frames": dropped,
                "heard_ratio": heard_ratio,
                "was_filler": was_filler,
            })
            with suppress(Exception):
                await session.send_event(WsServerEvent(type="ready", payload={"barge_in_flush": True}))
            if mark_interrupted and (not was_filler or had_pending_reply):
                self.engine.mark_interrupted(session_id, 0.0 if was_filler else heard_ratio)

        async def _start_speaking(
            text: str,
            *,
            cached_key: str | None = None,
            previous_text: str = "",
            append_after_filler: bool = False,
            on_first_audio: Callable[[float | None, bool], None] | None = None,
        ) -> bool:
            nonlocal speak_task
            should_fade_filler = bool(append_after_filler or session.speaking_is_filler)
            if cached_key and self.phrase_cache.has(cached_key):
                _cancel_speaking_task()
                cached_pcm = self.phrase_cache.get(cached_key)
                if cached_pcm:
                    if should_fade_filler and session.speaking_is_filler:
                        session.soft_flush_outbound(keep_frames=4, fade_frames=4)
                    await self._play_cached_pcm(
                        session,
                        cached_pcm,
                        rms=self.phrase_cache.get_rms(cached_key),
                        begin=True,
                        is_filler=False,
                        dsp=session_dsp,
                    )
                    if on_first_audio is not None:
                        with suppress(Exception):
                            on_first_audio(None, True)
                    return True

            if not self.tts or not self.tts.api_key:
                if should_fade_filler and session.speaking_is_filler:
                    session.soft_flush_outbound(keep_frames=4, fade_frames=4)
                if on_first_audio is not None:
                    with suppress(Exception):
                        on_first_audio(None, False)
                return False
            _cancel_speaking_task()
            speak_task = asyncio.create_task(
                self._speak_text(
                    session,
                    text,
                    previous_text=previous_text,
                    begin=True,
                    fade_filler=should_fade_filler,
                    on_first_audio=on_first_audio,
                    dsp=session_dsp,
                )
            )
            return False

        async def _emit_result(
            result: DialogTurnResult,
            *,
            cached_key: str | None = None,
            previous_text: str = "",
            append_after_filler: bool = False,
            turn_latency_ms: float | None = None,
        ) -> None:
            nonlocal last_agent_reply, active_reply_for_delivery, last_ticket, last_audit, last_state
            last_state = result.state
            ctx = self.engine.get_context(session_id)
            extractor = getattr(self.engine, "extractor", None)
            prev_ext_seq = getattr(session, "_last_extract_seq", 0)
            prev_rep_seq = getattr(session, "_last_reply_seq", 0)
            cur_ext_seq = getattr(extractor, "extract_call_seq", 0) if extractor is not None else 0
            cur_rep_seq = getattr(extractor, "reply_call_seq", 0) if extractor is not None else 0
            extract_ms = getattr(extractor, "last_extract_ms", None) if cur_ext_seq > prev_ext_seq else None
            reply_ms = getattr(extractor, "last_reply_ms", None) if cur_rep_seq > prev_rep_seq else None
            if cur_rep_seq > prev_rep_seq:
                llm_ttft_ms = getattr(extractor, "last_reply_ttft_ms", None)
            elif cur_ext_seq > prev_ext_seq:
                llm_ttft_ms = getattr(extractor, "last_extract_ttft_ms", None)
            else:
                llm_ttft_ms = None
            setattr(session, "_last_extract_seq", cur_ext_seq)
            setattr(session, "_last_reply_seq", cur_rep_seq)

            timing_logged = False
            speech_end_ts: float | None = None
            commit_ts: int | None = None
            if recorder is not None and turn_latency_ms is not None:
                speech_end_ts, commit_ts = recorder.current_turn_timing_base()

            def _record_turn_timing(tts_ttfb_ms: float | None, got_audio: bool) -> None:
                nonlocal timing_logged
                if timing_logged or recorder is None or turn_latency_ms is None:
                    return
                timing_logged = True
                first_audio_ts = recorder.elapsed_ms() if got_audio else None
                e2e_ms = (
                    max(0.0, round(first_audio_ts - speech_end_ts, 1))
                    if first_audio_ts is not None and speech_end_ts is not None
                    else None
                )
                recorder.log_event(
                    "turn_timing",
                    {
                        "speech_end_ts": speech_end_ts,
                        "commit_ts": commit_ts,
                        "extract_ms": extract_ms,
                        "reply_ms": reply_ms,
                        "llm_ttft_ms": llm_ttft_ms,
                        "tts_ttfb_ms": tts_ttfb_ms,
                        "first_audio_ts": first_audio_ts,
                        "e2e_from_speech_end_ms": e2e_ms,
                    },
                )

            await session.send_event(WsServerEvent(type="agent_reply", payload={"text": result.reply_text}))
            await session.send_event(WsServerEvent(type="state_update", payload=result.state.model_dump()))
            if result.ticket is not None:
                last_ticket = result.ticket
                _log_rec("ticket_created", {
                    "ticket_id": result.ticket.ticket_id,
                    "ticket_type": result.ticket.ticket_type.value,
                })
                await session.send_event(WsServerEvent(type="ticket_created", payload=result.ticket.model_dump()))
            if result.audit is not None:
                last_audit = result.audit
                _log_rec("audit_report", {"score": result.audit.score, "passed": result.audit.passed_all_critical})
                await session.send_event(WsServerEvent(type="audit_report", payload=result.audit.model_dump()))
            await session.send_event(
                WsServerEvent(
                    type="call_outcome",
                    payload=build_call_outcome(
                        result.state,
                        result.ticket or last_ticket,
                        call_ended=bool(result.should_end_call),
                        had_turns=had_user_turn or bool(result.reply_text),
                    ),
                )
            )
            def _on_speaking_first_audio(tts_ttfb_ms: float | None, got_audio: bool) -> None:
                if turn_latency_ms is not None:
                    _record_turn_timing(tts_ttfb_ms, got_audio)
                if not got_audio:
                    _consume_delivered_reply(1.0)

            active_reply_for_delivery = result.reply_text
            from_cache = await _start_speaking(
                result.reply_text,
                cached_key=cached_key,
                previous_text=previous_text or last_agent_reply,
                append_after_filler=append_after_filler,
                on_first_audio=_on_speaking_first_audio,
            )
            _log_rec("agent_reply", {
                "text": result.reply_text,
                "node": result.state.node.value,
                "from_cache": from_cache,
                "reply_source": ctx.last_reply_source if ctx else "unknown",
                "fallback_reason": (ctx.last_reply_fallback_reason or None) if ctx else None,
                "latency_ms": turn_latency_ms,
                "tts_ttfb_ms": None if from_cache or not self.tts else self.tts.last_ttfb_ms,
            })
            last_agent_reply = result.reply_text

        async def _handle_user_turn(
            user_text: str,
            *,
            source: str = "stt",
            batch_seq: int = 0,
            pre_extract_task: asyncio.Task[Any] | None = None,
            pre_extract_text: str = "",
        ) -> bool:
            nonlocal had_user_turn
            async with turn_lock:
                had_user_turn = True
                _log_rec("user_turn", {"text": user_text, "source": source})
                loop = asyncio.get_running_loop()
                t_start = loop.time()
                confirmed_filler_cat = ""
                filler_played = False
                done_processing = False
                played_filler_text = ""
                filler_lock = asyncio.Lock()

                async def _trigger_filler(cat: str) -> None:
                    nonlocal filler_played, played_filler_text
                    async with filler_lock:
                        fillers_played_total = getattr(session, "_fillers_played_count", 0)
                        if (
                            filler_played
                            or done_processing
                            or not cat
                            or fillers_played_total >= 2
                            or (loop.time() - t_start) < max(0.0, self.filler_delay_s - 0.005)
                        ):
                            return
                        phrases = FILLER_PHRASES.get(cat, ())
                        if not phrases:
                            return
                        phrase, cached_pcm = self.phrase_cache.next_in_group(cat, phrases)
                        filler_played = True
                        played_filler_text = phrase
                        setattr(session, "_fillers_played_count", fillers_played_total + 1)
                        _log_rec("filler_start", {"category": cat, "text": phrase, "from_cache": bool(cached_pcm)})
                        await session.send_event(
                            WsServerEvent(type="filler_start", payload={"category": cat, "text": phrase})
                        )
                        if cached_pcm:
                            _cancel_speaking_task()
                            await self._play_cached_pcm(
                                session,
                                cached_pcm,
                                rms=self.phrase_cache.get_rms(f"{cat}:{phrase}"),
                                begin=True,
                                is_filler=True,
                                dsp=session_dsp,
                            )

                async def _watchdog() -> None:
                    await asyncio.sleep(self.filler_delay_s)
                    if confirmed_filler_cat and getattr(session, "_fillers_played_count", 0) < 2:
                        await _trigger_filler(confirmed_filler_cat)

                watchdog_task = asyncio.create_task(_watchdog())

                async def _on_filler(cat: str) -> None:
                    nonlocal confirmed_filler_cat
                    confirmed_filler_cat = cat
                    if loop.time() - t_start >= self.filler_delay_s:
                        await _trigger_filler(cat)

                supports_pre_extracted = _engine_supports_pre_extracted(self.engine)
                has_tx = _engine_supports_snapshot(self.engine)
                snap = self.engine.snapshot_session(session_id) if (source == "stt" and has_tx) else None

                if (
                    active_reply_for_delivery
                    and not session.speaking_is_filler
                    and not session._barge_in_flushed
                    and (source == "text" or not session.is_speaking or session.current_heard_ratio() >= 0.80)
                ):
                    ratio = 1.0 if (source == "text" or not session.is_speaking) else session.current_heard_ratio()
                    _consume_delivered_reply(ratio)

                try:
                    pre_extracted: Any = None
                    if pre_extract_task is not None:
                        if supports_pre_extracted and pre_extract_text == user_text:
                            try:
                                pre_extracted = await pre_extract_task
                            except (asyncio.CancelledError, Exception):
                                pre_extracted = None
                        elif not pre_extract_task.done():
                            pre_extract_task.cancel()
                            with suppress(asyncio.CancelledError, Exception):
                                await pre_extract_task

                    if pre_extracted is not None and supports_pre_extracted:
                        res = await self.engine.process_turn(
                            session_id,
                            user_text,
                            on_filler=_on_filler,
                            pre_extracted=pre_extracted,
                        )
                    else:
                        res = await self.engine.process_turn(session_id, user_text, on_filler=_on_filler)
                finally:
                    done_processing = True
                    watchdog_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await watchdog_task
                    # Wait for any in-flight filler event emission before sending agent_reply
                    async with filler_lock:
                        pass

                # Overlap resolution & transactional rollback for voice STT turns
                if source == "stt" and not res.should_end_call:
                    superseded_reason = ""
                    if not turn_queue.empty() or pending_utterance_parts:
                        superseded_reason = "queued_followup"
                    elif user_activity_seq > batch_seq:
                        deadline = time.monotonic() + 1.5
                        while time.monotonic() < deadline and not session._closed:
                            if not turn_queue.empty() or pending_utterance_parts:
                                superseded_reason = "continued_speech"
                                break
                            if time.monotonic() - last_user_activity_mono >= 0.50:
                                break
                            await asyncio.sleep(0.04)
                        if not superseded_reason and (not turn_queue.empty() or pending_utterance_parts):
                            superseded_reason = "continued_speech"

                    if superseded_reason:
                        if has_tx:
                            self.engine.restore_session(session_id, snap)
                        elif hasattr(self.engine, "rollback_unspoken_reply"):
                            self.engine.rollback_unspoken_reply(session_id, res.reply_text)
                        _log_rec("turn_superseded", {
                            "text": user_text,
                            "suppressed_reply": res.reply_text,
                            "reason": superseded_reason,
                            "restored_snapshot": bool(has_tx),
                        })
                        return bool(has_tx)

                turn_ms = round((loop.time() - t_start) * 1000, 1)
                await _emit_result(
                    res,
                    previous_text=last_agent_reply,
                    append_after_filler=bool(filler_played and played_filler_text and session.speaking_is_filler),
                    turn_latency_ms=turn_ms,
                )
                return False

        def _cancel_commit_timer() -> None:
            nonlocal commit_timer
            cur = asyncio.current_task()
            if commit_timer is not None and not commit_timer.done() and commit_timer is not cur:
                commit_timer.cancel()
            commit_timer = None

        def _cancel_activity_guard() -> None:
            nonlocal activity_guard_task
            cur = asyncio.current_task()
            if activity_guard_task is not None and not activity_guard_task.done() and activity_guard_task is not cur:
                activity_guard_task.cancel()
            activity_guard_task = None

        def _cancel_speculative_extract() -> None:
            nonlocal spec_task, spec_text
            if spec_task is not None and not spec_task.done():
                spec_task.cancel()
            spec_task = None
            spec_text = ""

        def _start_speculative_extract(text: str) -> None:
            nonlocal spec_task, spec_text
            if spec_task is not None or turn_lock.locked():
                return
            if not _engine_supports_pre_extracted(self.engine):
                return
            coro = _build_speculative_extract_coro(self.engine, session_id, text)
            if coro is None:
                return

            async def _guarded_extract() -> Any:
                try:
                    return await coro
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.debug("Speculative extract failed on %s: %s", session_id, exc)
                    return None

            spec_text = text
            spec_task = asyncio.create_task(_guarded_extract())

        def _commit_pending_turn(wait_s: float) -> None:
            nonlocal spec_task, spec_text, smart_turn_extensions, last_smart_turn_prob, saw_held_partial
            _cancel_commit_timer()
            _cancel_activity_guard()
            if not pending_utterance_parts:
                inbound_ring.clear()
                return
            merged_parts = len(pending_utterance_parts)
            committed_text = " ".join(pending_utterance_parts).strip()
            pending_utterance_parts.clear()
            inbound_ring.clear()
            prob = last_smart_turn_prob
            smart_turn_extensions = 0
            last_smart_turn_prob = None
            saw_held_partial = False

            taken_task: asyncio.Task[Any] | None = None
            taken_text = ""
            if spec_task is not None:
                if spec_text == committed_text:
                    taken_task = spec_task
                    taken_text = spec_text
                    spec_task = None
                    spec_text = ""
                else:
                    _cancel_speculative_extract()

            if not committed_text:
                if taken_task is not None and not taken_task.done():
                    taken_task.cancel()
                return

            _log_rec("turn_commit", {
                "text": committed_text,
                "wait_s": round(wait_s, 3),
                "smart_turn_prob": prob,
                "merged_parts": merged_parts,
            })
            turn_queue.put_nowait((committed_text, "stt", user_activity_seq, taken_task, taken_text))

        def _arm_commit_timer(wait_s: float) -> None:
            nonlocal commit_timer
            _cancel_commit_timer()
            if wait_s <= 0.0:
                _commit_pending_turn(0.0)
                return

            async def _wait_and_commit() -> None:
                try:
                    await asyncio.sleep(wait_s)
                    if not session._closed and pending_utterance_parts:
                        _commit_pending_turn(wait_s)
                except asyncio.CancelledError:
                    pass

            commit_timer = asyncio.create_task(_wait_and_commit())

        def _pause_commit_for_active_speech() -> None:
            nonlocal activity_guard_task
            _cancel_commit_timer()
            if not pending_utterance_parts or session._closed:
                return
            if activity_guard_task is not None and not activity_guard_task.done():
                return
            guard_s = max(1.15, endpoint_ms / 1000.0 + 0.65)

            async def _wait_quiet_and_commit() -> None:
                nonlocal activity_guard_task
                try:
                    while not session._closed and pending_utterance_parts:
                        quiet_for = time.monotonic() - last_user_activity_mono
                        if quiet_for >= guard_s:
                            _commit_pending_turn(quiet_for)
                            return
                        await asyncio.sleep(min(0.10, max(0.02, guard_s - quiet_for)))
                except asyncio.CancelledError:
                    pass
                finally:
                    if activity_guard_task is asyncio.current_task():
                        activity_guard_task = None

            activity_guard_task = asyncio.create_task(_wait_quiet_and_commit())

        async def _resolve_turn_wait_s(joined: str) -> float:
            nonlocal smart_turn_extensions, last_smart_turn_prob
            base_wait_s = compute_turn_wait_s(joined, speech_final=True)
            if saw_held_partial and base_wait_s >= 1.25:
                base_wait_s = 0.35

            if getattr(self.smart_turn, "available", False) and hasattr(self.smart_turn, "predict_pcm16"):
                seq_before = user_activity_seq
                st_res = await asyncio.to_thread(
                    self.smart_turn.predict_pcm16,
                    inbound_ring.read_bytes(),
                    sample_rate=16000,
                )
                if session._closed or user_activity_seq != seq_before:
                    return -1.0
                if getattr(st_res, "used_model", False):
                    prob_val = round(float(st_res.probability), 3)
                    last_smart_turn_prob = prob_val
                    extended = False
                    if st_res.complete:
                        resolved = (0.25 if base_wait_s <= 0.50 else 0.35) if base_wait_s < 1.30 else base_wait_s
                    else:
                        if smart_turn_extensions < 1:
                            smart_turn_extensions += 1
                            extended = True
                            resolved = round(min(2.2, base_wait_s + 0.65), 3)
                        else:
                            resolved = base_wait_s
                    _log_rec("smart_turn", {
                        "prob": prob_val,
                        "complete": bool(st_res.complete),
                        "ms": round(float(getattr(st_res, "inference_ms", 0.0)), 1),
                        "wait_s": round(resolved, 3),
                        "extended": extended,
                        "text": joined,
                    })
                    return resolved
            return base_wait_s

        async def _brain_worker() -> None:
            superseded_parts: list[str] = []
            try:
                while not session._closed:
                    text_val, src_val, seq_val, item_spec_task, item_spec_text = await turn_queue.get()
                    if src_val == "stt":
                        parts = [*superseded_parts, text_val]
                        superseded_parts.clear()
                        extra_spec_tasks: list[asyncio.Task[Any]] = []
                        while not turn_queue.empty():
                            nxt_text, nxt_src, nxt_seq, nxt_spec_task, nxt_spec_text = turn_queue.get_nowait()
                            if nxt_src != "stt":
                                turn_queue.put_nowait((nxt_text, nxt_src, nxt_seq, nxt_spec_task, nxt_spec_text))
                                break
                            parts.append(nxt_text)
                            seq_val = max(seq_val, nxt_seq)
                            if nxt_spec_task is not None:
                                extra_spec_tasks.append(nxt_spec_task)
                        text_val = " ".join(parts).strip()
                        if len(parts) > 1 or text_val != item_spec_text:
                            if item_spec_task is not None and not item_spec_task.done():
                                item_spec_task.cancel()
                            item_spec_task = None
                            item_spec_text = ""
                        for st in extra_spec_tasks:
                            if not st.done():
                                st.cancel()
                    if text_val:
                        rolled_back = await _handle_user_turn(
                            text_val,
                            source=src_val,
                            batch_seq=seq_val,
                            pre_extract_task=item_spec_task,
                            pre_extract_text=item_spec_text,
                        )
                        if rolled_back and src_val == "stt":
                            superseded_parts.append(text_val)
            except asyncio.CancelledError:
                pass

        async def _on_speech_activity(speech_ms: int) -> None:
            nonlocal user_activity_seq, last_user_activity_mono, saw_held_partial
            user_activity_seq += 1
            last_user_activity_mono = time.monotonic()
            saw_held_partial = False
            if pending_utterance_parts:
                _pause_commit_for_active_speech()
            if session.is_speaking and (session.speaking_is_filler or self.barge_in.should_soft_duck(speech_ms)):
                await _stop_speaking_for_barge_in(mark_interrupted=True, reason="vad_speech_activity")

        stt_stream = LocalOnnxSttStream(
            self.stt_engine,
            smart_turn=self.smart_turn,
            denoiser=InboundDenoiser(enabled=self.denoiser.enabled),
            endpoint_silence_ms=endpoint_ms,
            on_speech_activity=_on_speech_activity,
            on_debug_event=_log_rec,
        )
        await stt_stream.connect()

        async def _stt_consumer() -> None:
            nonlocal user_activity_seq, last_user_activity_mono, saw_held_partial
            try:
                async for ev in stt_stream.events():
                    user_activity_seq += 1
                    last_user_activity_mono = time.monotonic()
                    await session.send_event(
                        WsServerEvent(
                            type="transcript",
                            payload={
                                "role": "user",
                                "text": ev.text,
                                "is_final": ev.is_final,
                                "speech_final": ev.speech_final,
                            },
                        )
                    )
                    if session.is_speaking:
                        decision = self.barge_in.classify_mid_speech(
                            agent_speaking=True,
                            heard_ratio=session.current_heard_ratio(),
                            text=ev.text,
                            confidence=ev.confidence,
                            is_filler=session.speaking_is_filler,
                            awaiting_short_answer=last_agent_reply.rstrip().endswith("?"),
                        )
                        if decision == "ignore_backchannel":
                            continue
                        if decision == "interrupt":
                            await _stop_speaking_for_barge_in(mark_interrupted=True, reason="stt_mid_speech")
                    if ev.speech_final:
                        clean_ev = ev.text.strip()
                        if not clean_ev and not pending_utterance_parts:
                            continue
                        _cancel_commit_timer()
                        _cancel_activity_guard()
                        is_first_part = not pending_utterance_parts
                        if clean_ev:
                            pending_utterance_parts.append(clean_ev)
                        joined = " ".join(pending_utterance_parts).strip()
                        if not joined:
                            continue
                        if is_first_part:
                            _start_speculative_extract(joined)
                        elif spec_text and joined != spec_text:
                            _cancel_speculative_extract()
                        wait_s = await _resolve_turn_wait_s(joined)
                        saw_held_partial = False
                        if wait_s >= 0.0:
                            _arm_commit_timer(wait_s)
                    else:
                        if ev.is_final:
                            saw_held_partial = True
                        if pending_utterance_parts:
                            _pause_commit_for_active_speech()
            except asyncio.CancelledError:
                pass

        brain_worker_task = asyncio.create_task(_brain_worker())
        stt_consumer_task = asyncio.create_task(_stt_consumer())

        try:
            if _engine_supports_start_channel(self.engine):
                start_res = await self.engine.start_session(session_id, caller_id=caller_id, channel="voice")
            else:
                start_res = await self.engine.start_session(session_id, caller_id=caller_id)
            _log_rec("session_start", {
                "session_id": session_id,
                "caller_id": caller_id,
                "resumed": start_res.resumed_from_checkpoint,
            })
            await session.send_event(
                WsServerEvent(
                    type="session_resumed" if start_res.resumed_from_checkpoint else "ready",
                    payload={"session_id": session_id},
                )
            )
            greeting_cached = (
                "greeting"
                if (
                    not start_res.resumed_from_checkpoint
                    and start_res.reply_text == GREETING_PHRASE
                    and self.phrase_cache.has("greeting")
                )
                else None
            )
            await _emit_result(start_res, cached_key=greeting_cached)

            while True:
                msg = await websocket.receive()
                if msg.get("type") == "websocket.disconnect":
                    raise WebSocketDisconnect(code=int(msg.get("code") or 1000))
                if "text" in msg and msg["text"]:
                    data: dict[str, Any] = json.loads(msg["text"])
                    kind = str(data.get("type") or "")
                    if kind == "text_turn":
                        user_text = str(data.get("text") or "").strip()
                        if not user_text:
                            continue
                        if session.is_speaking:
                            await _stop_speaking_for_barge_in(mark_interrupted=True, reason="text_turn")
                        await session.send_event(
                            WsServerEvent(type="transcript", payload={"role": "user", "text": user_text})
                        )
                        await _handle_user_turn(user_text, source="text")
                    elif kind == "barge_in":
                        await _stop_speaking_for_barge_in(mark_interrupted=True, reason="client_button")
                    elif kind in ("end_of_speech", "mic_stop"):
                        await stt_stream.flush()
                    elif kind == "simulate_drop":
                        _log_rec("simulate_drop", {"session_id": session_id})
                        await self.engine.simulate_drop(session_id)
                        await session.send_event(WsServerEvent(type="ready", payload={"dropped_saved": True}))
                    elif kind == "end_call":
                        explicit_end_call = True
                        _log_rec("end_call", {"session_id": session_id})
                        final_outcome = build_call_outcome(
                            last_state,
                            last_ticket,
                            call_ended=True,
                            dropped=False,
                            had_turns=had_user_turn or (last_state is not None),
                        )
                        await session.send_event(WsServerEvent(type="call_outcome", payload=final_outcome))
                        break
                elif "bytes" in msg and msg["bytes"]:
                    if recorder is not None:
                        recorder.record_inbound(msg["bytes"])
                    inbound_ring.append(msg["bytes"])
                    await stt_stream.send_pcm16(msg["bytes"])
        except WebSocketDisconnect as exc:
            _log_rec("disconnect", {"code": exc.code})
            if not explicit_end_call:
                await self.engine.simulate_drop(session_id)
        finally:
            _cancel_commit_timer()
            _cancel_activity_guard()
            _cancel_speculative_extract()
            _cancel_speaking_task()
            _set_agent_speaking(False)
            if speak_task is not None:
                with suppress(BaseException):
                    await speak_task
            await stt_stream.close()
            stt_consumer_task.cancel()
            with suppress(BaseException):
                await stt_consumer_task
            brain_worker_task.cancel()
            with suppress(BaseException):
                await brain_worker_task
            session.close()
            outbound_task.cancel()
            with suppress(BaseException):
                await outbound_task
            ctx = self.engine.get_context(session_id) if hasattr(self.engine, "get_context") else None
            final_audit = last_audit
            if (
                final_audit is None
                and ctx is not None
                and hasattr(self.engine, "auditor")
                and hasattr(self.engine, "catalog")
                and any(t.role == "user" for t in ctx.transcript)
            ):
                with suppress(Exception):
                    final_audit = self.engine.auditor.audit(ctx, self.engine.catalog, last_ticket)
            analysis: dict[str, Any] | None = None
            if recorder is not None:
                with suppress(Exception):
                    analysis = await asyncio.to_thread(
                        recorder.finalize,
                        audit=final_audit,
                        ticket=last_ticket,
                        consult_state=ctx.state if ctx is not None else None,
                    )
            storage = getattr(self.engine, "storage", None)
            if storage is not None and hasattr(storage, "update_session_voice_metrics"):
                with suppress(Exception):
                    lat_p50 = (
                        (analysis.get("latency_summary") or {}).get("p50_e2e_ms")
                        if isinstance(analysis, dict)
                        else None
                    )
                    storage.update_session_voice_metrics(
                        session_id,
                        channel="voice",
                        duration_s=analysis.get("duration_s") if isinstance(analysis, dict) else None,
                        latency_p50_ms=lat_p50,
                        barge_in_count=analysis.get("barge_in_count") if isinstance(analysis, dict) else None,
                        audit=final_audit,
                    )
