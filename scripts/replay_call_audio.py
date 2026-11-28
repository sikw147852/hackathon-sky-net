"""Offline replay of a recorded stereo call (L=mic, R=agent) through LocalOnnxSttStream."""
from __future__ import annotations

import argparse
import asyncio
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from voice_core.stt_local import LocalOnnxSttEngine, LocalOnnxSttStream  # noqa: E402

DEFAULT_MP3 = ROOT / "data" / "runtime" / "call_logs" / "20261128_192819_6bd864d2d6" / "call.mp3"


def _resolve_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg  # type: ignore[import-not-found]

    return imageio_ffmpeg.get_ffmpeg_exe()


def _decode_mp3(mp3_path: Path, *, stereo: bool) -> bytes:
    ffmpeg = _resolve_ffmpeg()
    cmd = [ffmpeg, "-i", str(mp3_path)]
    if not stereo:
        cmd.extend(["-af", "pan=mono|c0=c0", "-ac", "1"])
    else:
        cmd.extend(["-ac", "2"])
    cmd.extend(["-f", "s16le", "-ar", "16000", "pipe:1"])
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
    return proc.stdout


def _chunk_rms_i16(samples: tuple[int, ...]) -> float:
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


async def replay_call(
    mp3_path: Path,
    *,
    echo_duck: bool = False,
    show_partials: bool = False,
    abs_floor_rms: float = 500.0,
    rel_db: float = -14.0,
    post_ratio: float = 0.30,
) -> int:
    raw = _decode_mp3(mp3_path, stereo=echo_duck)
    engine = LocalOnnxSttEngine()
    if not engine.warmup():
        print(f"ERROR: LocalOnnxSttEngine warmup failed: {engine.last_error}")
        return 1

    events: list[tuple[int, str, dict]] = []
    activities: list[tuple[int, int]] = []
    cur_t_ms = 0

    def on_debug(kind: str, payload: dict) -> None:
        events.append((cur_t_ms, kind, payload))

    def on_activity(speech_ms: int) -> None:
        activities.append((cur_t_ms, speech_ms))

    stream = LocalOnnxSttStream(
        engine,
        gate_abs_floor_rms=abs_floor_rms,
        gate_rel_db=rel_db,
        post_asr_min_ratio=post_ratio,
        on_speech_activity=on_activity,
        on_debug_event=on_debug,
    )
    await stream.connect()

    frame_samples = 512  # 32 ms @ 16 kHz
    if echo_duck:
        step = frame_samples * 4  # 2 channels * 2 bytes
        for idx in range(0, len(raw) - (len(raw) % 4), step):
            chunk = raw[idx : idx + step]
            cur_t_ms = int((idx // 4) * 1000 / 16000)
            vals = struct.unpack(f"<{len(chunk) // 2}h", chunk)
            left_pcm = struct.pack(f"<{len(vals) // 2}h", *vals[0::2])
            right_rms = _chunk_rms_i16(vals[1::2])
            stream.set_agent_speaking(right_rms > 300.0)
            await stream.send_pcm16(left_pcm)
            if stream._finalize_task is not None and not stream._finalize_task.done():
                await stream._finalize_task
            if stream._partial_task is not None and not stream._partial_task.done():
                await stream._partial_task
    else:
        step = frame_samples * 2
        for idx in range(0, len(raw) - (len(raw) % 2), step):
            chunk = raw[idx : idx + step]
            cur_t_ms = int((idx // 2) * 1000 / 16000)
            await stream.send_pcm16(chunk)
            if stream._finalize_task is not None and not stream._finalize_task.done():
                await stream._finalize_task
            if stream._partial_task is not None and not stream._partial_task.done():
                await stream._partial_task

    await stream.flush()
    await stream.close()

    print(f"Replay: {mp3_path} (echo_duck={echo_duck}, abs_floor={abs_floor_rms}, rel_db={rel_db}, post_ratio={post_ratio})")
    finals: list[dict] = []
    for t_ms, kind, p in events:
        if kind == "stt_partial" and not show_partials:
            continue
        if kind == "stt_final":
            finals.append(p)
        print(
            f"  t={t_ms / 1000:6.2f}s {kind:22s} "
            f"rms={float(p.get('rms', 0.0)):6.1f} "
            f"mean_rms={float(p.get('mean_rms', p.get('rms', 0.0))):6.1f} "
            f"ulvl={float(p.get('user_level_rms', 0.0)):6.1f} "
            f"speech_ms={int(p.get('speech_ms', 0)):5d} "
            f"text={p.get('text', '')!r}"
        )

    early_acts = [a for a in activities if a[0] < 2000]
    max_speech_ms = max((int(p.get("speech_ms", 0)) for p in finals), default=0)
    print(
        f"Summary: finals={len(finals)}, early_speech_activity_0_2s={len(early_acts)}, "
        f"max_utterance_ms={max_speech_ms}, final_user_level_rms={stream.user_level_rms:.1f}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay call.mp3 left channel through LocalOnnxSttStream.")
    parser.add_argument("--mp3", type=Path, default=DEFAULT_MP3, help="Path to stereo call.mp3")
    parser.add_argument("--echo-duck", action="store_true", help="Drive set_agent_speaking() from right channel")
    parser.add_argument("--show-partials", action="store_true", help="Print stt_partial events")
    parser.add_argument("--abs-floor", type=float, default=500.0)
    parser.add_argument("--rel-db", type=float, default=-14.0)
    parser.add_argument("--post-ratio", type=float, default=0.30)
    args = parser.parse_args()
    if not args.mp3.is_file():
        print(f"Audio file not found: {args.mp3}")
        return 1
    return asyncio.run(
        replay_call(
            args.mp3,
            echo_duck=args.echo_duck,
            show_partials=args.show_partials,
            abs_floor_rms=args.abs_floor,
            rel_db=args.rel_db,
            post_ratio=args.post_ratio,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
