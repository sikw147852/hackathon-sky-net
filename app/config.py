"""Environment configuration loader for Clodex SkyNet Agent."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class AppSettings:
    llm_provider: str = "openai"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4.1-mini"
    llm_fallback_base_url: str = ""
    llm_fallback_api_key: str = ""
    llm_fallback_model: str = ""
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = "bF7C2fCv7Zf30iT84wZ1"
    elevenlabs_model_id: str = "eleven_turbo_v2_5"
    stt_provider: str = "local"
    local_stt_model: str = "gigaam-v3-e2e-ctc"
    local_stt_quantization: str = "int8"
    local_stt_model_dir: str = "./models/asr"
    db_path: Path = Path("data/runtime/clodex_skynet.sqlite3")

    @classmethod
    def from_env(cls, *, env_file: Path | str | None = ".env") -> AppSettings:
        if env_file and Path(env_file).is_file():
            load_dotenv(env_file, override=False)
        src = os.environ
        return cls(
            llm_provider=src.get("LLM_PROVIDER", "openai").strip().lower(),
            llm_base_url=src.get("LLM_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/"),
            llm_api_key=src.get("LLM_API_KEY", "").strip(),
            llm_model=src.get("LLM_MODEL", "gpt-4.1-mini").strip(),
            llm_fallback_base_url=src.get("LLM_FALLBACK_BASE_URL", "").strip().rstrip("/"),
            llm_fallback_api_key=src.get("LLM_FALLBACK_API_KEY", "").strip(),
            llm_fallback_model=src.get("LLM_FALLBACK_MODEL", "").strip(),
            elevenlabs_api_key=src.get("ELEVENLABS_API_KEY", "").strip(),
            elevenlabs_voice_id=src.get("ELEVENLABS_VOICE_ID", "bF7C2fCv7Zf30iT84wZ1").strip() or "bF7C2fCv7Zf30iT84wZ1",
            elevenlabs_model_id=src.get("ELEVENLABS_MODEL_ID", "eleven_turbo_v2_5").strip() or "eleven_turbo_v2_5",
            stt_provider=src.get("STT_PROVIDER", "local").strip().lower(),
            local_stt_model=src.get("LOCAL_STT_MODEL", "gigaam-v3-e2e-ctc").strip(),
            local_stt_quantization=src.get("LOCAL_STT_QUANTIZATION", "int8").strip(),
            local_stt_model_dir=src.get("LOCAL_STT_MODEL_DIR", "./models/asr").strip(),
            db_path=Path(src.get("DB_PATH", "data/runtime/clodex_skynet.sqlite3")),
        )
