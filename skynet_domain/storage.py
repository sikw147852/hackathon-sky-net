"""SQLite WAL storage for SkyNet consultation tickets and 30-minute Session Resume checkpoints."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import time

from contracts.schemas import (
    AddressInfo,
    AgreementStatus,
    ConsultState,
    OrderFormFields,
    TicketRecord,
    TicketType,
)

_TICKET_PREFIXES: dict[TicketType, str] = {
    TicketType.ORDER: "SKY",
    TicketType.ADDRESS_CHECK: "CHK",
    TicketType.PLANNED_LEAD: "PLN",
    TicketType.TECH_SUPPORT: "SUP",
    TicketType.BILLING: "BIL",
    TicketType.B2B: "B2B",
}


class SkyNetStorage:
    """Persists mock orders/check-requests and resumable caller checkpoints."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tickets (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id TEXT UNIQUE NOT NULL,
                ticket_type TEXT NOT NULL,
                session_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS session_checkpoints (
                session_id TEXT PRIMARY KEY,
                caller_id TEXT NOT NULL,
                updated_at_epoch REAL NOT NULL,
                completed INTEGER NOT NULL DEFAULT 0,
                state_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_checkpoints_caller_time
                ON session_checkpoints(caller_id, completed, updated_at_epoch DESC);
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def _next_ticket_id(self, ticket_type: TicketType) -> str:
        prefix = _TICKET_PREFIXES[ticket_type]
        year = datetime.now(timezone.utc).year
        row = self._conn.execute(
            "SELECT COUNT(*) FROM tickets WHERE ticket_type=?",
            (ticket_type.value,),
        ).fetchone()
        next_num = int(row[0] if row else 0) + 1
        return f"{prefix}-{year}-{next_num:04d}"

    def create_ticket(
        self,
        *,
        ticket_type: TicketType,
        agreement_status: AgreementStatus,
        session_id: str,
        address: AddressInfo,
        needs_summary: str,
        order_fields: OrderFormFields,
        caller_id: str = "",
        tariff_snapshot: dict | None = None,
        equipment_snapshot: list[dict] | None = None,
        source_citations: list[dict[str, str]] | None = None,
    ) -> TicketRecord:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._conn:
            ticket_id = self._next_ticket_id(ticket_type)
            record = TicketRecord(
                ticket_id=ticket_id,
                ticket_type=ticket_type,
                agreement_status=agreement_status,
                session_id=session_id,
                caller_id=caller_id,
                created_at=now_iso,
                address=address,
                needs_summary=needs_summary,
                order_fields=order_fields,
                tariff_snapshot=tariff_snapshot or {},
                equipment_snapshot=equipment_snapshot or [],
                source_citations=source_citations or [],
                is_mock_data=True,
            )
            self._conn.execute(
                "INSERT INTO tickets(ticket_id, ticket_type, session_id, created_at, payload_json) VALUES(?,?,?,?,?)",
                (
                    ticket_id,
                    ticket_type.value,
                    session_id,
                    now_iso,
                    record.model_dump_json(),
                ),
            )
        return record

    def get_ticket(self, ticket_id: str) -> TicketRecord | None:
        row = self._conn.execute(
            "SELECT payload_json FROM tickets WHERE ticket_id=?",
            (ticket_id,),
        ).fetchone()
        return TicketRecord.model_validate_json(row[0]) if row else None

    def update_ticket(
        self,
        ticket_id: str,
        *,
        order_fields: OrderFormFields,
        address: AddressInfo | None = None,
    ) -> TicketRecord | None:
        existing = self.get_ticket(ticket_id)
        if existing is None:
            return None
        upd: dict[str, object] = {"order_fields": order_fields}
        if address is not None:
            upd["address"] = address
        updated = existing.model_copy(update=upd)
        with self._conn:
            self._conn.execute(
                "UPDATE tickets SET payload_json=? WHERE ticket_id=?",
                (updated.model_dump_json(), ticket_id),
            )
        return updated

    def list_tickets(self, *, limit: int = 50) -> list[TicketRecord]:
        rows = self._conn.execute(
            "SELECT payload_json FROM tickets ORDER BY seq DESC LIMIT ?",
            (max(1, min(200, int(limit))),),
        ).fetchall()
        return [TicketRecord.model_validate_json(r[0]) for r in rows]

    @staticmethod
    def _has_meaningful_progress(state: ConsultState) -> bool:
        """Return True when checkpoint contains address, needs, or recommendations worth resuming."""
        if state.address.street.strip() or state.recommendations is not None:
            return True
        n = state.needs
        return any([
            n.people_count is not None,
            n.rooms_count is not None,
            n.simultaneous_calls is not None,
            n.work_from_home,
            n.gaming_or_4k,
            n.needs_tv,
            n.needs_external_ip,
            n.stay_months is not None,
            n.budget_post_promo_max_rub is not None,
            n.requested_tariff_id is not None,
        ])

    def save_session_checkpoint(
        self,
        state: ConsultState,
        *,
        now_epoch: float | None = None,
        completed: bool = False,
    ) -> None:
        if not completed and not self._has_meaningful_progress(state):
            return
        ts = float(now_epoch if now_epoch is not None else time.time())
        caller = state.caller_id.strip() or state.session_id
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO session_checkpoints(session_id, caller_id, updated_at_epoch, completed, state_json)
                VALUES(?,?,?,?,?)
                ON CONFLICT(session_id) DO UPDATE SET
                    caller_id=excluded.caller_id,
                    updated_at_epoch=excluded.updated_at_epoch,
                    completed=excluded.completed,
                    state_json=excluded.state_json
                """,
                (state.session_id, caller, ts, int(completed), state.model_dump_json()),
            )

    def load_resumable_session(
        self,
        caller_id: str,
        *,
        ttl_minutes: int = 30,
        now_epoch: float | None = None,
    ) -> ConsultState | None:
        clean_caller = caller_id.strip()
        if not clean_caller:
            return None
        cutoff = float(now_epoch if now_epoch is not None else time.time()) - (ttl_minutes * 60.0)
        rows = self._conn.execute(
            """
            SELECT state_json FROM session_checkpoints
            WHERE caller_id=? AND completed=0 AND updated_at_epoch >= ?
            ORDER BY updated_at_epoch DESC LIMIT 5
            """,
            (clean_caller, cutoff),
        ).fetchall()
        for row in rows:
            st = ConsultState.model_validate_json(row[0])
            if self._has_meaningful_progress(st):
                return st
        return None

    def mark_session_completed(self, session_id: str) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE session_checkpoints SET completed=1 WHERE session_id=?",
                (session_id,),
            )

    def mark_caller_checkpoints_completed(self, caller_id: str) -> None:
        clean_caller = caller_id.strip()
        if not clean_caller:
            return
        with self._conn:
            self._conn.execute(
                "UPDATE session_checkpoints SET completed=1 WHERE caller_id=?",
                (clean_caller,),
            )
