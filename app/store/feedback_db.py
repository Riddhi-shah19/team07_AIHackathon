"""SQLite persistence layer for live cases, TSR feedback, escalations, reassignments, and reporting."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.config import CACHE_DIR, DATA_DIR, DB_PATH
from app.models import CustomerCaseCreate


_DEFAULT_TSR_BY_CATEGORY: dict[str, str] = {
    "errors": "Maya Lin (TSR - Tier 2)",
    "notebook_lm": "Maya Lin (TSR - Tier 2)",
    "billing_queries": "Arjun Mehta (TSR - Tier 2)",
    "feature_requests": "Arjun Mehta (TSR - Tier 2)",
    "model_armor": "Devon Patel (TSR - Tier 2)",
    "mcp_connectors": "Devon Patel (TSR - Tier 2)",
    "skills": "Devon Patel (TSR - Tier 2)",
    "agent_creation": "Devon Patel (TSR - Tier 2)",
    "general": "Maya Lin (TSR - Tier 2)",
}


class FeedbackStore:
    """Manages live support cases, TSR feedback, duplicate links, gaps, and Team Lead audit logs."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self.seed_initial_cases_if_empty()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS cases (
                    id TEXT PRIMARY KEY,
                    customer_name TEXT NOT NULL,
                    customer_email TEXT NOT NULL,
                    title TEXT NOT NULL,
                    customer_symptom TEXT NOT NULL,
                    component TEXT NOT NULL,
                    product_version TEXT DEFAULT '2.5',
                    environment TEXT DEFAULT 'Gemini Enterprise Business Edition',
                    severity TEXT DEFAULT 'Sev 2',
                    status TEXT NOT NULL DEFAULT 'open',
                    assigned_tsr TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    hours_ago INTEGER DEFAULT 0,
                    preliminary_notes TEXT DEFAULT '',
                    linked_bug_id TEXT,
                    escalation_reason TEXT DEFAULT '',
                    resolution_summary TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS case_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    details TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS precedent_feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id TEXT NOT NULL,
                    precedent_id TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    verdict TEXT NOT NULL,
                    component TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS duplicate_links (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id TEXT NOT NULL,
                    active_case_id TEXT NOT NULL,
                    tsr_name TEXT NOT NULL,
                    notes TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS knowledge_gaps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id TEXT NOT NULL,
                    component TEXT NOT NULL,
                    product_version TEXT,
                    symptom_summary TEXT NOT NULL,
                    tsr_name TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            cols = {r[1] for r in conn.execute("PRAGMA table_info(precedent_feedback)").fetchall()}
            if "component" not in cols:
                conn.execute("ALTER TABLE precedent_feedback ADD COLUMN component TEXT DEFAULT ''")

    def seed_initial_cases_if_empty(self) -> None:
        """Seed initial Gemini Enterprise active/escalated cases when the cases table is empty."""
        with self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
            if cnt > 0:
                return
            seed_path = DATA_DIR / "active_cases.json"
            if not seed_path.exists():
                return
            rows = json.loads(seed_path.read_text(encoding="utf-8"))
            for r in rows:
                conn.execute(
                    """
                    INSERT INTO cases (
                        id, customer_name, customer_email, title, customer_symptom,
                        component, product_version, environment, severity, status,
                        assigned_tsr, opened_at, hours_ago, preliminary_notes,
                        linked_bug_id, escalation_reason
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["id"],
                        r.get("customer_name", "Enterprise Customer"),
                        r.get("customer_email", "admin@enterprise.example"),
                        r["title"],
                        r["customer_symptom"],
                        r["component"],
                        r.get("product_version", "2.5"),
                        r.get("environment", "Gemini Enterprise Business Edition"),
                        r.get("severity", "Sev 2"),
                        r.get("status", "open"),
                        r.get("assigned_tsr", "Maya Lin (TSR - Tier 2)"),
                        r.get("opened_at", datetime.now(timezone.utc).isoformat()),
                        int(r.get("hours_ago", 1)),
                        r.get("preliminary_notes", ""),
                        r.get("linked_bug_id"),
                        r.get("escalation_reason", ""),
                    ),
                )

    def create_customer_case(self, payload: CustomerCaseCreate) -> dict[str, Any]:
        """Insert a newly submitted customer case into SQLite."""
        with self._connect() as conn:
            existing = [
                r["id"] for r in conn.execute("SELECT id FROM cases WHERE id LIKE 'CASE-GE-%'").fetchall()
            ]
            max_num = 905
            for cid in existing:
                try:
                    num = int(cid.split("-")[-1])
                    if num > max_num:
                        max_num = num
                except ValueError:
                    pass
            new_id = f"CASE-GE-{max_num + 1}"
            assigned_tsr = _DEFAULT_TSR_BY_CATEGORY.get(payload.category, "Maya Lin (TSR - Tier 2)")
            opened_at = datetime.now(timezone.utc).isoformat()
            ver = payload.product_version or "2.5"

            conn.execute(
                """
                INSERT INTO cases (
                    id, customer_name, customer_email, title, customer_symptom,
                    component, product_version, environment, severity, status,
                    assigned_tsr, opened_at, hours_ago, preliminary_notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, 0, ?)
                """,
                (
                    new_id,
                    payload.customer_name.strip(),
                    payload.customer_email.strip(),
                    payload.subject.strip(),
                    payload.description.strip(),
                    payload.category,
                    ver,
                    f"Gemini Enterprise Business Edition v{ver}",
                    payload.severity,
                    assigned_tsr,
                    opened_at,
                    "Submitted via Customer Portal; awaiting TSR triage.",
                ),
            )
            conn.execute(
                "INSERT INTO case_audit_log (case_id, action, actor, details) VALUES (?, ?, ?, ?)",
                (new_id, "CASE_CREATED", payload.customer_email, f"Category={payload.category}, Severity={payload.severity}"),
            )
        return self.get_case(new_id)  # type: ignore[return-value]

    def list_cases(
        self,
        status_filter: Optional[str] = None,
        owner_filter: Optional[str] = None,
        search: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Return cases ordered with escalated & open cases prioritized."""
        query = "SELECT * FROM cases WHERE 1=1"
        params: list[Any] = []
        if status_filter and status_filter != "all":
            query += " AND status = ?"
            params.append(status_filter)
        if owner_filter:
            query += " AND assigned_tsr = ?"
            params.append(owner_filter)
        if search:
            like = f"%{search.strip()}%"
            query += " AND (id LIKE ? OR title LIKE ? OR customer_name LIKE ? OR component LIKE ? OR customer_symptom LIKE ?)"
            params.extend([like, like, like, like, like])
        query += """
            ORDER BY
                CASE status
                    WHEN 'escalated' THEN 0
                    WHEN 'open' THEN 1
                    WHEN 'investigating' THEN 2
                    ELSE 3
                END,
                opened_at DESC
        """
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(query, params).fetchall()]

    def get_case(self, case_id: str) -> Optional[dict[str, Any]]:
        """Fetch a single case along with its audit trail."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
            if not row:
                return None
            case_dict = dict(row)
            audit = [
                dict(a)
                for a in conn.execute(
                    "SELECT action, actor, details, created_at FROM case_audit_log WHERE case_id = ? ORDER BY id DESC LIMIT 12",
                    (case_id,),
                ).fetchall()
            ]
            case_dict["audit_log"] = audit
            return case_dict

    def escalate_case(self, case_id: str, reason: str, actor: str) -> Optional[dict[str, Any]]:
        """Escalate a case for Team Lead intervention and possible reassignment."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE cases SET status = 'escalated', escalation_reason = ? WHERE id = ?",
                (reason.strip(), case_id),
            )
            if cur.rowcount == 0:
                return None
            conn.execute(
                "INSERT INTO case_audit_log (case_id, action, actor, details) VALUES (?, 'ESCALATED', ?, ?)",
                (case_id, actor, reason.strip()),
            )
        return self.get_case(case_id)

    def update_case_status(
        self,
        case_id: str,
        new_status: str,
        actor: str,
        resolution_summary: str = "",
    ) -> Optional[dict[str, Any]]:
        """Update a case status and optional resolution summary."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE cases SET status = ?, resolution_summary = CASE WHEN ? != '' THEN ? ELSE resolution_summary END WHERE id = ?",
                (new_status, resolution_summary.strip(), resolution_summary.strip(), case_id),
            )
            if cur.rowcount == 0:
                return None
            conn.execute(
                "INSERT INTO case_audit_log (case_id, action, actor, details) VALUES (?, 'STATUS_CHANGED', ?, ?)",
                (case_id, actor, f"Status -> {new_status}" + (f" ({resolution_summary.strip()})" if resolution_summary.strip() else "")),
            )
        return self.get_case(case_id)

    def reassign_case(
        self,
        case_id: str,
        new_owner: str,
        lead_name: str,
        notes: str = "",
    ) -> Optional[dict[str, Any]]:
        """Team Lead reassigns case owner and logs the change."""
        with self._connect() as conn:
            row = conn.execute("SELECT assigned_tsr FROM cases WHERE id = ?", (case_id,)).fetchone()
            if not row:
                return None
            prev_owner = row["assigned_tsr"]
            conn.execute(
                "UPDATE cases SET assigned_tsr = ? WHERE id = ?",
                (new_owner.strip(), case_id),
            )
            detail = f"{prev_owner} -> {new_owner.strip()}" + (f" | Note: {notes.strip()}" if notes.strip() else "")
            conn.execute(
                "INSERT INTO case_audit_log (case_id, action, actor, details) VALUES (?, 'REASSIGNED', ?, ?)",
                (case_id, lead_name, detail),
            )
        return self.get_case(case_id)

    def add_feedback(
        self,
        ticket_id: str,
        precedent_id: str,
        source_type: str,
        verdict: str,
        notes: str = "",
        component: str = "",
    ) -> None:
        with self._connect() as conn:
            if not component:
                row = conn.execute("SELECT component FROM cases WHERE id = ?", (ticket_id,)).fetchone()
                if row:
                    component = row["component"] or ""
            conn.execute(
                """
                INSERT INTO precedent_feedback (ticket_id, precedent_id, source_type, verdict, component, notes)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (ticket_id, precedent_id, source_type, verdict, component, notes),
            )

    def add_duplicate_link(
        self, ticket_id: str, active_case_id: str, tsr_name: str, notes: str = ""
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO duplicate_links (ticket_id, active_case_id, tsr_name, notes)
                VALUES (?, ?, ?, ?)
                """,
                (ticket_id, active_case_id, tsr_name, notes),
            )

    def add_knowledge_gap(
        self,
        ticket_id: str,
        component: str,
        product_version: str | None,
        symptom_summary: str,
        tsr_name: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO knowledge_gaps (ticket_id, component, product_version, symptom_summary, tsr_name)
                VALUES (?, ?, ?, ?, ?)
                """,
                (ticket_id, component, product_version, symptom_summary, tsr_name),
            )

    def get_adjustments(self) -> dict[str, Any]:
        """Aggregate global and category-specific feedback & duplicate link counts for ranking."""
        by_id: dict[str, dict[str, int]] = {}
        by_id_component: dict[tuple[str, str], dict[str, int]] = {}
        with self._connect() as conn:
            for row in conn.execute(
                "SELECT precedent_id, COALESCE(component, '') as comp, verdict, COUNT(*) as cnt "
                "FROM precedent_feedback GROUP BY precedent_id, comp, verdict"
            ):
                pid = row["precedent_id"]
                comp = row["comp"]
                verdict = row["verdict"]
                cnt = int(row["cnt"])
                by_id.setdefault(pid, {})
                by_id[pid][verdict] = by_id[pid].get(verdict, 0) + cnt
                if comp:
                    by_id_component.setdefault((pid, comp), {})
                    by_id_component[(pid, comp)][verdict] = by_id_component[(pid, comp)].get(verdict, 0) + cnt

            for row in conn.execute(
                "SELECT active_case_id, COUNT(*) as cnt FROM duplicate_links GROUP BY active_case_id"
            ):
                pid = row["active_case_id"]
                by_id.setdefault(pid, {})["duplicate_links"] = int(row["cnt"])
        return {"by_id": by_id, "by_id_component": by_id_component}

    def get_ops_state(self) -> dict[str, list[dict[str, Any]]]:
        """Return recent feedback, duplicate links, and knowledge gaps."""
        with self._connect() as conn:
            feedback = [
                dict(r)
                for r in conn.execute(
                    "SELECT ticket_id, precedent_id, source_type, verdict, component, notes, created_at "
                    "FROM precedent_feedback ORDER BY id DESC LIMIT 15"
                )
            ]
            links = [
                dict(r)
                for r in conn.execute(
                    "SELECT ticket_id, active_case_id, tsr_name, notes, created_at "
                    "FROM duplicate_links ORDER BY id DESC LIMIT 15"
                )
            ]
            gaps = [
                dict(r)
                for r in conn.execute(
                    "SELECT ticket_id, component, product_version, symptom_summary, tsr_name, created_at "
                    "FROM knowledge_gaps ORDER BY id DESC LIMIT 15"
                )
            ]
        return {"feedback": feedback, "duplicate_links": links, "knowledge_gaps": gaps}

    def get_report_data(self, kb_counts: dict[str, int]) -> dict[str, Any]:
        """Build comprehensive Support Operations & Escalation Report for Team Lead."""
        with self._connect() as conn:
            all_cases = [dict(r) for r in conn.execute("SELECT * FROM cases ORDER BY opened_at DESC").fetchall()]
            reassignments = [
                dict(r)
                for r in conn.execute(
                    "SELECT case_id, actor, details, created_at FROM case_audit_log WHERE action = 'REASSIGNED' ORDER BY id DESC LIMIT 20"
                ).fetchall()
            ]
            escalations = [c for c in all_cases if c["status"] == "escalated"]

        status_counts = {"open": 0, "investigating": 0, "escalated": 0, "resolved": 0}
        by_category: dict[str, dict[str, int]] = {}
        by_tsr: dict[str, dict[str, int]] = {}

        for c in all_cases:
            st = c["status"]
            status_counts[st] = status_counts.get(st, 0) + 1
            cat = c["component"]
            by_category.setdefault(cat, {"total": 0, "open_or_active": 0, "escalated": 0, "resolved": 0})
            by_category[cat]["total"] += 1
            if st == "escalated":
                by_category[cat]["escalated"] += 1
            elif st == "resolved":
                by_category[cat]["resolved"] += 1
            else:
                by_category[cat]["open_or_active"] += 1

            tsr = c["assigned_tsr"]
            by_tsr.setdefault(tsr, {"total": 0, "open": 0, "investigating": 0, "escalated": 0, "resolved": 0})
            by_tsr[tsr]["total"] += 1
            by_tsr[tsr][st] = by_tsr[tsr].get(st, 0) + 1

        ops = self.get_ops_state()
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "counts": {
                "live_cases_total": len(all_cases),
                "open": status_counts["open"],
                "investigating": status_counts["investigating"],
                "escalated": status_counts["escalated"],
                "resolved_live": status_counts["resolved"],
                "kb_resolved_cases": kb_counts.get("past_cases", 0),
                "kb_playbooks": kb_counts.get("playbooks", 0),
                "kb_bugs": kb_counts.get("bugs", 0),
            },
            "by_category": by_category,
            "by_tsr": by_tsr,
            "escalated_cases": escalations,
            "recent_reassignments": reassignments,
            "knowledge_gaps": ops["knowledge_gaps"],
            "duplicate_links": ops["duplicate_links"],
        }
