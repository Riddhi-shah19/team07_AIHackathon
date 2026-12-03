"""FastAPI RBAC Triage Orchestration Service for Customer, TSR, and Team Lead Portals."""

from __future__ import annotations

import csv
import io
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.auth import (
    DEMO_TSR_NAMES,
    DEMO_USERS,
    SESSION_COOKIE_NAME,
    authenticate_staff,
    create_session_token,
    get_current_staff,
    require_staff,
)
from app.engine.extractor import extract_signals
from app.engine.ranker import compute_similar_counts, detect_triage_mode, score_candidates
from app.engine.retriever import MultiSourceRetriever
from app.engine.synthesizer import synthesize_results
from app.eval.run_eval import run_evaluation
from app.models import (
    CustomerCaseCreate,
    DiagnosticSignals,
    DuplicateLinkRequest,
    EscalateRequest,
    FeedbackRequest,
    KnowledgeGapRequest,
    ReTriageRequest,
    ReassignRequest,
    StatusUpdateRequest,
    TicketInput,
    TriageResponse,
)
from app.providers.gemini_client import gemini_client
from app.store.feedback_db import FeedbackStore

APP_DIR = Path(__file__).resolve().parent

app = FastAPI(
    title="Gemini Enterprise Support — Case Intelligence & Precedent Finder",
    description="Role-Based Support Triage & Precedent Discovery Platform",
    version="2.0.0",
)

app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))

retriever = MultiSourceRetriever(gemini_client)
store = FeedbackStore()


# Customer portal category catalog derived from Gemini Enterprise Business Edition
CUSTOMER_CATALOG: dict[str, dict[str, str]] = {
    "feature_requests": {"label": "Feature Requests"},
    "billing_queries": {"label": "Billing Queries"},
    "model_armor": {"label": "Model Armor (Security Policy Violation)"},
    "mcp_connectors": {"label": "MCP Connector Issues"},
    "skills": {"label": "Skills Issue"},
    "agent_creation": {"label": "Agent Creation Issues"},
    "notebook_lm": {"label": "NotebookLM"},
    "general": {"label": "Other Issue"},
}


def _run_analysis(ticket: TicketInput, signals: DiagnosticSignals, started_at: float) -> TriageResponse:
    live_cases = store.list_cases()
    raw_candidates = retriever.retrieve(
        signals=signals,
        raw_description=ticket.description,
        live_cases=live_cases,
        exclude_case_id=ticket.ticket_id,
    )
    adjustments = store.get_adjustments()
    bug_fixed_versions = {
        it.id: str(it.raw["fixed_in_version"])
        for it in retriever.static_items
        if it.source_type == "bug" and it.raw.get("fixed_in_version")
    }
    scored = score_candidates(raw_candidates, signals, adjustments, bug_fixed_versions)
    similar_counts = compute_similar_counts(scored)
    mode, emerging_alert, novel_alert = detect_triage_mode(scored, signals)
    by_source, top_overall, draft_note = synthesize_results(
        ticket=ticket,
        signals=signals,
        scored=scored,
        mode=mode,
        retriever=retriever,
        client=gemini_client,
    )
    latency_ms = int((time.perf_counter() - started_at) * 1000)
    return TriageResponse(
        ticket=ticket,
        signals=signals,
        mode=mode,
        provider_used=gemini_client.provider_name,
        emerging_incident_alert=emerging_alert,
        novel_issue_alert=novel_alert,
        similar_counts=similar_counts,
        results_by_source=by_source,
        top_overall=top_overall,
        draft_internal_note=draft_note,
        triage_latency_ms=latency_ms,
    )


# ---------------------------------------------------------------------------
# PAGE ROUTES (Strict RBAC Separation)
# ---------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
def customer_portal(request: Request) -> Any:
    """Public Customer Portal for logging new cases. Staff users are routed to their own console."""
    staff = get_current_staff(request)
    if staff:
        target = "/lead" if staff["role"] == "lead" else "/tsr"
        return RedirectResponse(url=target, status_code=status.HTTP_302_FOUND)

    return templates.TemplateResponse(
        request=request,
        name="customer.html",
        context={"catalog": CUSTOMER_CATALOG},
    )


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, error: str = "") -> Any:
    """Staff Login page for TSRs and Team Lead."""
    staff = get_current_staff(request)
    if staff:
        target = "/lead" if staff["role"] == "lead" else "/tsr"
        return RedirectResponse(url=target, status_code=status.HTTP_302_FOUND)

    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"demo_users": list(DEMO_USERS.values()), "error": error},
    )


@app.post("/login", response_class=HTMLResponse)
def login_form_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
) -> Any:
    """Authenticate TSR or Team Lead and issue signed HTTP-only session cookie."""
    user = authenticate_staff(username, password)
    if not user:
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            status_code=status.HTTP_401_UNAUTHORIZED,
            context={
                "demo_users": list(DEMO_USERS.values()),
                "error": "Invalid username or password. Use one of the demo accounts below.",
            },
        )
    target = "/lead" if user.role == "lead" else "/tsr"
    resp = RedirectResponse(url=target, status_code=status.HTTP_302_FOUND)
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=create_session_token(user),
        httponly=True,
        samesite="lax",
    )
    return resp


@app.post("/api/auth/login")
def api_login(username: str = Form(...), password: str = Form(...)) -> JSONResponse:
    """Programmatic JSON login endpoint for API clients/tests."""
    user = authenticate_staff(username, password)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials.")
    target = "/lead" if user.role == "lead" else "/tsr"
    resp = JSONResponse({"status": "ok", "role": user.role, "display_name": user.display_name, "redirect_url": target})
    resp.set_cookie(key=SESSION_COOKIE_NAME, value=create_session_token(user), httponly=True, samesite="lax")
    return resp


@app.get("/logout")
def logout() -> RedirectResponse:
    """Clear staff session cookie and return to Customer Portal."""
    resp = RedirectResponse(url="/", status_code=status.HTTP_302_FOUND)
    resp.delete_cookie(SESSION_COOKIE_NAME)
    return resp


@app.get("/tsr", response_class=HTMLResponse)
def tsr_console(request: Request) -> Any:
    """TSR Triage Workspace (accessible strictly by TSR role)."""
    staff = get_current_staff(request)
    if not staff:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    if staff["role"] != "tsr":
        return RedirectResponse(url="/lead", status_code=status.HTTP_302_FOUND)

    return templates.TemplateResponse(
        request=request,
        name="console.html",
        context={
            "user": staff,
            "role": "tsr",
            "provider_name": gemini_client.provider_name,
            "is_live_gemini": gemini_client.is_live,
            "tsr_names": DEMO_TSR_NAMES,
        },
    )


@app.get("/lead", response_class=HTMLResponse)
def lead_console(request: Request) -> Any:
    """Team Lead Operations, Escalation, Reassignment & Reporting Console."""
    staff = get_current_staff(request)
    if not staff:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    if staff["role"] != "lead":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Team Lead privileges required.",
        )

    return templates.TemplateResponse(
        request=request,
        name="console.html",
        context={
            "user": staff,
            "role": "lead",
            "provider_name": gemini_client.provider_name,
            "is_live_gemini": gemini_client.is_live,
            "tsr_names": DEMO_TSR_NAMES,
        },
    )


# ---------------------------------------------------------------------------
# PUBLIC & CUSTOMER API ROUTES
# ---------------------------------------------------------------------------


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "static_kb_records": len(retriever.static_items),
        "live_cases": len(store.list_cases()),
        "provider": gemini_client.provider_name,
        "live_gemini": gemini_client.is_live,
    }


@app.post("/api/customer/cases")
def customer_submit_case(request: Request, payload: CustomerCaseCreate) -> dict[str, Any]:
    """Allow unauthenticated customers to submit a case. Staff roles cannot use customer intake."""
    staff = get_current_staff(request)
    if staff:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Staff accounts cannot submit cases via the Customer Portal.",
        )
    created = store.create_customer_case(payload)
    # Return ONLY customer-safe confirmation fields (never internal AI analysis)
    return {
        "status": "submitted",
        "case_id": created["id"],
        "case_status": created["status"],
        "category": created["component"],
        "subject": created["title"],
        "opened_at": created["opened_at"],
    }


# ---------------------------------------------------------------------------
# PROTECTED STAFF API ROUTES (TSR + TEAM LEAD)
# ---------------------------------------------------------------------------


@app.get("/api/cases")
def api_list_cases(
    request: Request,
    status_filter: Optional[str] = None,
    owner: Optional[str] = None,
    q: Optional[str] = None,
) -> dict[str, Any]:
    user = require_staff(request, ("tsr", "lead"))
    cases = store.list_cases(status_filter=status_filter, owner_filter=owner, search=q)
    all_cases = store.list_cases()
    summary = {
        "total": len(all_cases),
        "open": sum(1 for c in all_cases if c["status"] == "open"),
        "investigating": sum(1 for c in all_cases if c["status"] == "investigating"),
        "escalated": sum(1 for c in all_cases if c["status"] == "escalated"),
        "resolved": sum(1 for c in all_cases if c["status"] == "resolved"),
        "mine": sum(1 for c in all_cases if c["assigned_tsr"] == user["display_name"]),
    }
    return {"cases": cases, "summary": summary}


@app.get("/api/cases/{case_id}")
def api_get_case(request: Request, case_id: str) -> dict[str, Any]:
    require_staff(request, ("tsr", "lead"))
    case = store.get_case(case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found.")
    return case


@app.post("/api/cases/{case_id}/analyze", response_model=TriageResponse)
def api_analyze_case(request: Request, case_id: str) -> TriageResponse:
    """Run AI precedent discovery & grounded synthesis on a selected case (TSR & Lead only)."""
    require_staff(request, ("tsr", "lead"))
    case = store.get_case(case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found.")

    started = time.perf_counter()
    ticket = TicketInput(
        ticket_id=case["id"],
        title=case["title"],
        description=case["customer_symptom"],
        severity=case["severity"],
        reported_version=case.get("product_version"),
        reported_component=case.get("component"),
        environment_notes=case.get("environment"),
    )
    signals = extract_signals(ticket, gemini_client)
    return _run_analysis(ticket, signals, started)


@app.post("/api/retriage", response_model=TriageResponse)
def api_retriage(request: Request, payload: ReTriageRequest) -> TriageResponse:
    require_staff(request, ("tsr", "lead"))
    started = time.perf_counter()
    return _run_analysis(payload.ticket, payload.signals, started)


@app.post("/api/cases/{case_id}/escalate")
def api_escalate_case(request: Request, case_id: str, payload: EscalateRequest) -> dict[str, Any]:
    user = require_staff(request, ("tsr", "lead"))
    updated = store.escalate_case(case_id, payload.reason, user["display_name"])
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found.")
    return {"status": "escalated", "case": updated}


@app.post("/api/cases/{case_id}/status")
def api_update_status(request: Request, case_id: str, payload: StatusUpdateRequest) -> dict[str, Any]:
    user = require_staff(request, ("tsr", "lead"))
    updated = store.update_case_status(case_id, payload.status, user["display_name"], payload.resolution_summary)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found.")
    return {"status": "updated", "case": updated}


@app.post("/api/feedback")
def api_feedback(request: Request, req: FeedbackRequest) -> dict[str, Any]:
    require_staff(request, ("tsr", "lead"))
    store.add_feedback(
        req.ticket_id,
        req.precedent_id,
        req.source_type,
        req.verdict,
        req.notes,
        req.component or "",
    )
    return {"status": "recorded", "ops_state": store.get_ops_state()}


@app.post("/api/link-duplicate")
def api_link_duplicate(request: Request, req: DuplicateLinkRequest) -> dict[str, Any]:
    user = require_staff(request, ("tsr", "lead"))
    store.add_duplicate_link(req.ticket_id, req.active_case_id, user["display_name"], req.notes)
    return {"status": "linked", "ops_state": store.get_ops_state()}


@app.post("/api/flag-gap")
def api_flag_gap(request: Request, req: KnowledgeGapRequest) -> dict[str, Any]:
    user = require_staff(request, ("tsr", "lead"))
    store.add_knowledge_gap(
        req.ticket_id,
        req.component,
        req.product_version,
        req.symptom_summary,
        user["display_name"],
    )
    return {"status": "flagged", "ops_state": store.get_ops_state()}


@app.get("/api/ops-state")
def api_ops_state(request: Request) -> dict[str, Any]:
    require_staff(request, ("tsr", "lead"))
    return store.get_ops_state()


@app.get("/api/eval")
def api_eval(request: Request) -> dict[str, Any]:
    require_staff(request, ("tsr", "lead"))
    return run_evaluation(
        retriever=retriever,
        client=gemini_client,
        feedback_adjustments=store.get_adjustments(),
    )


# ---------------------------------------------------------------------------
# TEAM LEAD EXCLUSIVE ROUTES (Reassignment + Reports)
# ---------------------------------------------------------------------------


@app.post("/api/lead/cases/{case_id}/reassign")
def api_lead_reassign(request: Request, case_id: str, payload: ReassignRequest) -> dict[str, Any]:
    """Team Lead exclusive: change case owner (especially on escalations)."""
    user = require_staff(request, ("lead",))
    if payload.new_owner not in DEMO_TSR_NAMES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid TSR owner selected.")
    updated = store.reassign_case(case_id, payload.new_owner, user["display_name"], payload.notes)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found.")
    return {"status": "reassigned", "case": updated}


@app.get("/api/lead/report")
def api_lead_report(request: Request) -> dict[str, Any]:
    """Team Lead exclusive: total operational counts, TSR workload, and escalation report."""
    require_staff(request, ("lead",))
    kb_counts = {
        "past_cases": sum(1 for it in retriever.static_items if it.source_type == "past_case"),
        "playbooks": sum(1 for it in retriever.static_items if it.source_type == "playbook"),
        "bugs": sum(1 for it in retriever.static_items if it.source_type == "bug"),
    }
    return store.get_report_data(kb_counts)


@app.get("/api/lead/report/csv")
def api_lead_report_csv(request: Request) -> StreamingResponse:
    """Team Lead exclusive: downloadable CSV export of all live support cases & owners."""
    require_staff(request, ("lead",))
    cases = store.list_cases()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["Case ID", "Customer", "Category", "Severity", "Status", "Assigned Owner", "Subject", "Opened At", "Escalation Reason"]
    )
    for c in cases:
        writer.writerow(
            [
                c["id"],
                c["customer_name"],
                c["component"],
                c["severity"],
                c["status"],
                c["assigned_tsr"],
                c["title"],
                c["opened_at"],
                c.get("escalation_reason", ""),
            ]
        )
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=gemini_enterprise_support_report.csv"},
    )
