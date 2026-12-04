"""Shared loading/cleaning logic for the Nahj al-Balagha prep pipeline.

Standalone from src/islamic_rag runtime (registry/app are intentionally not
touched in this phase); only normalize/store utilities are reused.
"""

import html
import json
import re
from pathlib import Path

from islamic_rag.normalize import normalize

_XESC = re.compile(r"_x(0009|000A|000D|200C|200D|FEFF)_", re.IGNORECASE)
_XESC_ANY = re.compile(r"_x[0-9A-Fa-f]{4}_")
_X_MAP = {"0009": "\t", "000A": "\n", "000D": "", "200C": "‌", "200D": "", "feff": ""}
_MULTI_NL = re.compile(r"\n{2,}")
_MULTI_SP = re.compile(r"[ \t]{2,}")
_TRAIL_SP = re.compile(r"[ \t]+\n")


def clean_text(s: str) -> str:
    """Repair export corruption (documented in build report):
    literal backslash-escape sequences -> real chars, Excel `_xXXXX_` escapes,
    HTML entities. No editorial changes to the underlying text."""
    if not s:
        return s
    s = html.unescape(s)
    s = _XESC.sub(lambda m: _X_MAP.get(m.group(1).lower(), ""), s)
    s = _XESC_ANY.sub("", s)
    s = s.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", " ")
    s = _MULTI_NL.sub("\n", s)
    s = _MULTI_SP.sub(" ", s)
    s = _TRAIL_SP.sub("\n", s)
    return s.strip()


ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "db275-nahjolbalaghe database"
DB_PATH = ROOT / "data" / "nahj.db"

KIND = {
    1: ("kh", "خطبه"),
    2: ("lt", "نامه"),
    3: ("hk", "حکمت"),
    4: ("mq", "مقدمه"),
    5: ("eq", "اقتباس"),
}
BASE_TR = 4  # محمدتقی جعفری — canonical edition (coverage, granularity, headings)
BASE_TRANSLATOR_ID = "fa.jaafari"

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS nahj_translators (
    id INTEGER PRIMARY KEY,
    name_ar TEXT,
    name_fa TEXT,
    valid INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS nahj_docs (
    topic_id INTEGER PRIMARY KEY,
    translator_id INTEGER NOT NULL,
    category_id INTEGER NOT NULL,
    row_in_category INTEGER NOT NULL,
    title_ar TEXT,
    title_fa TEXT,
    desc_ar TEXT,
    desc_fa TEXT,
    razi_ar TEXT,
    razi_fa TEXT
);
CREATE TABLE IF NOT EXISTS nahj_raw (
    content_id INTEGER PRIMARY KEY,
    topic_id INTEGER NOT NULL,
    translator_id INTEGER NOT NULL,
    sort INTEGER,
    is_subject INTEGER,
    content_ar TEXT,
    content_fa TEXT
);
"""


def _rows(path, sheet_skip_header=True):
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True)
    ws = wb.active
    it = ws.iter_rows(values_only=True)
    header = next(it)
    cols = [str(h) for h in header]
    for r in it:
        if r[1] is None:
            continue
        yield dict(zip(cols, r))
    wb.close()


def load_tables():
    clean_stats = {"cells_repaired": 0, "cells_checked": 0}

    def _clean(s):
        s = s or ""
        clean_stats["cells_checked"] += 1
        out = clean_text(s.strip()) if s.strip() else s
        if out != s.strip():
            clean_stats["cells_repaired"] += 1
        return out

    translators = list(_rows(RAW_DIR / "nahj_translator.xlsx"))
    topics = {}
    for t in _rows(RAW_DIR / "nahj_topic.xlsx"):
        topics[int(t["id"])] = {
            "topic_id": int(t["id"]),
            "translator_id": int(t["translator_id"]),
            "category_id": int(t["category_id"]),
            "row_in_category": int(t["row_in_category"]),
            "title_ar": _clean(t["title_ar"]),
            "title_fa": _clean(t["title_fa"]),
            "desc_ar": _clean(t["desc_ar"]),
            "desc_fa": _clean(t["desc_fa"]),
            "razi_ar": _clean(t["razi_ar"]),
            "razi_fa": _clean(t["razi_fa"]),
        }
    contents = []
    for c in _rows(RAW_DIR / "nahj_content.xlsx"):
        cid = int(c["id"])
        tid_raw = c["topic_id"]
        contents.append(
            {
                "content_id": cid,
                "topic_id": int(tid_raw) if tid_raw is not None else 0,
                "sort": int(c["sort"]) if c["sort"] is not None else None,
                "is_subject": int(c["is_subject"]) if c["is_subject"] is not None else None,
                "content_ar": _clean(c["content_ar"]),
                "content_fa": _clean(c["content_fa"]),
            }
        )
    return translators, topics, contents, clean_stats


def attribution_for(category_id: int) -> str:
    if category_id == 4:
        return "سید رضی (نویسنده گردآوری)"
    if category_id == 5:
        return "امام علی(ع) — اقتباس از سایر منابع"
    return "امام علی(ع)"


def build_plan(translators, topics, contents):
    """Apply the cleaning policy and return (records, translations, report).

    records: list of dicts ready for the `records` table.
    translations: list of dicts ready for the `translations` table.
    """
    base_topics = {tid: t for tid, t in topics.items() if t["translator_id"] == BASE_TR}
    paras_by_topic = {}
    for c in contents:
        if c["topic_id"] in base_topics:
            paras_by_topic.setdefault(c["topic_id"], []).append(c)

    # Source contains exact duplicate documents (same (cat,row), same body text);
    # keep the lowest topic_id, drop byte-identical twins, error on divergent twins.
    seen_key = {}
    dropped_dups = []
    for tid in sorted(base_topics):
        t = base_topics[tid]
        key = (t["category_id"], t["row_in_category"])
        body = normalize(
            " ".join(
                c["content_ar"] + "\x1f" + c["content_fa"]
                for c in sorted(paras_by_topic.get(tid, []), key=lambda x: x["content_id"])
            )
        )
        if key in seen_key:
            if seen_key[key][1] == body:
                del base_topics[tid]
                dropped_dups.append(
                    {"kept_topic": seen_key[key][0], "dropped_topic": tid, "key": key}
                )
            else:
                raise ValueError(f"تکرار ناهمسان برای {key} (topic {tid}) — نیاز به تصمیم دستی")
        else:
            seen_key[key] = (tid, body)

    records, translations = [], []
    skipped = {"both_empty": [], "no_ar_base": [], "no_fa_base": []}
    report_docs = 0

    for tid in sorted(base_topics):
        t = base_topics[tid]
        kind_slug, kind_fa = KIND[t["category_id"]]
        rows = sorted(paras_by_topic.get(tid, []), key=lambda c: c["content_id"])
        heading_ar = heading_fa = ""
        kept = []
        for c in rows:
            if c["is_subject"] == 2:
                heading_ar, heading_fa = c["content_ar"], c["content_fa"]
                continue
            ar, fa = c["content_ar"], c["content_fa"]
            if not ar and not fa:
                skipped["both_empty"].append(c["content_id"])
                continue
            if not ar:
                skipped["no_ar_base"].append(c["content_id"])
            if not fa:
                skipped["no_fa_base"].append(c["content_id"])
            kept.append((c, ar, fa, heading_ar, heading_fa))
        doc_records = []
        for idx, (c, ar, fa, h_ar, h_fa) in enumerate(kept, start=1):
            rid = f"nahj:{kind_slug}:{t['row_in_category']}:{idx}"
            metadata = {
                "kind": kind_slug,
                "kind_fa": kind_fa,
                "number": t["row_in_category"],
                "title_fa": t["title_fa"],
                "title_ar": t["title_ar"],
                "para_idx": idx,
                "para_count": len(kept),
                "heading_ar": h_ar,
                "heading_fa": h_fa,
                "translator": BASE_TRANSLATOR_ID,
                "attribution": attribution_for(t["category_id"]),
                "topic_id": tid,
                "content_id": c["content_id"],
                "sha_nuzul": None,
                "sha_nuzul_source": None,
            }
            doc_records.append(
                {
                    "id": rid,
                    "source": "nahj",
                    "sura": t["category_id"] * 1000 + t["row_in_category"],
                    "aya": idx,
                    "text_display": ar,
                    "text_index": normalize(ar) if ar else "",
                    "prev_id": None,
                    "next_id": None,
                    "metadata": json.dumps(metadata, ensure_ascii=False),
                }
            )
            if fa:
                translations.append(
                    {
                        "record_id": rid,
                        "translator_id": BASE_TRANSLATOR_ID,
                        "language": "fa",
                        "text_display": fa,
                        "text_index": normalize(fa),
                    }
                )
        for i, r in enumerate(doc_records):
            if i > 0:
                r["prev_id"] = doc_records[i - 1]["id"]
            if i < len(doc_records) - 1:
                r["next_id"] = doc_records[i + 1]["id"]
        records.extend(doc_records)
        if doc_records:
            report_docs += 1

    valid_ids = {t["id"] for t in translators if t["valid"]}
    orphan_rows = [c["content_id"] for c in contents if c["topic_id"] not in topics]
    non_base_docs = sorted(
        {
            (t["category_id"], t["row_in_category"], t["translator_id"])
            for t in topics.values()
            if t["translator_id"] != BASE_TR
            and t["translator_id"] in valid_ids
            and (t["category_id"], t["row_in_category"])
            not in {(x["category_id"], x["row_in_category"]) for x in base_topics.values()}
        }
    )
    report = {
        "base_translator": BASE_TRANSLATOR_ID,
        "docs_base": len(base_topics),
        "dropped_duplicate_topics": dropped_dups,
        "docs_with_records": report_docs,
        "records": len(records),
        "translations": len(translations),
        "skipped": {k: sorted(v) for k, v in skipped.items()},
        "orphan_content_rows": sorted(orphan_rows),
        "docs_only_in_other_translators": [list(x) for x in non_base_docs],
    }
    return records, translations, report
