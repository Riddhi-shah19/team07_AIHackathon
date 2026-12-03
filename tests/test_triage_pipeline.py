"""End-to-end RBAC, case lifecycle, ranking order, feedback loop, and trap coverage tests."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.store.feedback_db import FeedbackStore


@pytest.fixture(autouse=True)
def isolated_test_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use an isolated temporary SQLite database so tests never pollute live demo state."""
    test_store = FeedbackStore(db_path=tmp_path / "test_triage.db")
    monkeypatch.setattr(main_module, "store", test_store)


def _new_client() -> TestClient:
    return TestClient(main_module.app)


def test_rbac_access_boundaries() -> None:
    # Unauthenticated / Customer can access / and /login, but NOT /tsr, /lead, or staff APIs
    cust = _new_client()
    assert cust.get("/").status_code == 200
    assert "Submit a Support Case" in cust.get("/").text
    assert cust.get("/tsr", follow_redirects=False).status_code == 302
    assert cust.get("/lead", follow_redirects=False).status_code == 302
    assert cust.get("/api/cases").status_code == 401
    assert cust.post("/api/cases/CASE-GE-901/analyze").status_code == 401

    # TSR can access /tsr and /api/cases, but NOT /lead, /api/lead/report, or /api/customer/cases
    tsr = _new_client()
    login_tsr = tsr.post("/api/auth/login", data={"username": "maya.lin", "password": "tsr123"})
    assert login_tsr.status_code == 200
    assert tsr.get("/tsr").status_code == 200
    assert tsr.get("/lead", follow_redirects=False).status_code == 403
    assert tsr.get("/api/lead/report").status_code == 403
    assert tsr.post(
        "/api/lead/cases/CASE-GE-902/reassign",
        json={"new_owner": "Devon Patel (TSR - Tier 2)"},
    ).status_code == 403
    assert tsr.post(
        "/api/customer/cases",
        json={
            "customer_name": "Blocked Staff",
            "customer_email": "staff@example.com",
            "category": "errors",
            "subject": "Should fail",
            "description": "Staff cannot submit via customer portal.",
        },
    ).status_code == 403

    # Team Lead can access /lead, reassignment, and reporting
    lead = _new_client()
    login_lead = lead.post("/api/auth/login", data={"username": "elena.rostova", "password": "lead123"})
    assert login_lead.status_code == 200
    assert lead.get("/lead").status_code == 200
    assert lead.get("/api/lead/report").status_code == 200
    assert lead.get("/api/lead/report/csv").status_code == 200


def test_customer_submit_and_tsr_analysis_exact_ranking_order() -> None:
    cust = _new_client()
    created_resp = cust.post(
        "/api/customer/cases",
        json={
            "customer_name": "Acme Corp",
            "customer_email": "it@acme.example",
            "category": "notebook_lm",
            "subject": "NotebookLM Drive not available",
            "description": "Users in Gemini Enterprise v2.5 see Google Drive not available inside NotebookLM.",
            "severity": "Sev 2",
            "product_version": "2.5",
        },
    )
    assert created_resp.status_code == 200
    created = created_resp.json()
    case_id = created["case_id"]
    # Customer response must NOT leak internal AI analysis or bugs
    assert "results_by_source" not in created
    assert "bugs" not in created

    # TSR sees newly submitted case and runs analysis
    tsr = _new_client()
    tsr.post("/api/auth/login", data={"username": "maya.lin", "password": "tsr123"})
    cases_list = tsr.get("/api/cases").json()["cases"]
    assert any(c["id"] == case_id for c in cases_list)

    analysis_resp = tsr.post(f"/api/cases/{case_id}/analyze")
    assert analysis_resp.status_code == 200
    analysis = analysis_resp.json()

    # Check total similar counts exist
    assert analysis["similar_counts"]["resolved_cases"] >= 1
    assert analysis["similar_counts"]["playbooks"] >= 1
    assert analysis["similar_counts"]["bugs"] >= 1
    assert analysis["similar_counts"]["open_cases"] >= 1

    # Check exact category priority order in top_overall:
    # past_case (Resolved) -> playbook -> bug -> active_case (Open)
    order_rank = {"past_case": 0, "playbook": 1, "bug": 2, "active_case": 3}
    observed_ranks = [order_rank[c["source_type"]] for c in analysis["top_overall"]]
    assert observed_ranks == sorted(observed_ranks), f"Expected Resolved->Playbooks->Bugs->Open order, got {observed_ranks}"


def test_escalation_lead_reassignment_and_eval_matrix() -> None:
    tsr = _new_client()
    tsr.post("/api/auth/login", data={"username": "arjun.mehta", "password": "tsr123"})
    esc = tsr.post(
        "/api/cases/CASE-GE-905/escalate",
        json={"reason": "Customer blocked on Skill schema validation before launch."},
    )
    assert esc.status_code == 200
    assert esc.json()["case"]["status"] == "escalated"

    lead = _new_client()
    lead.post("/api/auth/login", data={"username": "elena.rostova", "password": "lead123"})
    reassign = lead.post(
        "/api/lead/cases/CASE-GE-905/reassign",
        json={"new_owner": "Devon Patel (TSR - Tier 2)", "notes": "Routing to Skills specialist"},
    )
    assert reassign.status_code == 200
    assert reassign.json()["case"]["assigned_tsr"] == "Devon Patel (TSR - Tier 2)"

    # Verify Trap Coverage Matrix passes 100%
    ev = lead.get("/api/eval")
    assert ev.status_code == 200
    report = ev.json()
    assert report["total_scenarios"] == 5
    for sc in report["scenarios"]:
        assert sc["passed"], f"Eval failed: {sc}"
    assert report["pass_rate"] == 100.0


def test_ui_removals_and_feedback_loop_impacts_upcoming_cases() -> None:
    cust = _new_client()
    cust_html = cust.get("/").text
    assert "Common Issue Templates" not in cust_html
    assert "Errors (300 / 400 / 500 Family)" not in cust_html
    assert "Other Issue" in cust_html

    tsr = _new_client()
    tsr.post("/api/auth/login", data={"username": "maya.lin", "password": "tsr123"})
    tsr_html = tsr.get("/tsr").text
    assert "My Cases" in tsr_html
    assert "Escalate to Team Lead" in tsr_html

    lead = _new_client()
    lead.post("/api/auth/login", data={"username": "elena.rostova", "password": "lead123"})
    lead_html = lead.get("/lead").text
    assert "My Cases" in lead_html
    assert "Escalate to Team Lead" not in lead_html

    # Baseline analysis for CASE-GE-903 (model_armor)
    before = tsr.post("/api/cases/CASE-GE-903/analyze").json()
    pb_before = next(c for c in before["results_by_source"]["playbooks"] if c["id"] == "PB-GE-301")
    score_before = pb_before["score_breakdown"]["final_score"]

    # Mark PB-GE-301 Helpful and PB-GE-900 Not Relevant for model_armor
    fb1 = tsr.post(
        "/api/feedback",
        json={
            "ticket_id": "CASE-GE-903",
            "precedent_id": "PB-GE-301",
            "source_type": "playbook",
            "verdict": "helpful_confirmed",
            "component": "model_armor",
        },
    )
    assert fb1.status_code == 200

    fb2 = tsr.post(
        "/api/feedback",
        json={
            "ticket_id": "CASE-GE-903",
            "precedent_id": "PB-GE-900",
            "source_type": "playbook",
            "verdict": "not_relevant",
            "component": "model_armor",
        },
    )
    assert fb2.status_code == 200

    # Upcoming / new customer case in model_armor sees learned feedback boost/penalty
    new_case = cust.post(
        "/api/customer/cases",
        json={
            "customer_name": "Feedback Verify Org",
            "customer_email": "fb@verify.example",
            "category": "model_armor",
            "subject": "Model Armor security policy violation on internal docs",
            "description": "Model Armor blocks valid internal policy docs with security policy violation.",
            "severity": "Sev 2",
            "product_version": "2.5",
        },
    ).json()
    after = tsr.post(f"/api/cases/{new_case['case_id']}/analyze").json()
    pb_after = next(c for c in after["results_by_source"]["playbooks"] if c["id"] == "PB-GE-301")
    assert pb_after["score_breakdown"]["feedback_boost"] > 0
    assert pb_after["metadata"]["helpful_count"] >= 1
    assert pb_after["score_breakdown"]["final_score"] >= score_before


def test_openai_compatible_proxy_client(monkeypatch: pytest.MonkeyPatch) -> None:
    import json
    import httpx
    from app.config import settings
    from app.models import DiagnosticSignals
    from app.providers.gemini_client import GeminiClient

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            payload = DiagnosticSignals(
                component="notebook_lm",
                product_version="2.5",
                symptoms=["Google Drive source not available"],
                error_signatures=["DRIVE_NOT_AVAILABLE"],
                technical_hypotheses=["CAA OAuth scope block"],
                noise_filtered_summary="NotebookLM Drive unavailable",
            ).model_dump_json()
            return httpx.Response(200, json={"choices": [{"message": {"content": f"```json\n{payload}\n```"}}]})
        if request.url.path.endswith("/embeddings"):
            body = json.loads(request.content.decode("utf-8"))
            data = [{"index": i, "embedding": [0.5, 0.5, 0.5, 0.5]} for i, _ in enumerate(body["input"])]
            return httpx.Response(200, json={"data": data})
        return httpx.Response(404)

    monkeypatch.setattr(settings, "gemini_api_key", "sk-test-proxy-key")
    monkeypatch.setattr(settings, "gemini_base_url", "https://proxy.example.com/v1")

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    client = GeminiClient(http_client=mock_http)
    assert client.is_live is True
    assert "proxy.example.com" in client.provider_name

    extracted = client.generate_structured("test", "sys", DiagnosticSignals)
    assert extracted is not None
    assert extracted.component == "notebook_lm"

    vecs, provider = client.embed_texts(["hello", "world"])
    assert vecs.shape == (2, 4)
    assert provider.startswith("openai_compat:")
