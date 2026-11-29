"""SQLite WAL storage for SkyNet consultation tickets and 30-minute Session Resume checkpoints."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import time
from typing import Any

from contracts.schemas import (
    AddressInfo,
    AgreementStatus,
    AuditReport,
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

_PII_KEYS: frozenset[str] = frozenset({"phone", "first_name", "last_name", "caller_id", "flat"})
_ANALYTICS_BOOL_FIELDS: tuple[str, ...] = (
    "address_checked",
    "recommended",
    "post_promo_explained",
    "conditions_confirmed",
    "resumed_from_checkpoint",
    "address_switched",
    "tariff_switched",
    "router_warning",
)


def _serialize_json_col(record: dict[str, Any], raw_key: str, json_key: str, default_obj: Any) -> str:
    val = record[json_key] if json_key in record else record.get(raw_key, default_obj)
    if val is None:
        return json.dumps(default_obj, ensure_ascii=False)
    if isinstance(val, str):
        try:
            parsed = json.loads(val)
        except Exception:
            return json.dumps(default_obj, ensure_ascii=False)
        val = parsed
    if isinstance(val, dict):
        cleaned = {k: v for k, v in val.items() if k not in _PII_KEYS}
        return json.dumps(cleaned, ensure_ascii=False)
    if isinstance(val, list):
        items = [x.model_dump() if hasattr(x, "model_dump") else x for x in val]
        return json.dumps(items, ensure_ascii=False)
    return json.dumps(default_obj, ensure_ascii=False)


def _safe_json_loads(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except Exception:
        return fallback


class SkyNetStorage:
    """Persists mock orders/check-requests, resumable caller checkpoints, and PII-free analytics."""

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
            CREATE TABLE IF NOT EXISTS session_analytics (
                session_id TEXT PRIMARY KEY,
                source TEXT NOT NULL DEFAULT 'live',
                channel TEXT NOT NULL DEFAULT 'chat',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                intent TEXT NOT NULL DEFAULT 'UNKNOWN',
                final_node TEXT NOT NULL DEFAULT 'GREETING_ROUTER',
                building_status TEXT NOT NULL DEFAULT 'UNCHECKED',
                city TEXT NOT NULL DEFAULT '',
                street TEXT NOT NULL DEFAULT '',
                house TEXT NOT NULL DEFAULT '',
                corpus TEXT NOT NULL DEFAULT '',
                address_label TEXT NOT NULL DEFAULT '',
                address_checked INTEGER NOT NULL DEFAULT 0,
                recommended INTEGER NOT NULL DEFAULT 0,
                post_promo_explained INTEGER NOT NULL DEFAULT 0,
                conditions_confirmed INTEGER NOT NULL DEFAULT 0,
                resumed_from_checkpoint INTEGER NOT NULL DEFAULT 0,
                address_switched INTEGER NOT NULL DEFAULT 0,
                tariff_switched INTEGER NOT NULL DEFAULT 0,
                router_warning INTEGER NOT NULL DEFAULT 0,
                promo_eligible INTEGER,
                max_mbps INTEGER NOT NULL DEFAULT 0,
                requested_tariff_id TEXT NOT NULL DEFAULT '',
                requested_tariff_verdict TEXT NOT NULL DEFAULT '',
                selected_tariff_id TEXT NOT NULL DEFAULT '',
                selected_payment_period TEXT NOT NULL DEFAULT '',
                selected_devices_json TEXT NOT NULL DEFAULT '[]',
                needs_json TEXT NOT NULL DEFAULT '{}',
                objections_json TEXT NOT NULL DEFAULT '[]',
                ticket_id TEXT NOT NULL DEFAULT '',
                ticket_type TEXT NOT NULL DEFAULT '',
                agreement_status TEXT NOT NULL DEFAULT '',
                total_due_rub INTEGER,
                audit_score INTEGER,
                audit_passed_critical INTEGER,
                audit_checks_json TEXT NOT NULL DEFAULT '[]',
                turns_count INTEGER NOT NULL DEFAULT 0,
                duration_s REAL,
                latency_p50_ms REAL,
                barge_in_count INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_session_analytics_source_time
                ON session_analytics(source, updated_at DESC);
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def _next_ticket_id(self, ticket_type: TicketType) -> str:
        prefix = _TICKET_PREFIXES[ticket_type]
        year = datetime.now(timezone.utc).year
        like_prefix = f"{prefix}-{year}-%"
        rows = self._conn.execute(
            "SELECT ticket_id FROM tickets WHERE ticket_type=? AND ticket_id LIKE ?",
            (ticket_type.value, like_prefix),
        ).fetchall()
        max_num = 0
        for (tid,) in rows:
            tail = str(tid).rsplit("-", 1)[-1]
            if tail.isdigit():
                max_num = max(max_num, int(tail))
        return f"{prefix}-{year}-{max_num + 1:04d}"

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
            (max(1, min(2000, int(limit))),),
        ).fetchall()
        return [TicketRecord.model_validate_json(r[0]) for r in rows]

    @staticmethod
    def _opt_int(val: Any) -> int | None:
        if val is None or val == "":
            return None
        return int(val)

    @staticmethod
    def _opt_bool_int(val: Any) -> int | None:
        if val is None or val == "":
            return None
        return 1 if bool(val) else 0

    @staticmethod
    def _opt_float(val: Any) -> float | None:
        if val is None or val == "":
            return None
        return float(val)

    def upsert_session_analytics(self, record: dict[str, Any]) -> None:
        """Insert or merge a PII-free session analytics snapshot."""
        session_id = str(record.get("session_id") or "").strip()
        if not session_id:
            raise ValueError("session_id is required for session_analytics")

        now_iso = datetime.now(timezone.utc).isoformat()
        created_at = str(record.get("created_at") or now_iso)
        updated_at = str(record.get("updated_at") or now_iso)
        source = str(record.get("source") or "live").strip() or "live"
        channel = str(record.get("channel") or "chat").strip() or "chat"
        intent = str(record.get("intent") or "UNKNOWN").strip() or "UNKNOWN"
        final_node = str(record.get("final_node") or "GREETING_ROUTER").strip() or "GREETING_ROUTER"
        building_status = str(record.get("building_status") or "UNCHECKED").strip() or "UNCHECKED"

        city = str(record.get("city") or "").strip()
        street = str(record.get("street") or "").strip()
        house = str(record.get("house") or "").strip()
        corpus = str(record.get("corpus") or "").strip()
        address_label = str(record.get("address_label") or "").strip()

        address_checked = int(bool(record.get("address_checked", 0)))
        recommended = int(bool(record.get("recommended", 0)))
        post_promo_explained = int(bool(record.get("post_promo_explained", 0)))
        conditions_confirmed = int(bool(record.get("conditions_confirmed", 0)))
        resumed_from_checkpoint = int(bool(record.get("resumed_from_checkpoint", 0)))
        address_switched = int(bool(record.get("address_switched", 0)))
        tariff_switched = int(bool(record.get("tariff_switched", 0)))
        router_warning = int(bool(record.get("router_warning", 0)))

        promo_eligible = self._opt_bool_int(record.get("promo_eligible"))
        max_mbps = int(record.get("max_mbps") or 0)
        requested_tariff_id = str(record.get("requested_tariff_id") or "").strip()
        requested_tariff_verdict = str(record.get("requested_tariff_verdict") or "").strip()
        selected_tariff_id = str(record.get("selected_tariff_id") or "").strip()
        selected_payment_period = str(record.get("selected_payment_period") or "").strip()

        selected_devices_json = _serialize_json_col(record, "selected_devices", "selected_devices_json", [])
        needs_json = _serialize_json_col(record, "needs", "needs_json", {})
        objections_json = _serialize_json_col(record, "objections", "objections_json", [])

        ticket_id = str(record.get("ticket_id") or "").strip()
        ticket_type = str(record.get("ticket_type") or "").strip()
        agreement_status = str(record.get("agreement_status") or "").strip()
        total_due_rub = self._opt_int(record.get("total_due_rub"))

        audit_score = self._opt_int(record.get("audit_score"))
        audit_passed_critical = self._opt_bool_int(record.get("audit_passed_critical"))
        audit_checks_json = _serialize_json_col(record, "audit_checks", "audit_checks_json", [])

        turns_count = int(record.get("turns_count") or 0)
        duration_s = self._opt_float(record.get("duration_s"))
        latency_p50_ms = self._opt_float(record.get("latency_p50_ms"))
        barge_in_count = int(record.get("barge_in_count") or 0)

        with self._conn:
            self._conn.execute(
                """
                INSERT INTO session_analytics(
                    session_id, source, channel, created_at, updated_at,
                    intent, final_node, building_status,
                    city, street, house, corpus, address_label,
                    address_checked, recommended, post_promo_explained, conditions_confirmed,
                    resumed_from_checkpoint, address_switched, tariff_switched, router_warning,
                    promo_eligible, max_mbps,
                    requested_tariff_id, requested_tariff_verdict,
                    selected_tariff_id, selected_payment_period,
                    selected_devices_json, needs_json, objections_json,
                    ticket_id, ticket_type, agreement_status, total_due_rub,
                    audit_score, audit_passed_critical, audit_checks_json,
                    turns_count, duration_s, latency_p50_ms, barge_in_count
                )
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(session_id) DO UPDATE SET
                    source=CASE
                        WHEN excluded.source != '' THEN excluded.source
                        ELSE session_analytics.source
                    END,
                    channel=CASE
                        WHEN session_analytics.channel = 'voice' AND excluded.channel = 'chat' THEN 'voice'
                        WHEN excluded.channel != '' THEN excluded.channel
                        ELSE session_analytics.channel
                    END,
                    created_at=session_analytics.created_at,
                    updated_at=excluded.updated_at,
                    intent=CASE
                        WHEN excluded.intent != 'UNKNOWN' THEN excluded.intent
                        ELSE session_analytics.intent
                    END,
                    final_node=excluded.final_node,
                    building_status=CASE
                        WHEN excluded.building_status != 'UNCHECKED' THEN excluded.building_status
                        WHEN excluded.address_switched = 1 AND excluded.final_node = 'ADDRESS_CHECK' THEN 'UNCHECKED'
                        ELSE session_analytics.building_status
                    END,
                    city=CASE
                        WHEN excluded.street != '' OR (excluded.address_switched = 1 AND excluded.building_status = 'UNCHECKED') THEN excluded.city
                        ELSE session_analytics.city
                    END,
                    street=CASE
                        WHEN excluded.street != '' OR (excluded.address_switched = 1 AND excluded.building_status = 'UNCHECKED') THEN excluded.street
                        ELSE session_analytics.street
                    END,
                    house=CASE
                        WHEN excluded.street != '' OR (excluded.address_switched = 1 AND excluded.building_status = 'UNCHECKED') THEN excluded.house
                        ELSE session_analytics.house
                    END,
                    corpus=CASE
                        WHEN excluded.street != '' OR (excluded.address_switched = 1 AND excluded.building_status = 'UNCHECKED') THEN excluded.corpus
                        ELSE session_analytics.corpus
                    END,
                    address_label=CASE
                        WHEN excluded.street != '' OR (excluded.address_switched = 1 AND excluded.building_status = 'UNCHECKED') THEN excluded.address_label
                        ELSE session_analytics.address_label
                    END,
                    address_checked=MAX(session_analytics.address_checked, excluded.address_checked),
                    recommended=MAX(session_analytics.recommended, excluded.recommended),
                    post_promo_explained=MAX(session_analytics.post_promo_explained, excluded.post_promo_explained),
                    conditions_confirmed=excluded.conditions_confirmed,
                    resumed_from_checkpoint=MAX(session_analytics.resumed_from_checkpoint, excluded.resumed_from_checkpoint),
                    address_switched=MAX(session_analytics.address_switched, excluded.address_switched),
                    tariff_switched=MAX(session_analytics.tariff_switched, excluded.tariff_switched),
                    router_warning=MAX(session_analytics.router_warning, excluded.router_warning),
                    promo_eligible=COALESCE(excluded.promo_eligible, session_analytics.promo_eligible),
                    max_mbps=CASE
                        WHEN excluded.building_status = 'READY' THEN excluded.max_mbps
                        WHEN excluded.building_status IN ('UNKNOWN', 'PLANNED', 'B2B_ONLY') THEN 0
                        ELSE session_analytics.max_mbps
                    END,
                    requested_tariff_id=CASE
                        WHEN excluded.requested_tariff_id != '' THEN excluded.requested_tariff_id
                        ELSE session_analytics.requested_tariff_id
                    END,
                    requested_tariff_verdict=CASE
                        WHEN excluded.requested_tariff_verdict != '' THEN excluded.requested_tariff_verdict
                        ELSE session_analytics.requested_tariff_verdict
                    END,
                    selected_tariff_id=CASE
                        WHEN excluded.building_status IN ('UNKNOWN', 'PLANNED', 'B2B_ONLY') AND excluded.ticket_type != 'ORDER' THEN ''
                        WHEN excluded.selected_tariff_id != '' THEN excluded.selected_tariff_id
                        ELSE session_analytics.selected_tariff_id
                    END,
                    selected_payment_period=CASE
                        WHEN excluded.building_status IN ('UNKNOWN', 'PLANNED', 'B2B_ONLY') AND excluded.ticket_type != 'ORDER' THEN ''
                        WHEN excluded.selected_payment_period != '' THEN excluded.selected_payment_period
                        ELSE session_analytics.selected_payment_period
                    END,
                    selected_devices_json=CASE
                        WHEN excluded.building_status IN ('UNKNOWN', 'PLANNED', 'B2B_ONLY') AND excluded.ticket_type != 'ORDER' THEN '[]'
                        WHEN excluded.recommended = 1 THEN excluded.selected_devices_json
                        WHEN excluded.selected_devices_json != '[]' THEN excluded.selected_devices_json
                        ELSE session_analytics.selected_devices_json
                    END,
                    needs_json=CASE
                        WHEN excluded.needs_json != '{}' THEN excluded.needs_json
                        ELSE session_analytics.needs_json
                    END,
                    objections_json=CASE
                        WHEN excluded.objections_json != '[]' THEN excluded.objections_json
                        ELSE session_analytics.objections_json
                    END,
                    ticket_id=CASE
                        WHEN excluded.ticket_id != '' THEN excluded.ticket_id
                        ELSE session_analytics.ticket_id
                    END,
                    ticket_type=CASE
                        WHEN excluded.ticket_type != '' THEN excluded.ticket_type
                        ELSE session_analytics.ticket_type
                    END,
                    agreement_status=CASE
                        WHEN excluded.agreement_status != '' THEN excluded.agreement_status
                        ELSE session_analytics.agreement_status
                    END,
                    total_due_rub=CASE
                        WHEN excluded.total_due_rub IS NOT NULL THEN excluded.total_due_rub
                        WHEN excluded.building_status IN ('UNKNOWN', 'PLANNED', 'B2B_ONLY') AND excluded.ticket_type != 'ORDER' THEN NULL
                        ELSE session_analytics.total_due_rub
                    END,
                    audit_score=COALESCE(excluded.audit_score, session_analytics.audit_score),
                    audit_passed_critical=COALESCE(excluded.audit_passed_critical, session_analytics.audit_passed_critical),
                    audit_checks_json=CASE
                        WHEN excluded.audit_checks_json != '[]' THEN excluded.audit_checks_json
                        ELSE session_analytics.audit_checks_json
                    END,
                    turns_count=MAX(session_analytics.turns_count, excluded.turns_count),
                    duration_s=COALESCE(excluded.duration_s, session_analytics.duration_s),
                    latency_p50_ms=COALESCE(excluded.latency_p50_ms, session_analytics.latency_p50_ms),
                    barge_in_count=MAX(session_analytics.barge_in_count, excluded.barge_in_count)
                """,
                (
                    session_id,
                    source,
                    channel,
                    created_at,
                    updated_at,
                    intent,
                    final_node,
                    building_status,
                    city,
                    street,
                    house,
                    corpus,
                    address_label,
                    address_checked,
                    recommended,
                    post_promo_explained,
                    conditions_confirmed,
                    resumed_from_checkpoint,
                    address_switched,
                    tariff_switched,
                    router_warning,
                    promo_eligible,
                    max_mbps,
                    requested_tariff_id,
                    requested_tariff_verdict,
                    selected_tariff_id,
                    selected_payment_period,
                    selected_devices_json,
                    needs_json,
                    objections_json,
                    ticket_id,
                    ticket_type,
                    agreement_status,
                    total_due_rub,
                    audit_score,
                    audit_passed_critical,
                    audit_checks_json,
                    turns_count,
                    duration_s,
                    latency_p50_ms,
                    barge_in_count,
                ),
            )

    def update_session_voice_metrics(
        self,
        session_id: str,
        *,
        channel: str = "voice",
        duration_s: float | None = None,
        latency_p50_ms: float | None = None,
        barge_in_count: int | None = None,
        audit: AuditReport | None = None,
    ) -> None:
        """Update existing session_analytics row with post-call voice telemetry & audit."""
        clean_sid = str(session_id or "").strip()
        if not clean_sid:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        audit_score = int(audit.score) if audit is not None else None
        audit_passed_critical = (1 if audit.passed_all_critical else 0) if audit is not None else None
        audit_checks_json = (
            json.dumps([c.model_dump() for c in audit.checks], ensure_ascii=False)
            if audit is not None
            else None
        )
        with self._conn:
            self._conn.execute(
                """
                UPDATE session_analytics SET
                    channel=?,
                    updated_at=?,
                    duration_s=COALESCE(?, duration_s),
                    latency_p50_ms=COALESCE(?, latency_p50_ms),
                    barge_in_count=CASE
                        WHEN ? IS NOT NULL THEN MAX(barge_in_count, ?)
                        ELSE barge_in_count
                    END,
                    audit_score=COALESCE(?, audit_score),
                    audit_passed_critical=COALESCE(?, audit_passed_critical),
                    audit_checks_json=CASE
                        WHEN ? IS NOT NULL AND ? != '[]' THEN ?
                        ELSE audit_checks_json
                    END
                WHERE session_id=?
                """,
                (
                    str(channel or "voice"),
                    now_iso,
                    self._opt_float(duration_s),
                    self._opt_float(latency_p50_ms),
                    barge_in_count,
                    int(barge_in_count) if barge_in_count is not None else 0,
                    audit_score,
                    audit_passed_critical,
                    audit_checks_json,
                    audit_checks_json,
                    audit_checks_json,
                    clean_sid,
                ),
            )

    def list_session_analytics(
        self,
        *,
        source: str | None = None,
        limit: int = 2000,
    ) -> list[dict[str, Any]]:
        """List stored PII-free session analytics rows ordered by most recently updated."""
        lim = max(1, min(10000, int(limit)))
        prev_factory = self._conn.row_factory
        self._conn.row_factory = sqlite3.Row
        try:
            if source is not None and source != "all":
                rows = self._conn.execute(
                    "SELECT * FROM session_analytics WHERE source=? ORDER BY updated_at DESC LIMIT ?",
                    (source, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM session_analytics ORDER BY updated_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        finally:
            self._conn.row_factory = prev_factory

        out: list[dict[str, Any]] = []
        for raw in rows:
            item = dict(raw)
            item["selected_devices"] = _safe_json_loads(item.pop("selected_devices_json", "[]"), [])
            if not isinstance(item["selected_devices"], list):
                item["selected_devices"] = []
            raw_needs = _safe_json_loads(item.pop("needs_json", "{}"), {})
            item["needs"] = (
                {k: v for k, v in raw_needs.items() if k not in _PII_KEYS}
                if isinstance(raw_needs, dict)
                else {}
            )
            item["objections"] = _safe_json_loads(item.pop("objections_json", "[]"), [])
            if not isinstance(item["objections"], list):
                item["objections"] = []
            item["audit_checks"] = _safe_json_loads(item.pop("audit_checks_json", "[]"), [])
            if not isinstance(item["audit_checks"], list):
                item["audit_checks"] = []

            for bfield in _ANALYTICS_BOOL_FIELDS:
                item[bfield] = bool(item.get(bfield))
            item["promo_eligible"] = None if item.get("promo_eligible") is None else bool(item["promo_eligible"])
            item["audit_passed_critical"] = (
                None if item.get("audit_passed_critical") is None else bool(item["audit_passed_critical"])
            )
            out.append(item)
        return out

    def list_session_checkpoints_raw(
        self,
        *,
        limit: int = 1000,
    ) -> list[tuple[str, int, float, ConsultState]]:
        """List raw session_checkpoints as (session_id, completed, updated_at_epoch, ConsultState)."""
        lim = max(1, min(10000, int(limit)))
        rows = self._conn.execute(
            "SELECT session_id, completed, updated_at_epoch, state_json FROM session_checkpoints ORDER BY updated_at_epoch DESC LIMIT ?",
            (lim,),
        ).fetchall()
        out: list[tuple[str, int, float, ConsultState]] = []
        for sid, completed, epoch_ts, state_json in rows:
            try:
                st = ConsultState.model_validate_json(state_json)
            except Exception:
                continue
            out.append((str(sid), int(completed), float(epoch_ts), st))
        return out

    def delete_demo_analytics(self) -> dict[str, int]:
        """Remove seeded arena_demo analytics rows, tickets, and checkpoints cleanly."""
        with self._conn:
            c1 = self._conn.execute("DELETE FROM session_analytics WHERE source='arena_demo'").rowcount
            c2 = self._conn.execute("DELETE FROM tickets WHERE session_id LIKE 'demo-arena-%'").rowcount
            c3 = self._conn.execute("DELETE FROM session_checkpoints WHERE session_id LIKE 'demo-arena-%'").rowcount
        return {
            "analytics": max(0, int(c1)),
            "tickets": max(0, int(c2)),
            "checkpoints": max(0, int(c3)),
        }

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
