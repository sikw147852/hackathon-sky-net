"""ElevenLabs voice synthesis, procedural SFX, RMS orb envelopes, and Remotion timeline builder."""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import wave
from typing import Any

import httpx
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from voice_core.normalizer import normalize_for_tts  # noqa: E402

DEMO_DIR = Path(__file__).resolve().parent
CAPTURES_DIR = DEMO_DIR / "public" / "captures"
AUDIO_DIR = CAPTURES_DIR / "audio"
MANIFEST_PATH = CAPTURES_DIR / "capture_manifest.json"
TIMELINE_OUT_PATH = DEMO_DIR / "src" / "generated" / "timeline.json"

FPS = 60
TARGET_MIN_S = 54.0
TARGET_MAX_S = 58.6
HARD_LIMIT_S = 59.4

# Verified ElevenLabs voices:
# - Rostik's own clone (AutoBuy Chief PVC): gBPAjyiqPFnfxuPoQE0p
# - Marina working voice (Irina - Soft, Warm and Gentle): tHvkdDYIKRZSsD8v6JWR
CLIENT_VOICE_ID = "gBPAjyiqPFnfxuPoQE0p"
MARINA_VOICE_ID = "tHvkdDYIKRZSsD8v6JWR"


def find_ffmpeg_binaries() -> tuple[Path, Path]:
    compositor_dir = DEMO_DIR / "node_modules" / "@remotion" / "compositor-darwin-arm64"
    ffmpeg = compositor_dir / "ffmpeg"
    ffprobe = compositor_dir / "ffprobe"
    if ffmpeg.is_file() and ffprobe.is_file():
        return ffmpeg, ffprobe
    found_ffmpeg = next((DEMO_DIR / "node_modules").rglob("ffmpeg"), None)
    found_ffprobe = next((DEMO_DIR / "node_modules").rglob("ffprobe"), None)
    if not found_ffmpeg or not found_ffprobe:
        raise FileNotFoundError("Could not locate Remotion bundled ffmpeg/ffprobe in demo_studio/node_modules")
    return found_ffmpeg, found_ffprobe


def client_spoken_normalize(text: str) -> str:
    """Make numbers, 4K, and phone digits sound crisp & natural in Russian TTS."""
    out = " ".join(str(text or "").split())
    out = re.sub(r"\b4[KК]\b", "четыре ка", out, flags=re.I)
    out = out.replace("16:00", "шестнадцать ноль ноль")
    out = out.replace("3500 рублей", "три тысячи пятьсот рублей")
    out = out.replace("3 500 ₽", "три тысячи пятьсот рублей")
    out = out.replace("32, корпус 1", "тридцать два, корпус один")
    out = out.replace("+7 921 482 19 04", "плюс семь, девятьсот двадцать один, четыреста восемьдесят два, девятнадцать, ноль четыре")
    out = out.replace("921 482 19 04", "девятьсот двадцать один, четыреста восемьдесят два, девятнадцать, ноль четыре")
    out = out.replace("7 из 7", "семь из семи")
    return out


def clean_subtitle_text(text: str) -> str:
    """Keep on-screen Russian subtitles crisp and concise without clipped numbers."""
    return " ".join(str(text or "").split())


def synthesize_elevenlabs_mp3(
    client: httpx.Client,
    api_key: str,
    voice_id: str,
    spoken_text: str,
    *,
    speed: float = 1.08,
    stability: float = 0.48,
    similarity_boost: float = 0.85,
) -> Path:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(
        f"{voice_id}|{speed:.2f}|{stability:.2f}|{spoken_text}".encode("utf-8")
    ).hexdigest()[:16]
    raw_mp3 = AUDIO_DIR / f"tts_{digest}.mp3"
    if raw_mp3.is_file() and raw_mp3.stat().st_size > 1000:
        return raw_mp3

    for model_id in ("eleven_v4_turbo", "eleven_turbo_v2_5"):
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128"
        body = {
            "text": spoken_text,
            "model_id": model_id,
            "language_code": "ru",
            "voice_settings": {
                "stability": stability,
                "similarity_boost": similarity_boost,
                "speed": speed,
            },
        }
        resp = client.post(
            url,
            headers={"xi-api-key": api_key, "Content-Type": "application/json"},
            json=body,
        )
        if resp.status_code == 200 and len(resp.content) > 500:
            raw_mp3.write_bytes(resp.content)
            return raw_mp3
        if resp.status_code in (400, 422) and model_id == "eleven_v4_turbo":
            continue
        raise RuntimeError(f"ElevenLabs error HTTP {resp.status_code} ({model_id}): {resp.text[:220]}")
    raise RuntimeError("ElevenLabs synthesis failed for both models")


def _ffmpeg_env(bin_path: Path) -> dict[str, str]:
    env = dict(os.environ)
    lib_dir = str(bin_path.parent)
    prev = env.get("DYLD_LIBRARY_PATH", "")
    env["DYLD_LIBRARY_PATH"] = f"{lib_dir}:{prev}" if prev else lib_dir
    return env


def probe_duration(ffprobe: Path, audio_path: Path) -> float:
    out = subprocess.check_output(
        [
            str(ffprobe),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(audio_path),
        ],
        text=True,
        env=_ffmpeg_env(ffprobe),
    ).strip()
    return float(out)


def _decode_mono_samples(ffmpeg: Path, src: Path, sr: int) -> list[int]:
    wav_bytes = subprocess.check_output(
        [str(ffmpeg), "-v", "error", "-i", str(src), "-f", "wav", "-ac", "1", "-ar", str(sr), "pipe:1"],
        env=_ffmpeg_env(ffmpeg),
    )
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        pcm = wf.readframes(wf.getnframes())
    n = len(pcm) // 2
    if n == 0:
        raise RuntimeError(f"Empty audio decoded from {src}")
    return list(struct.unpack(f"<{n}h", pcm))


def trim_silence(ffmpeg: Path, src: Path, dst: Path) -> None:
    sr = 44100
    samples = _decode_mono_samples(ffmpeg, src, sr)
    n = len(samples)
    thresh = 240  # ~-42 dBFS
    win = int(0.01 * sr)  # 10ms window
    start_idx = 0
    for i in range(0, n, win):
        if max((abs(s) for s in samples[i : i + win]), default=0) > thresh:
            start_idx = max(0, i - int(0.015 * sr))
            break
    end_idx = n
    for i in range(n - win, start_idx, -win):
        if max((abs(s) for s in samples[i : i + win]), default=0) > thresh:
            end_idx = min(n, i + win + int(0.03 * sr))
            break
    trimmed = samples[start_idx:end_idx] if end_idx > start_idx else samples

    # Collapse internal silence runs > 160ms down to 110ms with 15ms crossfades
    max_sil_wins = 16  # 160ms
    keep_sil_wins = 11  # 110ms
    xfade_n = int(0.015 * sr)
    chunks: list[int] = []
    win_flags = [
        max((abs(s) for s in trimmed[i : i + win]), default=0) > thresh
        for i in range(0, len(trimmed), win)
    ]
    w_idx = 0
    while w_idx < len(win_flags):
        if win_flags[w_idx]:
            s0 = w_idx * win
            s1 = min(len(trimmed), (w_idx + 1) * win)
            chunks.extend(trimmed[s0:s1])
            w_idx += 1
        else:
            run_start = w_idx
            while w_idx < len(win_flags) and not win_flags[w_idx]:
                w_idx += 1
            run_len = w_idx - run_start
            if run_len <= max_sil_wins:
                s0 = run_start * win
                s1 = min(len(trimmed), w_idx * win)
                chunks.extend(trimmed[s0:s1])
            else:
                half = keep_sil_wins // 2
                head_s0 = run_start * win
                head_s1 = min(len(trimmed), (run_start + half) * win)
                tail_s0 = max(0, (w_idx - (keep_sil_wins - half)) * win)
                tail_s1 = min(len(trimmed), w_idx * win)
                head = trimmed[head_s0:head_s1]
                tail = trimmed[tail_s0:tail_s1]
                # Smooth crossfade across join
                join_n = min(xfade_n, len(head), len(tail))
                if join_n > 0:
                    for k in range(join_n):
                        alpha = k / join_n
                        head[-join_n + k] = int(head[-join_n + k] * (1.0 - alpha) + tail[k] * alpha)
                    chunks.extend(head)
                    chunks.extend(tail[join_n:])
                else:
                    chunks.extend(head)
                    chunks.extend(tail)
    trimmed = chunks if chunks else trimmed

    # Apply 10ms fade-in/out and 30ms tail pad
    fade_n = min(len(trimmed) // 4, int(0.010 * sr))
    for k in range(fade_n):
        trimmed[k] = int(trimmed[k] * (k / max(1, fade_n)))
        trimmed[-1 - k] = int(trimmed[-1 - k] * (k / max(1, fade_n)))
    trimmed.extend([0] * int(0.03 * sr))
    out_pcm = struct.pack(f"<{len(trimmed)}h", *trimmed)
    subprocess.run(
        [
            str(ffmpeg),
            "-y",
            "-v",
            "error",
            "-f",
            "s16le",
            "-ar",
            str(sr),
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(dst),
        ],
        input=out_pcm,
        check=True,
        env=_ffmpeg_env(ffmpeg),
    )


def apply_tempo(ffmpeg: Path, src: Path, dst: Path, tempo: float) -> None:
    subprocess.run(
        [
            str(ffmpeg),
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-af",
            f"atempo={tempo:.4f}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(dst),
        ],
        check=True,
        env=_ffmpeg_env(ffmpeg),
    )


def compute_rms_envelope(ffmpeg: Path, audio_path: Path, fps: int) -> list[float]:
    samples = _decode_mono_samples(ffmpeg, audio_path, 16000)
    sample_count = len(samples)
    samples_per_frame = max(1, int(round(16000 / fps)))
    raw_env: list[float] = []
    for i in range(0, sample_count, samples_per_frame):
        chunk = samples[i : i + samples_per_frame]
        if not chunk:
            continue
        rms = math.sqrt(sum(s * s for s in chunk) / len(chunk)) / 32768.0
        raw_env.append(rms)

    if not raw_env:
        return [0.0]
    peak = max(raw_env) or 1.0
    # Gentle exponential smoothing + normalization for organic silk wave motion
    smoothed: list[float] = []
    cur = 0.0
    for val in raw_env:
        norm = min(1.0, (val / peak) ** 0.72 * 1.05)
        cur = cur * 0.42 + norm * 0.58
        smoothed.append(round(cur, 3))
    return smoothed


def write_wav_mono(path: Path, samples: list[float], sample_rate: int = 44100) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        packed = bytearray()
        for s in samples:
            v = max(-1.0, min(1.0, s))
            packed.extend(struct.pack("<h", int(v * 32767)))
        wf.writeframes(bytes(packed))


def generate_procedural_sfx() -> dict[str, str]:
    sr = 44100

    # 1. Warm airy light-studio ambient chord pad (C major 9th gentle shimmer, 62s)
    bed_dur = 62.0
    bed_n = int(bed_dur * sr)
    freqs = [130.81, 196.00, 246.94, 293.66, 329.63]  # C3, G3, B3, D4, E4
    amps = [0.24, 0.18, 0.12, 0.11, 0.09]
    bed_samples: list[float] = []
    for i in range(bed_n):
        t = i / sr
        env = 1.0
        if t < 1.2:
            env = t / 1.2
        elif t > bed_dur - 1.8:
            env = max(0.0, (bed_dur - t) / 1.8)
        lfo = 0.86 + 0.14 * math.sin(2 * math.pi * 0.11 * t)
        val = 0.0
        for idx, (f, a) in enumerate(zip(freqs, amps)):
            detune = 1.0 + 0.0014 * math.sin(2 * math.pi * (0.07 + idx * 0.02) * t)
            val += a * math.sin(2 * math.pi * f * detune * t + idx * 0.7)
        bed_samples.append(val * env * lfo * 0.42)
    write_wav_mono(AUDIO_DIR / "ambient_bed.wav", bed_samples, sr)

    # 2. Soft airy whoosh (0.34s)
    w_dur = 0.34
    w_n = int(w_dur * sr)
    w_samples: list[float] = []
    lp = 0.0
    seed = 1234567
    for i in range(w_n):
        t = i / sr
        u = t / w_dur
        env = math.sin(math.pi * u) ** 1.7
        seed = (1103515245 * seed + 12345) & 0x7FFFFFFF
        noise = (seed / 0x3FFFFFFF) - 1.0
        lp = lp * 0.90 + noise * 0.10
        sweep = math.sin(2 * math.pi * (160 + 260 * math.sin(math.pi * u)) * t) * 0.25
        w_samples.append((lp * 0.85 + sweep) * env * 0.45)
    write_wav_mono(AUDIO_DIR / "sfx_whoosh.wav", w_samples, sr)

    # 3. Crisp muted glass tap (0.065s)
    c_dur = 0.065
    c_n = int(c_dur * sr)
    c_samples: list[float] = []
    for i in range(c_n):
        t = i / sr
        env = math.exp(-t * 95.0)
        tone = math.sin(2 * math.pi * 1180 * math.exp(-t * 14.0) * t) + 0.35 * math.sin(2 * math.pi * 2420 * t)
        c_samples.append(tone * env * 0.42)
    write_wav_mono(AUDIO_DIR / "sfx_click.wav", c_samples, sr)

    # 4. Bright gentle major-third chime for SKY-... ticket (0.60s)
    ch_dur = 0.60
    ch_n = int(ch_dur * sr)
    ch_samples: list[float] = []
    for i in range(ch_n):
        t = i / sr
        n1 = math.sin(2 * math.pi * 783.99 * t) * math.exp(-t * 6.5) * (1.0 - math.exp(-t * 140.0))
        t2 = max(0.0, t - 0.085)
        n2 = (
            math.sin(2 * math.pi * 1046.50 * t2) * math.exp(-t2 * 5.2) * (1.0 - math.exp(-t2 * 140.0))
            if t >= 0.085
            else 0.0
        )
        ch_samples.append((n1 * 0.55 + n2 * 0.65) * 0.48)
    write_wav_mono(AUDIO_DIR / "sfx_chime.wav", ch_samples, sr)

    # 5. Soft warm amber alert double-tone for CHK-... reset (0.36s)
    al_dur = 0.36
    al_n = int(al_dur * sr)
    al_samples: list[float] = []
    for i in range(al_n):
        t = i / sr
        p1 = math.sin(2 * math.pi * 659.25 * t) * math.exp(-t * 16.0) * (1.0 - math.exp(-t * 150.0))
        t2 = max(0.0, t - 0.13)
        p2 = (
            math.sin(2 * math.pi * 523.25 * t2) * math.exp(-t2 * 13.0) * (1.0 - math.exp(-t2 * 150.0))
            if t >= 0.13
            else 0.0
        )
        al_samples.append((p1 * 0.52 + p2 * 0.58) * 0.45)
    write_wav_mono(AUDIO_DIR / "sfx_alert.wav", al_samples, sr)

    return {
        "ambient": "captures/audio/ambient_bed.wav",
        "whoosh": "captures/audio/sfx_whoosh.wav",
        "click": "captures/audio/sfx_click.wav",
        "chime": "captures/audio/sfx_chime.wav",
        "alert": "captures/audio/sfx_alert.wav",
    }


def norm_center(box: dict[str, float], vw: float = 1440.0, vh: float = 900.0, scroll_y: float = 0.0) -> tuple[float, float]:
    cx = (box["x"] + box["w"] / 2.0) / vw
    cy = (box["y"] + box["h"] / 2.0 - scroll_y) / vh
    return round(cx, 4), round(cy, 4)


def main() -> int:
    load_dotenv(ROOT_DIR / ".env")
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ELEVENLABS_API_KEY is missing from .env")
    if not MANIFEST_PATH.is_file():
        raise FileNotFoundError(f"Missing capture manifest: {MANIFEST_PATH}")

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    ffmpeg, ffprobe = find_ffmpeg_binaries()
    print(f"[audio] Using ffmpeg={ffmpeg.name}, ffprobe={ffprobe.name}")

    sfx = generate_procedural_sfx()
    print("[audio] Generated procedural SFX & ambient pad")

    sky_ticket = manifest["act1"]["ticket_id"]
    chk_ticket = manifest["act2"]["ticket_id"]

    # Crisp 12-beat commercial voiceover edit synced to REAL captured UI states
    raw_cues: list[dict[str, Any]] = [
        # Act 1: Natural 5-step consultative flow -> real SKY-...
        {
            "act": 1,
            "id": "s1_a1",
            "who": "agent",
            "spoken_override": "Здравствуйте! Это оператор СкайНэт. Назовите улицу и номер дома.",
            "subtitle": "Здравствуйте! Это оператор SkyNet. Назовите улицу и номер дома.",
            "image": "captures/s1_a1.png",
            "focus": "orb_center",
            "callout": None,
            "orb_mode": "voice",
            "highlight": None,
            "gap_after_s": 0.12,
        },
        {
            "act": 1,
            "id": "s1_u2",
            "who": "client",
            "spoken_override": "Комендантский проспект, тридцать два, корпус один.",
            "subtitle": "Комендантский проспект, 32, корпус 1.",
            "image": "captures/s1_u2.png",
            "focus": "orb",
            "callout": {"text": "Живой запрос адреса и задач", "tone": "accent", "corner": "top-right"},
            "orb_mode": "voice",
            "highlight": None,
            "gap_after_s": 0.12,
        },
        {
            "act": 1,
            "id": "s1_a2",
            "who": "agent",
            "spoken_override": "Дом подключён! Сколько человек дома и для чего нужен интернет?",
            "subtitle": "Дом подключён! Сколько человек дома и для чего нужен интернет?",
            "image": "captures/s1_a2.png",
            "focus": "flags",
            "callout": {"text": "27 580 адресов СПб и ЛО · Оптика есть", "tone": "accent", "corner": "top-left"},
            "orb_mode": "voice",
            "highlight": "scenarioFlags",
            "gap_after_s": 0.12,
        },
        {
            "act": 1,
            "id": "s1_u3",
            "who": "client",
            "spoken_override": "Работаем вдвоём на удалёнке, созвоны и фильмы в четыре ка.",
            "subtitle": "Работаем вдвоём на удалёнке, постоянные созвоны и 4K.",
            "image": "captures/s1_u3.png",
            "focus": "orb",
            "callout": {"text": "Подбор скорости по нагрузке семьи", "tone": "accent", "corner": "top-right"},
            "orb_mode": "voice",
            "highlight": None,
            "gap_after_s": 0.12,
        },
        {
            "act": 1,
            "id": "s1_a3",
            "who": "agent",
            "spoken_override": "Хочу СкайНэт 400: 120 дней по 575 рублей, затем 1700 или от 850 по абонементу. Роутер свой?",
            "subtitle": "Хочу СкайНэт 400: 575 ₽ (120 дн.), далее 1 700 ₽ или от 850 ₽ аб. Роутер свой?",
            "image": "captures/s1_a3.png",
            "focus": "tariff",
            "callout": {"text": "Цена сейчас и после акции · 0 галлюцинаций", "tone": "accent", "corner": "top-left"},
            "orb_mode": "voice",
            "highlight": "tariffMatch",
            "gap_after_s": 0.12,
        },
        {
            "act": 1,
            "id": "s1_u4",
            "who": "client",
            "spoken_override": "Роутер старенький — добавляйте ваш гигабитный за три пятьсот, оформляем!",
            "subtitle": "Роутер старенький — добавляйте ваш гигабитный за 3 500 ₽, оформляем!",
            "image": "captures/s1_u4.png",
            "focus": "wide_dialogue",
            "callout": {"text": "Гигабитный роутер · Настройка бесплатно", "tone": "accent", "corner": "top-right"},
            "orb_mode": "voice",
            "highlight": None,
            "gap_after_s": 0.12,
        },
        {
            "act": 1,
            "id": "s1_a4",
            "who": "agent",
            "spoken_override": "Добавила, к оплате 5800. Назовите имя, квартиру и время визита.",
            "subtitle": "Добавила, к оплате 5 800 ₽. Назовите имя, квартиру и время визита.",
            "image": "captures/s1_a4.png",
            "focus": "manager_preview",
            "callout": {"text": "Прозрачный итог к оплате и сбор контактов", "tone": "accent", "corner": "top-left"},
            "orb_mode": "voice",
            "highlight": None,
            "gap_after_s": 0.12,
        },
        {
            "act": 1,
            "id": "s1_u5",
            "who": "client",
            "spoken_override": "Ростислав Курский, четвёртый этаж, сто шестьдесят первая, завтра в шестнадцать ноль ноль.",
            "subtitle": "Ростислав Курский, 4-й этаж, кв. 161, завтра в 16:00.",
            "image": "captures/s1_u5.png",
            "focus": "orb",
            "callout": {"text": "Конкретный слот визита · завтра в 16:00", "tone": "accent", "corner": "top-right"},
            "orb_mode": "voice",
            "highlight": None,
            "gap_after_s": 0.12,
        },
        {
            "act": 1,
            "id": "s1_a5",
            "who": "agent",
            "spoken_override": "Заявка оформлена, мастер завтра с 13 до 17. Нужен только паспорт.",
            "subtitle": f"Заявка {sky_ticket} оформлена, мастер завтра 13:00–17:00. Нужен только паспорт.",
            "image": "captures/s1_final.png",
            "focus": "manager_sky",
            "callout": {"text": f"Готовая заявка {sky_ticket} · Аудит 100/100", "tone": "success", "corner": "top-left"},
            "orb_mode": "success",
            "highlight": "managerCard",
            "gap_after_s": 0.45,
        },
        # Act 2: Address correction safety -> CHK-...
        {
            "act": 2,
            "id": "s2_u2_corps",
            "who": "client",
            "spoken_override": "Ой, секунду — я переезжаю во второй корпус!",
            "subtitle": "Ой, секунду — я переезжаю во второй корпус!",
            "image": "captures/s2_u2_corps.png",
            "focus": "orb_act2",
            "callout": {"text": "Смена корпуса → защита от ложной заявки", "tone": "warn", "corner": "top-right"},
            "orb_mode": "calm_warn",
            "highlight": None,
            "gap_after_s": 0.12,
        },
        {
            "act": 2,
            "id": "s2_chk_final",
            "who": "agent",
            "spoken_override": "Второго корпуса нет в базе — адрес сбросила и оформила проверку.",
            "subtitle": f"Второго корпуса нет в базе — оформила проверку {chk_ticket}.",
            "image": "captures/s2_final.png",
            "focus": "manager_chk",
            "callout": {"text": f"Жёсткий сброс адреса → проверка {chk_ticket}", "tone": "warn", "corner": "top-left"},
            "orb_mode": "calm_warn",
            "highlight": "managerCard",
            "gap_after_s": 0.40,
        },
        # Act 3: 6-block Product Analytics Dashboard
        {
            "act": 3,
            "id": "s3_analytics",
            "who": "client",
            "spoken_override": "Аналитика пилота, спрос по районам и контроль качества работают в реальном времени.",
            "subtitle": "Аналитика пилота, спрос по районам и контроль качества работают в реальном времени.",
            "image": "captures/s3_analytics_full.png",
            "focus": "analytics",
            "callout": {"text": "Телеметрия пилота · Спрос СПб/ЛО · Контроль качества", "tone": "accent", "corner": "top-right"},
            "orb_mode": "voice",
            "highlight": None,
            "gap_after_s": 0.30,
        },
    ]

    # Synthesize & trim all speech clips
    with httpx.Client(trust_env=False, timeout=45.0) as client:
        for cue in raw_cues:
            if cue["who"] == "agent":
                voice_id = MARINA_VOICE_ID
                spoken = normalize_for_tts(cue["spoken_override"], toponyms_only=True, tune_pauses=True)
                base_speed = 1.12
            else:
                voice_id = CLIENT_VOICE_ID
                spoken = client_spoken_normalize(cue["spoken_override"])
                base_speed = 1.12

            raw_mp3 = synthesize_elevenlabs_mp3(
                client, api_key, voice_id, spoken, speed=base_speed, stability=0.48, similarity_boost=0.85
            )
            trimmed_mp3 = AUDIO_DIR / f"trim_{cue['id']}.mp3"
            trim_silence(ffmpeg, raw_mp3, trimmed_mp3)
            dur = probe_duration(ffprobe, trimmed_mp3)
            cue["trimmed_mp3"] = trimmed_mp3
            cue["final_mp3"] = trimmed_mp3
            cue["dur_s"] = dur
            print(f"[audio] Synthesized {cue['id']:14s} ({cue['who']:6s}) -> {dur:.2f}s | {spoken[:65]}")

    # Timing structure:
    intro_s = 1.60
    click_lead_s = 0.70
    act2_trans_s = 0.35
    act3_click_s = 0.65
    outro_s = 2.50
    overhead_s = intro_s + click_lead_s + act2_trans_s + act3_click_s + outro_s
    gaps_s = sum(c["gap_after_s"] for c in raw_cues)
    speech_sum_s = sum(c["dur_s"] for c in raw_cues)
    total_raw_s = overhead_s + gaps_s + speech_sum_s
    print(f"[audio] Raw timeline: speech={speech_sum_s:.2f}s, gaps={gaps_s:.2f}s, overhead={overhead_s:.2f}s => total={total_raw_s:.2f}s")

    # Fit smoothly inside [TARGET_MIN_S, TARGET_MAX_S]
    if total_raw_s > TARGET_MAX_S:
        # First slightly tighten inter-turn breaths, then apply uniform gentle pitch-preserving atempo
        for c in raw_cues:
            if c["gap_after_s"] < 0.3:
                c["gap_after_s"] = 0.12
        gaps_s = sum(c["gap_after_s"] for c in raw_cues)
        avail_speech_s = TARGET_MAX_S - overhead_s - gaps_s
        tempo = min(1.22, max(1.02, speech_sum_s / max(10.0, avail_speech_s)))
        print(f"[audio] Applying gentle pitch-preserving atempo={tempo:.3f}x to fit <= {TARGET_MAX_S}s")
        for c in raw_cues:
            paced = AUDIO_DIR / f"paced_{c['id']}.mp3"
            apply_tempo(ffmpeg, c["trimmed_mp3"], paced, tempo)
            c["final_mp3"] = paced
            c["dur_s"] = probe_duration(ffprobe, paced)
    elif total_raw_s < TARGET_MIN_S:
        # Breathe slightly more on key moments if under minimum
        extra = (TARGET_MIN_S - total_raw_s) / max(1, len(raw_cues))
        for c in raw_cues:
            c["gap_after_s"] += min(0.2, extra)

    # Assemble frame-accurate timeline at 60 fps
    cursor_s = intro_s + click_lead_s
    intro_end_frame = round(intro_s * FPS)
    call_click_frame = round((intro_s + 0.45) * FPS)

    beats: list[dict[str, Any]] = []
    sfx_events: list[dict[str, Any]] = [
        {"frame": intro_end_frame - 8, "file": sfx["whoosh"], "volume": 0.28},
        {"frame": call_click_frame, "file": sfx["click"], "volume": 0.42},
    ]

    act_bounds: dict[int, dict[str, int]] = {}
    sky_frame = 0
    chk_frame = 0

    for idx, c in enumerate(raw_cues):
        if idx > 0 and c["act"] == 2 and raw_cues[idx - 1]["act"] == 1:
            sfx_events.append({"frame": round(cursor_s * FPS), "file": sfx["whoosh"], "volume": 0.28})
            cursor_s += act2_trans_s
        if idx > 0 and c["act"] == 3 and raw_cues[idx - 1]["act"] == 2:
            # Click Открыть аналитику ->
            click_f = round((cursor_s + 0.38) * FPS)
            sfx_events.append({"frame": click_f, "file": sfx["click"], "volume": 0.42})
            sfx_events.append({"frame": click_f + 6, "file": sfx["whoosh"], "volume": 0.26})
            cursor_s += act3_click_s

        start_f = round(cursor_s * FPS)
        dur_frames = max(1, round(c["dur_s"] * FPS))
        end_f = start_f + dur_frames

        if c["act"] not in act_bounds:
            act_bounds[c["act"]] = {"startFrame": start_f, "endFrame": end_f}
        else:
            act_bounds[c["act"]]["endFrame"] = end_f

        if c["focus"] == "manager_sky":
            sky_frame = start_f + 12
            sfx_events.append({"frame": sky_frame, "file": sfx["chime"], "volume": 0.36})
        if c["focus"] == "manager_chk":
            chk_frame = start_f + 8
            sfx_events.append({"frame": chk_frame, "file": sfx["alert"], "volume": 0.34})

        env = compute_rms_envelope(ffmpeg, c["final_mp3"], FPS)
        rel_audio = f"captures/audio/{c['final_mp3'].name}"
        img_full_path = DEMO_DIR / "public" / c["image"]
        # Match exact captured #orbCanvas vertical position (y=83.11 for doc_h<=1180, y=120.98 for doc_h>1180)
        from PIL import Image as _PILImage  # lazy import
        with _PILImage.open(img_full_path) as _im:
            img_doc_h = _im.height // int(manifest.get("deviceScaleFactor", 2))
        beat_orb_box = (
            manifest["act1"]["active_boxes"]["orbCanvas"]
            if img_doc_h <= 1180
            else manifest["act1"]["final_boxes"]["orbCanvas"]
        )
        beats.append({
            "act": c["act"],
            "id": c["id"],
            "who": c["who"],
            "subtitle": c["subtitle"],
            "image": c["image"],
            "orbBox": beat_orb_box,
            "audioFile": rel_audio,
            "startFrame": start_f,
            "endFrame": end_f,
            "envelope": env,
            "focus": c["focus"],
            "callout": c["callout"],
            "orbMode": c["orb_mode"],
            "highlight": c["highlight"],
        })
        cursor_s += c["dur_s"] + c["gap_after_s"]

    outro_start_frame = round(cursor_s * FPS)
    sfx_events.append({"frame": outro_start_frame - 6, "file": sfx["whoosh"], "volume": 0.24})
    total_frames = round((cursor_s + outro_s) * FPS)
    total_s = total_frames / FPS
    if total_s > HARD_LIMIT_S:
        raise RuntimeError(f"Total video duration {total_s:.2f}s exceeded hard limit {HARD_LIMIT_S}s")

    # Build camera, pageScrollY, and cursor keyframes using REAL captured DOM geometry
    vw, vh = 1440.0, 900.0
    idle_boxes = manifest["act1"]["idle_boxes"]
    act1_boxes = manifest["act1"]["final_boxes"]
    act2_boxes = manifest["act2"]["boxes"]
    doc1_h = act1_boxes.get("_document", {}).get("h", 1080)
    doc2_h = act2_boxes.get("_document", {}).get("h", 1080)
    an_full_h = manifest["act3"]["fullHeight"] or 1500

    # Safe scroll offsets so bottom ManagerCard + AnalyticsPulse fit cleanly inside 1440x900
    mgr_scroll_y_1 = max(0.0, round(min(doc1_h - vh, act1_boxes["managerCard"]["y"] - 240.0), 1))
    mgr_scroll_y_2 = max(0.0, round(min(doc2_h - vh, act2_boxes["managerCard"]["y"] - 220.0), 1))
    an_scroll_max = max(0.0, round(an_full_h - vh, 1))

    btn_call = idle_boxes["btnLiveCall"]
    btn_an = act2_boxes.get("btnOpenAnalytics") or act1_boxes.get("btnOpenAnalytics")

    # Coordinates for key UI zones
    orb_c = norm_center(act1_boxes["orbCanvas"], vw, vh, 0)
    voice_c = norm_center(act1_boxes["voiceCard"], vw, vh, 0)
    flags_c = norm_center(act1_boxes["scenarioFlags"], vw, vh, 0)
    tariff_c = norm_center(act1_boxes["tariffMatch"], vw, vh, 0)
    mgr1_c = norm_center(act1_boxes["managerCard"], vw, vh, mgr_scroll_y_1)
    mgr2_c = norm_center(act2_boxes["managerCard"], vw, vh, mgr_scroll_y_2)

    camera_keyframes: list[dict[str, Any]] = [
        {"frame": 0, "zoom": 0.94, "focusX": 0.5, "focusY": 0.48, "rotateX": 5.5, "rotateY": -4.0},
        {"frame": intro_end_frame + 12, "zoom": 1.0, "focusX": 0.5, "focusY": 0.49, "rotateX": 1.8, "rotateY": -1.2},
        {"frame": call_click_frame + 16, "zoom": 1.06, "focusX": 0.42, "focusY": 0.46, "rotateX": 1.4, "rotateY": 1.8},
    ]

    page_scroll_keyframes: list[dict[str, Any]] = [
        {"frame": 0, "scrollY": 0},
    ]

    for b in beats:
        f = b["startFrame"]
        foc = b["focus"]
        if foc == "orb_center":
            camera_keyframes.append({"frame": f + 18, "zoom": 1.32, "focusX": voice_c[0], "focusY": voice_c[1] + 0.02, "rotateX": 1.6, "rotateY": 2.4})
        elif foc == "orb":
            if b["id"] == "s1_u5":
                page_scroll_keyframes.append({"frame": f - 4, "scrollY": mgr_scroll_y_1})
                page_scroll_keyframes.append({"frame": f + 18, "scrollY": 0})
            camera_keyframes.append({"frame": f + 18, "zoom": 1.28, "focusX": voice_c[0] + 0.02, "focusY": voice_c[1] + 0.03, "rotateX": 1.4, "rotateY": 2.0})
        elif foc == "flags":
            camera_keyframes.append({"frame": f + 20, "zoom": 1.26, "focusX": 0.60, "focusY": 0.28, "rotateX": 1.5, "rotateY": -2.2})
        elif foc == "tariff":
            camera_keyframes.append({"frame": f + 22, "zoom": 1.26, "focusX": 0.58, "focusY": 0.56, "rotateX": 1.4, "rotateY": -2.0})
        elif foc == "wide_dialogue":
            camera_keyframes.append({"frame": f + 20, "zoom": 1.08, "focusX": 0.50, "focusY": 0.48, "rotateX": 1.0, "rotateY": 0.5})
        elif foc == "manager_preview":
            page_scroll_keyframes.append({"frame": f, "scrollY": 0})
            page_scroll_keyframes.append({"frame": f + 26, "scrollY": mgr_scroll_y_1})
            camera_keyframes.append({"frame": f + 28, "zoom": 1.18, "focusX": 0.50, "focusY": mgr1_c[1] + 0.02, "rotateX": 1.8, "rotateY": -1.0})
        elif foc == "manager_sky":
            page_scroll_keyframes.append({"frame": f - 2, "scrollY": 0})
            page_scroll_keyframes.append({"frame": f + 20, "scrollY": mgr_scroll_y_1})
            camera_keyframes.append({"frame": f + 22, "zoom": 1.21, "focusX": 0.50, "focusY": mgr1_c[1] + 0.02, "rotateX": 1.6, "rotateY": -1.2})
        elif foc == "orb_act2":
            page_scroll_keyframes.append({"frame": f - 9, "scrollY": mgr_scroll_y_1})
            page_scroll_keyframes.append({"frame": f - 7, "scrollY": 0})
            camera_keyframes.append({"frame": f + 14, "zoom": 1.22, "focusX": voice_c[0] + 0.04, "focusY": voice_c[1] + 0.04, "rotateX": 1.4, "rotateY": 1.8})
        elif foc == "manager_chk":
            page_scroll_keyframes.append({"frame": f - 4, "scrollY": 0})
            page_scroll_keyframes.append({"frame": f + 18, "scrollY": mgr_scroll_y_2})
            camera_keyframes.append({"frame": f + 20, "zoom": 1.21, "focusX": 0.50, "focusY": mgr2_c[1] + 0.02, "rotateX": 1.6, "rotateY": -1.4})
            # Pull back smoothly at end of Act 2 to expose Открыть аналитику ->
            end_a2 = b["endFrame"]
            page_scroll_keyframes.append({"frame": end_a2 + 2, "scrollY": mgr_scroll_y_2})
            page_scroll_keyframes.append({"frame": end_a2 + 16, "scrollY": max(0.0, doc2_h - vh)})
            camera_keyframes.append({"frame": end_a2 + 18, "zoom": 1.0, "focusX": 0.5, "focusY": 0.52, "rotateX": 1.2, "rotateY": 0.6})
        elif foc == "analytics":
            page_scroll_keyframes.append({"frame": f - 8, "scrollY": max(0.0, doc2_h - vh)})
            page_scroll_keyframes.append({"frame": f - 6, "scrollY": 0})
            page_scroll_keyframes.append({"frame": f + 56, "scrollY": 0})
            page_scroll_keyframes.append({"frame": b["endFrame"] - 10, "scrollY": min(1180.0, an_scroll_max * 0.45)})
            camera_keyframes.append({"frame": f + 12, "zoom": 1.02, "focusX": 0.50, "focusY": 0.50, "rotateX": 2.8, "rotateY": -2.0})
            camera_keyframes.append({"frame": b["endFrame"], "zoom": 1.05, "focusX": 0.50, "focusY": 0.51, "rotateX": 2.0, "rotateY": 1.4})

    camera_keyframes.append({"frame": outro_start_frame, "zoom": 0.96, "focusX": 0.5, "focusY": 0.5, "rotateX": 0.0, "rotateY": 0.0})

    # Synthetic cursor keyframes: idle -> Позвонить оператору click -> fade out -> hover tariff -> click Открыть аналитику
    call_x = round(btn_call["x"] + btn_call["w"] / 2.0, 1)
    call_y = round(btn_call["y"] + btn_call["h"] / 2.0, 1)

    act2_end = act_bounds[2]["endFrame"]
    act3_start = act_bounds[3]["startFrame"]
    an_click_f = act3_start - round(0.32 * FPS)
    an_scroll_bottom = max(0.0, doc2_h - vh)
    an_x = round(btn_an["x"] + btn_an["w"] / 2.0, 1) if btn_an else 340.0
    an_y = round((btn_an["y"] + btn_an["h"] / 2.0) - an_scroll_bottom, 1) if btn_an else 840.0

    cursor_keyframes: list[dict[str, Any]] = [
        {"frame": intro_end_frame - 6, "x": 860, "y": 580, "visible": False},
        {"frame": intro_end_frame + 6, "x": 720, "y": 540, "visible": True},
        {"frame": call_click_frame - 3, "x": call_x, "y": call_y, "visible": True},
        {"frame": call_click_frame, "x": call_x, "y": call_y, "visible": True, "click": True},
        {"frame": call_click_frame + 22, "x": call_x + 45, "y": call_y + 20, "visible": False},
        {"frame": act2_end + 8, "x": 620, "y": 640, "visible": False},
        {"frame": act2_end + 16, "x": 540, "y": 720, "visible": True},
        {"frame": an_click_f - 3, "x": an_x, "y": an_y, "visible": True},
        {"frame": an_click_f, "x": an_x, "y": an_y, "visible": True, "click": True},
        {"frame": act3_start + 8, "x": an_x + 30, "y": an_y - 20, "visible": False},
    ]

    # Sort keyframes cleanly by frame
    camera_keyframes.sort(key=lambda k: k["frame"])
    page_scroll_keyframes.sort(key=lambda k: k["frame"])
    cursor_keyframes.sort(key=lambda k: k["frame"])
    sfx_events.sort(key=lambda k: k["frame"])

    timeline = {
        "fps": FPS,
        "width": 1920,
        "height": 1080,
        "durationInFrames": total_frames,
        "durationSeconds": round(total_s, 3),
        "viewport": {"width": 1440, "height": 900},
        "introEndFrame": intro_end_frame,
        "callClickFrame": call_click_frame,
        "outroStartFrame": outro_start_frame,
        "skyTicketId": sky_ticket,
        "chkTicketId": chk_ticket,
        "idleImage": "captures/s1_idle.png",
        "ambientAudio": sfx["ambient"],
        "boxes": {
            "act1": act1_boxes,
            "act2": act2_boxes,
        },
        "beats": beats,
        "cameraKeyframes": camera_keyframes,
        "pageScrollKeyframes": page_scroll_keyframes,
        "cursorKeyframes": cursor_keyframes,
        "sfxEvents": sfx_events,
    }

    TIMELINE_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    TIMELINE_OUT_PATH.write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[audio] Saved timeline -> {TIMELINE_OUT_PATH} ({total_s:.2f}s, {total_frames} frames @ {FPS}fps)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
