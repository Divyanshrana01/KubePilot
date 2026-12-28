"""The moderation call is the only input check that fails closed, and it sends text to a
third party, so these tests pin both: errors reject, and PII is redacted before the call."""
from types import SimpleNamespace

import openai
import pytest
from fastapi import HTTPException

from app.api import query
from app.security import input_guard


@pytest.fixture
def moderation(monkeypatch):
    """Stub everything around the moderation call; returns a dict to set its outcome."""
    fake = {"flagged": False, "categories": {}, "error": None, "sent": []}

    def create(model, input):
        fake["sent"].append(input)
        if fake["error"]:
            raise fake["error"]
        categories = SimpleNamespace(model_dump=lambda by_alias: fake["categories"])
        return SimpleNamespace(results=[SimpleNamespace(flagged=fake["flagged"], categories=categories)])

    monkeypatch.setattr(input_guard, "_moderation_client", SimpleNamespace(moderations=SimpleNamespace(create=create)))
    monkeypatch.setattr(input_guard, "_SCAN_PROMPT", None)
    monkeypatch.setattr("app.security.content_moderation._SCAN_OUTPUT", None)
    monkeypatch.setattr(query, "is_allowed_user", lambda *a, **k: (True, 1, 0))
    monkeypatch.setattr(query, "check_budget", lambda *a: (True, 100_000))
    return fake


def prepare(question="What is a Pod?"):
    return query._prepare_input(question, SimpleNamespace(id="u"))[0]


def test_clean_question_passes(moderation):
    assert prepare() == "What is a Pod?"
    assert moderation["sent"] == ["What is a Pod?"]


def test_flagged_question_is_rejected_with_its_category(moderation):
    moderation.update(flagged=True, categories={"violence": True, "self-harm": False, "illicit": None})
    with pytest.raises(HTTPException) as exc:
        prepare()
    assert exc.value.status_code == 400
    assert exc.value.detail.endswith("moderation (violence)")


@pytest.mark.parametrize("error", [
    openai.APITimeoutError(request=None),
    openai.APIConnectionError(request=None),
    openai.OpenAIError("no api key"),
])
def test_question_is_rejected_when_moderation_fails(moderation, error):
    moderation["error"] = error
    with pytest.raises(HTTPException) as exc:
        prepare()
    assert exc.value.status_code == 503


def test_pii_is_redacted_before_the_text_leaves_the_app(moderation):
    prepare("Why can jane.doe@example.com not reach the cluster?")
    assert "jane.doe@example.com" not in moderation["sent"][0]
