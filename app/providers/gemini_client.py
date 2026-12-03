"""LLM & Embeddings wrapper supporting Native Google Gemini API, OpenAI-compatible/LiteLLM proxies, and offline fallback."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from typing import Any, Optional, Type, TypeVar
from urllib.parse import urlparse

import httpx
import numpy as np
from pydantic import BaseModel

from app.config import settings

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class GeminiClient:
    """Unified client for native google-genai or OpenAI-compatible/LiteLLM endpoints."""

    def __init__(self, http_client: Optional[httpx.Client] = None) -> None:
        self._client: Any = None
        self._openai_base_url: Optional[str] = None
        self._api_key: str = settings.gemini_api_key.strip()
        self._http: Optional[httpx.Client] = http_client

        if not settings.has_gemini_key:
            return

        if settings.use_openai_compatible:
            base = settings.gemini_base_url.strip().rstrip("/")
            if not base:
                base = "https://api.openai.com/v1"
            elif not base.endswith("/v1"):
                # Keep explicit custom path if user already provided /v1 or /openai, otherwise append /v1
                parsed = urlparse(base)
                if parsed.path in ("", "/"):
                    base = f"{base}/v1"
            self._openai_base_url = base
            if self._http is None:
                self._http = httpx.Client(timeout=30.0)
        else:
            try:
                from google import genai  # type: ignore

                self._client = genai.Client(api_key=self._api_key)
            except Exception as exc:  # pragma: no cover
                logger.warning("Failed to initialize Gemini client, falling back locally: %s", exc)
                self._client = None

    @property
    def is_live(self) -> bool:
        """Return True if either native Gemini or OpenAI-compatible proxy client is active."""
        return self._client is not None or self._openai_base_url is not None

    @property
    def embed_mode_key(self) -> str:
        """Cache key tag identifying the active embedding backend."""
        if self._openai_base_url is not None:
            return f"openai_compat:{settings.gemini_embed_model}"
        if self._client is not None:
            return f"gemini:{settings.gemini_embed_model}"
        return "local"

    @property
    def provider_name(self) -> str:
        """Human-readable label describing the active inference provider."""
        if self._openai_base_url is not None:
            host = urlparse(self._openai_base_url).netloc or self._openai_base_url
            return f"LiteLLM / OpenAI-Compatible ({settings.gemini_model} @ {host})"
        if self._client is not None:
            return f"Google Gemini ({settings.gemini_model} + {settings.gemini_embed_model})"
        return "Local Deterministic Engine (add GEMINI_API_KEY in .env for Gemini)"

    def generate_structured(
        self,
        prompt: str,
        system_instruction: str,
        schema: Type[T],
    ) -> Optional[T]:
        """Generate a Pydantic-validated JSON response using Gemini or OpenAI-compatible proxy."""
        if not self.is_live:
            return None

        if self._openai_base_url is not None and self._http is not None:
            return self._generate_openai_compat(prompt, system_instruction, schema)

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

    def _generate_openai_compat(
        self,
        prompt: str,
        system_instruction: str,
        schema: Type[T],
    ) -> Optional[T]:
        assert self._http is not None and self._openai_base_url is not None
        schema_json = json.dumps(schema.model_json_schema(), indent=2)
        sys_msg = (
            f"{system_instruction}\n\n"
            f"Respond ONLY with a valid JSON object matching this exact JSON Schema:\n{schema_json}"
        )
        try:
            resp = self._http.post(
                f"{self._openai_base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": settings.gemini_model,
                    "messages": [
                        {"role": "system", "content": sys_msg},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.1,
                    "response_format": {"type": "json_object"},
                },
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            cleaned = _strip_json_fences(content)
            return schema.model_validate_json(cleaned)
        except Exception as exc:
            logger.warning(
                "OpenAI-compatible /chat/completions failed (%s). "
                "If using a hackathon proxy key (sk-...), verify GEMINI_BASE_URL in .env. Falling back locally.",
                exc,
            )
            return None

    def embed_texts(self, texts: list[str]) -> tuple[np.ndarray, str]:
        """Compute L2-normalized dense vectors via active provider or deterministic fallback."""
        if not texts:
            return np.zeros((0, 384), dtype=np.float32), "empty"

        if self._openai_base_url is not None and self._http is not None:
            try:
                resp = self._http.post(
                    f"{self._openai_base_url}/embeddings",
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": settings.gemini_embed_model,
                        "input": texts,
                    },
                )
                resp.raise_for_status()
                payload = resp.json()
                ordered = sorted(payload["data"], key=lambda d: d.get("index", 0))
                vectors = np.array([item["embedding"] for item in ordered], dtype=np.float32)
                return _l2_normalize(vectors), f"openai_compat:{settings.gemini_embed_model}"
            except Exception as exc:
                logger.warning("OpenAI-compatible /embeddings failed (%s); using local fallback vectors.", exc)

        elif self._client is not None:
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


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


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
