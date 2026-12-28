"""_flag() falls back to a default on unknown keys, so a misspelt profile key silently
evaluates the wrong pipeline. These tests pin what each profile really runs."""
import pytest

from app.models import QueryRequest, ReflectionResult, RetrievedChunk
from app.services import rag_service
from eval.bench import STEPS
from eval.profiles import PROFILES

ALL = {**PROFILES, **{name: step["flags"] for name, step in STEPS.items()}}


@pytest.fixture
def calls(monkeypatch):
    seen: set[str] = set()
    chunks = [RetrievedChunk(text=f"t{i}", source="s") for i in range(20)]

    def stub(name):
        return lambda *a, **k: (seen.add(name), chunks)[1]

    monkeypatch.setattr(rag_service, "embed_texts", lambda texts: [[0.0]])
    monkeypatch.setattr(rag_service, "search", stub("dense"))
    monkeypatch.setattr(rag_service, "sparse_search", stub("sparse"))
    monkeypatch.setattr(rag_service, "hybrid_search", stub("hybrid"))
    monkeypatch.setattr(rag_service._hyde_retriever, "retrieve", stub("hyde"))
    monkeypatch.setattr(rag_service._reranker, "rerank", stub("rerank"))
    return seen


@pytest.mark.parametrize("name", ALL)
def test_profile_runs_the_stages_it_names(name, calls):
    flags = ALL[name]
    rag_service._retrieve("q", flags)
    assert ("rerank" in calls) == flags["rerank"]
    assert ("hyde" in calls) == flags["hyde"]
    if flags["search_mode"] == "hybrid":
        assert "hybrid" in calls or {"hyde", "sparse"} <= calls


def test_self_rag_searches_again_but_answers_the_original_question(monkeypatch):
    old, new = RetrievedChunk(text="old", source="a"), RetrievedChunk(text="new", source="b")
    searches: list[str] = []
    prompts: list[str] = []
    verdicts = iter([(0.2, True), (0.9, False)])

    def reflect(**_):
        score, retry = next(verdicts)
        return ReflectionResult(reflection_score=score, needs_regeneration=retry,
                                refined_question="refined", reasoning="")

    monkeypatch.setattr(rag_service, "reflect_on_answer", reflect)
    monkeypatch.setattr(rag_service, "_retrieve", lambda q, f: (searches.append(q), [old, new])[1])
    monkeypatch.setattr(rag_service, "generate", lambda system, prompt: (
        prompts.append(prompt), {"text": '{"answer": "x", "sources": [], "confidence": 1.0}'})[1])

    resp = rag_service._generate("original", [old], flags={"enable_self_reflective": True})

    assert searches == ["refined"]
    assert [p.endswith("Question: original") for p in prompts] == [True, True]
    assert [c.text for c in resp.metadata.retrieved_chunks] == ["old", "new"]


def test_users_get_the_benchmarked_setup_and_cannot_change_it(calls):
    # the api takes no retrieval settings: any that an old or hand-made client sends are dropped
    body = QueryRequest(question="What is a pod?", search_mode="dense", enable_hyde=True)
    assert body.model_dump(exclude_none=True) == {"question": "What is a pod?"}

    chunks = rag_service._retrieve(body.question)
    assert calls == {"hybrid", "rerank"}
    assert rag_service._cache_context(None)["search_mode"] == "hybrid"
    assert rag_service._cache_context(None)["crag"] is True
    assert rag_service._cache_context(None)["self_reflective"] is False
    assert chunks
