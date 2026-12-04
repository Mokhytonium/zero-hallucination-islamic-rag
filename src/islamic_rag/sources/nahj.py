import json

from .. import store
from ..pipeline import _hydrate, _verse_view
from ..retrieve import Candidate, hybrid_candidates
from ..settings import Settings
from ..settings import settings as _default_settings

_ROUTES = {"kh": "speech", "lt": "letter", "hk": "wisdom", "mq": "speech", "eq": "wisdom"}
_BASE = "https://nahj.makarem.ir"
_ID_TABLE: dict | None = None


def _id_table(settings: Settings) -> dict:
    # Printed number -> site-internal id mapping (nahj.makarem.ir has no numeric deep links).
    global _ID_TABLE
    if _ID_TABLE is None:
        path = settings.data_dir / "nahj_makarem_ids.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        _ID_TABLE = data.get("kinds", {})
    return _ID_TABLE


class NahjSource:
    id = "nahj"
    tier = 1
    label = "نهج البلاغه"

    def search(
        self, settings: Settings, query: str, k: int | None = None, light: bool = False
    ) -> list[Candidate]:
        s = settings
        if light:
            s = settings.model_copy(
                update={
                    "use_reranker": False,
                    "retrieval_pool": settings.hop_retrieval_pool,
                    "top_k": settings.hop_top_k,
                }
            )
        return hybrid_candidates(s, query, k=k, sources=[self.id])

    def get_context(self, settings: Settings, doc_id: str) -> dict | None:
        con = store.connect(settings.db_path)
        try:
            r = store.get_records(con, [doc_id]).get(doc_id)
            if r is None:
                return None
            return {
                "doc_id": doc_id,
                "verse": _verse_view(con, doc_id, settings),
                "before": _verse_view(con, r["prev_id"], settings),
                "after": _verse_view(con, r["next_id"], settings),
            }
        finally:
            con.close()

    def hydrate(
        self, con, cand: Candidate, label: str, settings: Settings, reason: str = ""
    ) -> dict:
        return _hydrate(con, cand, label, settings, reason)

    def validate_ref(self, con, doc_id: str) -> bool:
        return doc_id in store.get_records(con, [doc_id])

    def external_url(self, doc_id: str, settings: Settings | None = None) -> str:
        parts = doc_id.split(":")
        if len(parts) != 4 or parts[0] != self.id:
            return _BASE
        kind, number = parts[1], parts[2]
        route = _ROUTES.get(kind, "speech")
        site_id = _id_table(settings or _default_settings).get(kind, {}).get(str(number))
        if site_id:
            return f"{_BASE}/{route}/{site_id}"
        return f"{_BASE}/{route}"
