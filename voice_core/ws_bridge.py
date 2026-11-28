"""Browser WebSocket audio session + VoiceSessionOrchestrator wiring mic/TTS/fillers/dialog."""
from __future__ import annotations

import asyncio
import json
import struct
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from contracts.schemas import DialogTurnResult, WsServerEvent
from dialog.engine import MarinaDialogEngine
from dialog.flows import FILLER_PHRASES
from voice_core.audio_dsp import AudioPhraseCache, BrowserOutboundDSP
from voice_core.tts_elevenlabs import ElevenLabsTTS


class BrowserAudioSession:
    """Manages bidirectional 16 kHz PCM16 streaming & soft barge-in over a single FastAPI WebSocket."""

    def __init__(self, session_id: str, websocket: WebSocket, *, sample_rate: int = 16000) -> None:
        self.session_id = session_id
        self.websocket = websocket
        self.sample_rate = sample_rate
        self._out_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=500)
        self._pcm_buf = bytearray()
        self.utterance_enqueued_frames = 0
        self.utterance_sent_frames = 0
        self.utterance_streaming_done = True
        self._closed = False

    def begin_utterance(self) -> None:
        self.utterance_enqueued_frames = 0
        self.utterance_sent_frames = 0
        self.utterance_streaming_done = False

    def mark_utterance_enqueued_complete(self) -> None:
        self.utterance_streaming_done = True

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
        frames: list[bytes] = []
        while not self._out_queue.empty():
            try:
                frames.append(self._out_queue.get_nowait())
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
            await self.websocket.send_text(event.model_dump_json())

    async def drain_outbound_once(self) -> None:
        while not self._out_queue.empty() and not self._closed:
            frame = self._out_queue.get_nowait()
            await self.websocket.send_bytes(frame)
            self.utterance_sent_frames += 1


class VoiceSessionOrchestrator:
    """Coordinates WebSocket turn lifecycle, static RAM fillers, TTS playback, and live UI updates."""

    def __init__(
        self,
        engine: MarinaDialogEngine,
        *,
        tts: ElevenLabsTTS | None = None,
        phrase_cache: AudioPhraseCache | None = None,
        dsp: BrowserOutboundDSP | None = None,
    ) -> None:
        self.engine = engine
        self.tts = tts
        self.phrase_cache = phrase_cache or AudioPhraseCache()
        self.dsp = dsp or BrowserOutboundDSP(sample_rate=16000)

    async def _speak_text(self, session: BrowserAudioSession, text: str) -> None:
        if not self.tts or not self.tts.api_key:
            return
        session.begin_utterance()
        try:
            async for chunk in self.tts.stream_pcm16(text):
                processed = self.dsp.process_pcm16(chunk)
                await session.enqueue_pcm16(processed)
                await session.drain_outbound_once()
            await session.flush_phrase_tail()
            session.mark_utterance_enqueued_complete()
            await session.drain_outbound_once()
        except Exception:
            session.mark_utterance_enqueued_complete()

    async def _emit_result(self, session: BrowserAudioSession, result: DialogTurnResult) -> None:
        await session.send_event(WsServerEvent(type="agent_reply", payload={"text": result.reply_text}))
        await session.send_event(WsServerEvent(type="state_update", payload=result.state.model_dump()))
        if result.ticket is not None:
            await session.send_event(WsServerEvent(type="ticket_created", payload=result.ticket.model_dump()))
        if result.audit is not None:
            await session.send_event(WsServerEvent(type="audit_report", payload=result.audit.model_dump()))
        await self._speak_text(session, result.reply_text)

    async def handle_websocket(self, session_id: str, websocket: WebSocket, *, caller_id: str = "") -> None:
        await websocket.accept()
        session = BrowserAudioSession(session_id, websocket)
        start_res = await self.engine.start_session(session_id, caller_id=caller_id)
        await session.send_event(
            WsServerEvent(
                type="session_resumed" if start_res.resumed_from_checkpoint else "ready",
                payload={"session_id": session_id},
            )
        )
        await self._emit_result(session, start_res)

        try:
            while True:
                msg = await websocket.receive()
                if "text" in msg and msg["text"]:
                    data: dict[str, Any] = json.loads(msg["text"])
                    kind = str(data.get("type") or "")
                    if kind == "text_turn":
                        user_text = str(data.get("text") or "").strip()
                        if not user_text:
                            continue
                        await session.send_event(WsServerEvent(type="transcript", payload={"role": "user", "text": user_text}))

                        async def _on_filler(cat: str) -> None:
                            phrases = FILLER_PHRASES.get(cat, ())
                            if phrases:
                                phrase, cached_pcm = self.phrase_cache.next_in_group(cat, phrases)
                                await session.send_event(WsServerEvent(type="filler_start", payload={"category": cat, "text": phrase}))
                                if cached_pcm:
                                    session.begin_utterance()
                                    await session.enqueue_pcm16(cached_pcm)
                                    await session.flush_phrase_tail()
                                    session.mark_utterance_enqueued_complete()
                                    await session.drain_outbound_once()

                        res = await self.engine.process_turn(session_id, user_text, on_filler=_on_filler)
                        await self._emit_result(session, res)
                    elif kind == "barge_in":
                        _, heard_ratio = session.soft_flush_outbound()
                        await session.drain_outbound_once()
                        self.engine.mark_interrupted(session_id, heard_ratio)
                    elif kind == "simulate_drop":
                        await self.engine.simulate_drop(session_id)
                        await session.send_event(WsServerEvent(type="ready", payload={"dropped_saved": True}))
                elif "bytes" in msg and msg["bytes"]:
                    # Hook for live PCM16 mic frames routed to LocalOnnxSttStream in Voice Core chat
                    pass
        except WebSocketDisconnect:
            await self.engine.simulate_drop(session_id)
