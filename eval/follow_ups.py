"""Are follow-up questions filled in from the chat, and other questions left alone?

  UPSTASH_REDIS_URL= python -m eval.follow_ups tune        # adjust the prompt against this set
  UPSTASH_REDIS_URL= python -m eval.follow_ups held_out    # then run this one once

A case passes when the filled-in question names what it should (or is unchanged) and is routed correctly.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from app.services import chat_history
from app.services.router_service import classify_intent


def check(case: dict) -> tuple[bool, str, str]:
    question = chat_history.resolve_follow_up(uuid4(), json.dumps(case["chat"]), case["message"])
    intent = classify_intent(question)
    if case.get("same"):
        filled = question == case["message"]
    else:
        filled = all(word in question.lower() for word in case["expect"])
    return filled and intent in case["intent"], question, intent


def main(split: str) -> None:
    cases = json.loads(Path("eval/follow_ups.json").read_text())[split]

    # the chat comes from the case instead of the database, carried in the username
    def load_chat(_id, chat):
        return [{"question": q, "response": {"answer": a}} for q, a in json.loads(chat)]

    with patch.object(chat_history, "load_chat", load_chat), ThreadPoolExecutor(8) as pool:
        results = list(pool.map(check, cases))
    for name, same in (("follow-ups", False), ("new subjects", True)):
        group = [r[0] for r, c in zip(results, cases, strict=True) if bool(c.get("same")) == same]
        print(f"{name}: {sum(group)} of {len(group)} correct")
    for (ok, question, intent), case in zip(results, cases, strict=True):
        if not ok:
            print(f"  {case['message']} -> {question} [{intent}]")


if __name__ == "__main__":
    main(sys.argv[1])
