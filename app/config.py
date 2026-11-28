"""Environment configuration loader for Clodex SkyNet Agent."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv


def _env_float(src: Mapping[str, str], keys: tuple[str, ...], default: float) -> float:
    for key in keys:
        raw = str(src.get(key, "") or "").strip()
        if not raw:
            continue
        try:
            return float(raw)
        except ValueError:
            continue
    return default


def _env_stress_mode(src: Mapping[str, str], default: str = "toponyms") -> str:
    raw = str(src.get("ELEVENLABS_STRESS_MODE", "") or "").strip().lower()
    if raw in ("off", "toponyms", "all"):
        return raw
    return default


@dataclass(frozen=True)
class AppSettings:
    llm_provider: str = "openai"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-5.4-mini"
    llm_service_tier: str = "priority"
    llm_fallback_base_url: str = ""
    llm_fallback_api_key: str = ""
    llm_fallback_model: str = ""
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = "bF7C2fCv7Zf30iT84wZ1"
    elevenlabs_model_id: str = "eleven_turbo_v2_5"
    elevenlabs_fallback_model_id: str = "eleven_flash_v2_5"
    elevenlabs_stability: float = 0.25
    elevenlabs_similarity_boost: float = 0.70
    elevenlabs_speed: float = 1.10
    elevenlabs_stress_mode: str = "toponyms"
    elevenlabs_pronunciation_dict_id: str = ""
    elevenlabs_pronunciation_dict_version: str = ""
    stt_provider: str = "local"
    local_stt_model: str = "gigaam-v3-e2e-ctc"
    local_stt_quantization: str = "int8"
    local_stt_model_dir: str = "./models/asr"
    smart_turn_model_path: str = "./models/smart-turn/smart-turn-v3.2-cpu.onnx"
    smart_turn_enabled: bool = True
    db_path: Path = Path("data/runtime/clodex_skynet.sqlite3")
    skynet_addresses_path: Path = Path("data/runtime/skynet_addresses.json")

    @classmethod
    def from_env(cls, *, env_file: Path | str | None = ".env") -> AppSettings:
        if env_file and Path(env_file).is_file():
            load_dotenv(env_file, override=False)
        src = os.environ
        return cls(
            llm_provider=src.get("LLM_PROVIDER", "openai").strip().lower(),
            llm_base_url=src.get("LLM_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/"),
            llm_api_key=src.get("LLM_API_KEY", "").strip(),
            llm_model=src.get("LLM_MODEL", "gpt-5.4-mini").strip() or "gpt-5.4-mini",
            llm_service_tier=src.get("LLM_SERVICE_TIER", "priority").strip(),
            llm_fallback_base_url=src.get("LLM_FALLBACK_BASE_URL", "").strip().rstrip("/"),
            llm_fallback_api_key=src.get("LLM_FALLBACK_API_KEY", "").strip(),
            llm_fallback_model=src.get("LLM_FALLBACK_MODEL", "").strip(),
            elevenlabs_api_key=src.get("ELEVENLABS_API_KEY", "").strip(),
            elevenlabs_voice_id=src.get("ELEVENLABS_VOICE_ID", "bF7C2fCv7Zf30iT84wZ1").strip() or "bF7C2fCv7Zf30iT84wZ1",
            elevenlabs_model_id=src.get("ELEVENLABS_MODEL_ID", "eleven_turbo_v2_5").strip() or "eleven_turbo_v2_5",
            elevenlabs_fallback_model_id=src.get("ELEVENLABS_FALLBACK_MODEL_ID", "eleven_flash_v2_5").strip(),
            elevenlabs_stability=_env_float(src, ("ELEVENLABS_STABILITY",), 0.25),
            elevenlabs_similarity_boost=_env_float(
                src, ("ELEVENLABS_SIMILARITY", "ELEVENLABS_SIMILARITY_BOOST"), 0.70
            ),
            elevenlabs_speed=_env_float(src, ("ELEVENLABS_SPEED",), 1.10),
            elevenlabs_stress_mode=_env_stress_mode(src, "toponyms"),
            elevenlabs_pronunciation_dict_id=src.get("ELEVENLABS_PRONUNCIATION_DICT_ID", "").strip(),
            elevenlabs_pronunciation_dict_version=src.get("ELEVENLABS_PRONUNCIATION_DICT_VERSION", "").strip(),
            stt_provider=src.get("STT_PROVIDER", "local").strip().lower(),
            local_stt_model=src.get("LOCAL_STT_MODEL", "gigaam-v3-e2e-ctc").strip(),
            local_stt_quantization=src.get("LOCAL_STT_QUANTIZATION", "int8").strip(),
            local_stt_model_dir=src.get("LOCAL_STT_MODEL_DIR", "./models/asr").strip(),
            smart_turn_model_path=(
                src.get("SMART_TURN_MODEL_PATH", "./models/smart-turn/smart-turn-v3.2-cpu.onnx").strip()
                or "./models/smart-turn/smart-turn-v3.2-cpu.onnx"
            ),
            smart_turn_enabled=src.get("SMART_TURN_ENABLED", "true").strip().lower() not in ("0", "false", "no"),
            db_path=Path(src.get("DB_PATH", "data/runtime/clodex_skynet.sqlite3")),
            skynet_addresses_path=Path(src.get("SKYNET_ADDRESSES_PATH", "data/runtime/skynet_addresses.json")),
        )
