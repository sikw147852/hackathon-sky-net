"""Smart end-of-turn detection and gentle Barge-in classification for browser voice."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

_DANGLING_RU_TAIL = frozenset((
    "без в во на с со к ко по у от до из за про для под над при о об "
    "и а но или что чтобы если когда где как там тут вот ну "
    "я мы ты вы он она они мне меня нас "
    "корпус дом улица квартира этаж"
).split())

_SOFT_BACKCHANNELS = frozenset((
    "да ага угу ну ок окей хорошо ладно понял поняла понятно алло слушаю ясно конечно"
).split())

_HARD_INTERRUPT_WORDS = frozenset((
    "нет стоп подождите подожди секунду переезжаю другой дешевле дороже отмена хватит"
).split())


@dataclass(frozen=True)
class SmartTurnResult:
    complete: bool
    probability: float
    used_model: bool = False


def compute_turn_wait_s(text: str, *, speech_final: bool) -> float:
    """Estimate extra pause wait (seconds) so Marina does not interrupt mid-address or mid-thought."""
    s = str(text or "").strip()
    if not s:
        return 0.55
    if s.endswith((",", "—", "-", "...", "..")):
        return 1.35
    words = re.findall(r"[а-яёa-z0-9]+", s.casefold().replace("ё", "е"))
    ends_sentence = s.endswith((".", "!", "?"))
    if words and not s.endswith("?") and words[-1] in _DANGLING_RU_TAIL and not ends_sentence:
        return 1.35
    if not speech_final:
        return 0.35 if ends_sentence else 0.70
    return 0.0


class SmartTurnDetector:
    """Optional local ONNX intonation detector with deterministic Russian turn-wait fallback."""

    def __init__(self, model_path: str | Path = "", *, threshold: float = 0.50, enabled: bool = True) -> None:
        self.model_path = str(model_path or "").strip()
        self.threshold = threshold
        self.enabled = enabled
        self.available = False

    def predict(self, *, text: str = "", speech_final: bool = True) -> SmartTurnResult:
        wait_s = compute_turn_wait_s(text, speech_final=speech_final)
        return SmartTurnResult(complete=wait_s <= 0.40, probability=1.0 if wait_s <= 0.40 else 0.25, used_model=False)


class BargeInController:
    """Distinguishes soft backchannels from genuine user interruptions."""

    def __init__(self, *, min_interrupt_ms: int = 550) -> None:
        self.min_interrupt_ms = min_interrupt_ms

    def classify_mid_speech(
        self,
        *,
        agent_speaking: bool,
        heard_ratio: float,
        text: str,
        confidence: float = 1.0,
    ) -> str:
        """Return 'process', 'interrupt', or 'ignore_backchannel'."""
        if not agent_speaking or heard_ratio >= 0.82:
            return "process"
        words = re.findall(r"[а-яёa-z0-9]+", str(text or "").casefold().replace("ё", "е"))
        if not words:
            return "ignore_backchannel"
        if confidence >= 0.60 and any(w in _HARD_INTERRUPT_WORDS for w in words):
            return "interrupt"
        if len(words) <= 1 and heard_ratio < 0.75:
            return "ignore_backchannel"
        has_digits = any(any(ch.isdigit() for ch in w) for w in words)
        if not has_digits and len(words) <= 3 and all(w in _SOFT_BACKCHANNELS for w in words) and heard_ratio < 0.65:
            return "ignore_backchannel"
        return "interrupt"
