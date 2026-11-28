"""Offline / LLM Voice Arena runner verifying Marina scenarios and Post-Call Audit scores."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import statistics
import tempfile
import time
from typing import Any

from dialog.engine import MarinaDialogEngine
from dialog.prompts import BANNED_MODEL_CODES_RE
from skynet_domain.storage import SkyNetStorage
from tests.arena.llm_simulator import run_slide5_before_after_case

_SCENARIOS_PATH = Path(__file__).with_name("scenarios.json")


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


async def run_all_scenarios_detailed() -> dict[str, Any]:
    scenarios = json.loads(_SCENARIOS_PATH.read_text(encoding="utf-8"))
    passed = 0
    total = len(scenarios)
    results: list[dict[str, Any]] = []
    latencies_ms: list[float] = []
    reply_word_counts: list[int] = []
    price_hallucinations = 0
    jargon_leaks = 0
    model_code_leaks = 0

    with tempfile.TemporaryDirectory() as tmp:
        storage = SkyNetStorage(Path(tmp) / "arena.sqlite3")
        engine = MarinaDialogEngine(storage=storage)
        try:
            for idx, sc in enumerate(scenarios, 1):
                sid = f"arena-{idx:02d}-{sc['id']}"
                caller_id = f"arena-caller-{idx:02d}"
                await engine.start_session(sid, caller_id=caller_id)

                last_res = None
                resumed_seen = False
                t_start = time.perf_counter()

                for turn_idx, turn in enumerate(sc["turns"]):
                    last_res = await engine.process_turn(sid, turn)
                    reply_word_counts.append(len(last_res.reply_text.split()))
                    if last_res.resumed_from_checkpoint:
                        resumed_seen = True

                    if sc.get("interrupt_after_turn") == turn_idx:
                        engine.mark_interrupted(sid, float(sc.get("interrupt_heard_ratio", 0.45)))
                    else:
                        engine.mark_reply_delivered(sid, last_res.reply_text, 1.0)

                    if sc.get("simulate_drop_after_turn") == turn_idx:
                        await engine.simulate_drop(sid)
                        sid = f"{sid}-resumed"
                        engine = MarinaDialogEngine(storage=storage)
                        resume_res = await engine.start_session(sid, caller_id=caller_id)
                        if resume_res.resumed_from_checkpoint:
                            resumed_seen = True

                elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
                latencies_ms.append(elapsed_ms)
                assert last_res is not None

                ok = True
                reasons: list[str] = []

                if last_res.ticket is None or last_res.ticket.ticket_type.value != sc["expect_ticket_type"]:
                    ok = False
                    actual_tt = last_res.ticket.ticket_type.value if last_res.ticket else None
                    reasons.append(f"ticket={actual_tt} != {sc['expect_ticket_type']}")

                if "expect_tariff_id" in sc and last_res.state.order_fields.selected_tariff_id != sc["expect_tariff_id"]:
                    ok = False
                    reasons.append(
                        f"tariff={last_res.state.order_fields.selected_tariff_id} != {sc['expect_tariff_id']}"
                    )

                if "expect_corpus" in sc and last_res.state.address.corpus != sc["expect_corpus"]:
                    ok = False
                    reasons.append(f"corpus={last_res.state.address.corpus} != {sc['expect_corpus']}")

                if sc.get("expect_router_warning"):
                    has_warn = bool(last_res.state.recommendations and last_res.state.recommendations.router_warning)
                    if not has_warn:
                        ok = False
                        reasons.append("missing router_warning")

                if "expect_recommended_device" in sc:
                    devs = [
                        d.device_id
                        for d in (last_res.state.recommendations.equipment if last_res.state.recommendations else [])
                        if d.needed == "RECOMMENDED"
                    ]
                    if sc["expect_recommended_device"] not in devs:
                        ok = False
                        reasons.append(f"device {sc['expect_recommended_device']} not in {devs}")

                if "expect_requested_verdict" in sc:
                    req_chk = (
                        last_res.state.recommendations.requested_tariff_check
                        if last_res.state.recommendations
                        else None
                    )
                    actual_v = req_chk.verdict_code if req_chk else None
                    if actual_v != sc["expect_requested_verdict"]:
                        ok = False
                        reasons.append(f"requested_verdict={actual_v} != {sc['expect_requested_verdict']}")

                if "expect_needs_tv" in sc and last_res.state.needs.needs_tv is not sc["expect_needs_tv"]:
                    ok = False
                    reasons.append(f"needs_tv={last_res.state.needs.needs_tv} != {sc['expect_needs_tv']}")

                if sc.get("expect_external_ip"):
                    top = (
                        last_res.state.recommendations.top_tariffs[0]
                        if (last_res.state.recommendations and last_res.state.recommendations.top_tariffs)
                        else None
                    )
                    if top is None or not top.includes_external_ip:
                        ok = False
                        reasons.append("top tariff missing external IP")

                if sc.get("expect_resumed") and not resumed_seen:
                    ok = False
                    reasons.append("session did not resume from checkpoint")

                score = last_res.audit.score if last_res.audit else 0
                if score < sc.get("expect_min_audit_score", 80):
                    ok = False
                    reasons.append(f"audit={score} < {sc.get('expect_min_audit_score')}")

                if last_res.audit:
                    checks_map = {c.code: c.passed for c in last_res.audit.checks}
                    if not checks_map.get("NO_HALLUCINATED_PRICES", True):
                        price_hallucinations += 1
                    if not checks_map.get("NO_TECH_JARGON_OR_CLICHES", True):
                        jargon_leaks += 1
                ctx = engine.get_context(sid)
                if ctx is not None:
                    assistant_blob = " ".join(t.text for t in ctx.transcript if t.role == "assistant")
                    if BANNED_MODEL_CODES_RE.search(assistant_blob):
                        model_code_leaks += 1

                status = "PASS" if ok else f"FAIL ({'; '.join(reasons)})"
                print(f"[{status}] {sc['id']} | audit={score}/100 | {elapsed_ms}ms | {sc['title']}")
                if ok:
                    passed += 1

                results.append(
                    {
                        "id": sc["id"],
                        "category": sc.get("category", "general"),
                        "title": sc["title"],
                        "passed": ok,
                        "reasons": reasons,
                        "audit_score": score,
                        "ticket_type": last_res.ticket.ticket_type.value if last_res.ticket else None,
                        "ticket_id": last_res.ticket.ticket_id if last_res.ticket else None,
                        "selected_tariff_id": last_res.state.order_fields.selected_tariff_id,
                        "latency_ms": elapsed_ms,
                    }
                )
        finally:
            storage.close()

    avg_score = round(statistics.mean(r["audit_score"] for r in results), 2) if results else 0.0
    avg_reply_words = round(statistics.mean(reply_word_counts), 2) if reply_word_counts else 0.0
    max_reply_words = max(reply_word_counts) if reply_word_counts else 0
    summary = {
        "total": total,
        "passed": passed,
        "pass_rate_pct": round((passed / total) * 100.0, 2) if total else 0.0,
        "avg_audit_score": avg_score,
        "avg_reply_words": avg_reply_words,
        "max_reply_words": max_reply_words,
        "price_hallucinations": price_hallucinations,
        "jargon_leaks": jargon_leaks,
        "model_code_leaks": model_code_leaks,
        "latency_p50_ms": _percentile(latencies_ms, 50),
        "latency_p95_ms": _percentile(latencies_ms, 95),
        "results": results,
    }
    print(
        f"\nArena Summary: {passed}/{total} passed ({summary['pass_rate_pct']}%) | "
        f"avg_audit={avg_score}/100 | avg_reply_words={avg_reply_words} (max={max_reply_words}) | "
        f"price_hallucinations={price_hallucinations} | "
        f"model_code_leaks={model_code_leaks} | jargon_leaks={jargon_leaks} | "
        f"p50={summary['latency_p50_ms']}ms | p95={summary['latency_p95_ms']}ms"
    )
    return summary


async def run_all_scenarios() -> tuple[int, int]:
    summary = await run_all_scenarios_detailed()
    return summary["passed"], summary["total"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Clodex SkyNet Voice Arena runner")
    parser.add_argument("--report", type=Path, default=None, help="Optional JSON output path")
    parser.add_argument("--slide5", action="store_true", help="Also run Slide 5 Before/After benchmark")
    args = parser.parse_args()

    summary = asyncio.run(run_all_scenarios_detailed())
    if args.slide5:
        slide5 = asyncio.run(run_slide5_before_after_case())
        summary["slide5_before_after"] = slide5
        print("\n=== SLIDE 5 BEFORE / AFTER ===")
        print(json.dumps(slide5, ensure_ascii=False, indent=2))

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    return 0 if summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
