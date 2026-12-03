"""Stage 1: Diagnostic Signal Extraction for Gemini Enterprise Business Edition tickets."""

from __future__ import annotations

import re
from typing import Optional

from app.models import DiagnosticSignals, TicketInput
from app.providers.gemini_client import GeminiClient

_EXTRACTION_SYSTEM_PROMPT = """You are a senior Gemini Enterprise Business Edition Support Triage Engineer.
Deconstruct the incoming customer ticket into structured diagnostic signals.
Rules:
1. Normalize `component` into one of:
   errors, feature_requests, billing_queries, model_armor, mcp_connectors, skills, agent_creation, notebook_lm, general.
2. Extract HTTP error families (300-family, 400/403 permission denied/billing disabled, 500-family),
   24-hour cancellation refund eligibility cues (24-hr Yes/No), payment orchestration errors,
   Model Armor security policy violations, MCP/Skill/Agent issues, or NotebookLM Drive issues.
3. In `technical_hypotheses`, map plain-language customer complaints to internal root-cause terms
   (e.g., '403 billing disabled' -> 'entitlement cache TTL lag after billing re-link',
   'Drive not available in NotebookLM' -> 'Workspace CAA / Drive API OAuth scope restriction',
   '24hr refund failed' -> 'seat amendment timestamp overriding initial purchase window').
4. Never invent error codes or product versions that are not present in the input."""


_COMPONENT_KEYWORDS: dict[str, list[str]] = {
    "notebook_lm": ["notebooklm", "notebook lm", "drive not available", "drive source", "add source"],
    "model_armor": ["model armor", "security policy violation", "policy violation", "pii detection", "jailbreak"],
    "mcp_connectors": ["mcp", "sse", "connector", "oauth token", "tool execution"],
    "agent_creation": ["agent creation", "agent builder", "agent studio", "publish agent"],
    "skills": ["skill", "skills", "openapi schema", "skill lint"],
    "billing_queries": [
        "billing", "refund", "cancel", "cancellation", "24 hour", "24-hour", "24hr",
        "increase seats", "reduce seats", "seats", "payment orchestration", "pay_orch",
    ],
    "feature_requests": [
        "feature request", "mobile app", "remove primary admin", "primary admin",
        "admin dashboard", "usage dashboard", "aspect ratio", "video",
    ],
    "errors": ["300", "301", "302", "307", "400", "403", "500", "502", "503", "504", "permission denied", "billing disabled", "redirect loop"],
}

_HYPOTHESIS_RULES: list[tuple[list[str], list[str]]] = [
    (
        ["403", "permission denied", "billing disabled"],
        [
            "Workspace entitlement cache TTL lag after billing re-link",
            "Missing discoveryengine/gemini.enterpriseUser IAM role or suspended billing account",
        ],
    ),
    (
        ["302", "307", "300", "redirect"],
        [
            "IdP SAML/OIDC ACS redirect URI mismatch causing 300-family SSO loop",
        ],
    ),
    (
        ["500", "502", "503", "504", "internal"],
        [
            "500-family upstream timeout or Model Armor MCP buffer overflow",
        ],
    ),
    (
        ["refund", "cancel", "24"],
        [
            "24-hour cancellation refund eligibility evaluation (Yes/No rule)",
            "Seat amendment timestamp overriding original purchase window",
        ],
    ),
    (
        ["payment", "orchestration", "seat"],
        [
            "Payment orchestration gateway PAY_ORCH_502 during 3DS2 verification",
        ],
    ),
    (
        ["notebooklm", "drive"],
        [
            "Workspace Context-Aware Access or Drive SDK scope blocking NotebookLM Drive picker",
        ],
    ),
    (
        ["model armor", "violation", "policy"],
        [
            "Model Armor STRICT sensitivity threshold false positive on benign enterprise text",
        ],
    ),
    (
        ["mcp", "connector"],
        [
            "MCP SSE connector OAuth token refresh expiry after 60m idle TTL",
        ],
    ),
    (
        ["skill", "agent"],
        [
            "Agent Studio compiler rejecting hyphenated Skill schema parameter keys",
        ],
    ),
]


def extract_signals(ticket: TicketInput, client: GeminiClient) -> DiagnosticSignals:
    """Extract structured diagnostic signals via Gemini or deterministic fallback."""
    prompt = (
        f"Ticket ID: {ticket.ticket_id}\n"
        f"Title: {ticket.title}\n"
        f"Severity: {ticket.severity}\n"
        f"Reported Version: {ticket.reported_version or 'unspecified'}\n"
        f"Reported Component: {ticket.reported_component or 'unspecified'}\n"
        f"Environment Notes: {ticket.environment_notes or 'none'}\n"
        f"Customer Description:\n{ticket.description}"
    )

    llm_signals = client.generate_structured(
        prompt=prompt,
        system_instruction=_EXTRACTION_SYSTEM_PROMPT,
        schema=DiagnosticSignals,
    )
    if llm_signals is not None:
        return _merge_explicit_metadata(llm_signals, ticket)

    return _heuristic_extract(ticket)


def _merge_explicit_metadata(signals: DiagnosticSignals, ticket: TicketInput) -> DiagnosticSignals:
    if ticket.reported_version and not signals.product_version:
        signals.product_version = _normalize_version_str(ticket.reported_version)
    elif signals.product_version:
        signals.product_version = _normalize_version_str(signals.product_version)

    if ticket.reported_component and ticket.reported_component not in ("", "unknown"):
        if signals.component in ("", "unknown", "general"):
            signals.component = ticket.reported_component
    if ticket.environment_notes and ticket.environment_notes not in signals.environment:
        signals.environment.append(ticket.environment_notes)
    return signals


def _heuristic_extract(ticket: TicketInput) -> DiagnosticSignals:
    combined = f"{ticket.title} {ticket.description} {ticket.environment_notes or ''}"
    lowered = combined.lower()

    # If customer chose "Other Issue" (general) or left component blank, auto-detect from problem text
    if ticket.reported_component and ticket.reported_component not in ("", "unknown", "general"):
        component = ticket.reported_component
    else:
        component = _detect_component(lowered)

    version = _normalize_version_str(ticket.reported_version) if ticket.reported_version else _extract_version(lowered)

    error_sigs = re.findall(
        r"\b(?:HTTP\s*\d{3}|[A-Z]+_[A-Z0-9_]{3,}|(?:300|301|302|307|400|403|404|429|500|502|503|504))\b",
        combined,
    )
    if "permission denied" in lowered and "PERMISSION_DENIED" not in error_sigs:
        error_sigs.append("PERMISSION_DENIED")
    if "billing disabled" in lowered and "BILLING_DISABLED" not in error_sigs:
        error_sigs.append("BILLING_DISABLED")
    if "payment orchestration" in lowered and "PAYMENT_ORCHESTRATION_ERROR" not in error_sigs:
        error_sigs.append("PAYMENT_ORCHESTRATION_ERROR")

    symptoms: list[str] = []
    for phrase in [
        "permission denied",
        "billing disabled",
        "redirect loop",
        "24-hour cancellation",
        "within 24 hours",
        "refund",
        "payment orchestration error",
        "increase seats",
        "reduce seats",
        "security policy violation",
        "drive not available",
        "remove primary admin",
        "admin dashboard",
        "aspect ratio",
        "mobile app",
        "mcp connector",
        "agent creation",
        "skills",
    ]:
        if phrase in lowered:
            symptoms.append(phrase)
    if not symptoms:
        symptoms.append(ticket.title or ticket.description[:90].strip())

    recent_changes: list[str] = []
    for pat in [r"(?:upgrad|updat|reduc|increas|cancel|switch|link|enabl)[^.,;]{0,60}"]:
        for m in re.findall(pat, lowered):
            recent_changes.append(m.strip())

    resource_state: Optional[str] = None
    if "24" in lowered and ("within 24" in lowered or "10 hours" in lowered or "24-hr" in lowered):
        resource_state = "24-hour cancellation window: YES (eligible check)"
    elif "10 days" in lowered or "outside 24" in lowered or "after 24" in lowered:
        resource_state = "24-hour cancellation window: NO (>24h)"

    environment: list[str] = ["Gemini Enterprise Business Edition"]
    for env_kw in ["workspace", "okta", "saml", "caa", "agent studio", "mcp", "eu billing", "sevenv", "enclave"]:
        if env_kw in lowered:
            environment.append(env_kw)

    hypotheses: list[str] = []
    for triggers, mapped in _HYPOTHESIS_RULES:
        if any(t in lowered for t in triggers):
            hypotheses.extend(mapped)
    if not hypotheses:
        hypotheses.append(f"Unclassified {component} runtime issue")

    summary = f"{component} (v{version or 'unspecified'}): {', '.join(symptoms[:3])}"
    return DiagnosticSignals(
        component=component,
        product_version=version,
        symptoms=list(dict.fromkeys(symptoms)),
        error_signatures=list(dict.fromkeys(error_sigs)),
        environment=list(dict.fromkeys(environment)),
        resource_state=resource_state,
        recent_changes=list(dict.fromkeys(recent_changes[:2])),
        technical_hypotheses=list(dict.fromkeys(hypotheses[:4])),
        noise_filtered_summary=summary,
    )


def _detect_component(lowered: str) -> str:
    best_comp = "general"
    best_hits = 0
    for comp, kws in _COMPONENT_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in lowered)
        if hits > best_hits:
            best_hits = hits
            best_comp = comp
    return best_comp


def _extract_version(lowered: str) -> Optional[str]:
    m = re.search(r"\bv?(\d+\.\d+(?:\.\d+)?)\b", lowered)
    return m.group(1) if m else None


def _normalize_version_str(ver: Optional[str]) -> Optional[str]:
    if not ver:
        return None
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", ver)
    return m.group(1) if m else ver.strip()
