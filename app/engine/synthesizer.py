"""Stage 3b: Grounded Synthesis Engine ordered strictly: Resolved Cases -> Playbooks -> Bugs -> Open Cases."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.engine.retriever import KnowledgeItem, MultiSourceRetriever
from app.models import (
    Citation,
    DiagnosticSignals,
    PrecedentCard,
    ScoreBreakdown,
    SourceType,
    TicketInput,
)
from app.providers.gemini_client import GeminiClient


class _SynthesizedCardContent(BaseModel):
    id: str
    why_matched: str
    key_differences: list[str] = Field(default_factory=list)
    action_steps: list[str] = Field(default_factory=list)


class _BatchSynthesisOutput(BaseModel):
    cards: list[_SynthesizedCardContent]
    draft_internal_note: str


_SYNTHESIS_SYSTEM_PROMPT = """You are a grounded Gemini Enterprise Business Edition Support Synthesis Engine.
For each retrieved precedent record, write:
1. `why_matched`: 1-2 concise sentences explaining why this record matches the customer's extracted signals.
2. `key_differences`: Explicit discrepancies (version mismatch, 24-hr cancellation eligibility delta, unverified status).
3. `action_steps`: Step-by-step troubleshooting/policy actions grounded ONLY in the retrieved record.
4. `draft_internal_note`: A short internal TSR triage summary (STRICTLY for TSR/Team Lead review, never auto-sent).

CRITICAL GROUNDING RULES:
- NEVER invent commands, bug IDs, or policies not present in the provided record text.
- If the mode is `novel_issue_fallback`, state that no verified match was found and focus strictly on safe diagnostic collection."""


# Strict display & ranking priority requested by user:
# 1. Resolved Closed Cases -> 2. Playbooks -> 3. Known Bugs -> 4. Open Cases
ORDERED_SOURCE_TYPES: tuple[SourceType, ...] = ("past_case", "playbook", "bug", "active_case")
SOURCE_KEY_MAP: dict[SourceType, str] = {
    "past_case": "resolved_cases",
    "playbook": "playbooks",
    "bug": "bugs",
    "active_case": "open_cases",
}


def synthesize_results(
    ticket: TicketInput,
    signals: DiagnosticSignals,
    scored: dict[SourceType, list[dict[str, Any]]],
    mode: str,
    retriever: MultiSourceRetriever,
    client: GeminiClient,
    max_per_source: int = 4,
) -> tuple[dict[str, list[PrecedentCard]], list[PrecedentCard], str]:
    """Build explainable, citation-verified PrecedentCards in exact category priority order."""
    selected: dict[SourceType, list[dict[str, Any]]] = {
        "past_case": scored["past_case"][:max_per_source],
        "playbook": scored["playbook"][:max_per_source],
        "bug": scored["bug"][:max_per_source],
        "active_case": scored["active_case"][:max_per_source],
    }

    if mode == "novel_issue_fallback":
        diag_items = retriever.get_diagnostic_playbooks(signals.component)
        diag_entries: list[dict[str, Any]] = []
        for idx, dit in enumerate(diag_items[:2]):
            score_val = 0.74 if idx == 0 else 0.60
            diag_entries.append(
                {
                    "item": dit,
                    "breakdown": ScoreBreakdown(
                        semantic_score=score_val,
                        lexical_score=0.25,
                        component_score=1.0 if dit.component == signals.component else 0.5,
                        version_multiplier=1.1,
                        quality_multiplier=1.15,
                        recency_multiplier=1.0,
                        feedback_boost=0.0,
                        final_score=score_val,
                    ),
                    "version_status": "compatible",
                    "version_info": f"Applies to {', '.join(dit.raw.get('applicable_versions', []))}",
                    "version_note": "Safe read-only diagnostic collection playbook.",
                    "resolution_quality": "official_playbook",
                    "helpful_count": 0,
                    "duplicate_link_count": 0,
                }
            )
        selected["playbook"] = diag_entries
        selected["past_case"] = [
            e for e in selected["past_case"] if e["resolution_quality"] == "confirmed_fix"
        ][:1]

    all_entries = [e for st in ORDERED_SOURCE_TYPES for e in selected[st]]
    llm_map: dict[str, _SynthesizedCardContent] = {}
    draft_note = ""

    llm_out = _call_llm_synthesis(ticket, signals, all_entries, mode, client)
    if llm_out is not None:
        llm_map = {c.id: c for c in llm_out.cards}
        draft_note = llm_out.draft_internal_note

    results_by_source: dict[str, list[PrecedentCard]] = {
        "resolved_cases": [],
        "playbooks": [],
        "bugs": [],
        "open_cases": [],
    }

    ordered_cards: list[PrecedentCard] = []
    for st in ORDERED_SOURCE_TYPES:
        for entry in selected[st]:
            card = _build_verified_card(entry, signals, mode, llm_map.get(entry["item"].id))
            results_by_source[SOURCE_KEY_MAP[st]].append(card)
        # Ensure each category is sorted descending by relevance score
        results_by_source[SOURCE_KEY_MAP[st]].sort(
            key=lambda c: c.score_breakdown.final_score, reverse=True
        )
        # Append top 2 per category into top_overall preserving strict category order:
        # Resolved Cases -> Playbooks -> Bugs -> Open Cases
        ordered_cards.extend(results_by_source[SOURCE_KEY_MAP[st]][:2])

    if not draft_note:
        draft_note = _build_fallback_draft_note(ticket, signals, ordered_cards, mode)

    return results_by_source, ordered_cards, draft_note


def _call_llm_synthesis(
    ticket: TicketInput,
    signals: DiagnosticSignals,
    entries: list[dict[str, Any]],
    mode: str,
    client: GeminiClient,
) -> _BatchSynthesisOutput | None:
    if not client.is_live or not entries:
        return None

    records_dump = []
    for e in entries:
        it: KnowledgeItem = e["item"]
        records_dump.append(
            {
                "id": it.id,
                "source_type": it.source_type,
                "version_status": e["version_status"],
                "version_note": e["version_note"],
                "resolution_quality": e["resolution_quality"],
                "record": it.raw,
            }
        )

    prompt = (
        f"Triage Mode: {mode}\n"
        f"Ticket: {ticket.ticket_id} - {ticket.title}\n"
        f"Extracted Signals: {signals.model_dump_json()}\n"
        f"Retrieved Precedents:\n{records_dump}"
    )
    return client.generate_structured(
        prompt=prompt,
        system_instruction=_SYNTHESIS_SYSTEM_PROMPT,
        schema=_BatchSynthesisOutput,
    )


def _build_verified_card(
    entry: dict[str, Any],
    signals: DiagnosticSignals,
    mode: str,
    llm_content: _SynthesizedCardContent | None,
) -> PrecedentCard:
    item: KnowledgeItem = entry["item"]
    raw = item.raw
    breakdown: ScoreBreakdown = entry["breakdown"]
    score = breakdown.final_score
    conf_label = "High" if score >= 0.70 else ("Medium" if score >= 0.45 else "Low")

    commands = _extract_grounded_commands(item)
    default_why, default_diffs, default_steps = _deterministic_card_narrative(entry, signals, mode)

    why_matched = llm_content.why_matched if llm_content else default_why
    key_diffs = llm_content.key_differences if (llm_content and llm_content.key_differences) else default_diffs
    action_steps = llm_content.action_steps if (llm_content and llm_content.action_steps) else default_steps

    if entry["version_status"] in ("version_mismatch", "minor_drift") and entry["version_note"] not in key_diffs:
        key_diffs = [entry["version_note"], *key_diffs]
    if entry["resolution_quality"] in ("unverified_workaround", "no_response_dead_end"):
        warn = "Unverified / dead-end thread: do not apply without engineering validation."
        if warn not in key_diffs:
            key_diffs = [warn, *key_diffs]

    not_rel_cnt = entry.get("not_relevant_count", 0)
    if not_rel_cnt > 0:
        fb_warn = f"Downweighted by TSR feedback: marked Not Relevant ({not_rel_cnt}x) in prior triage."
        if fb_warn not in key_diffs:
            key_diffs = [fb_warn, *key_diffs]

    citations = _build_citations(item)
    status = str(raw.get("status", "verified" if raw.get("verified") else "open"))

    metadata = {
        "assigned_tsr": raw.get("assigned_tsr"),
        "opened_at": raw.get("opened_at"),
        "hours_ago": raw.get("hours_ago"),
        "linked_bug_id": raw.get("linked_bug_id") or raw.get("workaround_playbook_id"),
        "owner_team": raw.get("owner_team"),
        "fixed_in_version": raw.get("fixed_in_version"),
        "category": raw.get("category"),
        "helpful_count": entry.get("helpful_count", 0),
        "not_relevant_count": entry.get("not_relevant_count", 0),
        "duplicate_link_count": entry.get("duplicate_link_count", 0),
    }

    return PrecedentCard(
        id=item.id,
        source_type=item.source_type,
        title=item.title,
        status=status,
        component=item.component,
        version_info=entry["version_info"],
        version_status=entry["version_status"],
        version_note=entry["version_note"],
        resolution_quality=entry["resolution_quality"],
        confidence_label=conf_label,
        score_breakdown=breakdown,
        why_matched=why_matched,
        key_differences=key_diffs,
        action_steps=action_steps,
        commands=commands,
        citations=citations,
        metadata={k: v for k, v in metadata.items() if v is not None},
        raw_record=raw,
    )


def _extract_grounded_commands(item: KnowledgeItem) -> list[str]:
    raw = item.raw
    if item.source_type == "playbook":
        return list(raw.get("verification_commands", []))
    if item.source_type == "past_case":
        return list(raw.get("commands", []))
    return []


def _deterministic_card_narrative(
    entry: dict[str, Any],
    signals: DiagnosticSignals,
    mode: str,
) -> tuple[str, list[str], list[str]]:
    item: KnowledgeItem = entry["item"]
    raw = item.raw
    diffs: list[str] = []

    if item.source_type == "active_case":
        why = (
            f"Matches open peer case {item.id} on {item.component} "
            f"(v{raw.get('product_version', '2.5')}) handled by {raw.get('assigned_tsr', 'Peer TSR')}."
        )
        steps = [
            f"Coordinate with case owner: {raw.get('assigned_tsr', 'Peer TSR')}.",
            f"Peer notes: {raw.get('preliminary_notes', 'Check live ticket notes.')}",
            "Link as duplicate open case if root cause matches.",
        ]
    elif item.source_type == "bug":
        why = (
            f"Symptoms align with engineering record {item.id}: "
            f"'{raw.get('title')}' ({', '.join(raw.get('error_codes', [])) or item.component})."
        )
        pb_id = raw.get("workaround_playbook_id")
        steps = [
            f"Bug status: {raw.get('status')} (Owner: {raw.get('owner_team', 'Engineering')}).",
            f"Follow linked playbook {pb_id}." if pb_id else "Collect diagnostic bundle and attach to bug.",
        ]
    elif item.source_type == "playbook":
        if mode == "novel_issue_fallback" and raw.get("category") == "diagnostic":
            why = (
                f"Surfaced as a safe diagnostic collection playbook because no verified "
                "bug or resolved case met the confidence gate."
            )
        else:
            why = (
                f"Official runbook / policy {item.id} for {item.component} "
                f"({', '.join(raw.get('applicable_versions', []))})."
            )
        steps = list(raw.get("steps", []))
    else:  # past_case
        why = (
            f"Resolved closed case {item.id} ({raw.get('status')}) with matching {item.component} "
            f"symptoms: '{raw.get('customer_symptom', '')[:110]}'."
        )
        if entry["resolution_quality"] == "no_response_dead_end":
            steps = ["Do not rely on this thread — closed with no customer response."]
        elif entry["resolution_quality"] == "unverified_workaround":
            steps = ["Treat with caution: speculative/unverified workaround only."]
        else:
            steps = list(raw.get("resolution_steps", []))

    if not diffs and entry["version_status"] == "exact_match":
        diffs.append("No version or policy conflicts detected.")

    return why, diffs, steps


def _build_citations(item: KnowledgeItem) -> list[Citation]:
    raw = item.raw
    citations: list[Citation] = []
    if item.source_type == "bug":
        citations.append(
            Citation(
                source_id=item.id,
                section="Technical Description",
                snippet=raw.get("technical_description", "")[:220],
            )
        )
    elif item.source_type == "playbook":
        citations.append(
            Citation(
                source_id=item.id,
                section="Prerequisites & Policy Steps",
                snippet=f"{raw.get('prerequisites', '')} First step: {(raw.get('steps') or [''])[0]}",
            )
        )
    elif item.source_type == "active_case":
        citations.append(
            Citation(
                source_id=item.id,
                section="Open Case Investigation Notes",
                snippet=raw.get("preliminary_notes") or raw.get("customer_symptom", "")[:220],
            )
        )
    else:
        citations.append(
            Citation(
                source_id=item.id,
                section=f"Resolution ({raw.get('resolution_quality', 'confirmed_fix')})",
                snippet=raw.get("root_cause") or (raw.get("resolution_steps") or [""])[0],
            )
        )
    return citations


def _build_fallback_draft_note(
    ticket: TicketInput,
    signals: DiagnosticSignals,
    top_cards: list[PrecedentCard],
    mode: str,
) -> str:
    if mode == "novel_issue_fallback":
        return (
            f"[INTERNAL TSR TRIAGE NOTE — REQUIRES HUMAN REVIEW]\n"
            f"Ticket {ticket.ticket_id} ({signals.component} v{signals.product_version or '2.5'}): "
            f"No high-confidence bug or resolved case found. Collect diagnostic bundle via PB-GE-900 and flag Knowledge Gap."
        )

    refs = ", ".join(f"{c.id} ({round(c.score_breakdown.final_score * 100)}%)" for c in top_cards[:4])
    return (
        f"[INTERNAL TSR TRIAGE NOTE — REQUIRES HUMAN REVIEW]\n"
        f"Ticket {ticket.ticket_id} ({signals.component} v{signals.product_version or '2.5'}): "
        f"Ranked precedents (Resolved -> Playbooks -> Bugs -> Open): {refs}."
    )
