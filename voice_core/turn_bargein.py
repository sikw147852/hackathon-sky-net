"""Smart end-of-turn detection and gentle Barge-in classification for browser voice."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from voice_core.smart_turn import SmartTurnResult, SmartTurnV3Detector

_DANGLING_RU_TAIL = frozenset((
    "без в во на с со к ко по у от до из за про для под над при о об "
    "и а но или что чтобы если когда где как там тут вот ну "
    "типа короче значит это этот эта эти вообще просто еще тоже даже прям "
    "я мы ты вы он она они мне меня нас "
    "корпус дом улица квартира этаж "
    "проспект бульвар шоссе переулок строение литера площадь "
    "рублей мегабит тысяч примерно около"
).split())

# Words that signal an incomplete Russian clause/address even if GigaAM inserts a trailing period.
_HARD_DANGLING_WORDS = frozenset((
    "без в во на с со к ко по у от до из за про для "
    "и а но или что чтобы если я мы он она они "
    "там вот ну типа короче значит это "
    "корпус дом улица проспект бульвар шоссе переулок квартира этаж строение литера"
).split())

_SHORT_FINAL_WORDS = frozenset((
    "да нет ага угу ок окей хорошо ладно понял поняла понятно "
    "верно подходит устраивает согласен согласна конечно давайте "
    "оформляйте спасибо пока алло але здравствуйте привет "
    "не надо все точно ясно"
).split())

_QUESTION_STARTERS = frozenset((
    "сколько какой какая какое какие когда где куда откуда почему зачем что кто чей чья можно есть ли а"
).split())

_SOFT_BACKCHANNELS = frozenset((
    "да ага угу ну ок окей хорошо ладно понял поняла понятно алло слушаю ясно конечно"
).split())

_HARD_INTERRUPT_WORDS = frozenset((
    "нет стоп стойте подождите подожди погодите секунду секундочку минутку "
    "переезжаю другой дешевле дороже отмена хватит сколько акции бюджет"
).split())


def compute_turn_wait_s(text: str, *, speech_final: bool) -> float:
    """Estimate pause wait (seconds) before committing a user turn so Marina avoids cutting off mid-thought."""
    s = str(text or "").strip()
    if not s:
        return 0.55
    if s.endswith((",", "—", "-", "...", "..")):
        return 1.35
    words = re.findall(r"[а-яёa-z0-9]+", s.casefold().replace("ё", "е"))
    ends_sentence = s.endswith((".", "!", "?"))
    if words and not s.endswith("?") and (
        (words[-1] in _DANGLING_RU_TAIL and not ends_sentence)
        or words[-1] in _HARD_DANGLING_WORDS
    ):
        return 1.35
    if not speech_final:
        return 0.35 if ends_sentence else 0.70

    # Committed speech_final turn-commit window:
    if not words:
        return 0.50
    if s.endswith("?"):
        return 0.40
    if 1 <= len(words) <= 3 and all(w in _SHORT_FINAL_WORDS for w in words):
        return 0.38
    if len(words) <= 6 and (
        (words[0] in _QUESTION_STARTERS and words[0] != "а")
        or (len(words) >= 2 and words[0] == "а" and words[1] in _QUESTION_STARTERS)
        or "сколько" in words
    ):
        return 0.45
    if not ends_sentence:
        return 1.25
    if len(words) >= 8 or "," in s:
        return 1.15
    return 0.95


class SmartTurnDetector:
    """Local ONNX intonation detector (SmartTurnV3Detector) with deterministic Russian turn-wait fallback."""

    def __init__(
        self,
        model_path: str | Path = "",
        *,
        threshold: float = 0.50,
        enabled: bool = True,
        cpu_count: int = 2,
        session: Any = None,
    ) -> None:
        self.model_path = str(model_path or "").strip()
        self.threshold = float(threshold)
        self.enabled = bool(enabled)
        self._onnx = SmartTurnV3Detector(
            self.model_path,
            threshold=self.threshold,
            enabled=self.enabled,
            cpu_count=cpu_count,
            session=session,
        )
        self.available = self._onnx.available

    @property
    def mode(self) -> str:
        return self._onnx.mode

    def warmup(self) -> float | None:
        return self._onnx.warmup()

    def predict_pcm16(self, pcm16_bytes: bytes, *, sample_rate: int = 16000) -> SmartTurnResult:
        return self._onnx.predict_pcm16(pcm16_bytes, sample_rate=sample_rate)

    def predict(
        self,
        *,
        text: str = "",
        speech_final: bool = True,
        audio_pcm16: bytes | None = None,
        sample_rate: int = 16000,
    ) -> SmartTurnResult:
        if self.available and audio_pcm16:
            res = self._onnx.predict_pcm16(audio_pcm16, sample_rate=sample_rate)
            if res.used_model:
                return res
        wait_s = compute_turn_wait_s(text, speech_final=speech_final)
        complete = wait_s <= 0.50
        return SmartTurnResult(
            complete=complete,
            probability=1.0 if complete else 0.25,
            inference_ms=0.0,
            used_model=False,
        )


class BargeInController:
    """Distinguishes soft backchannels from genuine user interruptions."""

    def __init__(self, *, min_interrupt_ms: int = 550) -> None:
        self.min_interrupt_ms = min_interrupt_ms

    def should_soft_duck(self, speech_ms: int) -> bool:
        """Return True once continuous user speech reaches the interruption duration threshold."""
        return speech_ms >= self.min_interrupt_ms

    def classify_mid_speech(
        self,
        *,
        agent_speaking: bool,
        heard_ratio: float,
        text: str,
        confidence: float = 1.0,
        is_filler: bool = False,
        awaiting_short_answer: bool = False,
    ) -> str:
        """Return 'process', 'interrupt', or 'ignore_backchannel'."""
        if is_filler:
            return "interrupt"
        if not agent_speaking or heard_ratio >= 0.82:
            return "process"
        words = re.findall(r"[а-яёa-z0-9]+", str(text or "").casefold().replace("ё", "е"))
        if not words:
            return "ignore_backchannel"
        if confidence >= 0.60 and any(w in _HARD_INTERRUPT_WORDS for w in words):
            return "interrupt"
        if awaiting_short_answer and heard_ratio >= 0.50:
            return "process"
        if len(words) <= 1 and heard_ratio < 0.75:
            return "ignore_backchannel"
        has_digits = any(any(ch.isdigit() for ch in w) for w in words)
        if not has_digits and len(words) <= 3 and all(w in _SOFT_BACKCHANNELS for w in words) and heard_ratio < 0.65:
            return "ignore_backchannel"
        return "interrupt"
