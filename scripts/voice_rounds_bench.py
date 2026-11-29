#!/usr/bin/env python3
"""AutoBuy-style multi-round ElevenLabs tuning & voting bench for SkyNet Marina (16 kHz MP3, 0 OpenAI cost)."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass
import importlib.util
import json
import math
from pathlib import Path
import re
import shutil
import statistics
import struct
import subprocess
import sys
import time
from typing import Any
import wave

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import AppSettings  # noqa: E402
from voice_core.audio_dsp import BrowserOutboundDSP  # noqa: E402
from voice_core.normalizer import format_russian_prosody_punctuation, normalize_for_tts  # noqa: E402

DEFAULT_SEED = 20261129
POLINA_ID = "wUndevsXFk0ArF7vJ61U"
IRINA_ID = "tHvkdDYIKRZSsD8v6JWR"
OUT_BASE = REPO_ROOT / "docs" / "voice-ab" / "rounds"

FROZEN_PHRASES: tuple[dict[str, str], ...] = (
    {
        "turn": "1",
        "stage": "Приветствие и адрес",
        "text": "Добрый день, я Марина из СкайНэт. Подскажите ваш адрес, проверю подключение.",
    },
    {
        "turn": "2",
        "stage": "Адрес (топоним) и потребности",
        "text": "Комендантский проспект, д. 31, корп. 1 подключён. Сколько человек и устройств обычно в сети?",
    },
    {
        "turn": "3",
        "stage": "Подбор тарифа и вопрос про роутер",
        "text": (
            "Подойдёт Хочу СкайНэт 400, 400 мегабит, хватит для созвонов и фильмов. "
            "Первые 120 дней по 575 рублей в месяц, после акции 1700 помесячно или от 850 по абонементу. "
            "Роутер свой или нужен наш?"
        ),
    },
    {
        "turn": "4",
        "stage": "Закрытие заявки",
        "text": "Заявка SKY-2026-0012 оформлена, мастер завтра 13:00–17:00. Понадобится паспорт, наличные не нужны. До свидания.",
    },
)

R4_SOFT_COMMAS: tuple[str, ...] = (
    "Добрый день, я Марина из СкайНэт, подскажите ваш адрес, проверю подключение.",
    "Комендантский проспект, д. 31, корп. 1 подключён, сколько человек и устройств обычно в сети?",
    (
        "Подойдёт Хочу СкайНэт 400, 400 мегабит, хватит для созвонов и фильмов, "
        "первые 120 дней по 575 рублей в месяц, после акции 1700 помесячно или от 850 по абонементу, "
        "роутер свой или нужен наш?"
    ),
    "Заявка SKY-2026-0012 оформлена, мастер завтра 13:00–17:00, понадобится паспорт, наличные не нужны, до свидания.",
)

R4_DASH_ELLIPSIS: tuple[str, ...] = (
    "Добрый день, я Марина из СкайНэт — подскажите ваш адрес, проверю подключение.",
    "Комендантский проспект, д. 31, корп. 1 подключён… сколько человек и устройств обычно в сети?",
    (
        "Подойдёт Хочу СкайНэт 400, 400 мегабит — хватит для созвонов и фильмов. "
        "Первые 120 дней по 575 рублей в месяц… после акции 1700 помесячно или от 850 по абонементу — "
        "роутер свой или нужен наш?"
    ),
    "Заявка SKY-2026-0012 оформлена — мастер завтра 13:00–17:00. Понадобится паспорт, наличные не нужны… до свидания.",
)

R4_SKYNET_LOWER: tuple[str, ...] = tuple(
    p["text"].replace("СкайНэт", "Скайнэт") for p in FROZEN_PHRASES
)

R4_DASH_SKYNET: tuple[str, ...] = tuple(
    s.replace("СкайНэт", "Скайнэт") for s in R4_DASH_ELLIPSIS
)


@dataclass(frozen=True)
class RoundVariant:
    slug: str
    label: str
    voice_id: str
    voice_name: str
    model_id: str
    stability: float = 0.45
    similarity_boost: float = 0.75
    speed: float = 1.00
    style: float | None = None
    stress_mode: str = "off"  # off | toponyms | all
    apply_text_normalization: str | None = "off"
    use_previous_text: bool = True
    use_previous_request_ids: bool = False
    seed: int | None = DEFAULT_SEED
    leveler_mode: str = "per_phrase_flat"  # per_phrase_flat | soft_400ms
    phrases_override: tuple[str, ...] | None = None
    apply_prosody_formatter: bool = False
    note: str = ""


def _http2_supported() -> bool:
    return importlib.util.find_spec("h2") is not None


def _nearest_v3_stability(val: float) -> float:
    return min((0.0, 0.5, 1.0), key=lambda x: abs(x - val))


def _resolve_stress_flags(stress_mode: str) -> tuple[bool, bool]:
    mode = str(stress_mode or "off").strip().lower()
    if mode == "off":
        return False, False
    if mode == "toponyms":
        return True, True
    if mode == "all":
        return True, False
    raise ValueError(f"Unsupported stress_mode: {stress_mode}")


def _encode_mono_mp3_or_wav(pcm16: bytes, out_path: Path, *, sample_rate: int = 16000) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.suffix.lower() == ".mp3":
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
                    str(out_path),
                ],
                input=pcm16,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=25,
                check=False,
            )
            if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
                return out_path
        except Exception:
            pass
        out_path = out_path.with_suffix(".wav")

    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16)
    return out_path


def _measure_pcm16_16k(pcm16: bytes) -> dict[str, Any]:
    usable = len(pcm16) - (len(pcm16) % 2)
    n = usable // 2
    if n <= 0:
        return {"duration_s": 0.0, "active_rms_dbfs": -96.0, "clips": 0}
    samples = struct.unpack(f"<{n}h", pcm16[:usable])
    clips = sum(1 for s in samples if abs(s) >= 32700)
    win = 320  # 20 ms at 16 kHz
    active_gate_sq = (32768.0 * (10.0 ** (-42.0 / 20.0))) ** 2
    active_sqs: list[float] = []
    for i in range(0, n - win + 1, win):
        fr = samples[i : i + win]
        msq = sum(v * v for v in fr) / win
        if msq > active_gate_sq:
            active_sqs.append(msq)
    mean_sq = (sum(active_sqs) / len(active_sqs)) if active_sqs else (sum(v * v for v in samples) / n)
    rms_db = round(10.0 * math.log10(max(mean_sq / (32768.0 * 32768.0), 1e-10)), 2)
    return {
        "duration_s": round(n / 16000.0, 2),
        "active_rms_dbfs": rms_db,
        "clips": clips,
    }


def _build_request_body(
    cfg: RoundVariant,
    spoken: str,
    prev_text: str,
    prev_req_ids: list[str],
    overrides: dict[str, Any],
) -> dict[str, Any]:
    is_v3 = cfg.model_id.startswith("eleven_v3")
    raw_stab = overrides.get("stability", cfg.stability)
    voice_settings: dict[str, Any] = {
        "stability": _nearest_v3_stability(raw_stab) if is_v3 else raw_stab,
        "similarity_boost": overrides.get("similarity_boost", cfg.similarity_boost),
    }
    if not overrides.get("drop_speed", False):
        voice_settings["speed"] = overrides.get("speed", cfg.speed)
    if cfg.style is not None and not overrides.get("drop_style", False):
        voice_settings["style"] = cfg.style

    body: dict[str, Any] = {
        "text": spoken,
        "model_id": cfg.model_id,
        "language_code": "ru",
        "voice_settings": voice_settings,
    }
    if cfg.seed is not None and not overrides.get("drop_seed", False):
        body["seed"] = cfg.seed
    if cfg.apply_text_normalization is not None and not overrides.get("drop_text_norm", False):
        body["apply_text_normalization"] = cfg.apply_text_normalization
    if (
        cfg.use_previous_text
        and prev_text
        and not is_v3
        and not overrides.get("drop_previous_text", False)
    ):
        body["previous_text"] = prev_text
    if (
        cfg.use_previous_request_ids
        and prev_req_ids
        and not is_v3
        and not overrides.get("drop_prev_req_ids", False)
    ):
        body["previous_request_ids"] = prev_req_ids[-3:]
    return body


def _adapt_overrides_from_error(
    detail: str,
    cfg: RoundVariant,
    overrides: dict[str, Any],
) -> tuple[bool, str]:
    low = detail.lower()
    changed = False
    reasons: list[str] = []
    if ("stability" in low or "0.0, 0.5" in low or "tdot" in low or "creative" in low) and "stability" not in overrides:
        snapped = _nearest_v3_stability(cfg.stability)
        overrides["stability"] = snapped
        changed = True
        reasons.append(f"stability->{snapped}")
    if "seed" in low and not overrides.get("drop_seed"):
        overrides["drop_seed"] = True
        changed = True
        reasons.append("drop_seed")
    if "speed" in low and not overrides.get("drop_speed"):
        overrides["drop_speed"] = True
        changed = True
        reasons.append("drop_speed")
    if "previous_text" in low and not overrides.get("drop_previous_text"):
        overrides["drop_previous_text"] = True
        changed = True
        reasons.append("drop_previous_text")
    if "previous_request_ids" in low and not overrides.get("drop_prev_req_ids"):
        overrides["drop_prev_req_ids"] = True
        changed = True
        reasons.append("drop_prev_req_ids")
    if "apply_text_normalization" in low and not overrides.get("drop_text_norm"):
        overrides["drop_text_norm"] = True
        changed = True
        reasons.append("drop_text_norm")
    if "style" in low and not overrides.get("drop_style"):
        overrides["drop_style"] = True
        changed = True
        reasons.append("drop_style")
    if not changed and cfg.model_id.startswith("eleven_v3") and not overrides.get("_v3_minimal"):
        overrides["_v3_minimal"] = True
        overrides["stability"] = _nearest_v3_stability(cfg.stability)
        overrides["drop_seed"] = True
        overrides["drop_speed"] = True
        changed = True
        reasons.append("v3_minimal_fallback")
    return changed, ",".join(reasons)


async def fetch_subscription(client: httpx.AsyncClient) -> dict[str, Any]:
    try:
        r = await client.get("https://api.elevenlabs.io/v1/user/subscription", timeout=8.0)
        if r.status_code >= 400:
            return {"status": f"http_{r.status_code}"}
        d = r.json()
        return {
            "tier": d.get("tier"),
            "status": d.get("status"),
            "character_count": d.get("character_count"),
            "character_limit": d.get("character_limit"),
        }
    except Exception as exc:
        return {"status": f"err:{exc}"}


async def synthesize_variant(
    client: httpx.AsyncClient,
    cfg: RoundVariant,
    out_mp3: Path,
) -> dict[str, Any]:
    if cfg.phrases_override is not None and len(cfg.phrases_override) != len(FROZEN_PHRASES):
        raise ValueError(f"phrases_override length mismatch for {cfg.slug}")

    add_stress, toponyms_only = _resolve_stress_flags(cfg.stress_mode)
    dsp = BrowserOutboundDSP(sample_rate=16000)
    gap_pcm = b"\x00" * int(16000 * 2 * 0.65)
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{cfg.voice_id}/stream?output_format=pcm_16000"

    buf = bytearray()
    ttfb_list: list[float] = []
    turn_metrics: list[dict[str, Any]] = []
    prev_text = ""
    prev_req_ids: list[str] = []
    overrides: dict[str, Any] = {}
    fallback_notes: list[str] = []
    chars_sent = 0
    effective_body_opts: dict[str, Any] = {}

    for idx, row in enumerate(FROZEN_PHRASES, 1):
        raw_text = cfg.phrases_override[idx - 1] if cfg.phrases_override is not None else row["text"]
        if cfg.apply_prosody_formatter:
            raw_text = format_russian_prosody_punctuation(raw_text)
        spoken = normalize_for_tts(
            raw_text,
            add_stress=add_stress,
            toponyms_only=toponyms_only,
            voice6_tuning=False,
            tune_pauses=cfg.phrases_override is None,
        )
        chars_sent += len(spoken)

        raw_16k = bytearray()
        ttfb_ms: float | None = None
        last_body: dict[str, Any] = {}
        req_id = ""

        for attempt in range(3):
            body = _build_request_body(cfg, spoken, prev_text, prev_req_ids, overrides)
            last_body = body
            t_send = time.perf_counter()
            async with client.stream("POST", url, json=body) as resp:
                if resp.status_code in (400, 422):
                    detail = (await resp.aread()).decode("utf-8", errors="ignore")[:400]
                    can_retry, note = _adapt_overrides_from_error(detail, cfg, overrides)
                    if can_retry and attempt < 2:
                        fallback_notes.append(f"turn{idx}:{note}")
                        continue
                    raise RuntimeError(f"ElevenLabs HTTP {resp.status_code} ({cfg.model_id}): {detail}")
                if resp.status_code >= 400:
                    detail = (await resp.aread()).decode("utf-8", errors="ignore")[:400]
                    raise RuntimeError(f"ElevenLabs HTTP {resp.status_code} ({cfg.model_id}): {detail}")
                req_id = resp.headers.get("request-id", "")
                pending = b""
                async for chunk in resp.aiter_bytes():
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
                    if ttfb_ms is None:
                        ttfb_ms = round((time.perf_counter() - t_send) * 1000.0, 1)
                    raw_16k.extend(data)
                break

        effective_body_opts = {
            "model_id": last_body.get("model_id"),
            "voice_settings": last_body.get("voice_settings"),
            "seed": last_body.get("seed"),
            "apply_text_normalization": last_body.get("apply_text_normalization"),
            "used_previous_text": "previous_text" in last_body,
            "used_previous_request_ids": "previous_request_ids" in last_body,
            "stress_mode": cfg.stress_mode,
            "leveler_mode": cfg.leveler_mode,
        }
        if req_id:
            prev_req_ids.append(req_id)
        prev_text = normalize_for_tts(raw_text, add_stress=False, tune_pauses=True)
        if ttfb_ms is not None:
            ttfb_list.append(ttfb_ms)

        if cfg.leveler_mode == "soft_400ms":
            dsp.reset()
            proc = dsp.process_pcm16(bytes(raw_16k))
        elif cfg.leveler_mode == "per_phrase_flat":
            proc = dsp.process_utterance_flat(bytes(raw_16k))
        else:
            raise ValueError(f"Unsupported leveler_mode: {cfg.leveler_mode}")

        metrics = _measure_pcm16_16k(proc)
        turn_metrics.append({
            "turn": idx,
            "stage": row["stage"],
            "text": raw_text,
            "spoken": spoken,
            "ttfb_ms": ttfb_ms,
            **metrics,
        })
        buf.extend(proc)
        if idx < len(FROZEN_PHRASES):
            buf.extend(gap_pcm)

    out_path = _encode_mono_mp3_or_wav(bytes(buf), out_mp3, sample_rate=16000)
    rms_vals = [t["active_rms_dbfs"] for t in turn_metrics]
    clips = sum(t["clips"] for t in turn_metrics)
    return {
        "status": "ok",
        "slug": cfg.slug,
        "label": cfg.label,
        "voice_id": cfg.voice_id,
        "voice_name": cfg.voice_name,
        "model_id": cfg.model_id,
        "stability": cfg.stability,
        "similarity_boost": cfg.similarity_boost,
        "speed": cfg.speed,
        "stress_mode": cfg.stress_mode,
        "leveler_mode": cfg.leveler_mode,
        "audio_file": out_path.name,
        "audio_path": str(out_path),
        "file_bytes": out_path.stat().st_size,
        "median_ttfb_ms": round(statistics.median(ttfb_list), 1) if ttfb_list else None,
        "total_duration_s": round(len(buf) / 2 / 16000.0, 2),
        "rms_std_db": round(statistics.stdev(rms_vals), 2) if len(rms_vals) > 1 else 0.0,
        "clips": clips,
        "chars_sent": chars_sent,
        "note": cfg.note,
        "fallback_notes": fallback_notes,
        "effective_body_opts": effective_body_opts,
        "config": asdict(cfg),
        "turns": turn_metrics,
    }


def _short_model_tag(model_id: str) -> str:
    return (
        model_id.replace("eleven_", "")
        .replace("multilingual", "multi")
        .replace("_v", "_v")
    )


def build_round1_variants() -> list[RoundVariant]:
    models = (
        ("turbo_v2_5", "eleven_turbo_v2_5", "быстрая разговорная база v2.5"),
        ("v4_turbo", "eleven_v4_turbo", "новая v4 turbo (HQ)"),
        ("v4_full", "eleven_v4", "полная v4 (макс. выразительность)"),
        ("multilingual_v2", "eleven_multilingual_v2", "multilingual_v2 (эталонная русская дикция)"),
    )
    variants: list[RoundVariant] = []
    for idx, (m_tag, model_id, m_note) in enumerate(models, 1):
        variants.append(
            RoundVariant(
                slug=f"R1_P{idx}_polina_{m_tag}",
                label=f"Polina | {model_id}",
                voice_id=POLINA_ID,
                voice_name="Polina",
                model_id=model_id,
                stability=0.45,
                similarity_boost=0.75,
                speed=1.00,
                stress_mode="off",
                note=f"Голос #2 Polina — {m_note} (stab=0.45, speed=1.00)",
            )
        )
    for idx, (m_tag, model_id, m_note) in enumerate(models, 1):
        variants.append(
            RoundVariant(
                slug=f"R1_I{idx}_irina_{m_tag}",
                label=f"Irina | {model_id}",
                voice_id=IRINA_ID,
                voice_name="Irina",
                model_id=model_id,
                stability=0.45,
                similarity_boost=0.75,
                speed=0.95,
                stress_mode="off",
                note=f"Голос #8 Irina — {m_note} (stab=0.45, speed=0.95)",
            )
        )
    return variants


def build_round2_variants(
    voice_id: str,
    voice_name: str,
    models: list[str],
    *,
    speed: float = 1.00,
    similarity: float = 0.75,
) -> list[RoundVariant]:
    stabilities = (0.25, 0.35, 0.45, 0.60)
    variants: list[RoundVariant] = []
    vtag = re.sub(r"[^a-z0-9]+", "", voice_name.lower()) or "voice"
    for b_idx, model_id in enumerate(models):
        branch = chr(65 + b_idx)
        m_tag = _short_model_tag(model_id)
        for idx, stab in enumerate(stabilities, 1):
            stag = f"{int(round(stab * 100)):03d}"
            variants.append(
                RoundVariant(
                    slug=f"R2_{branch}{idx}_{vtag}_{m_tag}_stab{stag}",
                    label=f"{voice_name} | {model_id} | stab={stab:.2f}",
                    voice_id=voice_id,
                    voice_name=voice_name,
                    model_id=model_id,
                    stability=stab,
                    similarity_boost=similarity,
                    speed=speed,
                    stress_mode="off",
                    note=f"Ветка {branch} ({model_id}), stability={stab:.2f}, sim={similarity:.2f}, speed={speed:.2f}",
                )
            )
    return variants


def build_round3_variants(
    voice_id: str,
    voice_name: str,
    models: list[str],
    *,
    stability: float,
    speeds: list[float] | None = None,
) -> list[RoundVariant]:
    vtag = re.sub(r"[^a-z0-9]+", "", voice_name.lower()) or "voice"
    variants: list[RoundVariant] = []
    if len(models) == 1:
        model_id = models[0]
        spd_list = speeds or [0.92, 0.98, 1.05]
        sims = (0.65, 0.75, 0.85)
        idx = 1
        for spd in spd_list:
            spd_tag = f"{int(round(spd * 100)):03d}"
            for sim in sims:
                sim_tag = f"{int(round(sim * 100)):03d}"
                variants.append(
                    RoundVariant(
                        slug=f"R3_{idx}_{vtag}_spd{spd_tag}_sim{sim_tag}",
                        label=f"{voice_name} | {model_id} | spd={spd:.2f} | sim={sim:.2f}",
                        voice_id=voice_id,
                        voice_name=voice_name,
                        model_id=model_id,
                        stability=stability,
                        similarity_boost=sim,
                        speed=spd,
                        stress_mode="off",
                        note=f"Раунд 3: speed={spd:.2f}, similarity_boost={sim:.2f} (stab={stability:.2f})",
                    )
                )
                idx += 1
        return variants

    focused_pairs = (
        (0.90, 0.75, "спокойнее темп"),
        (0.95, 0.65, "якорный темп, мягче тембр"),
        (0.95, 0.85, "якорный темп, плотнее/чётче тембр"),
        (1.02, 0.75, "чуть живее темп"),
    )
    for b_idx, model_id in enumerate(models):
        branch = chr(65 + b_idx)
        m_tag = _short_model_tag(model_id)
        for idx, (spd, sim, desc) in enumerate(focused_pairs, 1):
            spd_tag = f"{int(round(spd * 100)):03d}"
            sim_tag = f"{int(round(sim * 100)):03d}"
            variants.append(
                RoundVariant(
                    slug=f"R3_{branch}{idx}_{vtag}_{m_tag}_spd{spd_tag}_sim{sim_tag}",
                    label=f"{voice_name} | {model_id} | spd={spd:.2f} | sim={sim:.2f}",
                    voice_id=voice_id,
                    voice_name=voice_name,
                    model_id=model_id,
                    stability=stability,
                    similarity_boost=sim,
                    speed=spd,
                    stress_mode="off",
                    note=f"Ветка {branch} ({model_id}), {desc} (stab={stability:.2f})",
                )
            )
    return variants


def build_round4_variants(
    voice_id: str,
    voice_name: str,
    models: list[str],
    *,
    stability: float,
    similarity: float,
    speed: float,
) -> list[RoundVariant]:
    if len(models) == 1:
        model_id = models[0]
        base = dict(
            voice_id=voice_id,
            voice_name=voice_name,
            model_id=model_id,
            stability=stability,
            similarity_boost=similarity,
            speed=speed,
        )
        return [
            RoundVariant(
                slug="R4_1_stress_off_clean",
                label="Ударения: выкл + обычная пунктуация",
                stress_mode="off",
                note="Чистый текст без U+0301, обычные паузы",
                **base,
            ),
            RoundVariant(
                slug="R4_2_stress_toponyms",
                label="Ударения: только топонимы СПб",
                stress_mode="toponyms",
                note="U+0301 только на названиях улиц/пригородов СПб",
                **base,
            ),
            RoundVariant(
                slug="R4_3_toponyms_skynet_lower",
                label="Топонимы + «Скайнэт» (вместо «СкайНэт»)",
                stress_mode="toponyms",
                phrases_override=R4_SKYNET_LOWER,
                note="Проверка более мягкого ударения бренда «Скайнэт»",
                **base,
            ),
            RoundVariant(
                slug="R4_4_punct_soft_commas",
                label="Пунктуация: мягкие запятые (stress=toponyms)",
                stress_mode="toponyms",
                phrases_override=R4_SOFT_COMMAS,
                note="Запятые вместо точек между частями фразы",
                **base,
            ),
            RoundVariant(
                slug="R4_5_punct_dash_ellipsis",
                label="Пунктуация: живые тире и многоточия (stress=toponyms)",
                stress_mode="toponyms",
                phrases_override=R4_DASH_ELLIPSIS,
                note="Живые паузы — и … (как во 2-м финалисте AutoBuy)",
                **base,
            ),
            RoundVariant(
                slug="R4_6_toponyms_req_stitch",
                label="Топонимы + сшивка previous_request_ids",
                stress_mode="toponyms",
                use_previous_text=False,
                use_previous_request_ids=True,
                note="Сшивка интонации по previous_request_ids вместо previous_text",
                **base,
            ),
        ]

    vtag = re.sub(r"[^a-z0-9]+", "", voice_name.lower()) or "voice"
    specs = (
        ("stress_off", "выкл + обычная пунктуация", "off", None, "База R3 (без U+0301)"),
        ("toponyms", "ударения только на топонимах СПб", "toponyms", None, "U+0301 только на топонимах СПб"),
        ("toponyms_skynet", "топонимы + «Скайнэт»", "toponyms", R4_SKYNET_LOWER, "Мягкое произношение бренда «Скайнэт»"),
        ("dash_ellipsis", "топонимы + живые «— / …» + «Скайнэт»", "toponyms", R4_DASH_SKYNET, "Живые паузы — и … + «Скайнэт»"),
    )
    variants: list[RoundVariant] = []
    for b_idx, model_id in enumerate(models):
        branch = chr(65 + b_idx)
        m_tag = _short_model_tag(model_id)
        for idx, (s_tag, title, s_mode, ovr, desc) in enumerate(specs, 1):
            variants.append(
                RoundVariant(
                    slug=f"R4_{branch}{idx}_{vtag}_{m_tag}_{s_tag}",
                    label=f"{voice_name} | {model_id} | {title}",
                    voice_id=voice_id,
                    voice_name=voice_name,
                    model_id=model_id,
                    stability=stability,
                    similarity_boost=similarity,
                    speed=speed,
                    stress_mode=s_mode,
                    phrases_override=ovr,
                    note=f"Ветка {branch} ({model_id}), {desc}",
                )
            )
    return variants


def record_round_favorites(round_id: str, favorites: list[str], feedback: str = "") -> Path:
    fav_path = OUT_BASE / "favorites.json"
    if not fav_path.is_file():
        raise FileNotFoundError(f"Favorites file not found: {fav_path}")
    data = json.loads(fav_path.read_text(encoding="utf-8"))
    round_key = f"round{round_id}"
    if round_key not in data.get("rounds", {}):
        raise KeyError(f"Round {round_key} not found in {fav_path}")
    known_slugs = {v["slug"] for v in data["rounds"][round_key].get("variants", [])}
    unknown = [f for f in favorites if f not in known_slugs]
    if unknown:
        raise ValueError(f"Unknown favorite slugs for {round_key}: {unknown}")
    data["rounds"][round_key]["status"] = "picked"
    data["rounds"][round_key]["favorites"] = favorites
    if feedback:
        data["rounds"][round_key]["feedback"] = feedback
    fav_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return fav_path


def _update_favorites_registry(round_key: str, results: list[dict[str, Any]]) -> Path:
    fav_path = OUT_BASE / "favorites.json"
    if fav_path.is_file():
        data = json.loads(fav_path.read_text(encoding="utf-8"))
    else:
        data = {
            "seed": DEFAULT_SEED,
            "phrases": list(FROZEN_PHRASES),
            "rounds": {},
            "final_shootout": [],
        }
    existing = data.get("rounds", {}).get(round_key, {})
    data.setdefault("rounds", {})[round_key] = {
        "status": existing.get("status") or "awaiting_pick",
        "variants": [
            {
                "slug": r["slug"],
                "label": r["label"],
                "voice_id": r["voice_id"],
                "voice_name": r["voice_name"],
                "model_id": r["model_id"],
                "audio_path": r.get("audio_path"),
                "median_ttfb_ms": r.get("median_ttfb_ms"),
                "total_duration_s": r.get("total_duration_s"),
                "effective_body_opts": r.get("effective_body_opts"),
            }
            for r in results
        ],
        "favorites": existing.get("favorites") or [],
    }
    fav_path.parent.mkdir(parents=True, exist_ok=True)
    fav_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return fav_path


def _write_round_markdown(round_id: str, round_dir: Path, results: list[dict[str, Any]]) -> Path:
    lines = [
        f"# Раунд {round_id} — голосование за голос Марины (16 кГц)",
        "",
        "| Трек | Голос | Модель | Stability | Similarity | Speed | Stress | Длит. | Median TTFB | Комментарий |",
        "|---|---|---|---:|---:|---:|---|---:|---:|---|",
    ]
    for r in results:
        file_col = f"`{r['audio_file']}`" if r.get("status") == "ok" else f"ERR: `{r.get('error', '')[:45]}`"
        lines.append(
            f"| {file_col} | {r['voice_name']} (`{r['voice_id']}`) | `{r['model_id']}` | "
            f"{r['stability']:.2f} | {r['similarity_boost']:.2f} | {r['speed']:.2f} | "
            f"`{r['stress_mode']}` | {r.get('total_duration_s', 0.0)}s | {r.get('median_ttfb_ms')} ms | {r['note']} |"
        )
    lines.extend(["", "## Зафиксированные 4 фразы этого раунда", ""])
    for row in FROZEN_PHRASES:
        lines.append(f"{row['turn']}. **{row['stage']}:** `{row['text']}`")
    md_path = round_dir / "README.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path


async def _run_round_async(args: argparse.Namespace) -> None:
    cfg = AppSettings.from_env(env_file=REPO_ROOT / ".env")
    el_key = cfg.elevenlabs_api_key
    if not el_key:
        raise RuntimeError("ELEVENLABS_API_KEY missing in .env")

    rid = str(args.round).strip()
    if rid == "1":
        variants = build_round1_variants()
    elif rid in ("2", "2b"):
        if not args.voice_id:
            raise SystemExit("--voice-id is required for round 2")
        models = args.models or ["eleven_turbo_v2_5"]
        variants = build_round2_variants(
            args.voice_id.strip(),
            args.voice_name or args.voice_id.strip()[:6],
            models,
            speed=args.speed,
            similarity=args.similarity,
        )
    elif rid == "3":
        if not args.voice_id or not args.models:
            raise SystemExit("--voice-id and --models <model_id...> are required for round 3")
        variants = build_round3_variants(
            args.voice_id.strip(),
            args.voice_name or args.voice_id.strip()[:6],
            args.models,
            stability=args.stability,
            speeds=args.speeds or None,
        )
    elif rid == "4":
        if not args.voice_id or not args.models:
            raise SystemExit("--voice-id and --models <model_id...> are required for round 4")
        variants = build_round4_variants(
            args.voice_id.strip(),
            args.voice_name or args.voice_id.strip()[:6],
            args.models,
            stability=args.stability,
            similarity=args.similarity,
            speed=args.speed,
        )
    else:
        raise ValueError(f"Unsupported round: {rid}")

    round_dir = OUT_BASE / f"round{rid}"
    round_dir.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(max(1, int(args.concurrency)))

    async with httpx.AsyncClient(
        http2=_http2_supported(),
        limits=httpx.Limits(max_connections=4, max_keepalive_connections=2, keepalive_expiry=60.0),
        timeout=httpx.Timeout(connect=5.0, read=25.0, write=6.0, pool=5.0),
        headers={"xi-api-key": el_key, "Content-Type": "application/json"},
        trust_env=False,
    ) as client:
        sub_before = await fetch_subscription(client)
        # Warm up unique voices so live TTFB reflects warm keep-alive performance
        for vid in {v.voice_id for v in variants}:
            try:
                await client.get(f"https://api.elevenlabs.io/v1/voices/{vid}", timeout=5.0)
            except Exception:
                pass

        async def _job(v: RoundVariant) -> dict[str, Any]:
            async with sem:
                out_mp3 = round_dir / f"{v.slug}.mp3"
                try:
                    res = await synthesize_variant(client, v, out_mp3)
                    print(
                        f"OK {v.slug}: voice={v.voice_name} model={v.model_id} "
                        f"ttfb={res['median_ttfb_ms']}ms dur={res['total_duration_s']}s "
                        f"bytes={res['file_bytes']} clips={res['clips']} fallbacks={res['fallback_notes'] or 'none'}"
                    )
                    return res
                except Exception as exc:
                    print(f"ERR {v.slug}: {exc}", file=sys.stderr)
                    return {
                        "status": "error",
                        "error": str(exc),
                        "slug": v.slug,
                        "label": v.label,
                        "voice_id": v.voice_id,
                        "voice_name": v.voice_name,
                        "model_id": v.model_id,
                        "stability": v.stability,
                        "similarity_boost": v.similarity_boost,
                        "speed": v.speed,
                        "stress_mode": v.stress_mode,
                        "audio_file": None,
                        "audio_path": None,
                        "note": v.note,
                    }

        results = list(await asyncio.gather(*(_job(v) for v in variants)))
        sub_after = await fetch_subscription(client)

    report = {
        "round": rid,
        "seed": DEFAULT_SEED,
        "subscription_before": sub_before,
        "subscription_after": sub_after,
        "variants": results,
    }
    report_path = round_dir / f"round{rid}_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path = _write_round_markdown(rid, round_dir, results)
    fav_path = _update_favorites_registry(f"round{rid}", results)
    print(f"REPORT: {report_path}")
    print(f"README: {md_path}")
    print(f"FAVORITES: {fav_path}")


async def build_final_shootout_async(picks: list[str]) -> Path:
    """Assemble final_shootout folder from `roundX:slug` picks plus a soft_400ms DSP check on the last pick."""
    cfg = AppSettings.from_env(env_file=REPO_ROOT / ".env")
    fav_path = OUT_BASE / "favorites.json"
    if not fav_path.is_file():
        raise FileNotFoundError(f"Favorites file not found: {fav_path}")
    data = json.loads(fav_path.read_text(encoding="utf-8"))

    shootout_dir = OUT_BASE / "final_shootout"
    shootout_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    last_match: dict[str, Any] | None = None

    for idx, spec in enumerate(picks, 1):
        if ":" not in spec:
            raise ValueError(f"Invalid pick format {spec!r}; expected roundX:slug")
        round_key, slug = spec.split(":", 1)
        rep_path = OUT_BASE / round_key / f"{round_key}_report.json"
        if not rep_path.is_file():
            raise FileNotFoundError(f"Report not found: {rep_path}")
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
        match = next((v for v in rep.get("variants", []) if v.get("slug") == slug), None)
        if match is None:
            raise KeyError(f"Variant {slug} not found in {rep_path}")
        src_audio = Path(match["audio_path"])
        dest_name = f"FINAL_{idx}_{slug}{src_audio.suffix}"
        dest_path = shootout_dir / dest_name
        shutil.copy2(src_audio, dest_path)
        entries.append({
            "final_file": dest_name,
            "final_audio": str(dest_path),
            "source_round": round_key,
            "source_slug": slug,
            "voice_id": match.get("voice_id"),
            "voice_name": match.get("voice_name"),
            "model_id": match.get("model_id"),
            "median_ttfb_ms": match.get("median_ttfb_ms"),
            "total_duration_s": match.get("total_duration_s"),
            "effective_body_opts": match.get("effective_body_opts"),
            "note": match.get("note"),
        })
        last_match = match

    if last_match and cfg.elevenlabs_api_key and last_match.get("config"):
        raw_cfg = dict(last_match["config"])
        if isinstance(raw_cfg.get("phrases_override"), list):
            raw_cfg["phrases_override"] = tuple(raw_cfg["phrases_override"])
        raw_cfg["slug"] = f"{last_match['slug']}_soft400ms"
        raw_cfg["leveler_mode"] = "soft_400ms"
        raw_cfg["note"] = "Сравнение DSP: потоковый мягкий выравниватель 400 мс вместо flat"
        soft_cfg = RoundVariant(**raw_cfg)
        async with httpx.AsyncClient(
            http2=_http2_supported(),
            timeout=httpx.Timeout(connect=5.0, read=25.0, write=6.0, pool=5.0),
            headers={"xi-api-key": cfg.elevenlabs_api_key, "Content-Type": "application/json"},
            trust_env=False,
        ) as client:
            soft_dest = shootout_dir / f"FINAL_{len(entries) + 1}_{soft_cfg.slug}.mp3"
            soft_res = await synthesize_variant(client, soft_cfg, soft_dest)
            entries.append({
                "final_file": soft_res["audio_file"],
                "final_audio": soft_res["audio_path"],
                "source_round": "shootout_dsp",
                "source_slug": soft_cfg.slug,
                "voice_id": soft_res["voice_id"],
                "voice_name": soft_res["voice_name"],
                "model_id": soft_res["model_id"],
                "median_ttfb_ms": soft_res["median_ttfb_ms"],
                "total_duration_s": soft_res["total_duration_s"],
                "effective_body_opts": soft_res["effective_body_opts"],
                "note": soft_cfg.note,
            })

    data["final_shootout"] = entries
    fav_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (shootout_dir / "shootout_summary.json").write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_lines = [
        "# Финальный шут-аут (Раунд 5) — выбор голоса Марины",
        "",
        "| Файл | Источник | Голос | Модель | Median TTFB | Длит. | Описание |",
        "|---|---|---|---|---:|---:|---|",
    ]
    for e in entries:
        md_lines.append(
            f"| `{e['final_file']}` | `{e['source_round']}:{e['source_slug']}` | {e['voice_name']} | "
            f"`{e['model_id']}` | {e['median_ttfb_ms']} ms | {e['total_duration_s']}s | {e['note']} |"
        )
    (shootout_dir / "README.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"FINAL_SHOOTOUT: {shootout_dir} ({len(entries)} files)")
    return shootout_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="Multi-round ElevenLabs voting bench for SkyNet Marina.")
    parser.add_argument("--round", type=str, default="", help="Round id: 1, 2, 2b, 3, 4")
    parser.add_argument("--voice-id", type=str, default="", help="Target voice_id for rounds 2-4")
    parser.add_argument("--voice-name", type=str, default="", help="Short readable voice name for slugs")
    parser.add_argument("--models", nargs="*", default=[], help="Model IDs for round 2 or single model for rounds 3-4")
    parser.add_argument("--stability", type=float, default=0.45)
    parser.add_argument("--similarity", type=float, default=0.75)
    parser.add_argument("--speed", type=float, default=1.00)
    parser.add_argument("--speeds", nargs="*", type=float, default=[], help="3 speeds for round 3")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--record-favorites-round", type=str, default="")
    parser.add_argument("--favorites", nargs="*", default=[])
    parser.add_argument("--feedback", type=str, default="")
    parser.add_argument("--build-shootout", action="store_true")
    parser.add_argument("--picks", nargs="*", default=[], help="List of roundX:slug for --build-shootout")
    args = parser.parse_args()

    if args.record_favorites_round:
        if not args.favorites:
            raise SystemExit("--favorites required with --record-favorites-round")
        p = record_round_favorites(args.record_favorites_round, args.favorites, args.feedback)
        print(f"RECORDED_FAVORITES round={args.record_favorites_round}: {args.favorites} -> {p}")
    if args.round:
        asyncio.run(_run_round_async(args))
    if args.build_shootout:
        if not args.picks:
            raise SystemExit("--picks required with --build-shootout (e.g. round1:slug1 round4:slug2)")
        asyncio.run(build_final_shootout_async(args.picks))
    if not args.round and not args.record_favorites_round and not args.build_shootout:
        parser.error("Specify --round, --record-favorites-round, or --build-shootout")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
