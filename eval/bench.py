"""Step-by-step RAG ablation: naive baseline first, then one technique at a time.

  python -m eval.bench retrieval --split dev          # Hit/Recall/MRR/nDCG per step
  python -m eval.bench answers --split dev --steps 0-naive,3c-voyage   # + generation + RAGAS

Retrieval is scored against pooled labels (eval/qrels.json): every chunk any step puts in its
top 10 is graded once by an LLM and reused, so all steps share the same yardstick.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean, median

from voyageai.error import RateLimitError

from app.config import settings
from app.models import RetrievedChunk
from app.services import rag_service, reranking, vector_store
from app.services.llm_service import generate_with_json
from app.services.query_cache_service import query_cache

QUESTIONS = Path("eval/bench_questions.json")
QRELS = Path("eval/qrels.json")
OUT = Path("eval/results/bench")
JUDGE_MODEL = "gpt-4o"
PLAIN, HEADINGS = "documents_plain", "documents_headings"
MINILM, BGE = "cross-encoder/ms-marco-MiniLM-L-6-v2", "BAAI/bge-reranker-v2-m3"
VOYAGE_25, VOYAGE_3 = "rerank-2.5", "rerank-3"

OFF = {"search_mode": "dense", "rerank": False, "hyde": False,
       "enable_crag": False, "enable_self_reflective": False}


def _step(collection: str, reranker: str = MINILM, reuse: str | None = None, **flags) -> dict:
    return {"collection": collection, "reranker": reranker, "reuse": reuse,
            "flags": {**OFF, **flags}}


#each step keeps only what earned its place in the steps before it (see README)
STEPS: dict[str, dict] = {
    "0-naive": _step(PLAIN),
    "1-headings": _step(HEADINGS),
    "2-hybrid": _step(PLAIN, search_mode="hybrid"),
    "3a-minilm": _step(PLAIN, search_mode="hybrid", rerank=True),
    "3b-bge": _step(PLAIN, BGE, search_mode="hybrid", rerank=True),
    "3c-voyage": _step(PLAIN, VOYAGE_25, search_mode="hybrid", rerank=True),
    "3e-voyage-rerank-3": _step(PLAIN, VOYAGE_3, search_mode="hybrid", rerank=True),
    "3d-dense-voyage": _step(PLAIN, VOYAGE_25, rerank=True),
    "4-hyde": _step(PLAIN, VOYAGE_25, search_mode="hybrid", rerank=True, hyde=True),
    #crag and self-rag only act after retrieval, so they reuse step 3c's stored chunks
    "5-crag": _step(PLAIN, VOYAGE_25, "3c-voyage", search_mode="hybrid", rerank=True,
                    enable_crag=True),
    "6b-self-rag-reretrieve": _step(PLAIN, VOYAGE_25, "3c-voyage", search_mode="hybrid", rerank=True,
                        enable_self_reflective=True),
}


def activate(step: dict) -> None:
    """Point the real pipeline at this step's collection and reranker."""
    if settings.qdrant_collection_name != step["collection"]:
        settings.qdrant_collection_name = step["collection"]
        vector_store.invalidate_sparse_index()
    reranker = rag_service._reranker
    if step["reranker"] in (VOYAGE_25, VOYAGE_3):
        reranker.backend, settings.voyage_model = "voyage", step["reranker"]
    else:
        reranker.backend = "local"
    if reranker.backend == "local" and settings.reranker_model != step["reranker"]:
        settings.reranker_model = step["reranker"]
        reranker._local_model = None
    reranker.rerank = _strict_rerank


#production falls back to the unreranked order when the reranker errors. here that would
#silently score the wrong pipeline, so retry until it works or crash.
def _strict_rerank(query: str, chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
    reranker = rag_service._reranker
    if reranker.backend == "local":
        return reranker._rerank_local(query, chunks, top_k)
    reranking._voyage_rate_limiter._min_interval = 63.0 / settings.voyage_rerank_rpm  # 5% spare: exactly 3/min still trips a 3 rpm cap
    for _ in range(4):
        try:
            return reranker._rerank_voyage(query, chunks, top_k)
        except RateLimitError:
            time.sleep(30)
    return reranker._rerank_voyage(query, chunks, top_k)


#the headings collection stores "headings\nchunk"; map back to the plain chunk so the same
#passage gets the same label whichever collection it came from
def load_canonical() -> dict[str, list[str]]:
    points, _ = vector_store.get_client().scroll(PLAIN, limit=100_000, with_payload=True)
    by_source: dict[str, list[str]] = {}
    for p in points:
        by_source.setdefault(p.payload["source"], []).append(p.payload["text"])
    return by_source


def canonical(chunk: RetrievedChunk, by_source: dict[str, list[str]]) -> str:
    matches = [t for t in by_source[chunk.source] if chunk.text.endswith(t)]
    return max(matches, key=len)


def key(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:12]


_JUDGE = """Question: {question}
Reference answer: {reference}

Grade each numbered Kubernetes documentation passage:
2 = on its own it contains the information needed to answer the question correctly
1 = same specific topic and partly useful, but not enough to answer
0 = does not help answer this question, even if it shares keywords

{passages}

JSON: {{"grades": {{"1": int, "2": int, ...}}}} with one entry per passage."""


def judge(q: dict, texts: list[str]) -> dict[str, int]:
    grades: dict[str, int] = {}
    for i in range(0, len(texts), 10):
        batch = texts[i:i + 10]
        passages = "\n\n".join(f"[{n}] {t}" for n, t in enumerate(batch, 1))
        raw = generate_with_json(
            "You are a strict search relevance assessor.",
            _JUDGE.format(question=q["question"], reference=q["reference"], passages=passages),
            model=JUDGE_MODEL,
        )["text"]
        got = json.loads(raw)["grades"]
        for n, t in enumerate(batch, 1):
            grades[key(t)] = int(got[str(n)])  # KeyError = judge skipped one; fail loudly
    return grades


def score(ranked: list[int], all_grades: list[int]) -> dict[str, float]:
    """ranked: grades of the retrieved chunks in order. all_grades: every label in the pool."""
    dcg = lambda gs: sum((2**g - 1) / math.log2(i + 2) for i, g in enumerate(gs))  # noqa: E731
    total = sum(g == 2 for g in all_grades)
    first = next((i for i, g in enumerate(ranked[:10], 1) if g == 2), None)
    return {
        "hit@5": float(2 in ranked[:5]),
        "recall@5": sum(g == 2 for g in ranked[:5]) / min(5, total),
        "mrr@10": 1 / first if first else 0.0,
        "ndcg@5": dcg(ranked[:5]) / dcg(sorted(all_grades, reverse=True)[:5]),
    }


def bootstrap_diff(a: list[float], b: list[float], n: int = 10_000) -> tuple[float, float]:
    """95% CI of mean(b - a), resampling questions (paired)."""
    rng, d = random.Random(0), [y - x for x, y in zip(a, b, strict=True)]
    means = sorted(mean(rng.choices(d, k=len(d))) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n)]


def retrieval(questions: list[dict], names: list[str], split: str) -> None:
    by_source = load_canonical()
    runs: dict[str, dict] = {}
    for name in names:
        path = OUT / f"{split}_{name}.json"
        run = json.loads(path.read_text()) if path.exists() else {"ranked": {}, "latency": {}}
        runs[name] = run
        todo = [q for q in questions if q["id"] not in run["ranked"]]
        if not todo:
            continue
        activate(STEPS[name])
        flags = {**STEPS[name]["flags"], "top_k": 10}
        rag_service._retrieve(todo[0]["question"], flags)  # warm models/index untimed
        query_cache._memory_store.clear()  # else later steps reuse this step's embeddings
        path.parent.mkdir(parents=True, exist_ok=True)
        for q in todo:
            t0 = time.perf_counter()
            chunks = rag_service._retrieve(q["question"], flags)
            run["latency"][q["id"]] = time.perf_counter() - t0
            run["ranked"][q["id"]] = [canonical(c, by_source) for c in chunks]
            path.write_text(json.dumps(run))  # resumable: voyage steps take ~20 min
        print("retrieved", name, flush=True)

    qrels = json.loads(QRELS.read_text()) if QRELS.exists() else {}

    def fill(q: dict) -> None:
        known = qrels.setdefault(q["id"], {})
        pool = {t for r in runs.values() for t in r["ranked"][q["id"]] if key(t) not in known}
        known.update(judge(q, sorted(pool)))

    with ThreadPoolExecutor(8) as ex:
        list(ex.map(fill, questions))
    QRELS.write_text(json.dumps(qrels, indent=0, sort_keys=True))

    usable = [q for q in questions if 2 in qrels[q["id"]].values()]
    print(f"\n{split}: {len(usable)} questions scored, "
          f"{len(questions) - len(usable)} dropped (no answering passage in the pool)")
    table = {
        name: [score([qrels[q["id"]][key(t)] for t in run["ranked"][q["id"]]],
                     list(qrels[q["id"]].values())) for q in usable]
        for name, run in runs.items()
    }
    print("| step | Hit@5 | Recall@5 | MRR@10 | nDCG@5 | nDCG@5 vs first (95% CI) | p50 s |")
    print("|---|---|---|---|---|---|---|")
    base = [s["ndcg@5"] for s in table[names[0]]]
    for name, rows in table.items():
        cur = [s["ndcg@5"] for s in rows]
        lo, hi = bootstrap_diff(base, cur)
        cells = [f"{mean(r[m] for r in rows):.3f}" for m in rows[0]]
        print(f"| {name} | {' | '.join(cells)} | {mean(cur) - mean(base):+.3f} "
              f"[{lo:+.3f}, {hi:+.3f}] | {median(runs[name]['latency'].values()):.2f} |")


def answers(questions: list[dict], names: list[str], split: str) -> None:
    """Generate from the chunks `retrieval` stored for each step, then score with RAGAS."""
    from eval.ragas_adapter import run as run_ragas
    from eval.reporting import METRIC_KEYS

    source_of = {t: s for s, texts in load_canonical().items() for t in texts}

    def answer(q: dict, step: dict, texts: list[str]) -> dict:
        chunks = [RetrievedChunk(text=t, source=source_of[t]) for t in texts[:5]]
        t0 = time.perf_counter()
        chunks, grade, triggered = rag_service._apply_crag(q["question"], chunks, step["flags"])
        resp = rag_service._generate(q["question"], chunks, grade, triggered, step["flags"])
        return {
            "id": q["id"], "question": q["question"], "ground_truth": q["reference"],
            #from the response, not `chunks`: self-rag may have retrieved more
            "answer": resp.answer,
            "contexts": [c.text for c in resp.metadata.retrieved_chunks],
            "latency": time.perf_counter() - t0, "crag_triggered": triggered,
            "reflections": resp.metadata.reflection_iterations,
        }

    for name in names:
        step, path = STEPS[name], OUT / f"{split}_{name}_answers.json"
        if not path.exists():
            activate(step)  # self-rag retrieves again
            stored = json.loads((OUT / f"{split}_{step['reuse'] or name}.json").read_text())
            with ThreadPoolExecutor(4) as ex:
                rows = list(ex.map(lambda q: answer(q, step, stored["ranked"][q["id"]]), questions))
            for row, m in zip(rows, run_ragas(rows), strict=True):
                row["ragas"] = {k: m[k] for k in METRIC_KEYS}
            path.write_text(json.dumps(rows, indent=1))
        rows = json.loads(path.read_text())
        cells = []
        for k in METRIC_KEYS:
            vals = [r["ragas"][k] for r in rows if not math.isnan(r["ragas"][k])]
            cells.append(f"{mean(vals):.3f} ({len(vals)})")
        print(f"| {name} | {' | '.join(cells)} | {median(r['latency'] for r in rows):.1f} | "
              f"crag={sum(r['crag_triggered'] for r in rows)} "
              f"reflect={sum(r['reflections'] > 0 for r in rows)} |", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["retrieval", "answers"])
    ap.add_argument("--split", choices=["dev", "test", "oos"], default="dev")
    ap.add_argument("--steps", required=True, help="comma-separated, first one is the baseline")
    args = ap.parse_args()
    questions = [q for q in json.loads(QUESTIONS.read_text()) if q["split"] == args.split]
    {"retrieval": retrieval, "answers": answers}[args.what](
        questions, args.steps.split(","), args.split)


if __name__ == "__main__":
    # hand-checked: answering chunk at rank 2, one of two found
    s = score([0, 2, 1], [2, 2, 1, 0])
    assert s["hit@5"] == 1 and s["recall@5"] == 0.5 and s["mrr@10"] == 0.5 and 0 < s["ndcg@5"] < 1
    assert score([2, 2, 1], [2, 2, 1])["ndcg@5"] == 1
    main()
