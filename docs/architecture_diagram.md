# Architecture & Triage Flow Diagram

## One-Page Technical Flow

```mermaid
flowchart LR
    subgraph Ingestion["1. Multi-Source Ingestion"]
        D1["Active Current Cases\n(data/active_cases.json)"]
        D2["Known Engineering Bugs\n(data/bugs.json)"]
        D3["Official Playbooks\n(data/playbooks.json)"]
        D4["Past Resolved Cases\n(data/past_cases.json)"]
        IDX["Unified Indexer\nBM25 + Gemini Embeddings Cache"]
        D1 & D2 & D3 & D4 --> IDX
    end

    subgraph Stage1["2. Customer Signal Extraction"]
        IN["Incoming Ticket\n(Raw Problem Statement + Metadata)"]
        EX["Signal Extractor\n(Gemini Structured JSON / Regex Fallback)"]
        REF["TSR Signal Refinement\n(Editable Component, Version, Hypotheses)"]
        IN --> EX --> REF
    end

    subgraph Stage2["3. Parallel Retrieval & Filtering"]
        LEX["BM25 Lexical Search\n(Error Codes & Exact Tokens)"]
        SEM["Dense Vector Search\n(Symptom-to-Bug Semantics)"]
        IDX --> LEX & SEM
        REF --> LEX & SEM
    end

    subgraph Stage3["4. Hybrid Ranking & Guardrails"]
        SCORE["Composite Scorer\nSem + Lex + Comp x Ver x Qual x Recency + Feedback"]
        ALERT{"Emerging Incident\nor Novel Gate?"}
        SYN["Grounded Synthesis Engine\nWhy Matched + Deltas + Commands + Citations"]
        VER["Citation Verifier + Human-Only Draft Note"]
        LEX & SEM --> SCORE --> ALERT --> SYN --> VER
    end
```

## Four Modular Reference Layers
1. **TSR Triage Interface (`app/templates/index.html`, `app/static/app.js`)**: Split-pane intake & editable signal bar, alert banners, categorized precedent cards, and feedback controls.
2. **Triage Orchestration Service (`app/main.py`)**: Coordinates Stage 1 extraction, Stage 2 retrieval, Stage 3 scoring/synthesis, and SQLite feedback logging.
3. **Unified Knowledge & Context Layer (`app/engine/retriever.py`, `data/*.json`)**: Dual BM25 + Gemini dense vector index across all four repositories with version/component/quality metadata.
4. **Synthesis & Grounding Engine (`app/engine/ranker.py`, `app/engine/synthesizer.py`)**: Applies version-drift & resolution-quality multipliers, triggers the Novel Issue Guardrail when below confidence threshold, and verifies citations against retrieved records.
