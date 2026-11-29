"""Runtime transcript and state context for Marina dialog sessions."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import time

from contracts.schemas import AuditReport, ConsultState, TicketRecord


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
class PendingOffer:
    offer_id: str
    kind: str  # "tariff" | "address_check" | "planned_lead"
    tariff_id: str = ""
    offered_tariff_ids: tuple[str, ...] = ()
    address_key: str = ""
    text: str = ""
    delivered: bool = False
    has_post_promo: bool = False
    asked_router: bool = False


@dataclass
class DialogRuntimeContext:
    state: ConsultState
    transcript: list[TranscriptEntry] = field(default_factory=list)
    started_monotonic: float = field(default_factory=time.monotonic)
    awaiting_resume_confirmation: bool = False
    resumed_from_checkpoint: bool = False
    resumed_source_session_id: str = ""
    presented_tariffs: bool = False
    pending_offer: PendingOffer | None = None
    last_delivered_offer: PendingOffer | None = None
    asked_router_question: bool = False
    asked_order_fields: bool = False
    asked_cable_question: bool = False
    flat_had_previous_contract: bool = False
    cable_present: bool | None = None
    router_model_named: str = ""
    explicit_tariff_choice_id: str | None = None
    offered_cheaper_tariff_id: str | None = None
    explicit_payment_period: str | None = None
    declined_equipment: set[str] = field(default_factory=set)
    handled_objections: set[str] = field(default_factory=set)
    last_reply_source: str = "greeting"
    last_reply_fallback_reason: str = ""
    heard_check_count: int = 0
    declined_non_ready_check: bool = False
    source: str = "live"
    channel: str = "chat"
    address_switched: bool = False
    tariff_switched: bool = False
    initial_recommended_tariff_id: str = ""
    all_objections_seen: set[str] = field(default_factory=set)
    last_audit: AuditReport | None = None
    last_ticket: TicketRecord | None = None

    def get_delivered_offer(self) -> PendingOffer | None:
        if self.pending_offer is not None and self.pending_offer.delivered:
            return self.pending_offer
        if self.last_delivered_offer is not None and self.last_delivered_offer.delivered:
            return self.last_delivered_offer
        return None

    def reset_for_address_change(self) -> None:
        self.presented_tariffs = False
        self.pending_offer = None
        self.last_delivered_offer = None
        self.asked_router_question = False
        self.asked_order_fields = False
        self.asked_cable_question = False
        self.flat_had_previous_contract = False
        self.cable_present = None
        self.explicit_tariff_choice_id = None
        self.offered_cheaper_tariff_id = None
        self.declined_non_ready_check = False
        self.heard_check_count = 0

    def reset_for_full_restart(self, new_state: ConsultState) -> None:
        self.state = new_state
        self.awaiting_resume_confirmation = False
        self.resumed_from_checkpoint = False
        self.resumed_source_session_id = ""
        self.presented_tariffs = False
        self.pending_offer = None
        self.last_delivered_offer = None
        self.asked_router_question = False
        self.asked_order_fields = False
        self.asked_cable_question = False
        self.flat_had_previous_contract = False
        self.cable_present = None
        self.router_model_named = ""
        self.explicit_tariff_choice_id = None
        self.offered_cheaper_tariff_id = None
        self.explicit_payment_period = None
        self.declined_equipment.clear()
        self.handled_objections.clear()
        self.heard_check_count = 0
        self.declined_non_ready_check = False
        self.last_reply_fallback_reason = ""
        self.address_switched = False
        self.tariff_switched = False
        self.initial_recommended_tariff_id = ""
        self.all_objections_seen.clear()
        self.last_audit = None
        self.last_ticket = None

    def last_completed_assistant_text(self) -> str:
        """Return text of the most recent non-interrupted assistant turn for anti-repeat checks."""
        for entry in reversed(self.transcript):
            if entry.role == "assistant" and not entry.interrupted and entry.text:
                return entry.text
        return ""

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
