"""Role-based authentication and signed session management for Customer, TSR, and Team Lead."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Literal, Optional

from fastapi import HTTPException, Request, status

from app.config import settings

UserRole = Literal["customer", "tsr", "lead"]

SESSION_COOKIE_NAME = "ge_triage_session"


@dataclass(frozen=True)
class DemoUser:
    """Demo staff account definition."""

    username: str
    display_name: str
    role: Literal["tsr", "lead"]
    specialty: str
    password_hash: str


def _hash_password(password: str) -> str:
    return hashlib.sha256(f"ge_salt::{password}".encode("utf-8")).hexdigest()


# Demo TSRs and Team Lead accounts
DEMO_USERS: dict[str, DemoUser] = {
    "maya.lin": DemoUser(
        username="maya.lin",
        display_name="Maya Lin (TSR - Tier 2)",
        role="tsr",
        specialty="HTTP Errors (300/400/500) & NotebookLM",
        password_hash=_hash_password("tsr123"),
    ),
    "arjun.mehta": DemoUser(
        username="arjun.mehta",
        display_name="Arjun Mehta (TSR - Tier 2)",
        role="tsr",
        specialty="Billing, Refunds, Seats & Feature Requests",
        password_hash=_hash_password("tsr123"),
    ),
    "devon.patel": DemoUser(
        username="devon.patel",
        display_name="Devon Patel (TSR - Tier 2)",
        role="tsr",
        specialty="Model Armor, MCP Connectors, Skills & Agents",
        password_hash=_hash_password("tsr123"),
    ),
    "elena.rostova": DemoUser(
        username="elena.rostova",
        display_name="Elena Rostova (Team Lead)",
        role="lead",
        specialty="Escalations, Reassignment & Support Ops Reporting",
        password_hash=_hash_password("lead123"),
    ),
}

DEMO_TSR_NAMES: list[str] = [
    u.display_name for u in DEMO_USERS.values() if u.role == "tsr"
] + [u.display_name for u in DEMO_USERS.values() if u.role == "lead"]


def authenticate_staff(username: str, password: str) -> Optional[DemoUser]:
    """Validate staff username and password."""
    user = DEMO_USERS.get(username.strip().lower())
    if not user:
        return None
    if not hmac.compare_digest(user.password_hash, _hash_password(password)):
        return None
    return user


def create_session_token(user: DemoUser) -> str:
    """Create HMAC-SHA256 signed session token containing username, display_name, and role."""
    payload = json.dumps(
        {
            "username": user.username,
            "display_name": user.display_name,
            "role": user.role,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    b64 = base64.urlsafe_b64encode(payload).decode("ascii")
    sig = hmac.new(settings.session_secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def decode_session_token(token: Optional[str]) -> Optional[dict[str, str]]:
    """Verify and decode a signed session cookie."""
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.split(".", 1)
        expected_sig = hmac.new(
            settings.session_secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        data = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
        if data.get("role") not in ("tsr", "lead"):
            return None
        return data
    except Exception:
        return None


def get_current_staff(request: Request) -> Optional[dict[str, str]]:
    """Return decoded staff user from session cookie, or None for unauthenticated/customer."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    return decode_session_token(token)


def require_staff(request: Request, allowed_roles: tuple[str, ...]) -> dict[str, str]:
    """Enforce role-based access control on staff endpoints."""
    user = get_current_staff(request)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Staff authentication required (TSR or Team Lead).",
        )
    if user.get("role") not in allowed_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{user.get('role')}' is not authorized for this action.",
        )
    return user
