from types import SimpleNamespace

from app.models import RetrievedChunk
from app.services import reranking


def test_voyage_is_not_called_after_the_token_limit(monkeypatch):
    calls = []

    def rerank(**kwargs):
        calls.append(kwargs)
        # voyage prefers the second passage
        return SimpleNamespace(total_tokens=60, results=[SimpleNamespace(index=1, relevance_score=0.9)])

    saved = {"total": 1000 - 100}  # used by earlier runs of the app
    redis = SimpleNamespace(incrby=lambda key, n: saved.update(total=saved["total"] + n) or saved["total"])
    monkeypatch.setattr(reranking, "get_redis_client", lambda: redis)
    monkeypatch.setattr(reranking, "background", SimpleNamespace(submit=lambda fn, *a: fn(*a)))
    monkeypatch.setattr(reranking, "_voyage_tokens", reranking._TokenMeter())
    monkeypatch.setattr(reranking, "_voyage_rate_limiter", SimpleNamespace(wait=lambda: None))
    monkeypatch.setattr(reranking.settings, "voyage_token_limit", 1000)
    reranker = reranking.Reranker()
    reranker.backend, reranker._voyage_client = "voyage", SimpleNamespace(rerank=rerank)

    chunks = [RetrievedChunk(text="a", source="s"), RetrievedChunk(text="b", source="s")]
    texts = [reranker.rerank("q", chunks, top_k=1)[0].text for _ in range(3)]

    assert len(calls) == 2  # 960, then 1020 crosses the limit
    assert texts == ["b", "b", "a"]  # the third keeps the search order
