from __future__ import annotations

import logging
from typing import Any

from langsmith import traceable

from app.config import settings
from app.services.llm_service import openai_client

logger = logging.getLogger(__name__)

#runs on every question, so fail fast instead of using the shared client's 60s timeout
_moderation_client = openai_client.with_options(timeout=5.0, max_retries=1)


def _load_guard() -> Any | None:
    """Try to import llm-guard scanner; return None if unavailable."""
    try:
        from llm_guard import scan_prompt
        return scan_prompt
    except Exception:
        logger.debug("llm-guard not available; input guard will use fallback")
        return None


_SCAN_PROMPT = _load_guard()
_scanners: list[Any] | None = None

def _get_scanners() -> list[Any]:
    """Lazy-build llm-guard input scanner instances from settings."""
    global _scanners
    if _scanners is not None:
        return _scanners

    from llm_guard.input_scanners import PromptInjection, Toxicity, TokenLimit

    _scanners = []
    #the bundled gelectra prompt-injection model false-positives on benign instructional
    #questions and can't be tuned in this llm-guard version, so it's gated behind a setting
    #(default off). Injection is still gated by the regex in app/models.py. See config.py.
    if settings.prompt_injection_scan_enabled:
        _scanners.append(PromptInjection(threshold=settings.prompt_injection_threshold))
    _scanners += [
        Toxicity(threshold=settings.toxicity_threshold),
        TokenLimit(limit=4096),
    ]
    return _scanners


#runs the user's question through all the input scanners, returns whats safe and whats not
@traceable
def scan_input(text: str) -> dict[str, Any]:
    #if llm-guard isnt installed just let everything through, dont block users over a missing dep
    if _SCAN_PROMPT is None:
        return {
            "is_safe": True,
            "failed_checks": [],
            "scores": {},
            "sanitized": text,
        }

    try:
        scanners = _get_scanners()
        sanitized, is_valid = _SCAN_PROMPT(scanners, text)
        failed = [name for name, valid in is_valid.items() if not valid]
        return {
            "is_safe": len(failed) == 0,
            "failed_checks": failed,
            "scores": {},
            "sanitized": str(sanitized),
        }
    except Exception:
        logger.exception("llm-guard scan failed; allowing input")
        return {
            "is_safe": True,
            "failed_checks": [],
            "scores": {},
            "sanitized": text,
        }


#asks openai's moderation model which harm categories the text falls into, empty if none.
#raises openai.OpenAIError when the call fails, so the caller can reject the question
@traceable
def moderate_input(text: str) -> list[str]:
    result = _moderation_client.moderations.create(model="omni-moderation-latest", input=text).results[0]
    if not result.flagged:
        return []
    return [name for name, hit in result.categories.model_dump(by_alias=True).items() if hit] or ["flagged"]


#runs the local scanners, then moderation. the text leaves the app here, so redact pii first.
#the local scanners fail open; moderation errors propagate (see moderate_input)
def check_input_safe(text: str) -> tuple[bool, str | None]:
    result = scan_input(text)
    if not result["is_safe"]:
        checks = ", ".join(result["failed_checks"]) if result["failed_checks"] else "security scan"
        return False, f"Input blocked by {checks}"

    categories = moderate_input(text)
    if categories:
        return False, f"Input blocked by moderation ({', '.join(categories)})"
    return True, None

    