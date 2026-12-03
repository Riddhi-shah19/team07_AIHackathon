# Gemini Enterprise Business Edition — Knowledge Base & Support Policies

This document summarizes the canonical cases, bugs, playbooks, and support policies modeled in the **Case Intelligence & Precedent Finder** prototype.

---

## 1. Case Taxonomy (Gemini Enterprise Business Edition)

| Category | Sub-Issues Covered | Primary Playbook(s) |
| :--- | :--- | :--- |
| **Errors (`errors`)** | **300-Family** (301/302/307/308 SSO redirect loops), **400-Family** (400/403 Permission Denied / Billing Disabled), **500-Family** (500/502/503/504 internal & upstream timeouts) | `PB-GE-101`, `PB-GE-104`, `PB-GE-105` |
| **Feature Requests (`feature_requests`)** | Mobile App, Remove Primary Admin, Admin Dashboard for Usage, Aspect Ratio Change for Video | `PB-GE-601` |
| **Billing Queries (`billing_queries`)** | Cancellation (24-hr Yes/No rule), Refund, Increase Seats, Reduce Seats, Payment Orchestration Error | `PB-GE-201`, `PB-GE-202`, `PB-GE-203` |
| **Model Armor (`model_armor`)** | Security Policy Violation blocks & false-positive threshold tuning | `PB-GE-301` |
| **MCP Connectors (`mcp_connectors`)** | Remote MCP SSE OAuth token expiry, firewall/TLS diagnostics | `PB-GE-401` |
| **Skills (`skills`)** | Workspace Skill validation, schema lint failures | `PB-GE-402` |
| **Agent Creation (`agent_creation`)** | Agent Studio publish/validation errors when binding Skills | `PB-GE-402` |
| **NotebookLM (`notebook_lm`)** | Google Drive source not available in NotebookLM Enterprise | `PB-GE-501` |

---

## 2. Known Bugs Registry (`data/bugs.json`)

| Bug ID | Title | Status | Affected Versions | Fixed In |
| :--- | :--- | :--- | :--- | :--- |
| `BUG-GE-101` | Mobile app SSO session fails to persist across workspace tenant switch | `open` | 2.4, 2.5 | — |
| `BUG-GE-102` | Refund 24-hour cancellation auto-refund blocked when seat reduction precedes cancellation | `fix_in_progress` | 2.4, 2.5 | — |
| `BUG-GE-103` | Payment orchestration error (`PAY_ORCH_502`) during 3DS2 verification on seat increase | `open` | 2.5 | — |
| `BUG-GE-104` | HTTP 403 Permission Denied / Billing Disabled persists up to 45m after billing re-link | `fixed` | 2.3, 2.4 | **2.5** |
| `BUG-GE-105` | NotebookLM Drive source unavailable when Context-Aware Access or DLP blocks Drive scope | `open` | 2.4, 2.5 | — |
| `BUG-GE-106` | HTTP 500 internal error in Model Armor inspector on multi-turn MCP payloads | `fixed` | 2.4 | **2.5** |
| `BUG-GE-107` | MCP connector SSE transport drops OAuth token refresh after 60m idle TTL | `fix_in_progress` | 2.5 | — |
| `BUG-GE-108` | Agent creation validation fails when attaching Skills with hyphenated parameter keys | `open` | 2.4, 2.5 | — |

---

## 3. Support Policies & Escalation Rules

### A. Billing & 24-Hour Cancellation / Refund Policy (`PB-GE-201`)
1. **24-Hour Cancellation = YES** (cancelled `<= 24h` after initial purchase/activation):
   - Customer is eligible for a **100% full refund**.
   - If automated refund fails due to prior seat change (`BUG-GE-102`), TSR applies `PB-GE-202` and issues a manual credit memo override.
2. **24-Hour Cancellation = NO** (cancelled `> 24h` after activation):
   - Current term is **non-refundable** by default; TSR disables future auto-renewal.
   - Exceptions require documented Sev-1 platform outage and **Team Lead approval**.
3. **Seat Increase / Reduce & Payment Orchestration Error**:
   - Seat increases apply immediately with prorated billing; if `PAY_ORCH_502` (`BUG-GE-103`) blocks onboarding, TSR escalates to Team Lead for a 7-day temporary grace entitlement (`PB-GE-203`).
   - Seat reductions take effect at the next renewal boundary.

### B. Feature Request Handling Policy (`PB-GE-601`)
- **Remove Primary Admin**: Cannot delete directly; TSR guides admin to promote a backup Super Admin, transfer Primary Admin role, and then remove the legacy account.
- **Admin Usage Dashboard**: Provide BigQuery Audit Log Sink + Looker Studio template workaround.
- **Mobile App / Video Aspect Ratio**: Document roadmap status, link `BUG-GE-101` if SSO tenant-switch issues occur, and log customer demand.

### C. Role-Based Access & Escalation Policy
- **Customer**: Can submit new cases directly on `/` with no login; never sees internal AI triage, bugs, playbooks, or peer cases.
- **TSR**: Logs in at `/login` to view the case queue, run AI precedent analysis (ranked **Resolved Cases → Playbooks → Bugs → Open Cases**), apply playbooks, mark cases resolved, or escalate blockers to Team Lead.
- **Team Lead**: Sees all operational counts, has exclusive authority to **reassign case owners** (including escalated cases), and generates **Support Ops & Escalation Reports** (CSV / Printable).
