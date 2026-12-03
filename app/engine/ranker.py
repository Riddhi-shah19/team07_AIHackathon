"""Stage 3a: Hybrid Relevance, Version-Drift, Resolution-Quality, Counts & Novelty Gate Ranker."""

from __future__ import annotations

import re
from typing import Any, Optional

from app.config import settings
from app.engine.retriever import KnowledgeItem, RetrievedCandidate
from app.models import (
    DiagnosticSignals,
    EmergingIncidentAlert,
    NovelIssueAlert,
    ResolutionQuality,
    ScoreBreakdown,
    SimilarCounts,
    SourceType,
    VersionStatus,
)


def parse_version(ver: Optional[str]) -> Optional[tuple[int, int, int]]:
    """Parse semantic version string like '2.5.1' or 'v2.5' into (major, minor, patch)."""
    if not ver:
        return None
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", ver)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def evaluate_version_compatibility(
    customer_version: Optional[str],
    item: KnowledgeItem,
    bug_fixed_versions: Optional[dict[str, str]] = None,
) -> tuple[float, VersionStatus, str, str]:
    """Return (multiplier, version_status, version_info_label, human_note)."""
    cust_v = parse_version(customer_version)
    raw = item.raw

    # Check if a playbook/past_case specifically mitigates a bug already fixed in <= customer_version
    linked_bug = raw.get("linked_bug_id")
    if cust_v is not None and linked_bug and bug_fixed_versions and linked_bug in bug_fixed_versions:
        fixed_str = bug_fixed_versions[linked_bug]
        fixed_v = parse_version(fixed_str)
        if fixed_v is not None and cust_v[:2] >= fixed_v[:2]:
            # Playbooks like PB-GE-104 can still cover current versions if listed in applicable_versions
            if item.source_type == "playbook" and customer_version in raw.get("applicable_versions", []):
                return (
                    1.08,
                    "compatible",
                    f"Applies to {', '.join(raw.get('applicable_versions', []))} (note: {linked_bug} fixed in v{fixed_str})",
                    f"Playbook applies to v{customer_version}; note that historical bug {linked_bug} was fixed in v{fixed_str}.",
                )
            ver_label = f"v{raw.get('product_version', 'unknown')} (Linked {linked_bug} fixed in v{fixed_str})"
            return (
                0.42,
                "version_mismatch",
                ver_label,
                f"Version note: linked bug {linked_bug} was fixed in v{fixed_str}, though symptoms/runbook steps may still help verify configuration.",
            )

    if item.source_type == "bug":
        affected = raw.get("affected_versions", [])
        fixed_in = raw.get("fixed_in_version")
        version_info = f"Affects {', '.join(affected)}" + (f" | Fixed in v{fixed_in}" if fixed_in else " | Unfixed")

        if cust_v is None:
            return 0.90, "verify_version", version_info, "Customer version unspecified — verify version before applying."

        fixed_v = parse_version(fixed_in)
        if fixed_v is not None and cust_v[:2] >= fixed_v[:2]:
            return (
                0.30,
                "version_mismatch",
                version_info,
                f"Version mismatch: bug was fixed in v{fixed_in}, customer is on v{customer_version}.",
            )

        for av in affected:
            pv = parse_version(av)
            if pv and pv[:2] == cust_v[:2]:
                return 1.15, "exact_match", version_info, f"Exact match for customer version v{customer_version}."

        for av in affected:
            pv = parse_version(av)
            if pv and pv[0] == cust_v[0] and abs(pv[1] - cust_v[1]) == 1:
                return (
                    0.65,
                    "minor_drift",
                    version_info,
                    f"Version drift: bug affects {', '.join(affected)}, customer is on v{customer_version}.",
                )

        return (
            0.35,
            "version_mismatch",
            version_info,
            f"Version mismatch: bug applies to {', '.join(affected)}, not v{customer_version}.",
        )

    if item.source_type == "playbook":
        applicable = raw.get("applicable_versions", [])
        version_info = f"Applies to {', '.join(applicable)}"
        if cust_v is None:
            return 0.92, "verify_version", version_info, "Confirm customer version matches playbook scope."

        for av in applicable:
            pv = parse_version(av)
            if pv and pv[:2] == cust_v[:2]:
                return 1.12, "compatible", version_info, f"Verified compatible with v{customer_version}."

        return (
            0.40,
            "version_mismatch",
            version_info,
            f"Version mismatch: playbook covers {', '.join(applicable)}; customer is on v{customer_version}.",
        )

    rec_ver_str = raw.get("product_version")
    version_info = f"v{rec_ver_str}" if rec_ver_str else "Version unknown"
    rec_v = parse_version(rec_ver_str)

    if cust_v is None or rec_v is None:
        return 0.90, "verify_version", version_info, "Version not confirmed on both records."

    if cust_v[:2] == rec_v[:2]:
        return 1.15, "exact_match", version_info, f"Exact version match (v{rec_ver_str})."

    if cust_v[0] == rec_v[0] and abs(cust_v[1] - rec_v[1]) == 1:
        # Check if same major release line (e.g. 2.4 vs 2.5)
        return (
            0.78,
            "minor_drift",
            version_info,
            f"Minor version drift: precedent is v{rec_ver_str}, customer is v{customer_version}.",
        )

    return (
        0.35,
        "version_mismatch",
        version_info,
        f"Outdated version warning: precedent is v{rec_ver_str} vs customer v{customer_version}.",
    )


def evaluate_resolution_quality(item: KnowledgeItem) -> tuple[float, ResolutionQuality]:
    """Weight verified resolved cases & official playbooks higher than unverified or dead-end threads."""
    raw = item.raw
    if item.source_type == "playbook":
        return (1.15 if raw.get("verified") else 0.75), "official_playbook"
    if item.source_type == "active_case":
        return 1.05, "active_peer"
    if item.source_type == "bug":
        status = raw.get("status", "open")
        return (1.08 if status in ("open", "fix_in_progress") else 0.85), "known_bug"

    rq = raw.get("resolution_quality", "unverified_workaround")
    if rq == "confirmed_fix":
        return 1.15, "confirmed_fix"
    if rq == "unverified_workaround":
        return 0.58, "unverified_workaround"
    return 0.25, "no_response_dead_end"


def evaluate_recency(item: KnowledgeItem) -> float:
    if item.source_type != "active_case":
        return 1.0
    hours = item.raw.get("hours_ago", 24)
    if hours <= 6:
        return 1.12
    if hours <= 24:
        return 1.06
    return 1.0


def _component_score(signal_comp: str, item_comp: str) -> float:
    if not signal_comp or signal_comp in ("unknown", "general"):
        return 0.5
    if signal_comp == item_comp:
        return 1.0
    # Skills & agent_creation are tightly related
    if {signal_comp, item_comp} == {"skills", "agent_creation"}:
        return 0.80
    # Model armor & errors (500-family) are partially related
    if {signal_comp, item_comp} == {"model_armor", "errors"}:
        return 0.55
    if item_comp == "general":
        return 0.45
    return 0.1


def score_candidates(
    candidates_by_source: dict[SourceType, list[RetrievedCandidate]],
    signals: DiagnosticSignals,
    feedback_adjustments: dict[str, Any],
    bug_fixed_versions: Optional[dict[str, str]] = None,
) -> dict[SourceType, list[dict[str, Any]]]:
    """Apply composite scoring across all retrieved candidates."""
    if "by_id" in feedback_adjustments:
        by_id: dict[str, dict[str, int]] = feedback_adjustments.get("by_id", {})
        by_id_comp: dict[tuple[str, str], dict[str, int]] = feedback_adjustments.get("by_id_component", {})
    else:
        by_id = feedback_adjustments
        by_id_comp = {}

    scored: dict[SourceType, list[dict[str, Any]]] = {
        "past_case": [],
        "playbook": [],
        "bug": [],
        "active_case": [],
    }

    for source_type, candidates in candidates_by_source.items():
        for cand in candidates:
            item = cand.item
            comp_score = _component_score(signals.component, item.component)
            ver_mult, ver_status, ver_info, ver_note = evaluate_version_compatibility(
                signals.product_version, item, bug_fixed_versions
            )
            qual_mult, res_quality = evaluate_resolution_quality(item)
            rec_mult = evaluate_recency(item)

            fb = by_id.get(item.id, {})
            comp_fb = by_id_comp.get((item.id, signals.component), {})

            helpful_global = fb.get("helpful_confirmed", 0)
            helpful_comp = comp_fb.get("helpful_confirmed", 0)
            neg_global = fb.get("not_relevant", 0) + fb.get("outdated_version", 0)
            neg_comp = comp_fb.get("not_relevant", 0) + comp_fb.get("outdated_version", 0)

            helpful_delta = min(0.24, helpful_global * 0.04 + helpful_comp * 0.08)
            negative_delta = min(0.45, neg_global * 0.08 + neg_comp * 0.14)
            fb_boost = round(helpful_delta - negative_delta, 3)

            base = 0.55 * cand.semantic_score + 0.30 * cand.lexical_score + 0.15 * comp_score
            if signals.component not in ("", "unknown", "general") and comp_score < 0.2:
                base *= 0.40

            final = max(0.0, min(1.0, base * ver_mult * qual_mult * rec_mult + fb_boost))

            breakdown = ScoreBreakdown(
                semantic_score=round(cand.semantic_score, 3),
                lexical_score=round(cand.lexical_score, 3),
                component_score=round(comp_score, 3),
                version_multiplier=round(ver_mult, 3),
                quality_multiplier=round(qual_mult, 3),
                recency_multiplier=round(rec_mult, 3),
                feedback_boost=fb_boost,
                final_score=round(final, 3),
            )

            scored[source_type].append(
                {
                    "item": item,
                    "breakdown": breakdown,
                    "version_status": ver_status,
                    "version_info": ver_info,
                    "version_note": ver_note,
                    "resolution_quality": res_quality,
                    "helpful_count": helpful_global,
                    "not_relevant_count": neg_global,
                    "duplicate_link_count": fb.get("duplicate_links", 0),
                }
            )

        scored[source_type].sort(key=lambda x: x["breakdown"].final_score, reverse=True)

    return scored


def compute_similar_counts(
    scored: dict[SourceType, list[dict[str, Any]]],
    min_score: float = 0.32,
) -> SimilarCounts:
    """Count total relevant matches across each of the 4 repositories."""
    resolved_cnt = sum(1 for e in scored["past_case"] if e["breakdown"].final_score >= min_score)
    pb_cnt = sum(1 for e in scored["playbook"] if e["breakdown"].final_score >= min_score)
    bug_cnt = sum(1 for e in scored["bug"] if e["breakdown"].final_score >= min_score)
    open_cnt = sum(1 for e in scored["active_case"] if e["breakdown"].final_score >= min_score)
    return SimilarCounts(
        resolved_cases=resolved_cnt,
        playbooks=pb_cnt,
        bugs=bug_cnt,
        open_cases=open_cnt,
        total=resolved_cnt + pb_cnt + bug_cnt + open_cnt,
    )


def detect_triage_mode(
    scored: dict[SourceType, list[dict[str, Any]]],
    signals: DiagnosticSignals,
) -> tuple[str, Optional[EmergingIncidentAlert], Optional[NovelIssueAlert]]:
    """Determine if the ticket triggers Emerging Incident Alert or Novel Issue Guardrail."""
    strong_active = [
        entry
        for entry in scored["active_case"]
        if entry["breakdown"].final_score >= settings.emerging_incident_threshold
        and entry["version_status"] in ("exact_match", "compatible", "verify_version")
        and entry["breakdown"].component_score >= 0.8
    ]

    emerging_alert: Optional[EmergingIncidentAlert] = None
    if strong_active:
        ids = [e["item"].id for e in strong_active]
        tsrs = list(dict.fromkeys([e["item"].raw.get("assigned_tsr", "Peer TSR") for e in strong_active]))
        bug_ids = list(
            dict.fromkeys([e["item"].raw.get("linked_bug_id") for e in strong_active if e["item"].raw.get("linked_bug_id")])
        )
        emerging_alert = EmergingIncidentAlert(
            title=f"Concurrent Open Case(s) Detected ({len(ids)} Active)",
            summary=(
                f"Active case(s) {', '.join(ids)} match this {signals.component} issue. "
                "Check peer findings or link duplicates."
            ),
            active_case_ids=ids,
            investigating_tsrs=tsrs,
            linked_bug_ids=bug_ids,
        )

    verified_scores: list[float] = []
    for entry in scored["past_case"]:
        if entry["resolution_quality"] == "confirmed_fix":
            verified_scores.append(entry["breakdown"].final_score)
    for entry in scored["playbook"]:
        if entry["item"].raw.get("category") != "diagnostic" and entry["version_status"] != "version_mismatch":
            verified_scores.append(entry["breakdown"].final_score)
    for entry in scored["bug"]:
        if entry["version_status"] != "version_mismatch":
            verified_scores.append(entry["breakdown"].final_score)

    highest_verified = max(verified_scores) if verified_scores else 0.0

    if not emerging_alert and highest_verified < settings.novel_issue_threshold:
        novel_alert = NovelIssueAlert(
            title="Novel / Low-Confidence Issue — Speculative Fixes Suppressed",
            reason=(
                f"Highest verified precedent scored {round(highest_verified * 100)}% "
                f"(below {round(settings.novel_issue_threshold * 100)}% confidence threshold)."
            ),
            recommended_action=(
                "Use the diagnostic collection playbook below to gather tenant traces and flag a Knowledge Gap."
            ),
            highest_verified_score=round(highest_verified, 3),
        )
        return "novel_issue_fallback", None, novel_alert

    if emerging_alert:
        return "emerging_incident", emerging_alert, None

    return "standard", None, None
