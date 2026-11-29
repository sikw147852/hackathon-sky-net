#!/usr/bin/env python3
"""Offline-from-OpenAI ElevenLabs native Russian casting & A/B tuning bench (16 kHz browser MP3 output)."""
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
CASTING_OUT_DIR = OUT_DIR / "casting"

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
    stress_mode: str
    note: str


@dataclass(frozen=True)
class CastingCandidate:
    slug: str
    label: str
    voice_id: str
    source: str
    model_id: str
    stability: float
    similarity_boost: float
    speed: float
    stress_mode: str
    note: str


VARIANTS: tuple[VoiceVariant, ...] = (
    VoiceVariant(
        slug="t1_turbo25_nostress_stab35_spd102",
        label="turbo_v2_5 | stress=off | stab=0.35 | sim=0.75 | speed=1.02",
        model_id="eleven_turbo_v2_5",
        stability=0.35,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="off",
        note="Чистый русский без U+0301 на turbo_v2_5",
    ),
    VoiceVariant(
        slug="t2_turbo25_toponyms_stab35_spd102",
        label="turbo_v2_5 | stress=toponyms | stab=0.35 | sim=0.75 | speed=1.02",
        model_id="eleven_turbo_v2_5",
        stability=0.35,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="toponyms",
        note="Ударения только на топонимах СПб (финал AutoBuy)",
    ),
    VoiceVariant(
        slug="t3_turbo25_toponyms_stab45_spd100",
        label="turbo_v2_5 | stress=toponyms | stab=0.45 | sim=0.75 | speed=1.00",
        model_id="eleven_turbo_v2_5",
        stability=0.45,
        similarity_boost=0.75,
        speed=1.00,
        stress_mode="toponyms",
        note="Максимально ровная дикция и спокойный темп",
    ),
    VoiceVariant(
        slug="t4_v4turbo_nostress_stab50_spd102",
        label="eleven_v4_turbo | stress=off | stab=0.50 | sim=0.75 | speed=1.02",
        model_id="eleven_v4_turbo",
        stability=0.50,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="off",
        note="Модель v4_turbo без искусственных ударений",
    ),
    VoiceVariant(
        slug="t5_multiv2_toponyms_stab40_spd102",
        label="multilingual_v2 | stress=toponyms | stab=0.40 | sim=0.75 | speed=1.02",
        model_id="eleven_multilingual_v2",
        stability=0.40,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="toponyms",
        note="Самая чистая просодия multilingual_v2 с топонимами",
    ),
    VoiceVariant(
        slug="t6_flash25_nostress_stab40_spd105",
        label="flash_v2_5 | stress=off | stab=0.40 | sim=0.75 | speed=1.05",
        model_id="eleven_flash_v2_5",
        stability=0.40,
        similarity_boost=0.75,
        speed=1.05,
        stress_mode="off",
        note="Минимальная задержка flash_v2_5 без U+0301",
    ),
)

CASTING_CANDIDATES: tuple[CastingCandidate, ...] = (
    CastingCandidate(
        slug="01_marusya_customer_care",
        label="Marusya G – Trusted Customer Care",
        voice_id="sNQyZH8Wfcnv7zh3rHxR",
        source="Библиотека",
        model_id="eleven_turbo_v2_5",
        stability=0.40,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="off",
        note="Библиотека: Marusya G – Trusted Customer Care (создана для поддержки)",
    ),
    CastingCandidate(
        slug="02_polina_ivr_friendly",
        label="Polina - Confident and Friendly",
        voice_id="wUndevsXFk0ArF7vJ61U",
        source="Библиотека",
        model_id="eleven_turbo_v2_5",
        stability=0.40,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="off",
        note="Библиотека: Polina - Confident and Friendly (IVR / колл-центр)",
    ),
    CastingCandidate(
        slug="03_alisa_natural_ru",
        label="Alisa - Natural Russian Female",
        voice_id="t6lBrEl93uCiLR1Lgm8v",
        source="Библиотека",
        model_id="eleven_turbo_v2_5",
        stability=0.40,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="off",
        note="Библиотека: Alisa - Natural Russian Female (23–30 лет, чистый нейтральный русский)",
    ),
    CastingCandidate(
        slug="04_nastya_conversational",
        label="Nastya",
        voice_id="YjESejviApN7SHrbfnA2",
        source="Библиотека",
        model_id="eleven_turbo_v2_5",
        stability=0.40,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="off",
        note="Библиотека: Nastya (#1 популярный разговорный женский RU)",
    ),
    CastingCandidate(
        slug="05_alina_account",
        label="Alina - Calm and Natural",
        voice_id="USJ5Rjf2LwNEcibI3sN4",
        source="Твой аккаунт",
        model_id="eleven_turbo_v2_5",
        stability=0.40,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="off",
        note="Твой аккаунт: Alina - Calm and Natural (для виртуальных ассистентов)",
    ),
    CastingCandidate(
        slug="06_dasha_account",
        label="Dasha - Podcast Host",
        voice_id="sk83Bye6Z8drwXh0KBFz",
        source="Твой аккаунт",
        model_id="eleven_turbo_v2_5",
        stability=0.40,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="off",
        note="Твой аккаунт: Dasha - Podcast Host (21 год, мягкий живой русский)",
    ),
    CastingCandidate(
        slug="07_nataly_account",
        label="Nataly Vershinina - Calm & Friendly",
        voice_id="BE01v3e9mZOvL75SsISY",
        source="Твой аккаунт",
        model_id="eleven_turbo_v2_5",
        stability=0.40,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="off",
        note="Твой аккаунт: Nataly Vershinina - Calm & Friendly",
    ),
    CastingCandidate(
        slug="08_irina_account",
        label="Irina - Soft, Warm and Gentle",
        voice_id="tHvkdDYIKRZSsD8v6JWR",
        source="Твой аккаунт",
        model_id="eleven_turbo_v2_5",
        stability=0.40,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="off",
        note="Твой аккаунт: Irina - Soft, Warm and Gentle",
    ),
    CastingCandidate(
        slug="09_marusya_v4_turbo_nostress",
        label="Marusya G (eleven_v4_turbo)",
        voice_id="sNQyZH8Wfcnv7zh3rHxR",
        source="Библиотека",
        model_id="eleven_v4_turbo",
        stability=0.50,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="off",
        note="Сравнение модели: Marusya G на eleven_v4_turbo (без U+0301)",
    ),
    CastingCandidate(
        slug="10_marusya_multiv2_toponyms",
        label="Marusya G (eleven_multilingual_v2 + топонимы)",
        voice_id="sNQyZH8Wfcnv7zh3rHxR",
        source="Библиотека",
        model_id="eleven_multilingual_v2",
        stability=0.40,
        similarity_boost=0.75,
        speed=1.02,
        stress_mode="toponyms",
        note="Сравнение модели: Marusya G на eleven_multilingual_v2 (ударения только на топонимах)",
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


def _spoken_for_mode(raw_text: str, stress_mode: str) -> str:
    return normalize_for_tts(
        raw_text,
        add_stress=(stress_mode != "off"),
        toponyms_only=(stress_mode == "toponyms"),
        voice6_tuning=False,
        tune_pauses=True,
    )


async def _synth_track(
    sem: asyncio.Semaphore,
    out_dir: Path,
    dsp: BrowserOutboundDSP,
    *,
    api_key: str,
    voice_id: str,
    slug: str,
    label: str,
    source: str,
    model_id: str,
    stability: float,
    similarity_boost: float,
    speed: float,
    stress_mode: str,
    note: str,
) -> dict[str, Any]:
    gap_pcm = b"\x00" * int(16000 * 2 * 0.65)
    async with sem:
        tts = ElevenLabsTTS(
            api_key=api_key,
            voice_id=voice_id,
            model_id=model_id,
            fallback_model_id="",
            stability=stability,
            similarity_boost=similarity_boost,
            speed=speed,
            stress_mode=stress_mode,
            voice6_tuning=False,
            apply_text_normalization="off",
            output_format="pcm_16000",
            optimize_streaming_latency=None,
            first_chunk_timeout_s=8.0,
        )
        combined = bytearray()
        turns_info: list[dict[str, Any]] = []
        prev_raw = ""
        try:
            for idx, item in enumerate(REFERENCE_PHRASES):
                raw_text = item["text"]
                spoken = _spoken_for_mode(raw_text, stress_mode)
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

    out_path = _encode_mono_mp3_or_wav(bytes(combined), out_dir, slug, sample_rate=16000)
    total_dur_s = round(len(combined) / 2.0 / 16000.0, 2)
    ttfbs = [t["ttfb_ms"] for t in turns_info if t["ttfb_ms"] is not None]
    avg_ttfb = round(sum(ttfbs) / len(ttfbs), 1) if ttfbs else None
    print(
        f"[OK] {slug} ({voice_id} | {model_id} | stress={stress_mode}) -> "
        f"{out_path.name} ({total_dur_s}s, avg_ttfb={avg_ttfb}ms, {out_path.stat().st_size} bytes)"
    )
    return {
        "slug": slug,
        "label": label,
        "voice_id": voice_id,
        "source": source,
        "model_id": model_id,
        "stability": stability,
        "similarity_boost": similarity_boost,
        "speed": speed,
        "stress_mode": stress_mode,
        "note": note,
        "status": "ok",
        "audio_file": out_path.name,
        "file_bytes": out_path.stat().st_size,
        "total_duration_s": total_dur_s,
        "avg_ttfb_ms": avg_ttfb,
        "turns": turns_info,
    }


async def run_bench(
    out_dir: Path,
    *,
    mode: str,
    voice_id: str,
    api_key: str,
    concurrency: int = 3,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    dsp = BrowserOutboundDSP(sample_rate=16000)
    sem = asyncio.Semaphore(max(1, concurrency))

    if mode == "casting":
        jobs = [
            {
                "voice_id": c.voice_id,
                "slug": c.slug,
                "label": c.label,
                "source": c.source,
                "model_id": c.model_id,
                "stability": c.stability,
                "similarity_boost": c.similarity_boost,
                "speed": c.speed,
                "stress_mode": c.stress_mode,
                "note": c.note,
            }
            for c in CASTING_CANDIDATES
        ]
    else:
        jobs = [
            {
                "voice_id": voice_id,
                "slug": v.slug,
                "label": v.label,
                "source": "tune",
                "model_id": v.model_id,
                "stability": v.stability,
                "similarity_boost": v.similarity_boost,
                "speed": v.speed,
                "stress_mode": v.stress_mode,
                "note": v.note,
            }
            for v in VARIANTS
        ]

    async def _safe_job(job: dict[str, Any]) -> dict[str, Any]:
        try:
            return await _synth_track(sem, out_dir, dsp, api_key=api_key, **job)
        except Exception as exc:
            print(f"[ERR] {job['slug']} ({job['voice_id']} | {job['model_id']}): {exc}", file=sys.stderr)
            return {
                **job,
                "status": "error",
                "error": str(exc),
                "audio_file": None,
                "file_bytes": 0,
                "total_duration_s": 0.0,
                "avg_ttfb_ms": None,
                "turns": [],
            }

    results = list(await asyncio.gather(*(_safe_job(job) for job in jobs)))

    manifest = {
        "mode": mode,
        "voice_id": voice_id if mode == "tune" else "casting-multi",
        "phrases": [
            {
                **p,
                "spoken_off": _spoken_for_mode(p["text"], "off"),
                "spoken_toponyms": _spoken_for_mode(p["text"], "toponyms"),
            }
            for p in REFERENCE_PHRASES
        ],
        "variants": results,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    title = (
        "# Кастинг нативных русских голосов для Марины (16 kHz)"
        if mode == "casting"
        else f"# Voice A/B Tuning Set (`{voice_id}`, 16 kHz)"
    )
    md_lines = [
        title,
        "",
        "Выберите понравившийся вариант на слух и зафиксируйте `ELEVENLABS_VOICE_ID`, `ELEVENLABS_MODEL_ID`,",
        "`ELEVENLABS_STABILITY`, `ELEVENLABS_SIMILARITY`, `ELEVENLABS_SPEED`, `ELEVENLABS_STRESS_MODE` в `.env`.",
        "",
        "## Варианты",
        "",
        "| Файл | Голос (`voice_id`) | Модель | Stress | Stability | Similarity | Speed | Длит. | Avg TTFB | Комментарий |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for r in results:
        file_col = f"`{r['audio_file']}`" if r.get("audio_file") else f"ERR: `{r.get('error', '')[:45]}`"
        voice_col = f"{r['label']} (`{r['voice_id']}`)" if mode == "casting" else f"`{r['voice_id']}`"
        md_lines.append(
            f"| {file_col} | {voice_col} | `{r['model_id']}` | `{r['stress_mode']}` | "
            f"{r['stability']:.2f} | {r['similarity_boost']:.2f} | {r['speed']:.2f} | "
            f"{r['total_duration_s']}s | {r['avg_ttfb_ms']} ms | {r['note']} |"
        )
    md_lines.extend(["", "## Эталонные фразы (текст в TTS без U+0301 и с `toponyms`)", ""])
    for p in manifest["phrases"]:
        md_lines.append(f"- **{p['stage']}** (`{p['id']}`)")
        md_lines.append(f"  - Текст: `{p['text']}`")
        md_lines.append(f"  - `stress=off`: `{p['spoken_off']}`")
        md_lines.append(f"  - `stress=toponyms`: `{p['spoken_toponyms']}`")
    (out_dir / "README.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Synthesize ElevenLabs native RU casting or A/B tuning samples for Marina.")
    parser.add_argument("--mode", choices=("casting", "tune"), default="tune")
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--voice-id", type=str, default="")
    parser.add_argument("--concurrency", type=int, default=3)
    args = parser.parse_args()

    cfg = AppSettings.from_env(env_file=REPO_ROOT / ".env")
    api_key = cfg.elevenlabs_api_key
    if not api_key:
        print("ERROR: ELEVENLABS_API_KEY is empty in .env / environment", file=sys.stderr)
        return 1
    out_dir = args.out_dir or (CASTING_OUT_DIR if args.mode == "casting" else OUT_DIR)
    voice_id = (args.voice_id or cfg.elevenlabs_voice_id or VOICE6_ID).strip()
    manifest = asyncio.run(
        run_bench(
            out_dir,
            mode=args.mode,
            voice_id=voice_id,
            api_key=api_key,
            concurrency=args.concurrency,
        )
    )
    ok_count = sum(1 for v in manifest["variants"] if v.get("status") == "ok")
    return 0 if ok_count > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
