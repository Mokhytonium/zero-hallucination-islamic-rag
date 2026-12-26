import json

from islamic_rag import store
from islamic_rag.agent.tools import concordance
from islamic_rag.retrieve import _merge_and_build
from islamic_rag.settings import Settings


def _setup_db(tmp_path):
    settings = Settings(data_dir=tmp_path)
    con = store.connect(settings.db_path)
    store.init_schema(con)
    con.executemany(
        "INSERT INTO records(id, source, sura, aya, text_display, text_index, metadata) "
        "VALUES (?,?,?,?,?,?,?)",
        [
            (
                "quran:1:1",
                "quran",
                1,
                1,
                "بِسْمِ اللَّهِ",
                "بسم الله",
                json.dumps({"surah_name": "الفاتحة"}, ensure_ascii=False),
            ),
            (
                "nahj:kh:1:2",
                "nahj",
                1,
                2,
                "الْحَمْدُ لِلَّهِ",
                "الحمد الله",
                json.dumps({"kind_fa": "خطبه", "number": 1}, ensure_ascii=False),
            ),
        ],
    )
    con.executemany(
        "INSERT INTO translations(record_id, translator_id, language, text_display, text_index) "
        "VALUES (?,?,?,?,?)",
        [
            ("quran:1:1", settings.primary_translation, "fa", "به نام خدا", "به نام خدا"),
            ("nahj:kh:1:2", settings.nahj_translation, "fa", "ستایش خدا را", "ستایش خدا را"),
        ],
    )
    store.rebuild_fts(con)
    return settings, con


def test_concordance_selects_source(tmp_path):
    settings, con = _setup_db(tmp_path)
    con.close()
    res = concordance(settings, "الله")
    assert res["count"] == 2
    ids = {s["id"] for s in res["samples"]}
    assert ids == {"quran:1:1", "nahj:kh:1:2"}


def test_merge_and_build_does_not_merge_across_sources(tmp_path):
    settings, con = _setup_db(tmp_path)
    try:
        cands = _merge_and_build(
            con,
            ["quran:1:1", "nahj:kh:1:2"],
            {"quran:1:1": 1.0, "nahj:kh:1:2": 0.9},
            settings,
        )
    finally:
        con.close()
    assert len(cands) == 2
    assert {c.id for c in cands} == {"quran:1:1", "nahj:kh:1:2"}
    assert {c.source for c in cands} == {"quran", "nahj"}
