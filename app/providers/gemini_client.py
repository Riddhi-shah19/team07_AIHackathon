"""Google Gemini API wrapper with deterministic offline fallback for tests."""

from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Any, Optional, Type, TypeVar

import numpy as np
from pydantic import BaseModel

from app.config import settings

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class GeminiClient:
    """Thin wrapper over google-genai for structured JSON generation and embeddings."""

    def __init__(self) -> None:
        self._client: Any = None
        if settings.has_gemini_key:
            try:
                from google import genai  # type: ignore

                self._client = genai.Client(api_key=settings.gemini_api_key)
            except Exception as exc:  # pragma: no cover
                logger.warning("Failed to initialize Gemini client, falling back locally: %s", exc)
                self._client = None

    @property
    def is_live(self) -> bool:
        """Return True if a live Gemini client is initialized."""
        return self._client is not None

    @property
    def provider_name(self) -> str:
        """Human-readable label describing the active inference provider."""
        if self.is_live:
            return f"Google Gemini ({settings.gemini_model} + {settings.gemini_embed_model})"
        return "Local Deterministic Engine (add GEMINI_API_KEY in .env for Gemini)"

    def generate_structured(
        self,
        prompt: str,
        system_instruction: str,
        schema: Type[T],
    ) -> Optional[T]:
        """Generate a Pydantic-validated JSON response using Gemini, or None on fallback."""
        if not self.is_live:
            return None
        try:
            from google.genai import types  # type: ignore

            response = self._client.models.generate_content(
                model=settings.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    response_mime_type="application/json",
                    response_schema=schema,
                    temperature=0.1,
                ),
            )
            if response.text:
                return schema.model_validate_json(response.text)
        except Exception as exc:
            logger.warning("Gemini structured generation failed (%s); using fallback.", exc)
        return None

    def embed_texts(self, texts: list[str]) -> tuple[np.ndarray, str]:
        """Compute L2-normalized dense vectors via Gemini Embeddings or deterministic hash fallback."""
        if self.is_live and texts:
            try:
                result = self._client.models.embed_content(
                    model=settings.gemini_embed_model,
                    contents=texts,
                )
                vectors = np.array([emb.values for emb in result.embeddings], dtype=np.float32)
                return _l2_normalize(vectors), f"gemini:{settings.gemini_embed_model}"
            except Exception as exc:
                logger.warning("Gemini embed_content failed (%s); using local fallback vectors.", exc)

        vectors = np.vstack([_deterministic_semantic_vector(t) for t in texts]).astype(np.float32)
        return _l2_normalize(vectors), "local:hashed-ngrams-v2"


# Domain concept aliases for Gemini Enterprise Business Edition local fallback embeddings
_FALLBACK_CONCEPT_MAP: dict[str, list[str]] = {
    "403": ["permission_denied", "billing_disabled", "entitlement", "iam", "billing"],
    "permission": ["403", "permission_denied", "billing_disabled", "iam"],
    "billing": ["refund", "cancellation", "seats", "payment", "orchestration", "24h"],
    "refund": ["24", "cancellation", "credit", "billing_queries", "auto_refund"],
    "cancellation": ["cancel", "24", "refund", "renewal", "billing"],
    "orchestration": ["pay_orch_502", "3ds2", "payment", "seat", "checkout"],
    "300": ["301", "302", "307", "redirect", "sso", "saml", "loop"],
    "redirect": ["302", "307", "300", "sso", "acs"],
    "500": ["502", "503", "504", "internal_error", "timeout", "model_armor"],
    "armor": ["model_armor", "security", "policy", "violation", "pii", "sensitivity"],
    "violation": ["model_armor", "security", "policy", "blocked", "template"],
    "mcp": ["mcp_connectors", "sse", "oauth", "token", "refresh", "60"],
    "skill": ["skills", "agent_creation", "lint", "schema", "hyphenated"],
    "skills": ["skill", "agent_creation", "lint", "schema", "validation"],
    "agent": ["agent_creation", "skills", "publish", "skill_schema_invalid"],
    "notebooklm": ["notebook_lm", "drive", "drive_not_available", "caa", "scope"],
    "drive": ["notebook_lm", "notebooklm", "drive_not_available", "sdk", "caa"],
    "mobile": ["feature_requests", "oidc", "ios", "android", "pwa"],
    "admin": ["primary", "remove", "transfer", "usage", "dashboard", "feature_requests"],
    "aspect": ["video", "ratio", "9:16", "feature_requests"],
}


def _deterministic_semantic_vector(text: str, dim: int = 384) -> np.ndarray:
    """Create a deterministic normalized feature vector capturing tokens, bigrams, and concept aliases."""
    vec = np.zeros(dim, dtype=np.float32)
    tokens = re.findall(r"[a-z0-9_.\-]+", text.lower())
    expanded: list[str] = []
    for tok in tokens:
        expanded.append(tok)
        if tok in _FALLBACK_CONCEPT_MAP:
            expanded.extend(_FALLBACK_CONCEPT_MAP[tok])
    for i, tok in enumerate(expanded):
        h = int(hashlib.blake2b(tok.encode("utf-8"), digest_size=8).hexdigest(), 16)
        idx = h % dim
        sign = 1.0 if ((h >> 8) & 1) == 0 else -1.0
        vec[idx] += sign * 1.0
        if i + 1 < len(expanded):
            bg = f"{tok}__{expanded[i + 1]}"
            hb = int(hashlib.blake2b(bg.encode("utf-8"), digest_size=8).hexdigest(), 16)
            vec[hb % dim] += (1.0 if ((hb >> 8) & 1) == 0 else -1.0) * 0.6
    norm = float(math.sqrt(float(np.dot(vec, vec))))
    if norm > 0:
        vec /= norm
    return vec


def _l2_normalize(mat: np.ndarray) -> np.ndarray:
    if mat.ndim == 1:
        norm = np.linalg.norm(mat)
        return mat / norm if norm > 0 else mat
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    return mat / norms


gemini_client = GeminiClient()
