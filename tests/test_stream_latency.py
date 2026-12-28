"""The stream overlaps steps to answer sooner. These tests pin what must not change because of it:
unchecked drafts stay hidden, blocked questions get an HTTP error, cached values read back at once."""
import asyncio
import json
import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import query
from app.models import CRAGEvaluation, QueryRequest, RetrievedChunk
from app.services import rag_service
from app.services.query_cache_service import QueryCacheService

DOCS = [RetrievedChunk(text="docs passage", source="docs")]
WEB = [RetrievedChunk(text="web passage", source="web")]


@pytest.fixture
def answers(monkeypatch):
    """Each answer repeats which passages it was given; `closed` lists the ones that were stopped."""
    log = SimpleNamespace(started=[], closed=[])

    def generate_stream(system, prompt):
        name = "web" if "web passage" in prompt else "docs"
        log.started.append(name)
        try:
            yield f"{name} "
            yield "answer"
        except GeneratorExit:
            log.closed.append(name)
            raise

    monkeypatch.setattr(rag_service, "generate_stream", generate_stream)
    monkeypatch.setattr(rag_service, "_retrieve", lambda *a, **k: DOCS)
    monkeypatch.setattr(rag_service, "query_cache", SimpleNamespace(
        get_rag_answer=lambda *a: None, set_rag_answer=lambda *a: None))
    return log


def run(monkeypatch, chunks, score):
    evaluation = CRAGEvaluation(relevance_score=score, needs_web_search=chunks is WEB)
    monkeypatch.setattr(rag_service, "_apply_crag", lambda q, c, f: (
        WEB if chunks is WEB else c, evaluation, chunks is WEB))
    events = list(rag_service.run_rag_stream("q"))
    return "".join(e["text"] for e in events if e["type"] == "token"), events[-1]


def test_early_answer_is_used_when_the_passages_pass(monkeypatch, answers):
    shown, done = run(monkeypatch, DOCS, 0.9)
    assert shown == done["answer"] == "docs answer"
    assert answers.started == ["docs"]


def test_early_answer_is_dropped_when_the_app_falls_back_to_the_web(monkeypatch, answers):
    shown, done = run(monkeypatch, WEB, 0.1)
    assert shown == done["answer"] == "web answer"
    assert done["sources"] == ["web"]
    assert answers.closed == ["docs"]


@pytest.fixture
def endpoint(monkeypatch):
    monkeypatch.setattr(query, "is_allowed_user", lambda *a, **k: (True, 1, 0))
    monkeypatch.setattr(query, "check_budget", lambda *a: (True, 100_000))
    monkeypatch.setattr(query, "consume_budget", lambda *a: None)
    monkeypatch.setattr(query, "moderate_and_redact", lambda text: (True, text, None))
    monkeypatch.setattr(query, "embed_texts", lambda texts: [[0.0]])
    monkeypatch.setattr(query, "run_rag_stream", lambda q: iter([{"type": "done", "answer": q}]))
    return lambda question: query.query_stream(QueryRequest(question=question), SimpleNamespace(id="u"))


def test_routing_overlaps_the_safety_check_but_a_blocked_question_gets_a_400(monkeypatch, endpoint):
    routed = threading.Event()
    monkeypatch.setattr(query, "classify_intent", lambda q: (routed.set(), "rag")[1])
    # the guard only answers once routing has started, so this fails if they run one by one
    monkeypatch.setattr(query, "check_input_safe", lambda q: (not routed.wait(5), "violence"))
    with pytest.raises(HTTPException) as exc:
        endpoint("bad question")
    assert (exc.value.status_code, exc.value.detail) == (400, "injection_blocked: violence")


def test_only_the_redacted_question_leaves_the_safety_step(monkeypatch, endpoint):
    seen = []
    monkeypatch.setattr(query, "classify_intent", lambda q: (seen.append(q), "rag")[1])
    monkeypatch.setattr(query, "check_input_safe", lambda q: (seen.append(q), (True, ""))[1])
    response = endpoint("Email jane@example.com about pods")

    async def read():
        return [frame async for frame in response.body_iterator]

    frames = asyncio.run(read())
    assert len(seen) == 2 and not any("jane@example.com" in q for q in seen)
    assert json.loads(frames[-1][6:])["type"] == "done"


class FakeRedis:
    def __init__(self, fail=False):
        self.data, self.fail, self.release = {}, fail, threading.Event()
        self.finished = threading.Event()

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ex):
        self.release.wait(5)
        if self.fail:
            raise ConnectionError
        self.data[key] = value


@pytest.mark.parametrize("fail", [False, True])
def test_cached_value_reads_back_before_during_and_after_the_redis_write(monkeypatch, fail):
    cache, redis = QueryCacheService(), FakeRedis(fail)
    cache._redis_client = redis
    jobs = []
    monkeypatch.setattr("app.services.query_cache_service.background",
                        SimpleNamespace(submit=lambda *job: jobs.append(job)))
    cache.set_intent("q", "rag")
    assert redis.data == {} and cache.get_intent("q") == "rag"  # still being written

    redis.release.set()
    for write, *args in jobs:
        write(*args)
    assert cache._pending == {}
    assert cache.get_intent("q") == "rag"
    assert bool(cache._memory_store) is fail  # a failed write falls back to memory
