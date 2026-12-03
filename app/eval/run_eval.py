"""Automated Trap Coverage Matrix & Retrieval Accuracy Evaluator."""

from __future__ import annotations

import json
from typing import Any

from app.config import DATA_DIR
from app.engine.extractor import extract_signals
from app.engine.ranker import detect_triage_mode, score_candidates
from app.engine.retriever import MultiSourceRetriever
from app.engine.synthesizer import synthesize_results
from app.models import TicketInput
from app.providers.gemini_client import GeminiClient


def run_evaluation(
    retriever: MultiSourceRetriever,
    client: GeminiClient,
    feedback_adjustments: dict[str, dict[str, int]] | None = None,
    live_cases: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate all benchmark scenarios in data/eval_cases.json and return pass/fail metrics."""
    eval_path = DATA_DIR / "eval_cases.json"
    cases = json.loads(eval_path.read_text(encoding="utf-8"))
    adjustments = feedback_adjustments or {}

    results: list[dict[str, Any]] = []
    passed_count = 0

    bug_fixed_versions = {
        it.id: str(it.raw["fixed_in_version"])
        for it in retriever.static_items
        if it.source_type == "bug" and it.raw.get("fixed_in_version")
    }

    for case in cases:
        ticket = TicketInput(**case["ticket"])
        signals = extract_signals(ticket, client)
        raw_cands = retriever.retrieve(
            signals,
            ticket.description,
            live_cases=live_cases,
            exclude_case_id=ticket.ticket_id,
        )
        scored = score_candidates(raw_cands, signals, adjustments, bug_fixed_versions)
        mode, _, _ = detect_triage_mode(scored, signals)
        by_source, top_overall, _ = synthesize_results(ticket, signals, scored, mode, retriever, client)

        all_surfaced = [c for lst in by_source.values() for c in lst]
        surfaced_map = {c.id: c for c in all_surfaced}
        scored_map = {e["item"].id: e for lst in scored.values() for e in lst}
        top_ids = [c.id for c in top_overall]

        exp = case["expected"]
        mode_ok = mode == exp["mode"]

        expected_ids: list[str] = exp["expected_ids"]
        hits = [eid for eid in expected_ids if eid in surfaced_map]
        recall = len(hits) / len(expected_ids) if expected_ids else 1.0

        down_ids: list[str] = exp.get("downweighted_ids", [])
        ranking_ok = True
        if hits and down_ids:
            min_expected_score = min(surfaced_map[h].score_breakdown.final_score for h in hits)
            for did in down_ids:
                if did in surfaced_map and surfaced_map[did].score_breakdown.final_score >= min_expected_score:
                    ranking_ok = False

        must_flag = exp.get("must_flag_version_mismatch_on", [])
        version_flags_ok = True
        for vid in must_flag:
            entry = scored_map.get(vid)
            if entry is None or entry["version_status"] not in ("version_mismatch", "minor_drift"):
                version_flags_ok = False

        scenario_pass = mode_ok and recall == 1.0 and ranking_ok and version_flags_ok
        if scenario_pass:
            passed_count += 1

        results.append(
            {
                "eval_id": case["eval_id"],
                "name": case["name"],
                "trap_category": case["trap_category"],
                "passed": scenario_pass,
                "expected_mode": exp["mode"],
                "actual_mode": mode,
                "expected_ids": expected_ids,
                "matched_ids": hits,
                "recall": round(recall, 2),
                "top_overall_ids": top_ids,
                "ranking_guardrail_ok": ranking_ok,
                "version_flag_ok": version_flags_ok,
            }
        )

    total = len(cases)
    return {
        "total_scenarios": total,
        "passed_scenarios": passed_count,
        "pass_rate": round((passed_count / total) * 100, 1) if total else 0.0,
        "provider": client.provider_name,
        "scenarios": results,
    }


if __name__ == "__main__":
    cli_client = GeminiClient()
    cli_retriever = MultiSourceRetriever(cli_client)
    report = run_evaluation(cli_retriever, cli_client)
    print(json.dumps(report, indent=2))
