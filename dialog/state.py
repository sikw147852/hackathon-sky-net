"""Runtime transcript and state context for Marina dialog sessions."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import time

from contracts.schemas import ConsultState


@dataclass
class TranscriptEntry:
    role: str  # "user" | "assistant"
    text: str
    interrupted: bool = False
    heard_text: str = ""
    unheard_text: str = ""
    ts_ms: int = 0


def split_heard_and_unheard(full_text: str, heard_ratio: float) -> tuple[str, str]:
    """Estimate what portion of an interrupted assistant turn the caller actually heard."""
    clean = " ".join(full_text.split())
    if not clean:
        return "", ""
    if heard_ratio <= 0.08:
        return "", clean
    if heard_ratio >= 0.90:
        return clean, ""
    words = clean.split(" ")
    eff = max(0.0, min(0.85, heard_ratio - 0.08))
    n_words = int(len(words) * eff)
    if n_words <= 0:
        return "", clean
    if n_words >= len(words):
        return clean, ""
    heard = " ".join(words[:n_words]).rstrip(",;:—-")
    if not heard.endswith((".", "!", "?", "...")):
        heard += "..."
    unheard = " ".join(words[n_words:])
    return heard, unheard


_LEAD_OPENERS = (
    "хорошо", "поняла", "отлично", "давайте", "конечно", "смотрите", "да", "ага", "угу",
)


@dataclass
class DialogRuntimeContext:
    state: ConsultState
    transcript: list[TranscriptEntry] = field(default_factory=list)
    started_monotonic: float = field(default_factory=time.monotonic)
    awaiting_resume_confirmation: bool = False
    resumed_from_checkpoint: bool = False

    def add_user_turn(self, text: str) -> None:
        ms = int((time.monotonic() - self.started_monotonic) * 1000)
        self.transcript.append(TranscriptEntry(role="user", text=text.strip(), ts_ms=ms))

    def add_assistant_turn(self, text: str) -> None:
        ms = int((time.monotonic() - self.started_monotonic) * 1000)
        self.transcript.append(TranscriptEntry(role="assistant", text=text.strip(), ts_ms=ms))

    def mark_last_reply_interrupted(self, heard_ratio: float) -> None:
        for entry in reversed(self.transcript):
            if entry.role == "assistant":
                heard, unheard = split_heard_and_unheard(entry.text, heard_ratio)
                entry.interrupted = True
                entry.heard_text = heard
                entry.unheard_text = unheard
                break

    def last_assistant_opener(self) -> str:
        for entry in reversed(self.transcript):
            if entry.role == "assistant" and not entry.interrupted and entry.text:
                first = re.split(r"[\s,!?.—:-]+", entry.text.casefold().replace("ё", "е"), maxsplit=1)[0]
                return first if first in _LEAD_OPENERS else ""
        return ""

    def recent_turns_for_llm(self, limit: int = 8) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for row in self.transcript[-limit:]:
            if row.role == "assistant" and row.interrupted:
                content = (
                    f"{row.heard_text} [перебито собеседником, продолжение не прозвучало]"
                    if row.heard_text
                    else "[ассистент был перебит до начала фразы]"
                )
            else:
                content = row.text
            if content:
                out.append({"role": row.role, "content": content})
        return out
