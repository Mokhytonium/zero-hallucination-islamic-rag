# Zero-Hallucination Islamic RAG — Technical Architecture Overview

> English technical summary for reviewers, recruiters, and international contributors.  
> Full Persian documentation lives in [`docs/`](docs/).

## Overview

**Zero-Hallucination Islamic RAG** is an evidence-grounded research workbench for retrieving and verifying primary Islamic texts—currently the **Quran (6,236 verses)** and **Nahj al-Balagha (2,410 sermon/letter/wisdom segments)**—against a user's claim or research question.

### Core Design Invariant: Structural 0% Scripture Hallucination

Most RAG systems pass retrieved passages to an LLM and ask it to *quote* them. That still allows misquoted Arabic diacritics, fabricated citations, or paraphrased scripture. This system eliminates scripture hallucination **by construction**:

1. **The LLM never types or paraphrases Arabic scripture.** It only operates on canonical IDs (`quran:2:255`, `nahj:lt:53:1`) and emits inline tags of the form `[[REF:doc_id]]`.
2. **Every citation card is hydrated byte-for-byte from SQLite** at render time—with original diacritics, Persian translation, metadata, and neighboring context.
3. **Defense-in-depth enforcement** strips any diacritized Arabic runs (`ArabicStrippingSanitizer`), drops whole sentences carrying unapproved `doc_id`s (`clean_answer`), removes retyped translations, and buffers split SSE tags client-side (`RefStreamParser`) so raw tags never flash on screen.

---

## System Architecture

```mermaid
flowchart LR
    subgraph Offline["Offline Phase (One-Time Build)"]
        RAW["SQL Dumps & Source Files\n(Quran + Nahj al-Balagha)"] --> NORM["Normalization & Integrity Checks\n(Arabic/Persian, ZWNJ, Tashkeel)"]
        NORM --> DB[("SQLite + FTS5\n(records, translations, metadata)")]
        NORM --> EMB["Local BGE-M3\n(Dual AR + FA Dense Vectors)"]
        EMB --> DB
    end

    subgraph Online["Online Phase (Runtime — SSE Agent / Single-Shot)"]
        Q["User Claim / Question"] --> PLAN["Planner (T=0)\nProof-Tree Sub-Queries"]
        PLAN --> RET["Multi-Corpus Hybrid Retrieval\n(Dense AR/FA + FTS5 BM25 + RRF)"]
        DB --> RET
        RET --> GAP["Optional 3-Hop Loop\n(Gap Detection & Counter-Evidence)"]
        GAP --> RR["Optional Local Cross-Encoder\n(BGE-reranker-v2-m3)"]
        RR --> J["Verification Judge (T=0)\n5 Labels + Subject Gate"]
        J --> HYD["Byte-Exact Hydration\nfrom SQLite"]
        DB --> HYD
        HYD --> RSN["Grounded Reasoner (SSE)\nPersian Prose + [[REF:doc_id]]"]
        RSN --> SAN["Server Sanitizer + Sentence Gate\n& Client RefStreamParser"]
        SAN --> UI["React + TS + Tailwind RTL UI\n(Inline Verified Cards & Drawer)"]
    end
```

---

## Key Components

| Layer | Path | Responsibility |
|-------|------|----------------|
| **Source Registry** | `src/islamic_rag/sources/` | Corpus-agnostic `Source` protocol (`quran`, `nahj`, equal `tier=1`). Adding a new corpus (e.g., *Al-Kafi*) requires no orchestrator or UI changes. |
| **Storage & Index** | `src/islamic_rag/store.py` | Single SQLite database (WAL mode) with `records`, `translations`, `surahs`, `vectors`, `FTS5` virtual tables, config-aware `cache`, and `api_usage` tracking. |
| **Hybrid Retrieval** | `src/islamic_rag/retrieve.py` | Four-list weighted Reciprocal Rank Fusion (AR dense, FA dense, AR FTS5, FA FTS5), relative score floor, source-scoped consecutive ayah/paragraph merging (`(source, sura)`), and per-source balancing. |
| **Local Reranker** | `src/islamic_rag/rerank.py` | Optional `BAAI/bge-reranker-v2-m3` cross-encoder on CPU with graceful fallback to RRF if weights are absent. |
| **LLM Judge** | `src/islamic_rag/judge.py` | Zero-temperature classifier returning strictly JSON (`Direct_Match`, `Conditional_Match`, `Contradiction`, `Context_Mismatch`, `Superficial_Match`) with reason-first ordering, subject gate, and universality boundary. |
| **Agent Orchestrator** | `src/islamic_rag/agent/` | Up to 3-hop research loop (`fast` = 1 hop without reranker; `deep` = 3 hops + reranker + counter-evidence + citation chaining), streaming trace events (`thinking_step`), evidence cards, and prose deltas over SSE. |
| **BYOK Security** | `src/islamic_rag/llm/` | OpenAI-compatible client supporting OpenRouter, Google AI Studio, and OpenAI. Runtime keys travel only in the `X-LLM-Key` header, stay in `sessionStorage` on the client, are wrapped in `SecretStr`, and are redacted from all logs and error frames. |
| **Session Persistence** | `src/islamic_rag/session/store.py` | Multi-turn conversations stored in `data/sessions.db` including `evidence`, `meta`, and persisted reasoning `trace`. |
| **Web API & UI** | `web/` | FastAPI SSE backend + React 18 / TypeScript / Tailwind CSS / Zustand RTL workbench with inline verified citation cards, evidence drawer, translator switcher, and concordance lookup. |

---

## Measured Benchmarks (Core Retrieval & Judge Pipeline)

Measured on the 50-item Quran gold dataset (`eval/gold_quran.jsonl`, reports in `eval/report.json` and `eval/rerank_report_pool80.json`):

| Metric | Measured Value | Notes |
|--------|----------------|-------|
| **Scripture & Reference Hallucination** | **0%** (180/180 byte-exact checks) | Structural guarantee via DB hydration |
| **Retrieval `Recall@10` / `Recall@15`** | **0.62 / 0.73** | Up from 0.52 / 0.59 RRF baseline |
| **Retrieval `MRR`** | **0.55** | Up from 0.31 RRF baseline |
| **Retrieval `success@15`** | **0.82** | 6 misses recovered, 0 regressions |
| **Judge Label Accuracy** | **0.8974** (35/39) | Up from 0.85 baseline (`T=0`) |
| **Trap False Approvals** | **2** (`id36`, `id39`) | Remaining weakness: absent `sha_nuzul` data + payload sensitivity |
| **Judge Latency / Cost** | ~3.6 s / ~\$0.0006 per query | Full 39-call eval cost: \$0.0249 |
| **CPU Reranker Latency (`pool=80`)** | ~80 s/query (4-core CPU) | Intentional accuracy tradeoff in Deep mode only; Fast mode skips reranker |

> **Honesty note:** Multi-hop agent-vs-single-shot evaluation on the gold dataset has not yet been executed; all reported metrics above apply to the core retrieval/judge pipeline that the agent invokes as a tool.

---

## Quickstart

**Prerequisites:** Python 3.12, [`uv`](https://docs.astral.sh/uv/), and Node.js (for building the React frontend).

```bash
# 1. Install backend dependencies
uv sync --extra ml --extra web --extra dev

# 2. Build the Quran SQLite + FTS5 database and compute local BGE-M3 embeddings
uv run islamic-rag build
uv run islamic-rag embed

# 3. Build the React frontend
cd web/frontend && npm install && npm run build && cd ../..

# 4. Run the FastAPI server (configure BYOK API key in the UI settings)
uv run uvicorn web.app:app --host 127.0.0.1 --port 8000
```

### Verification

Current verified suite: **123 backend tests (`pytest`)** + **50 frontend tests (`vitest`)** + clean `ruff`.

```bash
uv run pytest -q
uv run ruff check src/ tests/ web/ eval/
cd web/frontend && npm test && npm run build
```

---

## Known Limitations & Roadmap

- **Upcoming corpus:** *Al-Kafi* hadith integration (with *isnad*/text separation) using the existing `SourceRegistry`.
- **Context data:** Ingest structured *sha'n al-nuzul* (occasions of revelation) to close the remaining trap-category gap.
- **Performance:** ONNX/INT8 quantization + length-sorted batching to cut CPU reranker latency.
- **Evaluation:** End-to-end benchmark of the 3-hop agent against single-shot retrieval/judging.
