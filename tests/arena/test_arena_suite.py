"""Pytest verification of the 36-scenario Voice Arena and Slide 5 Before/After proof."""
from __future__ import annotations

import asyncio

from tests.arena.llm_simulator import run_slide5_before_after_case
from tests.arena.run_arena import run_all_scenarios_detailed


def test_voice_arena_36_scenarios_all_pass():
    summary = asyncio.run(run_all_scenarios_detailed())
    assert summary["total"] >= 30
    assert summary["passed"] == summary["total"], f"Failed scenarios: {[r for r in summary['results'] if not r['passed']]}"
    assert summary["price_hallucinations"] == 0
    assert summary["model_code_leaks"] == 0
    assert summary["avg_audit_score"] >= 90.0


def test_slide5_before_after_reproducible():
    proof = asyncio.run(run_slide5_before_after_case())
    assert proof["before"]["passed"] is False
    assert proof["before"]["ticket_type"] == "ORDER"
    assert proof["before"]["corpus"] == "1"
    assert proof["before"]["audit_score"] <= 50

    assert proof["after"]["passed"] is True
    assert proof["after"]["ticket_type"] == "ADDRESS_CHECK"
    assert proof["after"]["corpus"] == "2"
    assert proof["after"]["verified"] is False
    assert proof["after"]["audit_score"] == 100
