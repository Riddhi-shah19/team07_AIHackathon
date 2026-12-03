# End-to-End Solution Walkthrough

This walkthrough demonstrates all **three Minimum Acceptance Criteria** in the TSR Triage Console (`http://localhost:8000`).

## Walkthrough 1: Historical Case + Playbook Resolution (Acceptance Criterion 1)
1. Click preset **EVAL-02: Vocabulary Gap + Unverified/Dead-End Suppression: CSV Export Hang**.
2. Inspect **Stage 1 Extracted Signals**:
   - Component: `csv_exporter`, Version: `4.2.1`
   - Inferred Technical Hypotheses: `thread-pool starvation in CSV serializer`, `synchronous schema reflection lock contention`
3. Inspect **Stage 3 Precedent Briefing**:
   - `BUG-4105` (*Thread-pool starvation in CSV serializer*) and `PB-204` (*Resolving CSV Serializer Thread-Pool Starvation*) rank at the top with grounded `repctl` commands.
   - Under **Past Cases**, `CASE-8801` (`confirmed_fix`) outranks `CASE-8420` (`Unverified Workaround`) and `CASE-7812` (`v3.8` + `Closed: No Response`).

## Walkthrough 2: Active Incident & Concurrent Case Detection (Acceptance Criterion 2)
1. Click preset **EVAL-01: Example Scenario: Gateway v4.2 80% Batch Stall** (or **EVAL-03** for a pre-bug Auth/SSO v4.3 outage).
2. Observe the **LIVE EMERGING INCIDENT** banner alerting the TSR to `CASE-9088` (opened 2h ago by Maya Lin) and linked bug `BUG-3312`.
3. Click **Link Duplicate Active Case** on `CASE-9088` and verify the link appears in **Ops & Escalation Log**.

## Walkthrough 3: Version-Mismatch & Novel-Issue Guardrail (Acceptance Criterion 3)
1. Click preset **EVAL-04: Novel Issue Guardrail** (`v4.4` ARM64 eBPF checksum mismatch) or **EVAL-05** (`v4.3` SAP ERP HTTP 429).
2. Observe the **GUARDRAIL ACTIVE: Novel / Low-Confidence Issue** banner.
3. Verify that speculative fixes are suppressed, `BUG-3890` (fixed in v4.3) is explicitly flagged `Version Mismatch Warning` in EVAL-05, and read-only diagnostic playbook `PB-902` is surfaced.
4. Click **+ Flag Knowledge Gap** to log the missing bug/playbook for Engineering review.
