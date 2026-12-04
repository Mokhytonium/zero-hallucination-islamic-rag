import json

from islamic_rag import judge, store
from islamic_rag.retrieve import (
    Candidate,
    format_address,
    format_doc_title,
    hybrid_candidates,
    translator_for,
)
from islamic_rag.settings import Settings
from islamic_rag.sources import NahjSource, SourceRegistry
from islamic_rag.sources import nahj as nahj_mod

_NAHJ_META1 = json.dumps(
    {"kind": "kh", "kind_fa": "خطبه", "number": 1, "para_idx": 1, "title_fa": "عنوان"}
)
_NAHJ_META2 = json.dumps(
    {"kind": "kh", "kind_fa": "خطبه", "number": 1, "para_idx": 2, "title_fa": "عنوان"}
)


def _setup(tmp_path, monkeypatch):
    s = Settings()
    monkeypatch.setattr(s, "data_dir", tmp_path)
    con = store.connect(s.db_path)
    store.init_schema(con)
    rows = [
        (
            "nahj:kh:1:1", "nahj", 1001, 1, "صبر نص", "صبر نص",
            "nahj:kh:1:2", None, _NAHJ_META1,
        ),
        (
            "nahj:kh:1:2", "nahj", 1001, 2, "صبر نص ۲", "صبر نص 2",
            None, "nahj:kh:1:1", _NAHJ_META2,
        ),
        (
            "quran:2:1", "quran", 2, 1, "صبر قرآني", "صبر قرآني",
            None, None, '{"surah_name":"البقرة"}',
        ),
    ]
    con.executemany(
        "INSERT INTO records(id, source, sura, aya, text_display, text_index, prev_id, next_id,"
        " metadata) VALUES (?,?,?,?,?,?,?,?,?)",
        rows,
    )
    con.executemany(
        "INSERT INTO translations(record_id, translator_id, language, text_display, text_index)"
        " VALUES (?,?,?,?,?)",
        [
            ("nahj:kh:1:1", "fa.jaafari", "fa", "متن صبر جعفری", "متن صبر"),
            ("nahj:kh:1:2", "fa.jaafari", "fa", "متن دوم", "متن دوم"),
            ("quran:2:1", "fa.makarem", "fa", "ترجمه مکارم", "ترجمه مکارم"),
        ],
    )
    store.rebuild_fts(con)
    con.commit()
    return s, con


def test_translator_and_address_are_source_aware():
    s = Settings()
    assert translator_for("nahj", s) == s.nahj_translation
    assert translator_for("quran", s) == s.primary_translation
    assert (
        format_address("nahj", {"kind_fa": "خطبه", "number": 18}, 1018, 3, 3)
        == "نهج‌البلاغه، خطبه 18، قطعه‌ی 3"
    )
    assert format_address("quran", {"surah_name": "البقرة"}, 2, 255, 256) == "البقرة (2:255-256)"


def test_nahj_document_title_carries_addressee():
    meta = {"kind_fa": "نامه", "number": 53, "title_fa": "به مالک اشتر نخعی(عهد نامه)"}
    assert format_doc_title("nahj", meta) == "نامه 53: به مالک اشتر نخعی(عهد نامه)"
    assert format_doc_title("nahj", {"kind_fa": "خطبه", "number": "18"}) == "خطبه 18"
    assert format_doc_title("quran", {"surah_name": "البقرة"}) == ""


def test_nahj_source_scoped_search(tmp_path, monkeypatch):
    s, _con = _setup(tmp_path, monkeypatch)
    cands = hybrid_candidates(s, "صبر", k=5, lexical_only=True, sources=["nahj"])
    assert cands and all(c.source == "nahj" for c in cands)
    assert all(c.translation_fa for c in cands)  # jaafari translation resolves
    assert all(c.address.startswith("نهج‌البلاغه") for c in cands)
    assert all(c.doc_title == "خطبه 1: عنوان" for c in cands)


def test_global_search_mixes_sources(tmp_path, monkeypatch):
    s, _con = _setup(tmp_path, monkeypatch)
    cands = hybrid_candidates(s, "صبر", k=10, lexical_only=True)
    assert {c.source for c in cands} == {"nahj", "quran"}


def test_external_url_uses_id_table_with_fallback(monkeypatch):
    monkeypatch.setattr(nahj_mod, "_ID_TABLE", {"kh": {"1": 16}, "hk": {}})
    src = NahjSource()
    assert src.external_url("nahj:kh:1:1") == "https://nahj.makarem.ir/speech/16"
    assert src.external_url("nahj:hk:112:1") == "https://nahj.makarem.ir/wisdom"
    assert src.external_url("garbage") == "https://nahj.makarem.ir"


def test_judge_context_view_is_source_aware(tmp_path, monkeypatch):
    from islamic_rag import judge

    s, con = _setup(tmp_path, monkeypatch)
    nahj_view = judge._context_view(con, "nahj:kh:1:2", s)
    assert nahj_view["address"] == "نهج‌البلاغه، خطبه 1، قطعه‌ی 2"
    assert nahj_view["translation_fa"] == "متن دوم"
    quran_view = judge._context_view(con, "quran:2:1", s)
    assert quran_view["address"] == "2:1"  # legacy short form keeps judge prompt stable
    con.close()


def test_registry_hydrate_nahj_payload(tmp_path, monkeypatch):
    s, con = _setup(tmp_path, monkeypatch)
    reg = SourceRegistry()
    reg.register(NahjSource())
    cand = Candidate(
        id="nahj:kh:1:1",
        ids=["nahj:kh:1:1", "nahj:kh:1:2"],
        sura=1001,
        aya_start=1,
        aya_end=2,
        score=0.5,
        text_display="صبر نص صبر نص ۲",
        text_index="صبر نص صبر نص 2",
        translation_fa="متن صبر جعفری متن دوم",
        address="نهج‌البلاغه، خطبه 1، قطعه‌ی 1-2",
        metadata=json.loads(_NAHJ_META1),
        source="nahj",
        doc_title="خطبه 1: عنوان",
    )
    payload = reg.hydrate(con, cand, "Direct_Match", s, "دلیل")
    user = judge._build_user(con, "صبر", [cand], s, False)
    con.close()
    assert payload["doc_title"] == "خطبه 1: عنوان"
    assert '"document_title": "خطبه 1: عنوان"' in user
    assert payload["source"] == "nahj"
    assert payload["tier"] == 1
    assert payload["revelation_place"] is None
    assert payload["context"]["after"]["id"] == "nahj:kh:1:1"  # prev/next chain resolves
    assert payload["context"]["after"]["translation_fa"] == "متن صبر جعفری"
    assert "nahj.makarem.ir" in payload["external_url"]
