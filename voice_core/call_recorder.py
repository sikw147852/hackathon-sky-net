"""Lightweight stereo call recorder (24 kbps MP3), structured event log, and post-call analyzer."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import math
from pathlib import Path
import re
import struct
import subprocess
import time
from typing import Any
import wave

from contracts.schemas import (
    AuditReport,
    BuildingStatus,
    ConsultState,
    IntentType,
    TicketRecord,
    TicketType,
)

log = logging.getLogger("voice_core.recorder")

_VALID_CALL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,80}$")
_SAMPLE_RATE = 16000
_BYTES_PER_SEC = _SAMPLE_RATE * 2
_MAX_RECORD_SECONDS = 600  # 10 min safety cap (~19.2 MB stereo PCM max in RAM during call)
_MAX_CHANNEL_BYTES = _MAX_RECORD_SECONDS * _BYTES_PER_SEC


def compute_pcm16_metrics(pcm16_bytes: bytes, *, sample_rate: int = _SAMPLE_RATE) -> dict[str, Any]:
    """Compute objective audio quality & static/clipping diagnostics on 16 kHz mono PCM16."""
    usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
    if usable <= 0:
        return {
            "duration_s": 0.0,
            "samples": 0,
            "rms": 0.0,
            "rms_dbfs": -96.0,
            "peak_dbfs": -96.0,
            "clipping_pct": 0.0,
            "mean_abs_diff": 0.0,
            "diff_ratio": 0.0,
            "silence_pct": 100.0,
            "static_suspected": False,
            "clipping_suspected": False,
            "too_quiet": False,
        }

    n = usable // 2
    samples = struct.unpack(f"<{n}h", pcm16_bytes[:usable])
    sum_sq = 0.0
    peak = 0
    clipped = 0
    silent = 0
    diff_sum = 0
    prev = samples[0]

    for idx, s in enumerate(samples):
        a = -s if s < 0 else s
        sum_sq += s * s
        if a > peak:
            peak = a
        if a >= 32500:
            clipped += 1
        if a < 120:
            silent += 1
        if idx > 0:
            d = s - prev
            diff_sum += -d if d < 0 else d
            prev = s

    rms = math.sqrt(sum_sq / max(1, n))
    mean_abs_diff = diff_sum / max(1, n - 1)
    diff_ratio = mean_abs_diff / max(rms, 1.0)
    rms_dbfs = 20.0 * math.log10(max(rms, 1.0) / 32768.0)
    peak_dbfs = 20.0 * math.log10(max(peak, 1) / 32768.0)
    clipping_pct = (clipped * 100.0) / max(1, n)
    silence_pct = (silent * 100.0) / max(1, n)
    duration_s = round(n / float(sample_rate), 2)

    static_suspected = bool(rms > 400.0 and diff_ratio > 0.95)
    clipping_suspected = bool(clipping_pct > 2.0)
    too_quiet = bool(duration_s >= 1.0 and rms_dbfs < -45.0)

    return {
        "duration_s": duration_s,
        "samples": n,
        "rms": round(rms, 1),
        "rms_dbfs": round(rms_dbfs, 1),
        "peak_dbfs": round(peak_dbfs, 1),
        "clipping_pct": round(clipping_pct, 3),
        "mean_abs_diff": round(mean_abs_diff, 1),
        "diff_ratio": round(diff_ratio, 3),
        "silence_pct": round(silence_pct, 1),
        "static_suspected": static_suspected,
        "clipping_suspected": clipping_suspected,
        "too_quiet": too_quiet,
    }


def _interleave_stereo(left_pcm: bytes, right_pcm: bytes) -> bytes:
    """Interleave two mono 16 kHz PCM16 buffers into stereo (L=mic, R=agent)."""
    len_l = len(left_pcm) - (len(left_pcm) % 2)
    len_r = len(right_pcm) - (len(right_pcm) % 2)
    total_samples = max(len_l, len_r) // 2
    if total_samples <= 0:
        return b""

    buf_l = left_pcm[:len_l].ljust(total_samples * 2, b"\x00")
    buf_r = right_pcm[:len_r].ljust(total_samples * 2, b"\x00")
    try:
        import numpy as np  # type: ignore[import-not-found]

        arr_l = np.frombuffer(buf_l, dtype="<i2")
        arr_r = np.frombuffer(buf_r, dtype="<i2")
        stereo = np.empty(total_samples * 2, dtype="<i2")
        stereo[0::2] = arr_l
        stereo[1::2] = arr_r
        return stereo.tobytes()
    except Exception:
        sl = struct.unpack(f"<{total_samples}h", buf_l)
        sr = struct.unpack(f"<{total_samples}h", buf_r)
        out = [0] * (total_samples * 2)
        out[0::2] = sl
        out[1::2] = sr
        return struct.pack(f"<{len(out)}h", *out)


def _encode_lightweight_audio(
    stereo_pcm: bytes,
    out_dir: Path,
    *,
    sample_rate: int = _SAMPLE_RATE,
) -> tuple[Path | None, str]:
    """Encode stereo PCM16 into compact 24 kbps MP3 via imageio_ffmpeg, or 8 kHz WAV fallback."""
    if not stereo_pcm:
        return None, ""

    mp3_path = out_dir / "call.mp3"
    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        proc = subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f", "s16le",
                "-ar", str(sample_rate),
                "-ac", "2",
                "-i", "pipe:0",
                "-c:a", "libmp3lame",
                "-b:a", "24k",
                "-ar", "16000",
                str(mp3_path),
            ],
            input=stereo_pcm,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=20,
            check=False,
        )
        if proc.returncode == 0 and mp3_path.is_file() and mp3_path.stat().st_size > 0:
            return mp3_path, "audio/mpeg"
    except Exception as exc:
        log.warning("MP3 encode failed, falling back to WAV: %s", exc)

    # Lightweight 8 kHz mono mix fallback
    wav_path = out_dir / "call.wav"
    total_pairs = len(stereo_pcm) // 4
    samples = struct.unpack(f"<{total_pairs * 2}h", stereo_pcm[: total_pairs * 4])
    downsampled = [
        max(-32768, min(32767, (samples[i] + samples[i + 1]) // 2))
        for i in range(0, len(samples), 4)
    ]
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(struct.pack(f"<{len(downsampled)}h", *downsampled))
    return wav_path, "audio/wav"


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    s = sorted(float(v) for v in values)
    if len(s) == 1:
        return round(s[0], 1)
    rank = (max(0.0, min(100.0, pct)) / 100.0) * (len(s) - 1)
    lo = int(math.floor(rank))
    hi = min(len(s) - 1, lo + 1)
    frac = rank - lo
    return round(s[lo] + (s[hi] - s[lo]) * frac, 1)


def build_call_outcome(
    consult_state: ConsultState | None = None,
    ticket: TicketRecord | None = None,
    *,
    call_ended: bool = False,
    dropped: bool = False,
    had_turns: bool = False,
) -> dict[str, Any]:
    """Compute structured business outcome & flags for live UI and post-call analysis."""
    coverage_status = consult_state.coverage.status if (consult_state is not None and consult_state.coverage is not None) else None
    if (ticket is not None and ticket.ticket_type == TicketType.ORDER) or (
        consult_state is not None and consult_state.conditions_confirmed
    ):
        code, label, tone, icon = "AGREED", "Договорились", "success", "check"
    elif (
        ticket is not None and ticket.ticket_type in (TicketType.ADDRESS_CHECK, TicketType.PLANNED_LEAD)
    ) or coverage_status in (BuildingStatus.UNKNOWN, BuildingStatus.PLANNED):
        code, label, tone, icon = "NEEDS_CHECK", "Передали на проверку", "warn", "clock"
    elif (
        (ticket is not None and ticket.ticket_type in (TicketType.TECH_SUPPORT, TicketType.BILLING, TicketType.B2B))
        or (consult_state is not None and consult_state.intent in (IntentType.TECH_SUPPORT, IntentType.BILLING, IntentType.B2B))
        or coverage_status == BuildingStatus.B2B_ONLY
    ):
        code, label, tone, icon = "TRANSFERRED", "Передали в обработку", "warn", "forward"
    elif dropped:
        code, label, tone, icon = "PAUSED", "Пауза · ждёт перезвона", "warn", "pause"
    elif call_ended and had_turns:
        code, label, tone, icon = "NOT_AGREED", "Не договорились", "danger", "cross"
    elif not call_ended and (had_turns or consult_state is not None):
        code, label, tone, icon = "IN_PROGRESS", "Идёт разговор", "accent", "live"
    else:
        code, label, tone, icon = "IDLE", "Ожидает звонка", "muted", "idle"

    return {
        "code": code,
        "label": label,
        "tone": tone,
        "icon": icon,
        "flags": {
            "agreed": code == "AGREED",
            "needs_check": code == "NEEDS_CHECK",
            "transferred": code == "TRANSFERRED",
            "paused": code == "PAUSED",
            "not_agreed": code == "NOT_AGREED",
            "has_ticket": bool(
                ticket is not None or (consult_state is not None and bool(consult_state.ticket_id))
            ),
        },
    }


class CallSessionRecorder:
    """Records timeline-aligned stereo PCM16, structured JSONL events, and post-call analysis."""

    def __init__(
        self,
        *,
        session_id: str,
        caller_id: str = "",
        base_dir: Path | str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.session_id = session_id
        self.caller_id = caller_id
        self.base_dir = Path(base_dir)
        self.metadata = dict(metadata or {})
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        safe_sid = re.sub(r"[^A-Za-z0-9_-]", "", session_id)[:24] or "call"
        self.call_id = f"{stamp}_{safe_sid}"
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.call_dir = self.base_dir / self.call_id
        self._t0 = time.monotonic()
        self._inbound = bytearray()
        self._outbound = bytearray()
        self._events: list[dict[str, Any]] = []
        self._events_file_ready = False
        self._finalized = False
        self._last_speech_end_ts_ms: float | None = None
        self._current_turn_speech_end_ts_ms: float | None = None
        self._current_turn_commit_ts_ms: int | None = None

    def _ensure_dir(self) -> None:
        if not self._events_file_ready:
            self.call_dir.mkdir(parents=True, exist_ok=True)
            self._events_file_ready = True

    def elapsed_ms(self) -> int:
        return max(0, int((time.monotonic() - self._t0) * 1000))

    def current_turn_timing_base(self) -> tuple[float | None, int | None]:
        """Return (speech_end_ts_ms, commit_ts_ms) for the active user turn."""
        return self._current_turn_speech_end_ts_ms, self._current_turn_commit_ts_ms

    def log_event(self, kind: str, payload: dict[str, Any] | None = None) -> None:
        self._ensure_dir()
        ts_ms = self.elapsed_ms()
        entry = {
            "ts_ms": ts_ms,
            "type": kind,
            "payload": payload or {},
        }
        if kind == "stt_final":
            p = entry["payload"]
            sil = float(p.get("silence_ms") or 0.0)
            asr = float(p.get("asr_ms") or 0.0)
            self._last_speech_end_ts_ms = max(0.0, round(ts_ms - sil - asr, 1))
        elif kind == "user_turn":
            p = entry["payload"]
            self._current_turn_commit_ts_ms = ts_ms
            if p.get("source") == "stt" and self._last_speech_end_ts_ms is not None:
                self._current_turn_speech_end_ts_ms = self._last_speech_end_ts_ms
            else:
                self._current_turn_speech_end_ts_ms = float(ts_ms)
        self._events.append(entry)
        try:
            with (self.call_dir / "events.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as exc:
            log.warning("Failed to append call event %s: %s", kind, exc)

    def _append_timeline(self, buf: bytearray, pcm16: bytes) -> None:
        usable = len(pcm16) - (len(pcm16) % 2)
        if usable <= 0 or len(buf) >= _MAX_CHANNEL_BYTES:
            return
        target_offset = int((time.monotonic() - self._t0) * _SAMPLE_RATE) * 2
        target_offset -= target_offset % 2
        target_offset = min(target_offset, _MAX_CHANNEL_BYTES)
        if target_offset > len(buf):
            gap = min(target_offset - len(buf), _MAX_CHANNEL_BYTES - len(buf))
            if gap > 0:
                buf.extend(b"\x00" * gap)
        room = _MAX_CHANNEL_BYTES - len(buf)
        if room > 0:
            buf.extend(pcm16[: min(usable, room)])

    def record_inbound(self, pcm16: bytes) -> None:
        self._append_timeline(self._inbound, pcm16)

    def record_outbound(self, pcm16: bytes) -> None:
        self._append_timeline(self._outbound, pcm16)

    def finalize(
        self,
        *,
        audit: AuditReport | None = None,
        ticket: TicketRecord | None = None,
        consult_state: ConsultState | None = None,
    ) -> dict[str, Any]:
        if self._finalized:
            analysis_path = self.call_dir / "analysis.json"
            if analysis_path.is_file():
                return json.loads(analysis_path.read_text(encoding="utf-8"))
        self._finalized = True
        self._ensure_dir()

        in_pcm = bytes(self._inbound)
        out_pcm = bytes(self._outbound)
        self._inbound.clear()
        self._outbound.clear()

        mic_metrics = compute_pcm16_metrics(in_pcm)
        agent_metrics = compute_pcm16_metrics(out_pcm)

        stereo = _interleave_stereo(in_pcm, out_pcm)
        audio_path, audio_mime = _encode_lightweight_audio(stereo, self.call_dir)
        audio_size = audio_path.stat().st_size if audio_path and audio_path.is_file() else 0

        stt_partials = [e["payload"] for e in self._events if e["type"] == "stt_partial"]
        stt_finals = [e["payload"] for e in self._events if e["type"] == "stt_final"]
        tts_events = [e["payload"] for e in self._events if e["type"] == "agent_reply"]
        turn_timings = [e["payload"] for e in self._events if e["type"] == "turn_timing"]
        barge_ins = [e["payload"] for e in self._events if e["type"] == "barge_in"]
        asr_times = [float(p["asr_ms"]) for p in (stt_partials + stt_finals) if "asr_ms" in p]
        timing_ttfbs = [float(p["tts_ttfb_ms"]) for p in turn_timings if p.get("tts_ttfb_ms") is not None]
        reply_ttfbs = [float(p["tts_ttfb_ms"]) for p in tts_events if p.get("tts_ttfb_ms") is not None]
        ttfbs = timing_ttfbs or reply_ttfbs

        latency_summary: dict[str, Any] = {"turns": len(turn_timings)}
        for metric_key in (
            "e2e_from_speech_end_ms",
            "extract_ms",
            "reply_ms",
            "llm_ttft_ms",
            "tts_ttfb_ms",
        ):
            vals = [float(t[metric_key]) for t in turn_timings if t.get(metric_key) is not None]
            latency_summary[metric_key] = {
                "count": len(vals),
                "p50_ms": _percentile(vals, 50.0),
                "p95_ms": _percentile(vals, 95.0),
                "max_ms": round(max(vals), 1) if vals else None,
            }
        latency_summary["p50_e2e_ms"] = latency_summary["e2e_from_speech_end_ms"]["p50_ms"]
        latency_summary["p95_e2e_ms"] = latency_summary["e2e_from_speech_end_ms"]["p95_ms"]

        issues: list[str] = []
        if agent_metrics["static_suspected"]:
            issues.append(
                f"Обнаружен резкий треск/шипение в канале агента (diff_ratio={agent_metrics['diff_ratio']})."
            )
        if agent_metrics["clipping_suspected"]:
            issues.append(f"Перегруз/клиппинг в голосе агента ({agent_metrics['clipping_pct']}%).")
        if mic_metrics["static_suspected"]:
            issues.append(
                f"Обнаружены сильные помехи/шипение в микрофоне (diff_ratio={mic_metrics['diff_ratio']})."
            )
        if mic_metrics["clipping_suspected"]:
            issues.append(f"Микрофон перегружен ({mic_metrics['clipping_pct']}% клиппинга).")
        if mic_metrics["too_quiet"] and not stt_finals:
            issues.append(f"Очень тихий микрофон ({mic_metrics['rms_dbfs']} dBFS), речь не распознана.")
        if len(stt_partials) >= 2 and not stt_finals:
            issues.append("Были промежуточные гипотезы STT, но ни одной финальной фразы.")
        if audit is not None and not audit.passed_all_critical and (ticket is not None or (consult_state and consult_state.recommendations is not None)):
            issues.append(f"Критичные замечания Post-Call аудитора ({audit.score}/100).")

        if not issues:
            verdict_ru = "Звук чистый (без шипения и перегруза), звонок обработан штатно."
        else:
            verdict_ru = "Найдены замечания: " + "; ".join(issues)

        had_turns = bool(stt_finals or tts_events or any(e["type"] == "user_turn" for e in self._events))
        has_explicit_end = any(e["type"] == "end_call" for e in self._events)
        was_dropped = (
            any(e["type"] == "simulate_drop" for e in self._events)
            and not has_explicit_end
            and ticket is None
        )
        call_outcome = build_call_outcome(
            consult_state,
            ticket,
            call_ended=True,
            dropped=was_dropped,
            had_turns=had_turns,
        )

        duration_s = round(max(self.elapsed_ms() / 1000.0, mic_metrics["duration_s"], agent_metrics["duration_s"]), 2)

        analysis: dict[str, Any] = {
            "call_id": self.call_id,
            "session_id": self.session_id,
            "caller_id": self.caller_id,
            "created_at": self.created_at,
            "duration_s": duration_s,
            "metadata": self.metadata,
            "audio_file": audio_path.name if audio_path else None,
            "audio_mime": audio_mime,
            "audio_bytes": audio_size,
            "audio_url": f"/api/calls/{self.call_id}/audio" if audio_path else None,
            "mic_metrics": mic_metrics,
            "agent_metrics": agent_metrics,
            "stt_summary": {
                "partials": len(stt_partials),
                "finals": len(stt_finals),
                "avg_asr_ms": round(sum(asr_times) / len(asr_times), 1) if asr_times else None,
                "max_asr_ms": round(max(asr_times), 1) if asr_times else None,
                "final_texts": [p.get("text", "") for p in stt_finals],
            },
            "tts_summary": {
                "replies": len(tts_events),
                "cached_replies": sum(1 for p in tts_events if p.get("from_cache")),
                "avg_ttfb_ms": round(sum(ttfbs) / len(ttfbs), 1) if ttfbs else None,
            },
            "latency_summary": latency_summary,
            "barge_in_count": len(barge_ins),
            "ticket_id": ticket.ticket_id if ticket else None,
            "ticket_type": ticket.ticket_type.value if ticket else None,
            "audit_score": audit.score if audit else None,
            "audit": audit.model_dump() if audit else None,
            "final_node": consult_state.node.value if consult_state else None,
            "call_outcome": call_outcome,
            "issues_detected": issues,
            "verdict_ru": verdict_ru,
        }

        (self.call_dir / "analysis.json").write_text(
            json.dumps(analysis, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        try:
            (self.base_dir / "latest.json").write_text(
                json.dumps(analysis, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass
        return analysis


def is_valid_call_id(call_id: str) -> bool:
    return bool(_VALID_CALL_ID_RE.fullmatch(str(call_id or "")))


def list_recorded_calls(base_dir: Path | str, *, limit: int = 20) -> list[dict[str, Any]]:
    root = Path(base_dir)
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    dirs = sorted((d for d in root.iterdir() if d.is_dir()), key=lambda p: p.name, reverse=True)
    for d in dirs:
        ap = d / "analysis.json"
        if not ap.is_file():
            continue
        try:
            data = json.loads(ap.read_text(encoding="utf-8"))
            items.append(data)
        except Exception:
            continue
        if len(items) >= max(1, limit):
            break
    return items


def load_recorded_call(base_dir: Path | str, call_id: str) -> dict[str, Any] | None:
    if not is_valid_call_id(call_id):
        return None
    call_dir = Path(base_dir) / call_id
    ap = call_dir / "analysis.json"
    if not ap.is_file():
        return None
    analysis = json.loads(ap.read_text(encoding="utf-8"))
    events: list[dict[str, Any]] = []
    ep = call_dir / "events.jsonl"
    if ep.is_file():
        for line in ep.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except Exception:
                    pass
    analysis["events"] = events
    return analysis
