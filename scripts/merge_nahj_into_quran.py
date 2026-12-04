"""Merge data/nahj.db into the single source-of-record data/quran.db.

Idempotent: nahj rows are removed from the target first, then re-copied.
Usage: uv run python scripts/merge_nahj_into_quran.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from islamic_rag import store
from islamic_rag.settings import settings

NAHJ_DB = ROOT / "data" / "nahj.db"
NAHJ_TR = "fa.jaafari"
NAHJ_SOURCE_ROWS = ("nahj.db275.jaafari", NAHJ_TR)
EXTRA_TABLES = ("nahj_translators", "nahj_docs", "nahj_raw")


def main() -> int:
    if not NAHJ_DB.exists():
        raise SystemExit(f"missing {NAHJ_DB} — run scripts/build_nahj_db.py first")
    con = store.connect(settings.db_path)
    store.init_schema(con)
    con.execute("ATTACH DATABASE ? AS n", (str(NAHJ_DB),))
    for t in EXTRA_TABLES:
        con.execute(f"CREATE TABLE IF NOT EXISTS {t} AS SELECT * FROM n.{t} WHERE 0")
    con.commit()

    # Wipe previous nahj copy (idempotent re-run).
    con.execute("DELETE FROM records WHERE source='nahj'")
    con.execute("DELETE FROM translations WHERE translator_id=?", (NAHJ_TR,))
    con.execute("DELETE FROM vectors WHERE record_id LIKE 'nahj:%'")
    con.execute(
        "DELETE FROM sources WHERE id IN ({})".format(",".join("?" * len(NAHJ_SOURCE_ROWS))),
        NAHJ_SOURCE_ROWS,
    )
    for t in EXTRA_TABLES:
        con.execute(f"DELETE FROM {t}")
    # Corpus content changed: verdicts cached under the old corpus must go (decision 40).
    con.execute("DELETE FROM cache")

    con.execute("INSERT INTO records SELECT * FROM n.records WHERE source='nahj'")
    con.execute(
        "INSERT INTO translations SELECT * FROM n.translations WHERE translator_id=?", (NAHJ_TR,)
    )
    con.execute("INSERT INTO vectors SELECT * FROM n.vectors")
    marks = ",".join("?" * len(NAHJ_SOURCE_ROWS))
    con.execute(
        f"INSERT OR REPLACE INTO sources SELECT * FROM n.sources WHERE id IN ({marks})",
        NAHJ_SOURCE_ROWS,
    )
    for t in EXTRA_TABLES:
        con.execute(f"INSERT OR REPLACE INTO main.{t} SELECT * FROM n.{t}")

    n_rec = con.execute("SELECT COUNT(*) c FROM records WHERE source='nahj'").fetchone()["c"]
    n_tr = con.execute(
        "SELECT COUNT(*) c FROM translations WHERE translator_id=?", (NAHJ_TR,)
    ).fetchone()["c"]
    n_vec = con.execute("SELECT COUNT(*) c FROM vectors WHERE record_id LIKE 'nahj:%'").fetchone()[
        "c"
    ]
    total = con.execute("SELECT COUNT(*) c FROM records").fetchone()["c"]
    by_src = {
        r["source"]: r["c"]
        for r in con.execute("SELECT source, COUNT(*) c FROM records GROUP BY source")
    }
    if n_rec != 2410 or n_tr != 2410 or n_vec != 4820:
        con.close()
        raise SystemExit(f"unexpected merge counts: records={n_rec} tr={n_tr} vec={n_vec}")

    store.rebuild_fts(con)
    con.commit()
    con.close()
    print(f"merged into {settings.db_path}: total={total} by_source={by_src} nahj_vectors={n_vec}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
