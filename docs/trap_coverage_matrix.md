# Precedent & Edge-Case Coverage Matrix ("Trap Coverage Matrix")

| Eval ID | Scenario & Trap | Input Summary | Expected Triage Behavior | Grounded Records |
| :--- | :--- | :--- | :--- | :--- |
| **EVAL-01** | **403 Permission Denied / Billing Disabled (Version Drift)** | Customer on Gemini Enterprise `v2.5` gets HTTP 403 `BILLING_DISABLED` after billing update. | Prioritizes resolved case `CASE-GE-701` and playbook `PB-GE-104`; flags `BUG-GE-104` (fixed in `v2.5`) and `CASE-GE-713` (`v2.3` no-response) as `version_mismatch`. | `CASE-GE-701`, `PB-GE-104`, `BUG-GE-104` (flagged) |
| **EVAL-02** | **24-Hr Cancellation Refund Policy (`Yes`) + Bug** | Customer cancelled within 24 hours after reducing seats; auto-refund did not trigger. | Surfaces `CASE-GE-704`, workaround `PB-GE-202`, policy `PB-GE-201`, and `BUG-GE-102`. | `CASE-GE-704`, `PB-GE-202`, `BUG-GE-102` |
| **EVAL-03** | **NotebookLM Drive Not Available (Concurrent Open Case)** | `v2.5` users see "Google Drive not available" in NotebookLM. | Triggers `emerging_incident`, surfaces resolved `CASE-GE-709`, `PB-GE-501`, `BUG-GE-105`, and active open peer `CASE-GE-901`. | `CASE-GE-709`, `PB-GE-501`, `BUG-GE-105`, `CASE-GE-901` |
| **EVAL-04** | **MCP Connector 60m Auth Timeout (Unverified Suppression)** | `v2.5` MCP SSE connector stops after 60 minutes. | Surfaces confirmed `CASE-GE-707`, `PB-GE-401`, `BUG-GE-107`, while downweighting speculative `CASE-GE-712` (`unverified_workaround`). | `CASE-GE-707`, `PB-GE-401`, `BUG-GE-107`, `CASE-GE-712` (downweighted) |
| **EVAL-05** | **Novel Unseen Issue Guardrail (`v2.6`)** | `v2.6` preview confidential GPU attestation `SEV_SNP_QUOTE_ERR`. | Triggers `novel_issue_fallback`, suppresses speculative fixes, surfaces diagnostic playbook `PB-GE-900`. | `PB-GE-900` |
