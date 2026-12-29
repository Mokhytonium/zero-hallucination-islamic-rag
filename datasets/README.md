# Databases & Datasets Guide

This repository separates **tracked source exports** (`datasets/`) from **local runtime artifacts** (`data/`, git-ignored).

## Tracked Source Exports (`datasets/`)

| Path | Description |
|------|-------------|
| `datasets/nahjolbalagha/` | Nahj al-Balagha Excel exports (`nahj_content.xlsx`, `nahj_topic.xlsx`, `nahj_translator.xlsx`) used by `scripts/build_nahj_db.py`. |

## Local Runtime Databases (`data/` — git-ignored)

Because compiled SQLite databases and model weights are large, `data/` is git-ignored and generated locally on your machine:

| Path | Purpose | How to Generate |
|------|---------|-----------------|
| `data/quran.db` | **Primary unified database** containing **Quran (6,236 verses)** + **Nahj al-Balagha (2,410 segments)**, translations, `FTS5` indexes, dense vectors, cache, and API usage logs. | `uv run islamic-rag build` → `uv run islamic-rag embed` (and `scripts/merge_nahj_into_quran.py` for Nahj) |
| `data/nahj.db` | Intermediate standalone Nahj al-Balagha SQLite build before merging into `data/quran.db`. | `uv run --with openpyxl python scripts/build_nahj_db.py` |
| `data/sessions.db` | Multi-turn agent chat history, evidence payloads, metadata, and persisted reasoning `trace`. | Created automatically at web app runtime |
| `data/raw/quran/` | Raw Tanzil Quran SQL dump (`quran.sql`) and Persian translation dumps (`trns/*.sql`). | Placed locally before running `islamic-rag build` |
| `data/models/bge-m3/` | Local `BAAI/bge-m3` embedding model weights (offline dense retrieval). | Downloaded locally on first run or manually |
| `data/models/bge-reranker-v2-m3/` | Optional `BAAI/bge-reranker-v2-m3` cross-encoder weights (Deep mode only). | `bash data/models/dl_reranker.sh` |

> **Tip:** Looking for the Quran database? It is always located at **`data/quran.db`** (never committed to Git). Run `uv run islamic-rag build` to generate it from `data/raw/quran/`.
