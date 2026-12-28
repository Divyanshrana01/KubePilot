"""Does the router refuse off-topic questions without refusing real ones?

  UPSTASH_REDIS_URL= python -m eval.scope tune        # adjust the prompt against this set
  UPSTASH_REDIS_URL= python -m eval.scope held_out    # then run this one once

The empty Redis URL keeps saved intents out of the result.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.services.router_service import classify_intent

ALLOWED = {"off_topic": {"off_topic"}, "greeting": {"chitchat"}, "in_scope": {"rag", "sql", "hybrid"}}


def main(split: str) -> None:
    groups = json.loads(Path("eval/scope_questions.json").read_text())[split]
    bench = json.loads(Path("eval/bench_questions.json").read_text())
    bench_split = {"tune": "dev", "held_out": "test"}[split]
    groups["in_scope"] += [q["question"] for q in bench if q["split"] == bench_split]

    with ThreadPoolExecutor(8) as pool:
        for group, questions in groups.items():
            intents = list(pool.map(classify_intent, questions))
            wrong = [(q, i) for q, i in zip(questions, intents, strict=True) if i not in ALLOWED[group]]
            print(f"{group}: {len(questions) - len(wrong)} of {len(questions)} correct")
            for question, intent in wrong:
                print(f"  {intent}: {question}")


if __name__ == "__main__":
    main(sys.argv[1])
