"""Off-topic questions never reach search or an answer model, and saved chats stay with their owner."""
import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import psycopg2
import pytest

from app.api import query
from app.config import settings
from app.core import graph as graph_module
from app.models import QueryRequest
from app.services import chat_history, router_service, sql_service
from app.services.router_service import OFF_TOPIC_REPLY


@pytest.fixture
def ask(monkeypatch):
    monkeypatch.setattr(query, "is_allowed_user", lambda *a, **k: (True, 1, 0))
    monkeypatch.setattr(query, "check_budget", lambda *a: (True, 100_000))
    monkeypatch.setattr(query, "consume_budget", lambda *a: None)
    monkeypatch.setattr(query, "check_input_safe", lambda q: (True, ""))
    monkeypatch.setattr(query, "embed_texts", lambda texts: [[0.0]])

    def run(question, intent, chat_id=None):
        monkeypatch.setattr(query, "classify_intent", intent if callable(intent) else lambda q: intent)
        response = query.query_stream(QueryRequest(question=question, chat_id=chat_id), SimpleNamespace(id="u"))

        async def read():
            return [json.loads(frame[6:]) async for frame in response.body_iterator]

        return asyncio.run(read())

    return run


def test_off_topic_gets_the_fixed_reply_without_search_or_a_model(monkeypatch, ask):
    def forbidden(*a, **k):
        raise AssertionError("an off-topic question must stop at the router")

    for name in ("run_rag_stream", "run_chitchat_stream"):
        monkeypatch.setattr(query, name, forbidden)
    monkeypatch.setattr(query.graph, "invoke", forbidden)
    done = ask("Who won the World Cup?", "off_topic")[-1]
    assert done["answer"] == OFF_TOPIC_REPLY
    assert (done["sources"], done["metadata"]["route"]) == ([], "off_topic")


@pytest.mark.parametrize("reply", ['{"intent": "general"}', "{}", "not json"])
def test_a_bad_classification_is_an_error_not_a_free_pass(monkeypatch, reply):
    monkeypatch.setattr(router_service, "query_cache", SimpleNamespace(get_intent=lambda q: None))
    monkeypatch.setattr(router_service, "generate_with_json", lambda **k: {"text": reply})
    with pytest.raises(ValueError):
        router_service.classify_intent("deployment of troops")


def test_history_gets_the_redacted_question_and_a_title_after_the_answer(monkeypatch, ask):
    saved = []
    monkeypatch.setattr(query, "save_turn", lambda *a: saved.append(a))
    monkeypatch.setattr(query, "update_title", lambda *a: "Pod restarts")
    monkeypatch.setattr(query, "run_rag_stream", lambda q: iter([{"type": "done", "answer": "a"}]))
    events = ask("jane@example.com asks why pods restart", "rag", chat_id := uuid4())
    assert [e["type"] for e in events[-2:]] == ["done", "title"]
    assert saved[0][:2] == (chat_id, "u")
    assert "jane@example.com" not in saved[0][2]


def test_an_answer_survives_a_history_failure(monkeypatch, ask):
    def broken(*a, **k):
        raise psycopg2.OperationalError

    monkeypatch.setattr(chat_history.psycopg2, "connect", broken)
    monkeypatch.setattr(query, "run_rag_stream", lambda q: iter([{"type": "done", "answer": "a"}]))
    assert ask("why do pods restart", "rag", uuid4())[-1]["answer"] == "a"


def test_a_follow_up_is_filled_in_before_the_scope_check_and_the_search(monkeypatch, ask):
    searched, saved = [], []
    monkeypatch.setattr(query, "resolve_follow_up", lambda chat_id, user, q: "How do I read Pod logs?")
    monkeypatch.setattr(query, "save_turn", lambda *a: saved.append(a))
    monkeypatch.setattr(query, "update_title", lambda *a: None)
    monkeypatch.setattr(query, "run_rag_stream", lambda q: searched.append(q) or iter(
        [{"type": "done", "answer": "a", "metadata": {}}]))
    routed = []
    done = ask("how do I see its logs?", lambda q: routed.append(q) or "rag", uuid4())[-1]
    assert searched == ["How do I read Pod logs?"]
    assert routed[-1] == "How do I read Pod logs?"
    assert done["metadata"]["refined_question"] == "How do I read Pod logs?"
    assert saved[0][2] == "how do I see its logs?"


def test_a_filled_in_follow_up_can_still_be_refused(monkeypatch, ask):
    monkeypatch.setattr(query, "resolve_follow_up", lambda *a: "Who won the World Cup in 2018?")
    monkeypatch.setattr(query, "save_turn", lambda *a: None)
    monkeypatch.setattr(query, "update_title", lambda *a: None)
    done = ask("and in 2018?", lambda q: "off_topic" if "World Cup" in q else "rag", uuid4())[-1]
    assert done["answer"] == OFF_TOPIC_REPLY


@pytest.mark.parametrize("reply", ['{"points_to": null, "question": "changed"}', '{"question": "changed"}', "not json"])
def test_a_question_that_stands_alone_is_not_reworded(monkeypatch, reply):
    monkeypatch.setattr(chat_history, "load_chat", lambda *a: [{"question": "q", "response": {"answer": "a"}}])
    monkeypatch.setattr(chat_history, "generate_with_json", lambda *a, **k: {"text": reply})
    assert chat_history.resolve_follow_up(uuid4(), "u", "What is a pod?") == "What is a pod?"


def test_sql_is_not_offered_when_the_database_cannot_answer(monkeypatch):
    monkeypatch.setattr(graph_module, "classify_intent", lambda q: "sql")
    monkeypatch.setattr(graph_module.sql_service, "generate_sql", lambda q: {"sql": "", "explanation": "Not recorded."})
    result = graph_module.graph.invoke({"question": "q"}, config={"configurable": {"thread_id": str(uuid4())}})
    assert "__interrupt__" not in result
    assert (result["final_answer"], result["sources"]) == ("Not recorded.", [])


@pytest.fixture
def users():
    """Two throwaway accounts in the local database. Skipped when it isn't running."""
    try:
        conn = psycopg2.connect(settings.database_url, connect_timeout=2)
    except psycopg2.OperationalError:
        pytest.skip("needs the local Postgres")
    with conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('chat_turns')")
        if cur.fetchone()[0] is None:
            pytest.skip("this database has no seed/migrations/004_chat_history.sql yet")
    names = [f"test-{uuid4()}" for _ in range(2)]
    with conn, conn.cursor() as cur:
        for name in names:
            cur.execute("INSERT INTO users (username, password_hash) VALUES (%s, 'x')", (name,))
    yield names
    with conn, conn.cursor() as cur:
        cur.execute("DELETE FROM users WHERE username = ANY(%s)", (names,))
    conn.close()


def test_a_chat_id_does_not_open_or_change_someone_elses_chat(users):
    owner, other = users
    chat_id = uuid4()
    pending = {"answer": "", "pending_sql": {"query_id": "q1"}}
    chat_history.save_turn(chat_id, owner, "mine", pending)

    chat_history.save_turn(chat_id, other, "intruder", {"answer": "x"})
    chat_history.save_sql_decision("q1", other, {"answer": "tampered"})
    assert chat_history.load_chat(chat_id, other) == []
    assert chat_history.list_chats(other) == []
    assert [(t["question"], t["response"]) for t in chat_history.load_chat(chat_id, owner)] == [("mine", pending)]

    assert not chat_history.rename_chat(chat_id, other, "x")
    assert not chat_history.delete_chat(chat_id, other)

    chat_history.save_sql_decision("q1", owner, {"answer": "15"})
    assert chat_history.load_chat(chat_id, owner)[0]["response"] == {"answer": "15"}


def test_a_users_own_title_is_kept_and_a_deleted_chat_is_gone(users, monkeypatch):
    owner, _ = users
    chat_id = uuid4()
    monkeypatch.setattr(chat_history, "generate_with_json", lambda *a: {"text": '{"title": "Automatic"}'})
    chat_history.save_turn(chat_id, owner, "q", {"answer": "a"})
    assert chat_history.update_title(chat_id, owner) == "Automatic"

    assert chat_history.rename_chat(chat_id, owner, "My title")
    assert chat_history.update_title(chat_id, owner) is None
    assert [c["title"] for c in chat_history.list_chats(owner)] == ["My title"]

    assert chat_history.delete_chat(chat_id, owner)
    assert chat_history.list_chats(owner) == chat_history.load_chat(chat_id, owner) == []


def test_generated_sql_cannot_read_accounts_or_chats(users, monkeypatch):
    service = sql_service.SQLService()
    monkeypatch.setattr(sql_service, "query_cache", SimpleNamespace(
        get_sql_result=lambda sql: None, set_sql_result=lambda sql, rows: None))
    assert service.execute_sql("SELECT count(*) AS n FROM incidents")[0]["n"] > 0
    schema = service._build_schema_context()
    assert "incidents" in schema and "password_hash" not in schema and "chat" not in schema
    for sql in ("SELECT * FROM users", "SELECT * FROM chat_turns", "SELECT * FROM checkpoints",
                "SELECT query_to_xml('select * from us' || 'ers', true, false, '')",
                "SELECT set_config('role', 'postgres', false); SELECT * FROM users"):
        with pytest.raises(psycopg2.Error):
            service.execute_sql(sql)
