"""Build data/nahj.db from the db275 Nahj al-Balagha xlsx exports.

Standalone prep phase: does NOT touch quran.db, the registry, or the web app.
Usage: uv run --with openpyxl python scripts/build_nahj_db.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import nahj_common as nc

from islamic_rag import store

LATIN = __import__("re").compile(r"[A-Za-z]")


def main() -> int:
    translators, topics, contents, clean_stats = nc.load_tables()
    records, translations, report = nc.build_plan(translators, topics, contents)
    report["cleaning"] = clean_stats

    # sanity: unique ids, no watermark-style Latin contamination in index text
    ids = [r["id"] for r in records]
    assert len(ids) == len(set(ids)), "duplicate record ids"
    latin_hits = [r["id"] for r in records if LATIN.search(r["text_index"])]
    report["latin_in_ar_index"] = latin_hits[:20]
    report["latin_count"] = len(latin_hits)

    con = store.connect(nc.DB_PATH)
    store.init_schema(con)
    con.executescript(nc.EXTRA_SCHEMA)
    for t in (
        "records",
        "translations",
        "vectors",
        "cache",
        "sources",
        "nahj_translators",
        "nahj_docs",
        "nahj_raw",
    ):
        con.execute(f"DELETE FROM {t}")

    con.execute(
        "INSERT INTO sources(id, kind, name, url, notes) VALUES (?,?,?,?,?)",
        (
            "nahj.db275.jaafari",
            "scripture",
            "Nahj al-Balagha (Arabic) — db275 export, Jaafari edition paragraphs",
            "",
            (
                "canonical base edition translator_id=4 (محمدتقی جعفری); "
                "headings (is_subject=2) stored as para context, not records"
            ),
        ),
    )
    con.execute(
        "INSERT INTO sources(id, kind, name, translator, language, url) VALUES (?,?,?,?,?,?)",
        (
            nc.BASE_TRANSLATOR_ID,
            "translation",
            "ترجمه فارسی محمدتقی جعفری",
            "محمدتقی جعفری",
            "fa",
            "",
        ),
    )

    con.executemany(
        "INSERT INTO records(id, source, sura, aya, text_display, text_index, "
        "prev_id, next_id, metadata) VALUES (?,?,?,?,?,?,?,?,?)",
        [
            (
                r["id"],
                r["source"],
                r["sura"],
                r["aya"],
                r["text_display"],
                r["text_index"],
                r["prev_id"],
                r["next_id"],
                r["metadata"],
            )
            for r in records
        ],
    )
    con.executemany(
        "INSERT INTO translations(record_id, translator_id, language, text_display, text_index) "
        "VALUES (?,?,?,?,?)",
        [
            (t["record_id"], t["translator_id"], t["language"], t["text_display"], t["text_index"])
            for t in translations
        ],
    )
    con.executemany(
        "INSERT OR REPLACE INTO nahj_translators(id, name_ar, name_fa, valid) VALUES (?,?,?,?)",
        [(int(t["id"]), t["name_ar"], t["name_fa"], int(t["valid"])) for t in translators],
    )
    con.executemany(
        "INSERT OR REPLACE INTO nahj_docs(topic_id, translator_id, category_id, row_in_category, "
        "title_ar, title_fa, desc_ar, desc_fa, razi_ar, razi_fa) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            (
                t["topic_id"],
                t["translator_id"],
                t["category_id"],
                t["row_in_category"],
                t["title_ar"],
                t["title_fa"],
                t["desc_ar"],
                t["desc_fa"],
                t["razi_ar"],
                t["razi_fa"],
            )
            for t in topics.values()
        ],
    )
    tr_by_topic = {tid: t["translator_id"] for tid, t in topics.items()}
    con.executemany(
        "INSERT OR REPLACE INTO nahj_raw(content_id, topic_id, translator_id, sort, is_subject, "
        "content_ar, content_fa) VALUES (?,?,?,?,?,?,?)",
        [
            (
                c["content_id"],
                c["topic_id"],
                tr_by_topic.get(c["topic_id"], 0),
                c["sort"],
                c["is_subject"],
                c["content_ar"],
                c["content_fa"],
            )
            for c in contents
        ],
    )

    store.rebuild_fts(con)
    report["fts_records"] = con.execute("SELECT COUNT(*) c FROM records_fts").fetchone()["c"]
    report["fts_translations"] = con.execute("SELECT COUNT(*) c FROM translations_fts").fetchone()[
        "c"
    ]
    report["raw_rows"] = con.execute("SELECT COUNT(*) c FROM nahj_raw").fetchone()["c"]
    report["docs_all"] = con.execute("SELECT COUNT(*) c FROM nahj_docs").fetchone()["c"]
    by_cat = dict(
        con.execute(
            "SELECT json_extract(metadata,'$.kind') k, COUNT(*) c FROM records GROUP BY k"
        ).fetchall()
    )
    report["records_by_kind"] = by_cat
    con.commit()
    con.close()

    out = nc.ROOT / "data" / "nahj_build_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {k: v for k, v in report.items() if k != "skipped"}, ensure_ascii=False, indent=2
        )
    )
    print("skipped counts:", {k: len(v) for k, v in report["skipped"].items()})
    print("DB written:", out.parent / "nahj.db")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
