import logging
import threading
import time
from typing import cast

from langsmith import traceable

from app.config import settings
from app.models import RetrievedChunk
from app.services.background import background
from app.services.redis_client import get_redis_client

logger = logging.getLogger(__name__)


#blocks just long enough between calls to stay under voyage's free-tier rpm cap,
#shared across Reranker instances since the rpm limit is per api key, not per object
class _RateLimiter:
    def __init__(self, calls_per_minute: int) -> None:
        self._min_interval = 60.0 / calls_per_minute
        self._lock = threading.Lock()
        self._last_call = 0.0

    @traceable(name="rerank_rate_limit_wait")
    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_call
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_call = time.monotonic()


_voyage_rate_limiter = _RateLimiter(settings.voyage_rerank_rpm)


#counts voyage tokens in redis, so the total survives restarts.
#shortcut: a fresh process learns the total after its first call, so each restart can overshoot
#by a few calls, and calls made while redis is down are only counted until the next restart
class _TokenMeter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._used = 0

    def check(self) -> None:
        if self._used >= settings.voyage_token_limit:
            raise RuntimeError(f"Voyage token limit reached ({self._used} used)")

    def add(self, tokens: int) -> None:
        with self._lock:
            self._used += tokens
        background.submit(self._sync, tokens)

    def _sync(self, tokens: int) -> None:
        try:
            total = int(get_redis_client().incrby("voyage_tokens_used", tokens))
        except Exception as exc:
            logger.warning("Could not save the Voyage token count: %s", exc)
            return
        with self._lock:
            self._used = max(self._used, total)


_voyage_tokens = _TokenMeter()


#reorders chunks already pulled by the vector/sparse search using a smarter model
#that actually reads (query, chunk) pairs together, instead of just comparing embeddings
class Reranker:
    def __init__(self) -> None:
        self.backend = settings.reranker_backend
        self._local_model: object | None = None
        self._voyage_client: object | None = None

    #preload the local cross-encoder at startup so the first reranked query doesn't eat the
    #model-load cost (~1-3s) inline. no-op for the voyage backend, which loads no local model.
    def warm(self) -> None:
        if self.backend == "voyage":
            return
        try:
            self._load_local_model()
        except Exception:
            logger.exception("reranker warmup failed; first reranked query will pay the load cost")

    #loads the cross-encoder model once and reuses it, since loading is slow
    def _load_local_model(self) -> object:
        if self._local_model is None:
            from sentence_transformers import CrossEncoder

            self._local_model = CrossEncoder(settings.reranker_model)
        return self._local_model

    #loads the voyage api client once, fails fast if no api key is configured
    def _load_voyage_client(self) -> object:
        if self._voyage_client is None:
            import voyageai

            if not settings.voyage_api_key:
                raise ValueError("Voyage API key is required for voyage reranker backend")
            self._voyage_client = voyageai.Client(api_key=settings.voyage_api_key)
        return self._voyage_client

    #main entry point: pick local or voyage backend, rerank, and if anything blows up
    #just fall back to returning the chunks in their original order instead of erroring out
    @traceable
    def rerank(
        self,
        query: str,
        chunks: list[RetrievedChunk],
        top_k: int | None = None,
    ) -> list[RetrievedChunk]:
        if not chunks:
            return []

        top_k = top_k or settings.reranker_initial_top_k
        top_k = min(top_k, len(chunks))

        try:
            if self.backend == "voyage":
                return self._rerank_voyage(query, chunks, top_k)
            return self._rerank_local(query, chunks, top_k)
        except Exception:
            logger.exception("Reranking failed, returning original order")
            return chunks[:top_k]


    #scores every (query, chunk) pair with the local cross-encoder model and
    #sorts chunks by that new score, keeping only the top_k best
    def _rerank_local(
        self,
        query: str,
        chunks: list[RetrievedChunk],
        top_k: int,
    ) -> list[RetrievedChunk]:
        model = self._load_local_model()
        pairs = [[query, chunk.text] for chunk in chunks]
        scores = cast("list[float]", model.predict(pairs))

        scored = [
            RetrievedChunk(text=chunk.text, source=chunk.source, score=float(score))
            for chunk, score in zip(chunks, scores, strict=True)
        ]
        scored.sort(key=lambda x: x.score, reverse=True)
        return scored[:top_k]


    #same idea as _rerank_local but sends the work to voyage's hosted rerank api instead
    #of running a model locally; voyage returns the original index of each result so we
    #can map its scores back onto our RetrievedChunk objects
    def _rerank_voyage(
        self,
        query: str,
        chunks: list[RetrievedChunk],
        top_k: int,
    ) -> list[RetrievedChunk]:
        _voyage_tokens.check()
        client = self._load_voyage_client()
        documents = [chunk.text for chunk in chunks]
        _voyage_rate_limiter.wait()
        result = client.rerank(
            query=query,
            documents=documents,
            model=settings.voyage_model,
            top_k=top_k,
        )
        _voyage_tokens.add(result.total_tokens)

        # Map results back to RetrievedChunk
        reranked: list[RetrievedChunk] = []
        for item in result.results:
            idx = item.index
            chunk = chunks[idx]
            reranked.append(
                RetrievedChunk(
                    text=chunk.text,
                    source=chunk.source,
                    score=float(item.relevance_score),
                )
            )
        return reranked
