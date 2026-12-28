"""Does generated SQL give the right answer, and is it withheld when the database can't answer?

  UPSTASH_REDIS_URL= python -m eval.sql_check tune        # adjust the prompt against this set
  UPSTASH_REDIS_URL= python -m eval.sql_check held_out    # then run this one once

Needs the seeded operations database. The first row of the generated query must contain the value
that a hand-checked query returns. Where "answer" is null, no query may be written.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.services.sql_service import SQLService

service = SQLService()


def _same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 0.51  # the model may round
    return a == b


def check(case: dict) -> tuple[bool, str]:
    result = service.generate_sql(case["question"])
    if case["answer"] is None:
        return not result["sql"], result["sql"] or result["explanation"]
    if not result["sql"]:
        return False, f"refused: {result['explanation']}"
    try:
        rows = service.execute_sql(result["sql"])
    except Exception as exc:
        return False, f"{exc} {result['sql']}"
    expected = next(iter(service.execute_sql(case["answer"])[0].values()))
    return bool(rows) and any(_same(v, expected) for v in rows[0].values()), f"wanted {expected}, got {rows[:1]} {result['sql']}"


def main(split: str) -> None:
    cases = json.loads(Path("eval/sql_questions.json").read_text())[split]
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(check, cases))
    for name, answerable in (("answered correctly", True), ("withheld when not recorded", False)):
        group = [r[0] for r, c in zip(results, cases, strict=True) if (c["answer"] is not None) == answerable]
        print(f"{name}: {sum(group)} of {len(group)}")
    for (ok, detail), case in zip(results, cases, strict=True):
        if not ok:
            print(f"  {case['question']}\n    {detail}")


if __name__ == "__main__":
    main(sys.argv[1])
