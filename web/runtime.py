import threading

from islamic_rag.settings import Settings

settings = Settings()
INFER_LOCK = threading.Lock()
READY = threading.Event()
_READY_LOCK = threading.Lock()


def ensure_ready(emit=None) -> None:
    """Load the embedding model once per process. The reranker is deep-mode only
    and loads lazily, so fast mode never waits for its ~2 GB load."""
    if READY.is_set():
        return
    if emit is not None:
        from islamic_rag.agent.trace import THINKING_STEP, thinking_step

        emit(
            THINKING_STEP,
            thinking_step(1, "warmup", "آماده‌سازی مدل جست‌وجو (فقط بار اول)…"),
        )
    with _READY_LOCK:
        if READY.is_set():
            return
        from islamic_rag.embeddings import get_model

        get_model(settings.embed_model, settings)
        READY.set()
