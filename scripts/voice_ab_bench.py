#!/usr/bin/env python3
"""Offline-from-OpenAI ElevenLabs Voice #6 A/B tuning bench (16 kHz browser MP3 output)."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import struct
import subprocess
import sys
import wave
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import AppSettings  # noqa: E402
from voice_core.audio_dsp import BrowserOutboundDSP  # noqa: E402
from voice_core.normalizer import normalize_for_tts  # noqa: E402
from voice_core.tts_elevenlabs import VOICE6_ID, ElevenLabsTTS  # noqa: E402

OUT_DIR = REPO_ROOT / "docs" / "voice-ab"

REFERENCE_PHRASES: tuple[dict[str, str], ...] = (
    {
        "id": "1_address_needs",
        "stage": "Проверка адреса и потребностей",
        "text": "Комендантский проспект, д. 31, корп. 1 подключён. Сколько человек и устройств обычно в сети?",
    },
    {
        "id": "2_tariff_pitch",
        "stage": "Подбор тарифа и роутер",
        "text": (
            "Подойдёт Хочу СкайНэт 400, 400 мегабит, хватит для созвонов и фильмов. "
            "Первые 120 дней по 575 рублей в месяц. После акции 1700 помесячно или от 850 по абонементу. "
            "Роутер свой или нужен наш?"
        ),
    },
    {
        "id": "3_order_closing",
        "stage": "Закрытие заявки",
        "text": "Заявка SKY-2026-0012 оформлена, мастер завтра 13:00–17:00. Понадобится паспорт, наличные не нужны.",
    },
)


@dataclass(frozen=True)
class VoiceVariant:
    slug: str
    label: str
    model_id: str
    stability: float
    similarity_boost: float
    speed: float
    note: str


VARIANTS: tuple[VoiceVariant, ...] = (
    VoiceVariant(
        slug="v1_turbo_stab025_spd110",
        label="turbo_v2_5 | stab=0.25 | sim=0.70 | speed=1.10 (текущий дефолт)",
        model_id="eleven_turbo_v2_5",
        stability=0.25,
        similarity_boost=0.70,
        speed=1.10,
        note="Базовый якорь из AutoBuy",
    ),
    VoiceVariant(
        slug="v2_turbo_stab035_spd105",
        label="turbo_v2_5 | stab=0.35 | sim=0.70 | speed=1.05",
        model_id="eleven_turbo_v2_5",
        stability=0.35,
        similarity_boost=0.70,
        speed=1.05,
        note="Чуть ровнее подача и спокойнее темп",
    ),
    VoiceVariant(
        slug="v3_turbo_stab035_spd100",
        label="turbo_v2_5 | stab=0.35 | sim=0.70 | speed=1.00",
        model_id="eleven_turbo_v2_5",
        stability=0.35,
        similarity_boost=0.70,
        speed=1.00,
        note="Естественный темп 1.00 с живой интонацией",
    ),
    VoiceVariant(
        slug="v4_turbo_stab045_spd100",
        label="turbo_v2_5 | stab=0.45 | sim=0.70 | speed=1.00",
        model_id="eleven_turbo_v2_5",
        stability=0.45,
        similarity_boost=0.70,
        speed=1.00,
        note="Максимум стабильности и дикции при темпе 1.00",
    ),
    VoiceVariant(
        slug="v5_flash_stab035_spd105",
        label="flash_v2_5 | stab=0.35 | sim=0.70 | speed=1.05",
        model_id="eleven_flash_v2_5",
        stability=0.35,
        similarity_boost=0.70,
        speed=1.05,
        note="Минимальная задержка flash_v2_5 со спокойным темпом",
    ),
    VoiceVariant(
        slug="v6_flash_stab025_spd110",
        label="flash_v2_5 | stab=0.25 | sim=0.70 | speed=1.10",
        model_id="eleven_flash_v2_5",
        stability=0.25,
        similarity_boost=0.70,
        speed=1.10,
        note="Минимальная задержка flash_v2_5 с текущими настройками",
    ),
)


def _encode_mono_mp3_or_wav(pcm16: bytes, out_dir: Path, slug: str, *, sample_rate: int = 16000) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    mp3_path = out_dir / f"{slug}.mp3"
    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        proc = subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f", "s16le",
                "-ar", str(sample_rate),
                "-ac", "1",
                "-i", "pipe:0",
                "-c:a", "libmp3lame",
                "-b:a", "128k",
                "-ar", str(sample_rate),
                str(mp3_path),
            ],
            input=pcm16,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=25,
            check=False,
        )
        if proc.returncode == 0 and mp3_path.is_file() and mp3_path.stat().st_size > 0:
            return mp3_path
    except Exception:
        pass

    wav_path = out_dir / f"{slug}.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16)
    return wav_path


def _rms_dbfs(pcm16: bytes) -> float:
    n = len(pcm16) // 2
    if n <= 0:
        return -96.0
    samples = struct.unpack(f"<{n}h", pcm16[: n * 2])
    mean_sq = sum(s * s for s in samples) / float(n)
    if mean_sq <= 1.0:
        return -96.0
    import math
    return round(10.0 * math.log10(mean_sq / (32768.0 * 32768.0)), 2)


async def run_bench(out_dir: Path, *, voice_id: str, api_key: str) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    dsp = BrowserOutboundDSP(sample_rate=16000)
    gap_pcm = b"\x00" * int(16000 * 2 * 0.65)

    results: list[dict[str, Any]] = []
    for var in VARIANTS:
        tts = ElevenLabsTTS(
            api_key=api_key,
            voice_id=voice_id,
            model_id=var.model_id,
            fallback_model_id="",
            stability=var.stability,
            similarity_boost=var.similarity_boost,
            speed=var.speed,
            toponyms_only=True,
            voice6_tuning=True,
            apply_text_normalization="off",
            output_format="pcm_16000",
        )
        combined = bytearray()
        turns_info: list[dict[str, Any]] = []
        prev_raw = ""
        try:
            for idx, item in enumerate(REFERENCE_PHRASES):
                raw_text = item["text"]
                spoken = normalize_for_tts(
                    raw_text,
                    add_stress=True,
                    toponyms_only=True,
                    voice6_tuning=True,
                    tune_pauses=True,
                )
                pcm = await tts.synthesize_pcm16(raw_text, previous_text=prev_raw)
                flat = dsp.process_utterance_flat(pcm)
                dur_s = round(len(flat) / 2.0 / 16000.0, 2)
                turns_info.append({
                    "id": item["id"],
                    "stage": item["stage"],
                    "raw_text": raw_text,
                    "spoken_tts": spoken,
                    "ttfb_ms": tts.last_ttfb_ms,
                    "duration_s": dur_s,
                    "rms_dbfs": _rms_dbfs(flat),
                })
                combined.extend(flat)
                if idx < len(REFERENCE_PHRASES) - 1:
                    combined.extend(gap_pcm)
                prev_raw = raw_text
        finally:
            await tts.aclose()

        out_path = _encode_mono_mp3_or_wav(bytes(combined), out_dir, var.slug, sample_rate=16000)
        total_dur_s = round(len(combined) / 2.0 / 16000.0, 2)
        ttfbs = [t["ttfb_ms"] for t in turns_info if t["ttfb_ms"] is not None]
        avg_ttfb = round(sum(ttfbs) / len(ttfbs), 1) if ttfbs else None
        results.append({
            **asdict(var),
            "voice_id": voice_id,
            "audio_file": out_path.name,
            "file_bytes": out_path.stat().st_size,
            "total_duration_s": total_dur_s,
            "avg_ttfb_ms": avg_ttfb,
            "turns": turns_info,
        })
        print(f"[OK] {var.slug} -> {out_path.name} ({total_dur_s}s, avg_ttfb={avg_ttfb}ms, {out_path.stat().st_size} bytes)")

    manifest = {
        "voice_id": voice_id,
        "phrases": [
            {
                **p,
                "spoken_tts": normalize_for_tts(
                    p["text"],
                    add_stress=True,
                    toponyms_only=True,
                    voice6_tuning=True,
                    tune_pauses=True,
                ),
            }
            for p in REFERENCE_PHRASES
        ],
        "variants": results,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    md_lines = [
        f"# Voice A/B Listening Set (`{voice_id}`, 16 kHz)",
        "",
        "Выберите понравившийся файл на слух и запишите его параметры в `.env`:",
        "`ELEVENLABS_MODEL_ID`, `ELEVENLABS_STABILITY`, `ELEVENLABS_SIMILARITY`, `ELEVENLABS_SPEED`.",
        "",
        "## Варианты",
        "",
        "| Файл | Модель | Stability | Similarity | Speed | Длит. | Avg TTFB | Комментарий |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for r in results:
        md_lines.append(
            f"| `{r['audio_file']}` | `{r['model_id']}` | {r['stability']:.2f} | "
            f"{r['similarity_boost']:.2f} | {r['speed']:.2f} | {r['total_duration_s']}s | "
            f"{r['avg_ttfb_ms']} ms | {r['note']} |"
        )
    md_lines.extend(["", "## Эталонные фразы (до / после `normalize_for_tts`)", ""])
    for p in manifest["phrases"]:
        md_lines.append(f"- **{p['stage']}** (`{p['id']}`)")
        md_lines.append(f"  - Текст: `{p['text']}`")
        md_lines.append(f"  - В TTS: `{p['spoken_tts']}`")
    (out_dir / "README.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Synthesize ElevenLabs A/B listening samples for Marina.")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    parser.add_argument("--voice-id", type=str, default="")
    args = parser.parse_args()

    cfg = AppSettings.from_env(env_file=REPO_ROOT / ".env")
    api_key = cfg.elevenlabs_api_key
    if not api_key:
        print("ERROR: ELEVENLABS_API_KEY is empty in .env / environment", file=sys.stderr)
        return 1
    voice_id = (args.voice_id or cfg.elevenlabs_voice_id or VOICE6_ID).strip()
    asyncio.run(run_bench(args.out_dir, voice_id=voice_id, api_key=api_key))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
