# Gemini Enterprise Business Edition — Case Intelligence & Precedent Finder

Role-based Customer Support Portal and TSR / Team Lead Triage Console powered by **FastAPI**, **Google Gemini API (`google-genai`)**, **BM25 + Dense Vector Hybrid Retrieval**, and **SQLite**.

## Role-Based Access & Portals

| Role | Entry Route | Capabilities | Demo Credentials |
| :--- | :--- | :--- | :--- |
| **Customer** | `GET /` | Clean white Customer Portal to log new support cases with category & preset dropdowns. Never sees internal AI triage, bugs, or peer cases. | *No login required* |
| **TSR (Tier 2)** | `GET /login` &rarr; `/tsr` | Views case queue in left sidebar, opens case details, runs AI precedent analysis (`Resolved Cases -> Playbooks -> Bugs -> Open Cases`), updates status, escalates blockers. | `maya.lin` / `tsr123`<br>`arjun.mehta` / `tsr123`<br>`devon.patel` / `tsr123` |
| **Team Lead** | `GET /login` &rarr; `/lead` | Full triage console + Live KPI counts strip, **case reassignment authority** across TSRs, escalation oversight, and **Support Ops Report** (UI + CSV download). | `elena.rostova` / `lead123` |

## Quick Start

1. **Install dependencies**
   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. **Configure Gemini API Key (optional for offline tests)**
   Copy `.env.example` to `.env` and add `GEMINI_API_KEY`.
3. **Run the server**
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8017
   ```
   Open `http://127.0.0.1:8017`.
4. **Run automated tests & trap matrix**
   ```powershell
   .\.venv\Scripts\python.exe -m pytest -v
   .\.venv\Scripts\python.exe -m app.eval.run_eval
   ```
