"""Post-render MP4 verification, faststart/size optimization, audio check, and 8-frame QA extraction."""
from __future__ import annotations

import io
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import wave

DEMO_DIR = Path(__file__).resolve().parent
ROOT_DIR = DEMO_DIR.parent
VIDEO_PATH = ROOT_DIR / "docs" / "clodex-skynet-demo.mp4"
TIMELINE_PATH = DEMO_DIR / "src" / "generated" / "timeline.json"
QA_DIR = DEMO_DIR / "out" / "qa_frames"


def find_ffmpeg() -> tuple[Path, Path]:
    d = DEMO_DIR / "node_modules" / "@remotion" / "compositor-darwin-arm64"
    return d / "ffmpeg", d / "ffprobe"


def ff_env(bin_path: Path) -> dict[str, str]:
    env = dict(os.environ)
    p = str(bin_path.parent)
    prev = env.get("DYLD_LIBRARY_PATH", "")
    env["DYLD_LIBRARY_PATH"] = f"{p}:{prev}" if prev else p
    return env


def probe_video(ffprobe: Path, path: Path) -> dict:
    out = subprocess.check_output(
        [
            str(ffprobe),
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ],
        text=True,
        env=ff_env(ffprobe),
    )
    return json.loads(out)


def main() -> int:
    if not VIDEO_PATH.is_file():
        raise FileNotFoundError(f"Missing rendered video: {VIDEO_PATH}")

    ffmpeg, ffprobe = find_ffmpeg()
    timeline = json.loads(TIMELINE_PATH.read_text(encoding="utf-8"))
    info = probe_video(ffprobe, VIDEO_PATH)
    dur = float(info["format"]["duration"])
    size_mb = VIDEO_PATH.stat().st_size / (1024 * 1024)
    print(f"[verify] Initial render: duration={dur:.2f}s, size={size_mb:.2f} MB")

    if dur > 60.0:
        raise RuntimeError(f"Video duration {dur:.2f}s exceeds 60.0s hard limit!")

    # Ensure +faststart and <= 14.5 MB budget (keeps embedded PPTX < 20 MB)
    tmp_path = DEMO_DIR / "out" / "optimized.mp4"
    tmp_path.parent.mkdir(parents=True, exist_ok=True)
    if size_mb > 14.5:
        for crf in (25, 26, 27):
            print(f"[verify] Size {size_mb:.2f} MB > 14.5 MB -> optimizing with CRF={crf} + faststart")
            subprocess.run(
                [
                    str(ffmpeg),
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(VIDEO_PATH),
                    "-c:v",
                    "libx264",
                    "-crf",
                    str(crf),
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-movflags",
                    "+faststart",
                    str(tmp_path),
                ],
                check=True,
                env=ff_env(ffmpeg),
            )
            new_mb = tmp_path.stat().st_size / (1024 * 1024)
            print(f"[verify] CRF={crf} -> {new_mb:.2f} MB")
            shutil.move(str(tmp_path), str(VIDEO_PATH))
            size_mb = new_mb
            if size_mb <= 14.5:
                break
    else:
        subprocess.run(
            [
                str(ffmpeg),
                "-y",
                "-v",
                "error",
                "-i",
                str(VIDEO_PATH),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(tmp_path),
            ],
            check=True,
            env=ff_env(ffmpeg),
        )
        shutil.move(str(tmp_path), str(VIDEO_PATH))

    info = probe_video(ffprobe, VIDEO_PATH)
    v_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    a_stream = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if a_stream is None:
        raise RuntimeError("Rendered video has NO audio stream!")
    print(
        f"[verify] Final MP4: {v_stream['width']}x{v_stream['height']} {v_stream['codec_name']} "
        f"| audio={a_stream['codec_name']} {a_stream['sample_rate']}Hz "
        f"| dur={float(info['format']['duration']):.2f}s | size={VIDEO_PATH.stat().st_size / (1024*1024):.2f} MB"
    )

    # Check audio levels via wav pipe
    wav_bytes = subprocess.check_output(
        [str(ffmpeg), "-v", "error", "-i", str(VIDEO_PATH), "-f", "wav", "-ac", "1", "-ar", "16000", "pipe:1"],
        env=ff_env(ffmpeg),
    )
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        pcm = wf.readframes(wf.getnframes())
    samples = struct.unpack(f"<{len(pcm)//2}h", pcm)
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768.0
    peak = max(abs(s) for s in samples) / 32768.0
    rms_db = 20 * math.log10(max(1e-6, rms))
    peak_db = 20 * math.log10(max(1e-6, peak))
    print(f"[verify] Audio levels: mean_rms={rms_db:.1f} dBFS, peak={peak_db:.1f} dBFS")
    if rms_db < -40.0:
        raise RuntimeError(f"Audio appears too quiet / silent: {rms_db:.1f} dBFS")

    # Extract 8 key QA PNG frames across the timeline
    QA_DIR.mkdir(parents=True, exist_ok=True)
    fps = timeline["fps"]
    beats = {b["id"]: b for b in timeline["beats"]}
    targets = [
        ("01_intro.png", 0.8),
        ("02_call_start.png", (timeline["callClickFrame"] + 1) / fps),
        ("03_flags.png", (beats["s1_a2"]["startFrame"] + beats["s1_a2"]["endFrame"]) / 2 / fps),
        ("04_tariff.png", (beats["s1_a3"]["startFrame"] + beats["s1_a3"]["endFrame"]) / 2 / fps),
        ("05_sky_card.png", (beats["s1_a5"]["startFrame"] + beats["s1_a5"]["endFrame"]) / 2 / fps),
        ("06_chk_reset.png", (beats["s2_chk_final"]["startFrame"] + beats["s2_chk_final"]["endFrame"]) / 2 / fps),
        ("07_analytics.png", (beats["s3_analytics"]["startFrame"] + beats["s3_analytics"]["endFrame"]) / 2 / fps),
        ("08_outro.png", (timeline["outroStartFrame"] + timeline["durationInFrames"]) / 2 / fps),
    ]
    for name, sec in targets:
        out_png = QA_DIR / name
        subprocess.run(
            [
                str(ffmpeg),
                "-y",
                "-v",
                "error",
                "-ss",
                f"{sec:.3f}",
                "-i",
                str(VIDEO_PATH),
                "-frames:v",
                "1",
                str(out_png),
            ],
            check=True,
            env=ff_env(ffmpeg),
        )
    print(f"[verify] Extracted {len(targets)} QA frames into {QA_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
