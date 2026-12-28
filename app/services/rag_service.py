from __future__ import annotations

import itertools
import time

from langsmith import traceable
from loguru import logger

from app.models import (
    ChatResponse,
    CRAGEvaluation,
    ResponseMetadata,
    RetrievedChunk,
    RetrievedChunkPreview,
)
from app.config import settings
from app.security.output_validator import validate_with_retry
from app.security.spotlighting import build_spotlighted_context
from app.security.system_prompt import (
    build_chitchat_system_prompt,
    build_streaming_system_prompt,
    build_system_prompt,
)
from app.services.background import background
from app.services.embedding_service import embed_texts
from app.services.llm_service import generate, generate_stream
from app.services.reranking import Reranker
from app.services.router_service import OFF_TOPIC_REPLY
from app.services.sparse_vector_service import fuse_rrf
from app.services.vector_store import search, hybrid_search, sparse_search
from app.services.query_cache_service import query_cache
from app.services.hyde import HyDERetriever
from app.services.crag import crag_pipeline
from app.services.self_reflective import reflect_on_answer, should_regenerate


_reranker = Reranker()
_hyde_retriever = HyDERetriever()


#small helper so we dont have to null check flags everywhere, just returns the default if missing
def _flag(flags: dict | None, key: str, default):
    if not isinstance(flags, dict):
        return default
    return flags.get(key, default)


#picks which search fn to use based on the search_mode flag and runs it.
#if reranking is on, we overfetch a larger candidate pool first since the reranker
#needs more options than top_k to actually improve on the initial ranking.
def _retrieve(question: str, flags: dict | None = None) -> list[RetrievedChunk]:
    top_k = int(_flag(flags, "top_k", settings.retrieval_top_k))
    mode = _flag(flags, "search_mode", settings.search_mode)
    use_rerank = bool(_flag(flags, "rerank", settings.reranking_enabled_by_default))
    use_hyde = bool(_flag(flags, "hyde", settings.hyde_enabled_by_default))
    fetch_k = max(top_k, settings.reranker_initial_top_k) if use_rerank else top_k

    if mode == "sparse":
        candidates = sparse_search(question, top_k=fetch_k)
    elif mode == "hybrid" and use_hyde:
        #hyde replaces the dense leg only; bm25 still matches the user's literal words
        dense = _hyde_retriever.retrieve(question, top_k=max(fetch_k, 20))
        sparse = sparse_search(question, top_k=max(fetch_k, 20))
        candidates = fuse_rrf([dense, sparse], rrf_k=settings.rrf_k)[:fetch_k]
    elif mode == "hybrid":
        query_embedding = embed_texts([question])[0]
        candidates = hybrid_search(query_embedding, question, top_k=fetch_k)
    elif use_hyde:
        candidates = _hyde_retriever.retrieve(question, top_k=fetch_k)
    else:
        query_embedding = embed_texts([question])[0]
        candidates = search(query_embedding, top_k=fetch_k)

    if use_rerank:
        return _reranker.rerank(question, candidates, top_k=top_k)
    return candidates


#wraps the chunks with the spotlight warning, calls the llm, then parses its json reply
def _generate(
    question: str,
    chunks: list[RetrievedChunk],
    crag_evaluation: CRAGEvaluation | None = None,
    crag_triggered: bool = False,
    flags: dict | None = None,
) -> ChatResponse:
    enable_self_reflective = bool(_flag(flags, "enable_self_reflective", settings.self_reflective_enabled_by_default))

    spotlighted = build_spotlighted_context(chunks)
    system = build_system_prompt()

    #the system prompt asks the llm for a json object, so we parse it here instead of
    #just dumping the raw json/markdown straight into the answer field. retries on bad json
    def _retry_llm(retry_prompt: str, _error: str) -> str:
        return generate(system, retry_prompt)["text"]

    def _ask():
        raw = generate(system, f"{spotlighted}\n\nQuestion: {question}")["text"]
        return validate_with_retry(raw, _retry_llm)

    parsed = _ask()

    #self-rag: reflect on the answer; if weak, search again with a refined question and retry.
    #the refined question is only a search query. answering it instead of the user's own words
    #let the rewrite drift off topic (see eval/RESULTS.md).
    iterations = 0
    last_score: float | None = None
    final_refined: str | None = None
    if enable_self_reflective:
        while True:
            reflection = reflect_on_answer(
                question=question,
                answer=parsed.answer,
                context=spotlighted,
            )
            last_score = float(reflection.reflection_score)
            if not should_regenerate(reflection, iterations):
                break
            final_refined = reflection.refined_question or question
            seen = {c.text for c in chunks}
            chunks = chunks + [c for c in _retrieve(final_refined, flags) if c.text not in seen]
            spotlighted = build_spotlighted_context(chunks)
            parsed = _ask()
            iterations += 1

    chunk_previews = [
        RetrievedChunkPreview(text=c.text, source=c.source, score=c.score) for c in chunks
    ]
    return ChatResponse(
        answer=parsed.answer,
        sources=list({c.source for c in chunks}),
        confidence=parsed.confidence,
        metadata=ResponseMetadata(
            route="rag",
            retrieved_chunks=chunk_previews,
            crag_triggered=crag_triggered,
            crag_relevance_score=crag_evaluation.relevance_score if crag_evaluation else None,
            reflection_iterations=iterations,
            reflection_score=last_score,
            refined_question=final_refined,
        ),
    )

#these flags get baked into the cache key, so different settings dont share the same cached answer
def _cache_context(flags: dict | None) -> dict:
    use_rerank = bool(_flag(flags, "rerank", settings.reranking_enabled_by_default))
    return {
        "search_mode": _flag(flags, "search_mode", settings.search_mode),
        "top_k": int(_flag(flags, "top_k", settings.retrieval_top_k)),
        "rerank": use_rerank,
        "rerank_backend": settings.reranker_backend if use_rerank else None,
        "hyde": bool(_flag(flags, "hyde", settings.hyde_enabled_by_default)),
        "crag": bool(_flag(flags, "enable_crag", settings.crag_enabled_by_default)),
        "self_reflective": bool(_flag(flags, "enable_self_reflective", settings.self_reflective_enabled_by_default)),
    }


#grades the retrieved chunks and swaps in web search results if theyre not relevant enough
def _apply_crag(
    question: str, chunks: list[RetrievedChunk], flags: dict | None
) -> tuple[list[RetrievedChunk], CRAGEvaluation, bool]:
    enable_crag = bool(_flag(flags, "enable_crag", settings.crag_enabled_by_default))
    return crag_pipeline(question, chunks, enable_crag=enable_crag)


#main entry point: checks cache first, otherwise retrieves chunks and generates an answer.
#plain rag only - sql/hybrid intents are routed and answered by the langgraph workflow in
#app/core/graph.py instead, since that's where sql execution is gated behind human approval
def run_rag(question: str, flags: dict | None = None) -> ChatResponse:
    cache_ctx = _cache_context(flags)
    cached = query_cache.get_rag_answer(question, cache_ctx)
    if cached is not None:
        resp = ChatResponse(**cached)
        resp.cache_hit = True
        resp.metadata.cache_hit = True
        return resp

    logger.info(
        "RAG query | mode={} top_k={} rerank={} hyde={} crag={}",
        cache_ctx["search_mode"],
        cache_ctx["top_k"],
        cache_ctx["rerank"],
        cache_ctx["hyde"],
        cache_ctx["crag"],
    )

    #time each stage so it's clear from the logs where a slow query actually spends its time
    #(retrieval+rerank vs CRAG grading vs answer generation), rather than guessing.
    t0 = time.perf_counter()
    chunks = _retrieve(question, flags=flags)
    t_retrieve = time.perf_counter()
    chunks, evaluation, triggered = _apply_crag(question, chunks, flags)
    t_crag = time.perf_counter()
    if triggered:
        logger.info(
            "CRAG fell back to web search | relevance={} label={}",
            evaluation.relevance_score,
            evaluation.relevance_label,
        )
    response = _generate(
        question, chunks, crag_evaluation=evaluation, crag_triggered=triggered, flags=flags
    )
    t_generate = time.perf_counter()

    logger.info(
        "RAG timing (s) | retrieve={:.2f} crag={:.2f} generate={:.2f} total={:.2f}",
        t_retrieve - t0,
        t_crag - t_retrieve,
        t_generate - t_crag,
        t_generate - t0,
    )

    query_cache.set_rag_answer(question, response.model_dump(), cache_ctx)
    return response


#the refusal for off-topic questions, in the same event shape as a real answer
def run_off_topic_stream():
    yield {"type": "token", "text": OFF_TOPIC_REPLY}
    yield {
        "type": "done",
        "answer": OFF_TOPIC_REPLY,
        "sources": [],
        "confidence": 1.0,
        "cache_hit": False,
        "pending_sql": None,
        "metadata": ResponseMetadata(route="off_topic").model_dump(),
    }


#stream a direct conversational reply for greetings / small talk: no retrieval, no CRAG,
#no sources — so the UI shows a clean answer instead of a 0%-confidence "weak answer" nudge
#with a misleading source count. metadata carries full defaults so the trace panel renders.
def run_chitchat_stream(question: str):
    yield {"type": "stage", "stage": "generating"}
    parts: list[str] = []
    for delta in generate_stream(build_chitchat_system_prompt(), question):
        parts.append(delta)
        yield {"type": "token", "text": delta}
    answer = "".join(parts).strip()
    yield {
        "type": "done",
        "answer": answer,
        "sources": [],
        "confidence": 1.0,
        "cache_hit": False,
        "pending_sql": None,
        "metadata": ResponseMetadata(route="chitchat").model_dump(),
    }


#starts the answer in the background and returns (future of the first token, the token stream)
def _start_answer(question: str, chunks: list[RetrievedChunk]):
    prompt = f"{build_spotlighted_context(chunks)}\n\nQuestion: {question}"
    stream = generate_stream(build_streaming_system_prompt(), prompt)
    return background.submit(next, stream, ""), stream


#streaming version of run_rag for the SSE endpoint. instead of returning one ChatResponse,
#it yields a sequence of event dicts the API serialises to the client:
#  {"type":"stage","stage":...}  pipeline progress (retrieving / grading / generating)
#  {"type":"token","text":...}   answer text deltas as the model produces them
#  {"type":"done", ...}          the final structured payload (answer/sources/confidence/meta)
#self-reflection is intentionally skipped here: it reflects *after* generation and may
#regenerate, which can't be expressed as a single forward token stream. it stays on /query.
#reduce_fn keeps only the final event in the trace instead of every streamed token
@traceable(reduce_fn=lambda events: events[-1] if events else None)
def run_rag_stream(question: str, flags: dict | None = None):
    cache_ctx = _cache_context(flags)
    cached = query_cache.get_rag_answer(question, cache_ctx)
    if cached is not None:
        resp = ChatResponse(**cached)
        resp.metadata.cache_hit = True
        #emit the whole cached answer as a single token so it appears instantly in the UI
        yield {"type": "token", "text": resp.answer}
        yield {
            "type": "done",
            "answer": resp.answer,
            "sources": resp.sources,
            "confidence": resp.confidence,
            "cache_hit": True,
            "pending_sql": None,
            "metadata": resp.metadata.model_dump(),
        }
        return

    yield {"type": "stage", "stage": "retrieving"}
    retrieved = chunks = _retrieve(question, flags=flags)
    #most questions pass the relevance check, so start the answer while it runs. nothing is
    #shown until the check passes; if it fails, this answer is dropped and a new one is written
    first_token, stream = _start_answer(question, retrieved)

    enable_crag = bool(_flag(flags, "enable_crag", settings.crag_enabled_by_default))
    evaluation: CRAGEvaluation | None = None
    triggered = False
    if enable_crag:
        yield {"type": "stage", "stage": "grading"}
        chunks, evaluation, triggered = _apply_crag(question, chunks, flags)

    yield {"type": "stage", "stage": "generating"}
    if chunks is not retrieved:
        first_token.add_done_callback(lambda _, dropped=stream: dropped.close())
        first_token, stream = _start_answer(question, chunks)

    parts: list[str] = []
    for delta in itertools.chain([first_token.result()], stream):
        parts.append(delta)
        yield {"type": "token", "text": delta}
    answer = "".join(parts).strip()

    sources = list({c.source for c in chunks})
    #no LLM-reported confidence on the streaming path (we asked for prose, not JSON), so use
    #the CRAG relevance score as the confidence signal when available, else a neutral default.
    confidence = float(evaluation.relevance_score) if evaluation else 0.85
    confidence = max(0.0, min(1.0, confidence))
    metadata = ResponseMetadata(
        route="rag",
        retrieved_chunks=[
            RetrievedChunkPreview(text=c.text, source=c.source, score=c.score) for c in chunks
        ],
        crag_triggered=triggered,
        crag_relevance_score=evaluation.relevance_score if evaluation else None,
    )
    response = ChatResponse(
        answer=answer, sources=sources, confidence=confidence, metadata=metadata
    )
    query_cache.set_rag_answer(question, response.model_dump(), cache_ctx)

    yield {
        "type": "done",
        "answer": answer,
        "sources": sources,
        "confidence": confidence,
        "cache_hit": False,
        "pending_sql": None,
        "metadata": metadata.model_dump(),
    }


#same as run_rag but skips the cache entirely and also returns the retrieved chunks.
#the eval harness uses this since it needs fresh, uncached runs plus the raw contexts for ragas
def run_rag_with_trace_no_cache(
    question: str, flags: dict | None = None
) -> tuple[ChatResponse, list[RetrievedChunk]]:
    chunks = _retrieve(question, flags=flags)
    chunks, evaluation, triggered = _apply_crag(question, chunks, flags)
    response = _generate(
        question, chunks, crag_evaluation=evaluation, crag_triggered=triggered, flags=flags
    )
    return response, chunks
