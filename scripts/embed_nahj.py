"""Embed data/nahj.db with local BGE-M3 (ar + fa vectors), standalone phase.

Usage: uv run python scripts/embed_nahj.py
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import nahj_common as nc

from islamic_rag import store
from islamic_rag.embeddings import _encode_bulk, get_model
from islamic_rag.settings import settings


def main() -> int:
    con = store.connect(nc.DB_PATH)
    recs = con.execute(
        "SELECT id, text_index FROM records WHERE source='nahj' AND text_index<>'' ORDER BY id"
    ).fetchall()
    trs = con.execute(
        "SELECT record_id, text_index FROM translations "
        "WHERE translator_id=? AND text_index<>'' ORDER BY record_id",
        (nc.BASE_TRANSLATOR_ID,),
    ).fetchall()
    assert len(recs) == 2410, f"expected 2410 records, got {len(recs)}"
    assert len(trs) == 2410, f"expected 2410 translations, got {len(trs)}"

    model = get_model(settings.embed_model, settings)
    batch = max(settings.embed_batch_size, 64)
    t0 = time.perf_counter()
    ar_vecs = _encode_bulk(model, [r["text_index"] for r in recs], batch, progress=True)
    fa_vecs = _encode_bulk(model, [r["text_index"] for r in trs], batch, progress=True)
    elapsed = round(time.perf_counter() - t0, 1)

    dim = ar_vecs.shape[1]
    rows = [
        (r["id"], "ar", settings.embed_model, dim, v.tobytes())
        for r, v in zip(recs, ar_vecs, strict=True)
    ]
    rows += [
        (r["record_id"], "fa", settings.embed_model, dim, v.tobytes())
        for r, v in zip(trs, fa_vecs, strict=True)
    ]
    con.execute("DELETE FROM vectors")
    store.insert_vectors(con, rows)
    n = con.execute("SELECT COUNT(*) c FROM vectors").fetchone()["c"]
    con.close()

    report = {
        "model": settings.embed_model,
        "dim": dim,
        "vectors": n,
        "expected": 2 * len(recs),
        "encode_seconds": elapsed,
    }
    assert n == report["expected"], report
    (nc.ROOT / "data" / "nahj_embed_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
