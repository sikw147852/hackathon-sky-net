"""Browser WebSocket audio pipeline (STT, Smart Turn, DSP, TTS, Barge-in)."""
from voice_core.audio_dsp import AudioPhraseCache, BrowserOutboundDSP, InboundDenoiser, InboundLeveler
from voice_core.normalizer import (
    CONTROL_SKYNET_UTTERANCES,
    SPB_TOPONYM_STRESS,
    VOICE6_STRESS,
    format_address_colloquial,
    format_russian_prosody_punctuation,
    int_to_ru_words,
    normalize_for_tts,
)
from voice_core.smart_turn import (
    RollingPcmBuffer,
    SmartTurnResult,
    SmartTurnV3Detector,
    compute_whisper_log_mel_features,
    resample_to_16k_float32,
)
from voice_core.stt_local import AdaptiveEnergyVad, LocalOnnxSttEngine, LocalOnnxSttStream, TextInjectSttStream
from voice_core.tts_elevenlabs import VOICE6_ID, ElevenLabsTTS
from voice_core.turn_bargein import BargeInController, SmartTurnDetector, compute_turn_wait_s
from voice_core.ws_bridge import BrowserAudioSession, VoiceSessionOrchestrator

__all__ = [
    "AdaptiveEnergyVad",
    "AudioPhraseCache",
    "BargeInController",
    "BrowserAudioSession",
    "BrowserOutboundDSP",
    "CONTROL_SKYNET_UTTERANCES",
    "ElevenLabsTTS",
    "InboundDenoiser",
    "InboundLeveler",
    "LocalOnnxSttEngine",
    "LocalOnnxSttStream",
    "RollingPcmBuffer",
    "SPB_TOPONYM_STRESS",
    "SmartTurnDetector",
    "SmartTurnResult",
    "SmartTurnV3Detector",
    "TextInjectSttStream",
    "VOICE6_ID",
    "VOICE6_STRESS",
    "VoiceSessionOrchestrator",
    "compute_turn_wait_s",
    "compute_whisper_log_mel_features",
    "format_address_colloquial",
    "format_russian_prosody_punctuation",
    "int_to_ru_words",
    "normalize_for_tts",
    "resample_to_16k_float32",
]
