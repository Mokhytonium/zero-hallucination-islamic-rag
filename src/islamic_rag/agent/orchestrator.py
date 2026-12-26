import hashlib
import json
import logging
import re
import time

from .. import PIPELINE_VERSION, store
from ..judge import APPROVED, QA_SYSTEM_PROMPT, call_judge
from ..normalize import normalize
from ..rerank import rerank_candidates, reranker_available
from ..retrieve import Candidate, _merge_and_build
from ..settings import Settings
from ..sources.registry import SourceRegistry
from .prompts import (
    GAP_SYSTEM_PROMPT,
    PLANNER_SYSTEM_PROMPT,
    REASONER_SYSTEM_PROMPT,
    compact_history,
    is_question,
    planner_user,
    reasoner_user,
)
from .refs import chunk_text, clean_answer
from .tools import get_verse_context, retrieve_evidence
from .trace import (
    COST,
    EVIDENCE_PAYLOAD,
    REF_REJECTED,
    TEXT_DELTA,
    THINKING_STEP,
    Emit,
    thinking_step,
)

NO_EVIDENCE_MESSAGE = "هیچ آیه یا روایت تأییدشده‌ای در پایگاه داده برای این گزاره یافت نشد."
NO_APPROVED_NOTE = (
    "چند شاهد نزدیک پیدا شد، اما داور هیچ‌کدام را تأیید نکرد؛ کارت‌های زیر تأییدنشده‌اند "
    "و نباید به‌عنوان پاسخ قطعی نقل شوند."
)
UNVERIFIED_REASON = "داور این شاهد را تأیید نکرد؛ فقط برای بررسی نمایش داده می‌شود."

_SENTENCE_END = re.compile(r"[.!?؟\n]")

_log = logging.getLogger("islamic_rag.agent")


def _json_parse(text: str) -> dict:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if not m:
            return {}
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return {}
    return data if isinstance(data, dict) else {}


class _CostEmittingClient:
    """Delegates to the BYOK client and emits a cost event after every call."""

    def __init__(self, client, emit: Emit) -> None:
        self._client = client
        self._emit = emit

    @property
    def key(self):
        return self._client.key

    @property
    def model(self) -> str:
        return self._client.model

    def complete(self, messages, **kw):
        res = self._client.complete(messages, **kw)
        self._emit(
            COST,
            {
                "prompt_tokens": res.prompt_tokens,
                "completion_tokens": res.completion_tokens,
                "model": res.model,
            },
        )
        return res

    def stream(self, messages, **kw):
        parts: list[str] = []
        for delta in self._client.stream(messages, **kw):
            parts.append(delta)
            yield delta
        # OpenAI-compatible streams may omit usage; report a rough estimate so
        # the cost meter does not silently undercount the reasoner.
        prompt_chars = sum(len(m.get("content") or "") for m in messages)
        self._emit(
            COST,
            {
                "prompt_tokens": prompt_chars // 4,
                "completion_tokens": sum(len(p) for p in parts) // 4,
                "model": self.model,
            },
        )


def _pool_summaries(pool: dict[str, Candidate]) -> list[dict]:
    return [
        {
            "doc_id": c.id,
            "address": c.address,
            "document": c.doc_title,
            "translation_fa": c.translation_fa[:200],
        }
        for c in pool.values()
    ]


def _agent_version(
    settings: Settings, deep: bool, sources: list[str] | None, history: list[dict]
) -> str:
    cfg = {
        "pipeline": PIPELINE_VERSION,
        "prompt": settings.agent_prompt_version,
        "mode": "deep" if deep else "fast",
        "sources": sorted(sources) if sources else "all",
        "hops": settings.agent_max_hops if deep else 1,
        "per_source": settings.agent_candidates_per_source,
        "reranker": settings.use_reranker,
        "rerank_pool": settings.agent_rerank_pool,
        "hop_k": settings.hop_top_k,
        "hop_pool": settings.hop_retrieval_pool,
        "context": settings.judge_include_context,
        "q_tr": settings.primary_translation,
        "n_tr": settings.nahj_translation,
        "history": history,
    }
    blob = json.dumps(cfg, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _balanced_candidates(candidates: list[Candidate], per_source: int) -> list[Candidate]:
    """Take the best `per_source` from every corpus so a dense Quran result set
    can never starve Nahj al-Balagha (the old global top-12 did exactly that)."""
    by_source: dict[str, list[Candidate]] = {}
    for c in sorted(candidates, key=lambda c: -c.score):
        bucket = by_source.setdefault(c.source, [])
        if len(bucket) < max(1, per_source):
            bucket.append(c)
    out = [c for bucket in by_source.values() for c in bucket]
    out.sort(key=lambda c: -c.score)
    return out


def _preselect_for_rerank(
    candidates: list[Candidate], total: int, per_source: int
) -> list[Candidate]:
    ordered = sorted(candidates, key=lambda c: -c.score)
    picked: list[Candidate] = []
    counts: dict[str, int] = {}
    for c in ordered:
        if len(picked) >= total:
            break
        if counts.get(c.source, 0) < per_source:
            picked.append(c)
            counts[c.source] = counts.get(c.source, 0) + 1
    seen = {c.id for c in picked}
    for c in ordered:
        if len(picked) >= total:
            break
        if c.id not in seen:
            picked.append(c)
            seen.add(c.id)
    return picked[:total]


def _select_candidates(
    settings: Settings, pool: dict[str, Candidate], *, deep: bool, query: str
) -> list[Candidate]:
    cands = list(pool.values())
    if not cands:
        return []
    if deep and settings.use_reranker and reranker_available(settings):
        pre = _preselect_for_rerank(
            cands, settings.agent_rerank_pool, settings.agent_candidates_per_source
        )
        cands = rerank_candidates(settings, normalize(query), pre)
    return _balanced_candidates(cands, settings.agent_candidates_per_source)


def _fallback_candidates(candidates: list[Candidate], limit: int = 3) -> list[Candidate]:
    picked: list[Candidate] = []
    seen_sources: set[str] = set()
    for c in candidates:
        if c.source not in seen_sources:
            picked.append(c)
            seen_sources.add(c.source)
            if len(picked) == limit:
                return picked
    seen_ids = {c.id for c in picked}
    for c in candidates:
        if len(picked) >= limit:
            break
        if c.id not in seen_ids:
            picked.append(c)
            seen_ids.add(c.id)
    return picked[:limit]


def _stream_reasoner(
    llm,
    message: str,
    approved: list[dict],
    history: list[dict],
    key: str,
    emit: Emit,
    cancelled,
) -> str:
    """Stream the reasoner, cleaning each sentence before it reaches the client
    so unapproved refs and retyped scripture never leave the server. Falls back
    to a non-streaming call if the provider fails before the first token."""
    messages = [
        {"role": "system", "content": REASONER_SYSTEM_PROMPT},
        {"role": "user", "content": reasoner_user(message, approved, history)},
    ]
    valid_ids = {e["doc_id"] for e in approved}
    translations = {e["doc_id"]: e.get("translation_fa", "") for e in approved}
    out: list[str] = []
    buffer = ""
    started = False

    def flush(sentence: str) -> None:
        cleaned, rejected = clean_answer(
            sentence,
            valid_ids,
            key=key,
            translations=translations,
            only_cited=False,
        )
        for doc_id in rejected:
            emit(REF_REJECTED, {"doc_id": doc_id, "reason": "در فهرست شواهد تأییدشده نیست."})
        if cleaned:
            out.append(cleaned)
            emit(TEXT_DELTA, {"delta": cleaned})

    try:
        for delta in llm.stream(messages, temperature=0, max_tokens=2500):
            started = True
            buffer += delta
            last = 0
            for m in _SENTENCE_END.finditer(buffer):
                last = m.end()
            if last:
                flush(buffer[:last])
                buffer = buffer[last:]
            if cancelled():
                break
    except Exception:
        if started:
            raise
        res = llm.complete(messages, temperature=0, max_tokens=2500)
        buffer = res.content
    if buffer and not cancelled():
        flush(buffer)
    return "".join(out)


def run_agent(
    settings: Settings,
    registry: SourceRegistry,
    client,
    message: str,
    *,
    sources: list[str] | None = None,
    emit: Emit | None = None,
    history: list[dict] | None = None,
    cancel_event=None,
    deep: bool = False,
) -> dict:
    emit_raw = emit or (lambda _n, _d: None)
    trace: list[dict] = []

    def emit(name: str, data: dict) -> None:
        if name == THINKING_STEP:
            trace.append(data)
        emit_raw(name, data)

    t0 = time.perf_counter()
    llm = _CostEmittingClient(client, emit)
    key = client.key.get_secret_value()
    pool: dict[str, Candidate] = {}
    hops_used = 1
    history_slim = compact_history(history)

    def cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    def add_pool(cands: list[Candidate]) -> None:
        for c in cands:
            pool.setdefault(c.id, c)

    def llm_json(system: str, user: str, max_tokens: int = 1200) -> dict:
        res = llm.complete(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )
        return _json_parse(res.content)

    qhash = hashlib.sha256(normalize(message).encode("utf-8")).hexdigest()
    version = _agent_version(settings, deep, sources, history_slim)
    if settings.agent_cache_enabled and not cancelled():
        con = store.connect(settings.db_path)
        try:
            cached = store.cache_get(
                con, qhash, (version, settings.embed_model, client.model)
            )
        finally:
            con.close()
        if cached:
            data = json.loads(cached)
            emit(THINKING_STEP, thinking_step(1, "cache", "پاسخ از حافظه‌ی موقت"))
            for payload in data.get("evidence", []):
                emit(EVIDENCE_PAYLOAD, payload)
            for chunk in chunk_text(data.get("answer", "")):
                emit(TEXT_DELTA, {"delta": chunk})
            meta = data.setdefault("meta", {})
            meta["cached"] = True
            meta["latency_s"] = round(time.perf_counter() - t0, 2)
            return data

    emit(THINKING_STEP, thinking_step(1, "planning", "تجزیه‌ی پرسش به زیرپرسش‌ها"))
    plan = llm_json(PLANNER_SYSTEM_PROMPT, planner_user(message, history_slim), max_tokens=500)
    plan_subs = plan.get("subqueries", [])
    subqueries = [
        sq["query"] for sq in plan_subs if isinstance(sq, dict) and sq.get("query")
    ] or [message]

    emit(
        THINKING_STEP,
        thinking_step(1, "retrieval", "بازیابی شواهد گام ۱", queries=subqueries),
    )
    for q in subqueries:
        if cancelled():
            break
        add_pool(retrieve_evidence(settings, registry, q, sources=sources, light=True))

    if deep:
        hop = 1
        while hop < settings.agent_max_hops and not cancelled():
            gap_user = json.dumps(
                {"statement": message, "evidence": _pool_summaries(pool)}, ensure_ascii=False
            )
            gap = llm_json(GAP_SYSTEM_PROMPT, gap_user, max_tokens=700)
            next_queries = [q for q in gap.get("next_queries", []) if q]
            chain_ids = [d for d in gap.get("chain_doc_ids", []) if d]
            if not next_queries and not chain_ids:
                break
            hop += 1
            hops_used = hop
            emit(
                THINKING_STEP,
                thinking_step(
                    hop, "gap", "پرکردن شکاف منطقی و جست‌وجوی شاهد مخالف/مقیّد",
                    queries=next_queries,
                ),
            )
            for q in next_queries:
                if cancelled():
                    break
                add_pool(retrieve_evidence(settings, registry, q, sources=sources, light=True))
            if chain_ids:
                con = store.connect(settings.db_path)
                try:
                    # Explicitly chained ids are requested to complete a quote or
                    # story; lift them to the pool's best score so the per-source
                    # cap cannot silently drop the continuation verses.
                    chain_score = max((c.score for c in pool.values()), default=1.0)
                    for doc_id in chain_ids:
                        if cancelled():
                            break
                        if not registry.validate_ref(con, doc_id):
                            continue
                        emit(
                            THINKING_STEP,
                            thinking_step(hop, "chain", "زنجیره‌ی استناد", detail=doc_id),
                        )
                        if doc_id not in pool:
                            add_pool(
                                _merge_and_build(con, [doc_id], {doc_id: chain_score}, settings)
                            )
                        ctx = get_verse_context(settings, registry, doc_id)
                        after = (ctx or {}).get("after") or {}
                        after_id = after.get("id")
                        if after_id and after_id not in pool:
                            add_pool(_merge_and_build(con, [after_id], {after_id: 0.0}, settings))
                finally:
                    con.close()
            if gap.get("done") and not next_queries:
                break

    if deep and pool and settings.use_reranker and reranker_available(settings):
        emit(
            THINKING_STEP,
            thinking_step(hops_used, "rerank", "بازرتبه‌بندی محلی شواهد"),
        )
    emit(
        THINKING_STEP,
        thinking_step(hops_used, "final", "داوری نهایی و آماده‌سازی شواهد"),
    )
    candidates = _select_candidates(settings, pool, deep=deep, query=message)

    approved: list[dict] = []
    fallback: list[dict] = []
    verdicts: list[dict] = []
    if candidates and not cancelled():
        question_mode = is_question(message)
        verdicts = call_judge(
            settings,
            message,
            candidates,
            client=llm,
            enforce_budget=False,
            purpose="agent_judge_qa" if question_mode else "agent_judge",
            system_prompt=QA_SYSTEM_PROMPT if question_mode else None,
            include_context=settings.judge_include_context,
        )
        labels = {v["id"]: v["label"] for v in verdicts if v["label"] in APPROVED}
        reasons = {v["id"]: v.get("reason", "") for v in verdicts}
        con = store.connect(settings.db_path)
        try:
            for cand in candidates:
                label = labels.get(cand.id)
                if label is None:
                    continue
                payload = registry.hydrate(con, cand, label, settings, reasons.get(cand.id, ""))
                approved.append(payload)
                emit(EVIDENCE_PAYLOAD, payload)
            if not approved:
                for cand in _fallback_candidates(candidates):
                    payload = registry.hydrate(
                        con, cand, "Unverified", settings, UNVERIFIED_REASON
                    )
                    fallback.append(payload)
                    emit(EVIDENCE_PAYLOAD, payload)
        finally:
            con.close()

    if not approved and not cancelled():
        _log.warning(
            "agent empty evidence: model=%s candidates=%d verdicts=%d labels=%s",
            client.model,
            len(candidates),
            len(verdicts),
            [v.get("label") for v in verdicts],
        )

    answer_text = ""
    if not cancelled():
        if approved:
            answer_text = _stream_reasoner(
                llm, message, approved, history_slim, key, emit, cancelled
            )
        else:
            # No approved evidence => never let the Reasoner improvise from its
            # own knowledge. Show the rejected neighbours as explicitly unverified.
            answer_text = NO_EVIDENCE_MESSAGE
            if fallback:
                answer_text += "\n\n" + NO_APPROVED_NOTE
            emit(
                THINKING_STEP,
                thinking_step(hops_used, "final", "بدون شاهد تأییدشده", detail=NO_EVIDENCE_MESSAGE),
            )
            for chunk in chunk_text(answer_text):
                emit(TEXT_DELTA, {"delta": chunk})

    result = {
        "answer": answer_text,
        "evidence": [*approved, *fallback],
        "trace": trace,
        "meta": {
            "hops_used": hops_used,
            "candidates_considered": len(candidates),
            "latency_s": round(time.perf_counter() - t0, 2),
            "judge_model": client.model,
            "mode": "deep" if deep else "fast",
            "unverified_count": len(fallback),
            "cancelled": cancelled(),
        },
    }
    if approved and not result["meta"]["cancelled"] and settings.agent_cache_enabled:
        con = store.connect(settings.db_path)
        try:
            store.cache_set(
                con,
                qhash,
                (version, settings.embed_model, client.model),
                json.dumps(result, ensure_ascii=False),
            )
        finally:
            con.close()
    return result
