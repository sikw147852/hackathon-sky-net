"""Offline / LLM Voice Arena runner verifying Marina scenarios and Post-Call Audit scores."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile

from dialog.engine import MarinaDialogEngine
from skynet_domain.storage import SkyNetStorage

_SCENARIOS_PATH = Path(__file__).with_name("scenarios.json")


async def run_all_scenarios() -> tuple[int, int]:
    scenarios = json.loads(_SCENARIOS_PATH.read_text(encoding="utf-8"))
    passed = 0
    total = len(scenarios)

    with tempfile.TemporaryDirectory() as tmp:
        storage = SkyNetStorage(Path(tmp) / "arena.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            for idx, sc in enumerate(scenarios, 1):
                sid = f"arena-{idx}-{sc['id']}"
                await engine.start_session(sid, caller_id=f"arena-{idx}")
                last_res = None
                for turn in sc["turns"]:
                    last_res = await engine.process_turn(sid, turn)
                assert last_res is not None
                ok = True
                reasons: list[str] = []
                if last_res.ticket is None or last_res.ticket.ticket_type.value != sc["expect_ticket_type"]:
                    ok = False
                    reasons.append(f"ticket={last_res.ticket.ticket_type.value if last_res.ticket else None} != {sc['expect_ticket_type']}")
                if "expect_tariff_id" in sc and last_res.state.order_fields.selected_tariff_id != sc["expect_tariff_id"]:
                    ok = False
                    reasons.append(f"tariff={last_res.state.order_fields.selected_tariff_id} != {sc['expect_tariff_id']}")
                if "expect_corpus" in sc and last_res.state.address.corpus != sc["expect_corpus"]:
                    ok = False
                    reasons.append(f"corpus={last_res.state.address.corpus} != {sc['expect_corpus']}")
                score = last_res.audit.score if last_res.audit else 0
                if score < sc.get("expect_min_audit_score", 80):
                    ok = False
                    reasons.append(f"audit={score} < {sc.get('expect_min_audit_score')}")

                status = "PASS" if ok else f"FAIL ({'; '.join(reasons)})"
                print(f"[{status}] {sc['id']} | audit={score}/100 | {sc['title']}")
                if ok:
                    passed += 1
        finally:
            storage.close()

    print(f"\nArena Summary: {passed}/{total} passed")
    return passed, total


def main() -> int:
    passed, total = asyncio.run(run_all_scenarios())
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
