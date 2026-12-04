import json

from pydantic import SecretStr

from islamic_rag import store
from islamic_rag.agent import orchestrator as orch
from islamic_rag.agent.trace import TraceCollector
from islamic_rag.llm.client import CompletionResult
from islamic_rag.retrieve import Candidate
from islamic_rag.settings import Settings
from islamic_rag.sources import default_registry

RID = "quran:2:255"


def _setup(tmp_path, monkeypatch):
    s = Settings()
    monkeypatch.setattr(s, "data_dir", tmp_path)
    con = store.connect(s.db_path)
    store.init_schema(con)
    con.execute(
        "INSERT INTO records(id, source, sura, aya, text_display, text_index, page, juz, prev_id, next_id, metadata) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (RID, "quran", 2, 255, "اللَّهُ لَا إِلَٰهَ إِلَّا هُوَ", "allah la ilaha illa hu",
         42, 3, None, None, json.dumps({"surah_name": "البقرة"})),
    )
    con.execute(
        "INSERT INTO translations(record_id, translator_id, language, text_display, text_index) "
        "VALUES (?,?,?,?,?)",
        (RID, "fa.makarem", "fa", "ترجمه", "tr"),
    )
    con.commit()
    con.close()
    return s


def _cand():
    return Candidate(
        id=RID, ids=[RID], sura=2, aya_start=255, aya_end=255, score=0.5,
        text_display="", text_index="", translation_fa="ترجمه", address="البقرة (2:255)",
        metadata={"surah_name": "البقرة"}, source="quran",
    )


def _mk(cid, source, score):
    return Candidate(
        id=cid, ids=[cid], sura=1, aya_start=1, aya_end=1, score=score,
        text_display="", text_index="", translation_fa="", address=cid,
        metadata={}, source=source,
    )


class FakeClient:
    def __init__(self, reasoner="پاسخ [[REF:quran:2:255]]", gap=None, judge_label="Direct_Match"):
        self.key = SecretStr("sk-test-abcdef0123456789")
        self.model = "fake-model"
        self.reasoner = reasoner
        self.gap = gap or {"next_queries": [], "chain_doc_ids": [], "done": True}
        self.judge_label = judge_label
        self.planner_calls = 0
        self.gap_calls = 0
        self.reasoner_calls = 0
        self.judge_prompts: list[str] = []

    def complete(self, messages, **kw):
        system = messages[0]["content"]
        if "decompose" in system:
            self.planner_calls += 1
            content = json.dumps({"subqueries": [{"role": "core", "query": "صبر"}]})
        elif "gap-detector" in system:
            self.gap_calls += 1
            content = json.dumps(self.gap)
        elif "verification judge" in system or "relevance judge" in system:
            self.judge_prompts.append(system)
            content = json.dumps(
                {"results": [{"id": RID, "label": self.judge_label, "reason": "دلیل"}]}
            )
        else:
            self.reasoner_calls += 1
            content = self.reasoner
        return CompletionResult(content, 10, 5, self.model)

    def stream(self, messages, **kw):
        system = messages[0]["content"]
        if "grounded Islamic research reasoner" not in system:
            self.complete(messages, **kw)
            return
        self.reasoner_calls += 1
        split = self.reasoner.find(".")
        if 0 < split + 1 < len(self.reasoner):
            cut = split + 1
            yield self.reasoner[:cut]
            yield self.reasoner[cut:]
        else:
            yield self.reasoner


def _run(s, client, *, deep=False, message="صبر فضیلت است"):
    emit = TraceCollector()
    res = orch.run_agent(
        s, default_registry(), client, message, emit=emit, deep=deep
    )
    return res, emit


def test_happy_path_evidence_and_refs(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "retrieve_evidence", lambda *a, **k: [_cand()])
    client = FakeClient(reasoner="صبر فضیلت است [[REF:quran:2:255]]. ادعای بی‌پشتوانه [[REF:quran:99:999]].")
    res, emit = _run(s, client)
    assert len(res["evidence"]) == 1
    assert res["evidence"][0]["doc_id"] == RID
    assert res["evidence"][0]["tier"] == 1
    assert "[[REF:quran:2:255]]" in res["answer"]
    assert "quran:99:999" not in res["answer"]
    assert "ادعای بی‌پشتوانه" not in res["answer"]
    assert emit.of("ref_rejected")[0]["doc_id"] == "quran:99:999"
    assert "".join(d["delta"] for d in emit.of("text_delta")) == res["answer"]
    assert len(emit.of("evidence_payload")) == 1
    assert len(emit.of("cost")) >= 3
    assert res["meta"]["hops_used"] == 1
    assert res["meta"]["mode"] == "fast"


def test_fast_path_skips_gap_and_rerank(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "retrieve_evidence", lambda *a, **k: [_cand()])
    monkeypatch.setattr(orch, "reranker_available", lambda settings: True)
    calls = []
    monkeypatch.setattr(
        orch, "rerank_candidates", lambda settings, q, cands: calls.append(q) or cands
    )
    _run(s, FakeClient())
    assert calls == []


def test_deep_path_runs_gap_loop_and_rerank(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "retrieve_evidence", lambda *a, **k: [_cand()])
    monkeypatch.setattr(orch, "reranker_available", lambda settings: True)
    calls = []
    monkeypatch.setattr(
        orch, "rerank_candidates", lambda settings, q, cands: calls.append(q) or cands
    )
    client = FakeClient()  # gap detector reports done=True with no follow-up queries
    res, _ = _run(s, client, deep=True)
    assert client.gap_calls == 1
    assert len(calls) == 1
    assert res["meta"]["mode"] == "deep"


def test_hop_cap_enforced(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "retrieve_evidence", lambda *a, **k: [_cand()])
    client = FakeClient(gap={"next_queries": ["شاهد مخالف"], "chain_doc_ids": [], "done": False})
    res, _emit = _run(s, client, deep=True)
    assert res["meta"]["hops_used"] == s.agent_max_hops == 3
    assert client.gap_calls == 2


def test_chain_pulls_next_verse_for_unfinished_passage(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    con = store.connect(s.db_path)
    con.execute(
        "INSERT INTO records(id, source, sura, aya, text_display, text_index, page, juz, prev_id, next_id, metadata) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("quran:2:256", "quran", 2, 256, "متن بعد", "matn baad", 43, 3, RID, None,
         json.dumps({"surah_name": "البقرة"})),
    )
    con.commit()
    con.close()
    monkeypatch.setattr(orch, "retrieve_evidence", lambda *a, **k: [_cand()])
    monkeypatch.setattr(orch, "reranker_available", lambda settings: False)
    calls = []
    real = orch._merge_and_build

    def spy(con_, ids, scores, settings_, *a, **kw):
        calls.append(ids)
        return real(con_, ids, scores, settings_, *a, **kw)

    monkeypatch.setattr(orch, "_merge_and_build", spy)
    monkeypatch.setattr(
        orch,
        "get_verse_context",
        lambda st, reg, doc_id: {"doc_id": doc_id, "after": {"id": "quran:2:256"}},
    )
    client = FakeClient(
        gap={"next_queries": [], "chain_doc_ids": ["quran:2:255"], "done": True}
    )
    _run(s, client, deep=True)
    assert ["quran:2:255"] not in calls  # already in the pool from retrieval
    assert ["quran:2:256"] in calls  # continuation verse fetched via the context tool


def test_rejected_label_shows_unverified_fallback(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "retrieve_evidence", lambda *a, **k: [_cand()])
    client = FakeClient(judge_label="Superficial_Match", reasoner="هیچ شاهدی یافت نشد.")
    res, emit = _run(s, client)
    assert len(res["evidence"]) == 1
    assert res["evidence"][0]["label"] == "Unverified"
    assert res["evidence"][0]["reason"] == orch.UNVERIFIED_REASON
    assert emit.of("evidence_payload")[0]["label"] == "Unverified"
    # Empty approved evidence => Reasoner is never called; honest message returned.
    assert client.reasoner_calls == 0
    assert res["answer"].startswith(orch.NO_EVIDENCE_MESSAGE)
    assert orch.NO_APPROVED_NOTE in res["answer"]
    assert "".join(d["delta"] for d in emit.of("text_delta")) == res["answer"]
    assert res["meta"]["unverified_count"] == 1


def test_scripture_stripped_from_answer(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "retrieve_evidence", lambda *a, **k: [_cand()])
    client = FakeClient(reasoner="بِسْمِ اللَّهِ الرَّحْمَٰنِ الرَّحِيمِ [[REF:quran:2:255]]")
    res, _ = _run(s, client)
    assert "بِسْمِ" not in res["answer"]
    assert "[[REF:quran:2:255]]" in res["answer"]


def test_question_uses_relevance_judge(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "retrieve_evidence", lambda *a, **k: [_cand()])
    client = FakeClient()
    _run(s, client, message="آیا صبر فضیلت است؟")
    assert client.judge_prompts
    assert any("relevance judge" in prompt for prompt in client.judge_prompts)


def test_balanced_candidates_keep_both_sources():
    out = orch._balanced_candidates(
        [_mk("quran:1:1", "quran", 0.9), _mk("quran:1:2", "quran", 0.8), _mk("nahj:hk:1:1", "nahj", 0.1)],
        per_source=1,
    )
    assert {c.source for c in out} == {"quran", "nahj"}
    assert len(out) == 2


def test_agent_cache_hit_skips_llm(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "retrieve_evidence", lambda *a, **k: [_cand()])
    client = FakeClient()
    first, _ = _run(s, client)
    assert not first["meta"].get("cached")
    second, emit = _run(s, client)
    assert second["meta"]["cached"] is True
    assert client.planner_calls == 1
    assert len(emit.of("evidence_payload")) == 1
    assert "".join(d["delta"] for d in emit.of("text_delta")) == second["answer"]


def test_cancel_stops_early(tmp_path, monkeypatch):
    import threading

    s = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "retrieve_evidence", lambda *a, **k: [_cand()])
    ev = threading.Event()
    ev.set()
    client = FakeClient()
    emit = TraceCollector()
    res = orch.run_agent(
        s, default_registry(), client, "صبر", emit=emit, cancel_event=ev
    )
    assert res["meta"]["cancelled"] is True
    assert res["answer"] == ""
