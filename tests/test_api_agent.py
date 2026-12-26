import json

import pytest
from fastapi.testclient import TestClient

import web.app as webapp
from web import api_agent

KEY = "sk-test-abcdef0123456789abcdef"


def fake_run_agent(settings, registry, client, message, **kw):
    emit = kw["emit"]
    emit("thinking_step", {"hop": 1, "phase": "planning", "title": "تجزیه"})
    emit("evidence_payload", {"doc_id": "quran:2:255", "text_display": "نص", "tier": 1})
    emit("text_delta", {"delta": "پاسخ "})
    emit("text_delta", {"delta": "[[REF:quran:2:255]]"})
    return {
        "answer": "پاسخ [[REF:quran:2:255]]",
        "evidence": [{"doc_id": "quran:2:255"}],
        "meta": {"hops_used": 1, "latency_s": 0.2},
    }


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(webapp, "_warmup", lambda: None)
    monkeypatch.setattr(api_agent, "ensure_ready", lambda emit=None: None)
    monkeypatch.setattr(api_agent, "run_agent", fake_run_agent)
    monkeypatch.setattr(api_agent.settings, "data_dir", tmp_path)
    api_agent._MODEL_CACHE.clear()
    with TestClient(webapp.app) as c:
        yield c


def _stream(client, json, headers=None):
    with client.stream("POST", "/api/agent/chat", json=json, headers=headers or {}) as r:
        return r.status_code, "".join(r.iter_text())


def test_chat_streams_full_event_contract(client):
    status, body = _stream(client, {"message": "صبر"}, {"X-LLM-Key": KEY})
    assert status == 200
    for name in ("session", "thinking_step", "evidence_payload", "text_delta", "done"):
        assert f"event: {name}" in body
    assert KEY not in body


def test_missing_key_rejected(client):
    r = client.post("/api/agent/chat", json={"message": "صبر"})
    assert r.status_code == 400
    assert r.json()["code"] == "missing_key"


def test_empty_message_rejected(client):
    r = client.post("/api/agent/chat", json={"message": "  "}, headers={"X-LLM-Key": KEY})
    assert r.status_code == 400


def test_session_persisted_and_listed(client):
    _stream(client, {"message": "صبر فضیلت است"}, {"X-LLM-Key": KEY})
    sessions = client.get("/api/agent/sessions").json()["sessions"]
    assert len(sessions) == 1
    sid = sessions[0]["id"]
    detail = client.get(f"/api/agent/sessions/{sid}").json()
    roles = [m["role"] for m in detail["messages"]]
    assert roles == ["user", "assistant"]
    assert detail["messages"][1]["evidence"][0]["doc_id"] == "quran:2:255"
    assert detail["messages"][1]["trace"] == [
        {"hop": 1, "phase": "planning", "title": "تجزیه"}
    ]


def test_delete_session(client):
    _stream(client, {"message": "صبر"}, {"X-LLM-Key": KEY})
    sid = client.get("/api/agent/sessions").json()["sessions"][0]["id"]
    assert client.delete(f"/api/agent/sessions/{sid}").json()["status"] == "ok"
    assert client.get("/api/agent/sessions").json()["sessions"] == []


def test_error_event_redacts_key(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError(f"provider rejected {KEY}")

    monkeypatch.setattr(api_agent, "run_agent", boom)
    status, body = _stream(client, {"message": "صبر"}, {"X-LLM-Key": KEY})
    assert status == 200
    assert "event: error" in body
    assert KEY not in body


def test_providers_endpoint(client):
    data = client.get("/api/agent/providers").json()
    ids = {p["id"] for p in data["providers"]}
    assert {"openrouter", "google", "openai"} <= ids


def test_chat_defaults_to_fast_mode(client, monkeypatch):
    captured = {}

    def spy(settings, registry, client_, message, **kw):
        captured.update(kw)
        return fake_run_agent(settings, registry, client_, message, **kw)

    monkeypatch.setattr(api_agent, "run_agent", spy)
    _stream(client, {"message": "صبر"}, {"X-LLM-Key": KEY})
    assert captured["deep"] is False


def test_chat_forwards_deep_research(client, monkeypatch):
    captured = {}

    def spy(settings, registry, client_, message, **kw):
        captured.update(kw)
        return fake_run_agent(settings, registry, client_, message, **kw)

    monkeypatch.setattr(api_agent, "run_agent", spy)
    _stream(client, {"message": "صبر", "deep_research": True}, {"X-LLM-Key": KEY})
    assert captured["deep"] is True


def test_sources_pass_through_to_agent(client, monkeypatch):
    captured = {}

    def spy(settings, registry, client_, message, **kw):
        captured.update(kw)
        return fake_run_agent(settings, registry, client_, message, **kw)

    monkeypatch.setattr(api_agent, "run_agent", spy)
    _stream(client, {"message": "صبر", "sources": ["nahj"]}, {"X-LLM-Key": KEY})
    assert captured["sources"] == ["nahj"]


def test_verse_endpoint_for_nahj_doc(client, tmp_path):
    from islamic_rag import store

    db = tmp_path / "quran.db"  # fixture redirects settings.data_dir to tmp_path
    con = store.connect(db)
    store.init_schema(con)
    meta = json.dumps(
        {
            "kind": "kh",
            "kind_fa": "خطبه",
            "number": 18,
            "para_idx": 3,
            "para_count": 4,
            "title_fa": "نکوهش اختلاف عالمان",
            "heading_fa": "حکم از آن قرآن است",
            "attribution": "امام علی(ع)",
        }
    )
    con.executemany(
        "INSERT INTO records(id, source, sura, aya, text_display, text_index, prev_id, next_id,"
        " metadata) VALUES (?,?,?,?,?,?,?,?,?)",
        [
            ("nahj:kh:18:2", "nahj", 1018, 2, "پیشین", "پیشین", None, "nahj:kh:18:3", meta),
            ("nahj:kh:18:3", "nahj", 1018, 3, "أَمْ أَنْزَلَ", "ام انزل", "nahj:kh:18:2", None, meta),
        ],
    )
    con.execute(
        "INSERT INTO sources(id, kind, name) VALUES (?, 'translation', ?)",
        ("fa.jaafari", "ترجمه فارسی محمدتقی جعفری"),
    )
    con.execute(
        "INSERT INTO translations(record_id, translator_id, language, text_display, text_index)"
        " VALUES (?,?,?,?,?)",
        ("nahj:kh:18:3", "fa.jaafari", "fa", "یا خداوند دینی ناقص فرستاده", "یا خداوند"),
    )
    store.rebuild_fts(con)
    con.commit()
    con.close()
    data = client.get("/api/verse?ids=nahj:kh:18:3").json()
    assert data["source"] == "nahj"
    assert data["address"] == "نهج‌البلاغه، خطبه 18، قطعه‌ی 3"
    assert data["nahj"]["kind"] == "kh"
    assert data["nahj"]["number"] == 18
    assert data["nahj"]["attribution"] == "امام علی(ع)"
    assert data["translations"]["fa.jaafari"] == "یا خداوند دینی ناقص فرستاده"
    assert data["before"]["id"] == "nahj:kh:18:2"


def test_models_endpoint_normalizes(client, monkeypatch):
    raw = [
        {
            "id": "google/gemini-2.5-flash-lite",
            "name": "Gemini 2.5 Flash Lite",
            "context_length": 1000000,
            "pricing": {"prompt": "0.0000001"},
        },
        {
            "id": "deepseek/deepseek-chat-v3:free",
            "name": "DeepSeek V3",
            "context_length": 128000,
            "pricing": {"prompt": "0"},
        },
        {"id": "openai/gpt-4o", "name": "GPT-4o", "context_length": 128000},
    ]
    monkeypatch.setattr(api_agent.OpenAICompatClient, "list_models", lambda self: raw)
    r = client.get("/api/agent/models?provider=openrouter", headers={"X-LLM-Key": KEY})
    assert r.status_code == 200
    data = r.json()
    assert data["provider"] == "openrouter"
    by_id = {m["id"]: m for m in data["models"]}
    assert by_id["deepseek/deepseek-chat-v3:free"]["isFree"] is True
    assert by_id["deepseek/deepseek-chat-v3:free"]["contextLength"] == "128K"
    assert by_id["google/gemini-2.5-flash-lite"]["recommended"] is True
    assert by_id["google/gemini-2.5-flash-lite"]["contextLength"] == "1M"
    assert by_id["openai/gpt-4o"]["isFree"] is False
    assert KEY not in json.dumps(data)


def test_models_missing_key_rejected(client):
    r = client.get("/api/agent/models?provider=openrouter")
    assert r.status_code == 400
    assert r.json()["code"] == "missing_key"


def test_models_provider_error_falls_back_without_blocking_key(client, monkeypatch):
    def boom(self):
        raise RuntimeError(f"provider rejected {KEY} (HTTP 403)")

    monkeypatch.setattr(api_agent.OpenAICompatClient, "list_models", boom)
    r = client.get("/api/agent/models?provider=openrouter", headers={"X-LLM-Key": KEY})
    assert r.status_code == 200
    data = r.json()
    assert data["fallback"] is True
    assert data["warning"]
    ids = {m["id"] for m in data["models"]}
    assert "google/gemini-2.5-flash-lite" in ids
    assert KEY not in r.text


def test_models_cached_for_second_call(client, monkeypatch):
    calls = []

    def fake_list(self):
        calls.append(1)
        return [{"id": "google/gemini-2.5-flash", "name": "Gemini 2.5 Flash"}]

    monkeypatch.setattr(api_agent.OpenAICompatClient, "list_models", fake_list)
    headers = {"X-LLM-Key": KEY}
    first = client.get("/api/agent/models?provider=openrouter", headers=headers).json()
    second = client.get("/api/agent/models?provider=openrouter", headers=headers).json()
    assert len(calls) == 1
    assert first["cached"] is False
    assert second["cached"] is True
    assert second["models"] == first["models"]