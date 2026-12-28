import json
import uuid
from collections.abc import Callable
from concurrent.futures import Future, wait
from itertools import chain

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from langgraph.types import Command
from langsmith import get_current_run_tree, traceable
from loguru import logger
from openai import OpenAIError

from app.config import settings
from app.core.graph import graph
from app.middleware.auth import User, get_current_user
from app.middleware.rate_limiter import is_allowed_user
from app.models import ChatResponse, PendingSQLBlock, QueryRequest, SQLApprovalRequest
from app.security.content_moderation import moderate_and_redact, redact_pii
from app.security.input_guard import check_input_safe
from app.security.input_restructuring import count_tokens, restructure_input
from app.security.token_budget import check_budget, consume_budget
from app.services.background import background
from app.services.chat_history import resolve_follow_up, save_sql_decision, save_turn, update_title
from app.services.embedding_service import embed_texts
from app.services.rag_service import run_chitchat_stream, run_off_topic_stream, run_rag_stream
from app.services.router_service import classify_intent

router = APIRouter(tags=["query"])


#rough total-token estimate for the budget check: the question itself plus headroom for the reply
def _estimate_tokens(question: str) -> int:
    return count_tokens(question) + settings.reserved_output_tokens


#runs the input-side safety pipeline shared by /query and /query/stream: per-user rate limit,
#daily token budget, input restructuring, PII redaction, and the input guard. Raises the right
#HTTPException on any block/limit; returns the cleaned question plus the estimated token spend
#so the caller can consume the budget once an answer is actually produced.
#on_redacted is called with the cleaned question just before the guard, for work that can overlap it.
#the question still holds personal data here, so its trace must not record the input
@traceable(name="safety_checks", process_inputs=lambda _: {})
def _prepare_input(
    question: str, user: User, on_redacted: Callable[[str], None] | None = None
) -> tuple[str, int]:
    allowed, _, _ = is_allowed_user(
        user.id,
        limit=settings.rate_limit_requests,
        window_seconds=settings.rate_limit_time_window_seconds,
    )
    if not allowed:
        raise HTTPException(status_code=429, detail="Rate limit exceeded")

    estimated = _estimate_tokens(question)
    ok, remaining = check_budget(user.id, estimated)
    if not ok:
        raise HTTPException(
            status_code=429,
            detail=(
                f"You have {remaining} tokens remaining today; "
                f"this request estimated to use {estimated}."
            ),
        )

    restructured, _method = restructure_input(question)

    #redact before the guard: its moderation check sends the text to openai
    moderated_in = redact_pii(restructured)
    if on_redacted:
        on_redacted(moderated_in)

    try:
        guard_allowed, guard_reason = check_input_safe(moderated_in)
    except OpenAIError as exc:
        #fail closed: answers need openai too, so letting the question through gains little
        logger.exception("input moderation failed; rejecting the question")
        raise HTTPException(
            status_code=503, detail="Safety check unavailable, please try again shortly."
        ) from exc
    if not guard_allowed:
        raise HTTPException(status_code=400, detail=f"injection_blocked: {guard_reason}")

    return moderated_in, estimated


#turns a graph-run's final state into the response shape the api returns.
#shared by both /query and /query/approve since they both end up reading the same state
def _response_from_state(result: dict, thread_id: str) -> ChatResponse:
    if "__interrupt__" in result:
        #graph paused to ask a human to approve a generated sql query before running it
        intr = result["__interrupt__"][0].value
        return ChatResponse(
            answer="",
            sources=[],
            confidence=0.0,
            pending_sql=PendingSQLBlock(
                sql=intr.get("sql", ""),
                query_id=thread_id,
                explanation=intr.get("explanation", ""),
            ),
        )

    return ChatResponse(
        answer=result.get("final_answer", ""),
        sources=result.get("sources", []),
        confidence=result.get("confidence", 0.0),
        cache_hit=result.get("cache_hit", False),
        metadata=result.get("metadata", {}),
    )


#main endpoint the ui calls to ask a question. runs the safety pipeline first (rate
#limit, token budget, input restructuring/guard/moderation), then the rag/sql graph,
#which itself pauses for human approval before running any generated sql
#NOTE: this is a sync `def` (not `async def`) on purpose. The whole pipeline below is
#blocking work — llm-guard CPU model scans, the sync OpenAI client, graph.invoke, Postgres
#checkpoint writes. FastAPI runs sync path operations in its threadpool, so one slow request
#no longer blocks the event loop (and every other in-flight request) the way an `async def`
#doing blocking work would.
@router.post("/query", response_model=ChatResponse)
def query(
    body: QueryRequest,
    user: User = Depends(get_current_user),
) -> ChatResponse:
    #rate limit, token budget, input restructuring, PII redaction, input guard
    moderated_in, estimated = _prepare_input(body.question, user)

    thread_id = str(uuid.uuid4())
    result = graph.invoke(
        {"question": moderated_in, "user_id": user.id},
        config={"configurable": {"thread_id": thread_id}},
    )

    response = _response_from_state(result, thread_id)

    #sql approval is still pending - nothing was generated yet, so there's nothing to
    #moderate or charge for. the budget/moderation steps below run once an answer exists
    if response.pending_sql is not None:
        return response

    #layer: redact pii from the answer before it goes out
    out_allowed, redacted, _ = moderate_and_redact(response.answer)
    if not out_allowed:
        raise HTTPException(status_code=500, detail="output_blocked")
    response.answer = redacted

    #only charge the budget once the request actually produced an answer
    consume_budget(user.id, estimated)

    return response


#serialize one event dict as a Server-Sent Events frame
def _sse(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"


#keeps the final answer in the trace, not every streamed token or the chat title after it
def _traced_output(events: list[str]) -> str | None:
    return next((e for e in reversed(events) if '"type": "done"' in e), events[-1] if events else None)


#streaming counterpart of /query. Returns text/event-stream so the UI can show pipeline
#progress (retrieving -> grading -> generating) and the answer token-by-token instead of
#staring at a spinner for the whole multi-stage pipeline. The input safety pipeline runs
#synchronously up front (so a block still returns a normal HTTP error before streaming
#starts); only the RAG answer path streams. SQL/hybrid intents need human approval, which
#can't be a single forward stream, so they're emitted as one terminal `done` event carrying
#the pending_sql block — the client then approves via the existing /query/sql/execute.
@router.post("/query/stream")
def query_stream(
    body: QueryRequest,
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    jobs: dict[str, Future] = {}

    #embed_texts caches the embedding; if it fails here, the search makes the call itself
    def start_routing(question: str) -> None:
        jobs["intent"] = background.submit(classify_intent, question)
        jobs["embedding"] = background.submit(embed_texts, [question])

    #these only need the redacted question, so they run while the guard checks it. their results
    #are not used unless it passes
    def start_jobs(question: str) -> None:
        start_routing(question)
        if body.chat_id:
            jobs["resolved"] = background.submit(resolve_follow_up, body.chat_id, user.id, question)

    #one event stream per kind of question, all ending in a "done" event. refined is the
    #filled-in version of a follow-up, or None
    def answer_events(question: str, refined: str | None):
        intent = jobs["intent"].result()

        #not kubernetes or the team's operations: a fixed reply, with no search or llm answer
        if intent == "off_topic":
            yield from run_off_topic_stream()
            return

        #greetings / small talk: stream a direct reply, skip retrieval entirely
        if intent == "chitchat":
            yield from run_chitchat_stream(question)
            return

        if intent == "rag":
            wait([jobs["embedding"]])
            yield from run_rag_stream(question)
            return

        #sql / hybrid: run the graph to either the approval interrupt or a final answer
        thread_id = str(uuid.uuid4())
        result = graph.invoke(
            {"question": question, "user_id": user.id, "refined_question": refined},
            config={"configurable": {"thread_id": thread_id}},
        )
        yield {"type": "done", **_response_from_state(result, thread_id).model_dump()}

    #the raw question holds personal data, so the trace records the redacted one instead
    @traceable(name="answer_question", process_inputs=lambda _: {}, reduce_fn=_traced_output)
    def event_gen(raw_question: str):
        question, estimated = _prepare_input(raw_question, user, start_jobs)
        if run := get_current_run_tree():
            run.inputs = {"question": question}
        yield _sse({"type": "stage", "stage": "routing"})
        try:
            #a question that stands on its own keeps the routing already under way
            resolved = jobs["resolved"].result() if "resolved" in jobs else question
            refined = resolved if resolved != question else None
            if refined:
                start_routing(refined)
            for ev in answer_events(resolved, refined):
                if ev["type"] == "done":
                    if refined:
                        ev["metadata"]["refined_question"] = refined
                    #redact PII from the assembled answer before the final payload
                    _allowed, redacted, _ = moderate_and_redact(ev["answer"])
                    ev = {**ev, "answer": redacted}
                    if body.chat_id:
                        #saved before it is sent, so closing the page can't lose it
                        save_turn(body.chat_id, user.id, question, ev)
                yield _sse(ev)
            #sql waiting for approval has no answer yet, so it isn't charged
            if not ev.get("pending_sql"):
                consume_budget(user.id, estimated)
        except Exception as exc:
            logger.exception("streaming query failed")
            yield _sse({"type": "error", "detail": str(exc)})
            return

        #after the answer, so nobody waits for it
        if body.chat_id and (title := update_title(body.chat_id, user.id)):
            yield _sse({"type": "title", "title": title})

    events = event_gen(body.question)
    #runs the safety checks now, so a blocked question gets a normal HTTP error, not a stream
    first = next(events)
    return StreamingResponse(
        chain([first], events),
        media_type="text/event-stream",
        #disable proxy/browser buffering so events flush as they're produced
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


#called after the ui shows the user a pending_sql block and they approve/reject it.
#resumes the graph run that's paused at request_sql_approval in app/core/graph.py.
#path must stay /query/sql/execute - the streamlit ui posts there (scripts/streamlit_app.py)
@router.post("/query/sql/execute", response_model=ChatResponse)
def approve_query(
    body: SQLApprovalRequest,
    user: User = Depends(get_current_user),
) -> ChatResponse:
    config = {"configurable": {"thread_id": body.query_id}}

    if graph.get_state(config).values == {}:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No pending query found for this query_id",
        )

    result = graph.invoke(Command(resume={"approved": body.approved}), config=config)
    response = _response_from_state(result, body.query_id)

    if response.pending_sql is None:
        out_allowed, redacted, _ = moderate_and_redact(response.answer)
        if not out_allowed:
            raise HTTPException(status_code=500, detail="output_blocked")
        response.answer = redacted
        save_sql_decision(body.query_id, user.id, response.model_dump())

    return response
