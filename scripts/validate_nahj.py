"""Validate data/nahj.db against the (cleaned) source xlsx: byte-exact hydration,
chain integrity, schema invariants, FTS sanity, vector coverage.

Usage: uv run --with openpyxl python scripts/validate_nahj.py
Add --merged to run the same checks against the nahj slice of data/quran.db.
Exits non-zero on any failure; writes data/nahj_validation.json.
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import nahj_common as nc
import numpy as np

from islamic_rag import store
from islamic_rag.normalize import normalize

ID_RE = re.compile(r"^nahj:(kh|lt|hk|mq|eq):\d+:\d+$")
MERGED = "--merged" in sys.argv


def main() -> int:
    translators, topics, contents, stats = nc.load_tables()
    records, translations, report = nc.build_plan(translators, topics, contents)
    by_id = {r["id"]: r for r in records}
    tr_by_rid = {t["record_id"]: t for t in translations}
    content_by_id = {c["content_id"]: c for c in contents}

    con = store.connect(nc.DB_PATH.parent / "quran.db" if MERGED else nc.DB_PATH)
    failures = []

    def check(name, ok, detail=""):
        if not ok:
            failures.append({"check": name, "detail": detail})

    db_records = con.execute("SELECT * FROM records WHERE source='nahj' ORDER BY id").fetchall()
    check("count_records", len(db_records) == len(records), f"{len(db_records)} != {len(records)}")

    n_meta = 0
    for r in db_records:
        meta = json.loads(r["metadata"])
        n_meta += 1
        src = by_id.get(r["id"])
        if src is None:
            failures.append({"check": "unknown_id", "detail": r["id"]})
            continue
        check("id_format", bool(ID_RE.match(r["id"])), r["id"])
        check("display_byte_exact", r["text_display"] == src["text_display"], r["id"])
        check("index_byte_exact", r["text_index"] == src["text_index"], r["id"])
        check(
            "prev_next_exact",
            (r["prev_id"], r["next_id"]) == (src["prev_id"], src["next_id"]),
            r["id"],
        )
        check("sura_aya", (r["sura"], r["aya"]) == (src["sura"], src["aya"]), r["id"])
        # recompute text_index from the raw source cell, independent of build_plan
        cell = content_by_id.get(meta["content_id"])
        if cell is None:
            failures.append({"check": "missing_content_id", "detail": r["id"]})
            continue
        check("rederive_ar", r["text_display"] == cell["content_ar"], r["id"])
        check("rederive_index", r["text_index"] == normalize(cell["content_ar"]), r["id"])

        # prev/next chain resolves within same document
        for nb in (r["prev_id"], r["next_id"]):
            if nb:
                ok = con.execute("SELECT 1 FROM records WHERE id=?", (nb,)).fetchone() is not None
                check("neighbor_exists", ok, f"{r['id']}->{nb}")

    db_trs = con.execute(
        "SELECT t.* FROM translations t"
        + (" JOIN records r ON r.id=t.record_id WHERE r.source='nahj' AND" if MERGED else " WHERE")
        + " t.translator_id=?",
        (nc.BASE_TRANSLATOR_ID,),
    ).fetchall()
    check(
        "count_translations",
        len(db_trs) == len(translations),
        f"{len(db_trs)} != {len(translations)}",
    )
    for t in db_trs:
        src = tr_by_rid.get(t["record_id"])
        if src is None:
            failures.append({"check": "unknown_tr", "detail": t["record_id"]})
            continue
        check("tr_display_exact", t["text_display"] == src["text_display"], t["record_id"])
        check("tr_index_exact", t["text_index"] == src["text_index"], t["record_id"])
        rid = t["record_id"]
        cid = json.loads(by_id[rid]["metadata"])["content_id"]
        check("tr_rederive_fa", t["text_display"] == content_by_id[cid]["content_fa"], rid)

    fts_r = con.execute(
        "SELECT COUNT(*) c FROM records_fts f JOIN records r ON r.rowid=f.rowid"
        + (" WHERE r.source='nahj'" if MERGED else "")
    ).fetchone()["c"]
    fts_t = con.execute(
        "SELECT COUNT(*) c FROM translations_fts f JOIN translations t ON t.rowid=f.rowid"
        + (" JOIN records r ON r.id=t.record_id WHERE r.source='nahj'" if MERGED else "")
    ).fetchone()["c"]
    check("fts_record_count", fts_r == len(db_records), f"{fts_r} vs {len(db_records)}")
    check("fts_translation_count", fts_t == len(db_trs), f"{fts_t} vs {len(db_trs)}")

    def fts_hits(q, table="records_fts"):
        return con.execute(
            f"SELECT COUNT(*) c FROM {table} WHERE {table} MATCH ?", ('"' + q + '"',)
        ).fetchone()["c"]

    check("fts_ar_adl", fts_hits(normalize("عدل")) > 0, "FTS عربی «عدل» بدون نتیجه")
    check("fts_ar_sabr", fts_hits(normalize("صبر")) > 0, "FTS عربی «صبر» بدون نتیجه")
    check("fts_fa_donya", fts_hits(normalize("دنیا"), "translations_fts") > 0, "FTS فارسی «دنیا» بدون نتیجه")
    check("fts_fa_taqwa", fts_hits(normalize("تقوا"), "translations_fts") > 0, "FTS فارسی «تقوا» بدون نتیجه")

    lat = con.execute(
        "SELECT COUNT(*) c FROM records WHERE text_index GLOB '*[A-Za-z]*'"
        + (" AND source='nahj'" if MERGED else "")
    ).fetchone()["c"]
    check("no_latin_in_ar_index", lat == 0, f"{lat} records with Latin in index")

    raw_n = con.execute("SELECT COUNT(*) c FROM nahj_raw").fetchone()["c"]
    check("raw_preserved", raw_n == len(contents), f"{raw_n} vs {len(contents)}")

    # vectors (phase 3) — report presence; hard-check only if built
    vec = con.execute(
        "SELECT COUNT(*) c FROM vectors v"
        + (" JOIN records r ON r.id=v.record_id WHERE r.source='nahj'" if MERGED else "")
    ).fetchone()["c"]
    vectors_status = "absent"
    if vec:
        vectors_status = "present"
        check("vectors_both_kinds", vec == 2 * len(db_records), f"{vec} vs {2 * len(db_records)}")
        sample = con.execute("SELECT vec, dim FROM vectors WHERE kind='ar' LIMIT 5").fetchall()
        for s in sample:
            arr = np.frombuffer(s["vec"], dtype=np.float32)
            check("vec_len", arr.shape[0] == s["dim"], "dim mismatch")
            check("vec_norm", abs(float(np.linalg.norm(arr)) - 1.0) < 1e-3, "not unit-norm")

    con.close()

    out = {
        "ok": not failures,
        "records_checked": len(db_records),
        "translations_checked": len(db_trs),
        "meta_rows": n_meta,
        "fts_records": fts_r,
        "fts_translations": fts_t,
        "vectors": vec,
        "vectors_status": vectors_status,
        "failures": failures[:50],
        "failure_count": len(failures),
        "build_report": {
            **{k: report[k] for k in ("docs_base", "records", "translations")},
            "cleaning": stats,
        },
    }
    (nc.ROOT / "data" / "nahj_validation.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(out, ensure_ascii=False, indent=2)[:3000])
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
