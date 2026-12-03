"""Stage 2: Unified Multi-Source Knowledge Index & Dynamic Hybrid Retriever."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import numpy as np
from rank_bm25 import BM25Okapi

from app.config import CACHE_DIR, DATA_DIR, EMBED_CACHE_PATH, EMBED_META_PATH
from app.models import DiagnosticSignals, SourceType
from app.providers.gemini_client import GeminiClient


@dataclass
class KnowledgeItem:
    """Normalized representation of a record from any of the four repositories."""

    id: str
    source_type: SourceType
    title: str
    component: str
    search_text: str
    raw: dict[str, Any]


@dataclass
class RetrievedCandidate:
    """Candidate returned by dual-index retrieval with normalized lexical & semantic scores."""

    item: KnowledgeItem
    semantic_score: float
    lexical_score: float


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9_.\-]+", text.lower())


class MultiSourceRetriever:
    """Maintains BM25 and dense embedding indexes over static KB + live SQLite cases."""

    def __init__(self, client: GeminiClient, data_dir: Path = DATA_DIR) -> None:
        self.client = client
        self.data_dir = data_dir
        self.static_items: list[KnowledgeItem] = []
        self._static_embeddings: np.ndarray | None = None
        self._embed_provider: str = "uninitialized"
        self.load_static_corpus()

    def load_static_corpus(self) -> None:
        """Load bugs, playbooks, and historical past_cases JSON and cache embeddings."""
        items: list[KnowledgeItem] = []
        items.extend(self._load_bugs())
        items.extend(self._load_playbooks())
        items.extend(self._load_past_cases())
        self.static_items = items
        self._static_embeddings, self._embed_provider = self._load_or_build_embeddings()

    @property
    def items(self) -> list[KnowledgeItem]:
        """Compatibility accessor for static items."""
        return self.static_items

    def _load_json(self, filename: str) -> list[dict[str, Any]]:
        path = self.data_dir / filename
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)

    def _load_bugs(self) -> list[KnowledgeItem]:
        rows = self._load_json("bugs.json")
        out: list[KnowledgeItem] = []
        for r in rows:
            txt = " ".join(
                [
                    r["id"],
                    r["title"],
                    r["technical_description"],
                    r["symptoms_manifestation"],
                    r["component"],
                    " ".join(r.get("affected_versions", [])),
                    " ".join(r.get("error_codes", [])),
                ]
            )
            out.append(
                KnowledgeItem(
                    id=r["id"],
                    source_type="bug",
                    title=r["title"],
                    component=r["component"],
                    search_text=txt,
                    raw=r,
                )
            )
        return out

    def _load_playbooks(self) -> list[KnowledgeItem]:
        rows = self._load_json("playbooks.json")
        out: list[KnowledgeItem] = []
        for r in rows:
            txt = " ".join(
                [
                    r["id"],
                    r["title"],
                    r.get("category", ""),
                    r["component"],
                    " ".join(r.get("applicable_versions", [])),
                    r.get("prerequisites", ""),
                    " ".join(r.get("steps", [])),
                    " ".join(r.get("verification_commands", [])),
                ]
            )
            out.append(
                KnowledgeItem(
                    id=r["id"],
                    source_type="playbook",
                    title=r["title"],
                    component=r["component"],
                    search_text=txt,
                    raw=r,
                )
            )
        return out

    def _load_past_cases(self) -> list[KnowledgeItem]:
        rows = self._load_json("past_cases.json")
        out: list[KnowledgeItem] = []
        for r in rows:
            txt = " ".join(
                [
                    r["id"],
                    r["title"],
                    r["customer_symptom"],
                    r.get("root_cause", ""),
                    r["component"],
                    r.get("product_version", ""),
                    r.get("environment", ""),
                    " ".join(r.get("resolution_steps", [])),
                ]
            )
            out.append(
                KnowledgeItem(
                    id=r["id"],
                    source_type="past_case",
                    title=r["title"],
                    component=r["component"],
                    search_text=txt,
                    raw=r,
                )
            )
        return out

    def _live_case_to_item(self, r: dict[str, Any]) -> KnowledgeItem:
        status = r.get("status", "open")
        is_resolved = status == "resolved"
        source_type: SourceType = "past_case" if is_resolved else "active_case"
        raw_copy = dict(r)
        if is_resolved:
            raw_copy.setdefault("resolution_quality", "confirmed_fix")
            raw_copy.setdefault(
                "resolution_steps",
                [r.get("resolution_summary") or "Resolved in live support queue."],
            )
            raw_copy.setdefault("root_cause", r.get("resolution_summary") or r.get("preliminary_notes", ""))
        txt = " ".join(
            [
                r["id"],
                r["title"],
                r["customer_symptom"],
                r["component"],
                r.get("product_version", ""),
                r.get("environment", ""),
                r.get("preliminary_notes", ""),
                r.get("resolution_summary", ""),
            ]
        )
        return KnowledgeItem(
            id=r["id"],
            source_type=source_type,
            title=r["title"],
            component=r["component"],
            search_text=txt,
            raw=raw_copy,
        )

    def _corpus_fingerprint(self) -> str:
        payload = json.dumps([it.search_text for it in self.static_items], ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def _load_or_build_embeddings(self) -> tuple[np.ndarray, str]:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        fp = self._corpus_fingerprint()
        desired_mode = "gemini" if self.client.is_live else "local"

        if EMBED_CACHE_PATH.exists() and EMBED_META_PATH.exists():
            try:
                meta = json.loads(EMBED_META_PATH.read_text(encoding="utf-8"))
                if meta.get("fingerprint") == fp and meta.get("mode") == desired_mode:
                    data = np.load(EMBED_CACHE_PATH)
                    return data["embeddings"], meta.get("provider", desired_mode)
            except Exception:
                pass

        texts = [it.search_text for it in self.static_items]
        vectors, provider = self.client.embed_texts(texts)
        np.savez_compressed(EMBED_CACHE_PATH, embeddings=vectors)
        EMBED_META_PATH.write_text(
            json.dumps({"fingerprint": fp, "mode": desired_mode, "provider": provider}),
            encoding="utf-8",
        )
        return vectors, provider

    def retrieve(
        self,
        signals: DiagnosticSignals,
        raw_description: str,
        live_cases: Optional[list[dict[str, Any]]] = None,
        exclude_case_id: Optional[str] = None,
        top_k_per_source: int = 12,
    ) -> dict[SourceType, list[RetrievedCandidate]]:
        """Run simultaneous BM25 + dense vector search across static KB and live SQLite cases."""
        assert self._static_embeddings is not None

        if live_cases is None:
            live_cases = self._load_json("active_cases.json")

        live_items = [
            self._live_case_to_item(r)
            for r in live_cases
            if not exclude_case_id or r["id"] != exclude_case_id
        ]

        all_items = list(self.static_items) + live_items
        if live_items:
            live_vecs, _ = self.client.embed_texts([it.search_text for it in live_items])
            all_embeddings = np.vstack([self._static_embeddings, live_vecs])
        else:
            all_embeddings = self._static_embeddings

        bm25 = BM25Okapi([_tokenize(it.search_text) for it in all_items])

        query_text = " ".join(
            [
                signals.component,
                signals.product_version or "",
                " ".join(signals.symptoms),
                " ".join(signals.error_signatures),
                " ".join(signals.technical_hypotheses),
                signals.resource_state or "",
                " ".join(signals.environment),
                raw_description,
            ]
        )

        bm25_raw = np.array(bm25.get_scores(_tokenize(query_text)), dtype=np.float32)
        max_bm25 = float(np.max(bm25_raw)) if bm25_raw.size > 0 else 0.0
        lex_scores = bm25_raw / max_bm25 if max_bm25 > 0 else np.zeros_like(bm25_raw)

        q_vecs, _ = self.client.embed_texts([query_text])
        q_vec = q_vecs[0]
        raw_cos = all_embeddings @ q_vec
        sem_scores = np.clip(raw_cos, 0.0, 1.0)

        grouped: dict[SourceType, list[RetrievedCandidate]] = {
            "past_case": [],
            "playbook": [],
            "bug": [],
            "active_case": [],
        }

        for idx, item in enumerate(all_items):
            cand = RetrievedCandidate(
                item=item,
                semantic_score=float(sem_scores[idx]),
                lexical_score=float(lex_scores[idx]),
            )
            grouped[item.source_type].append(cand)

        for st in grouped:
            grouped[st].sort(
                key=lambda c: 0.65 * c.semantic_score + 0.35 * c.lexical_score,
                reverse=True,
            )
            grouped[st] = grouped[st][:top_k_per_source]

        return grouped

    def get_diagnostic_playbooks(self, component: str) -> list[KnowledgeItem]:
        """Return verified diagnostic collection playbooks for Novel Issue fallback."""
        diags = [it for it in self.static_items if it.source_type == "playbook" and it.raw.get("category") == "diagnostic"]
        diags.sort(key=lambda it: 0 if it.component == component else (1 if it.component == "general" else 2))
        return diags
