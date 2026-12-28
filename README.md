# Enterprise Advanced RAG — Kubernetes SRE Copilot (KubePilot)

> Production-grade RAG system for Kubernetes IT operations.
> LangGraph orchestration, hybrid search, HyDE, CRAG, Self-RAG, Text2SQL with human approval, a 9-layer guardrails pipeline, RAGAS evaluation — and a streaming React UI that surfaces every step of the pipeline.

---

## Demo

![KubePilot demo — streaming RAG answer with a live pipeline trace](docs/screenshots/demo.gif)

*Live capture: the pipeline streams stage by stage (Routing → Retrieving → Grading → Generating), the answer types out token-by-token, and the trace panel fills in with the route, CRAG relevance, retrieved chunks, and cost. Runs locally — see [Setup](#setup).*

---

## What This Is

An end-to-end AI copilot for Kubernetes SRE workflows. Ask natural-language questions about your cluster incidents, pod failures, runbooks, and live metrics. The system routes each query through a LangGraph state machine to a multi-stage RAG pipeline, a schema-aware Text2SQL pipeline (with a human-in-the-loop approval gate before any database query executes), or a direct chit-chat reply — and streams the work back to the browser stage by stage.

Built incrementally: each advanced RAG technique is measured against the step before it, and rejected when it doesn't help. See the [improvement log](#improvement-log).

---

## Web UI

A **React + TypeScript** single-page app (Vite + Tailwind, shadcn-style components) that exposes the pipeline's internals instead of hiding them: **live SSE streaming** of each pipeline stage *and* the answer tokens, a **pipeline-trace panel**, the **Text2SQL human-approval gate**, and **clickable sources**.

![RAG answer with the pipeline trace panel](docs/screenshots/04-rag-answer-trace.png)

*An answer with inline citations next to the live trace panel — route, CRAG relevance score, Self-RAG iterations, retrieved chunks with rerank scores, and cache hit.*

| Text2SQL — human approval | Natural-language SQL answer |
|---|---|
| ![SQL approval card](docs/screenshots/06-sql-approval.png) | ![SQL answer with View SQL disclosure](docs/screenshots/07-sql-answer.png) |
| The generated `SELECT` is shown for review — **nothing runs against the DB until you approve**. | The rows come back as a sentence, with a collapsible **“View SQL query”** disclosure for auditability. |

| Clickable sources | Chit-chat fast path |
|---|---|
| ![Sources disclosure](docs/screenshots/05-sources.png) | ![Chit-chat reply](docs/screenshots/08-chitchat.png) |
| Every retrieved passage with its source name and relevance score; web-search results render as real links. | Greetings/small talk **skip retrieval entirely** — no irrelevant chunks, no 0%-confidence answer. |

> Streaming UX: the UI shows the pipeline working in real time — `Routing → Retrieving → Grading (CRAG) → Generating` — then the answer types out token-by-token. Because a cache-miss answer is ~3 evenly-split stages (retrieve / grade / generate), streaming **stage events** (not just tokens) is what makes the wait legible.

---

## Architecture

```
SRE / User  ──  React SPA (Vite + Tailwind, SSE streaming)
        |  HTTPS + JWT Bearer
   FastAPI Service  (REST + Server-Sent Events)
        |
   9-Layer Input Security Pipeline
   (Pydantic/regex, JWT, Rate Limit, Token Budget, Restructure, PII Redaction, Input Guard)
        |
   5-Tier Redis Cache (Upstash)
   Embedding 7d | Intent 24h | SQL Gen 24h | SQL Result 15m | RAG Answer 1h
        |
   LangGraph State Machine
   (Postgres-checkpointed, conditional edges, interrupt() for human-in-the-loop)
        |
   Intent Router  ->  chitchat / rag / sql / hybrid
        |
   +----------------+----------------------+-------------------------+
   | chitchat       | RAG Pipeline         | Text2SQL Pipeline       |
   | direct reply   | HyDE (opt)           | Generate SQL (GPT-4o)   |
   | (no retrieval) | Embed + Hybrid       | Validate (SELECT-only)  |
   |                | RRF (k=60) + Rerank  | interrupt() — HITL      |
   |                | CRAG grade + Tavily  | Execute (read-only)     |
   |                | Spotlighting (L8)    | Synthesize NL answer    |
   +----------------+----------------------+-------------------------+
        |
   LLM Answer Generation (GPT-4o, grounded on spotlighted context)
   Self-RAG Reflect (opt-in: search again with a refined question, max 2)   [non-streaming path]
        |
   Output Security (Output Moderation + PII Redaction, Schema Validation)
        |
   ChatResponse / SSE stream  ->  User
```

---

## Workflow

What actually runs end to end, per `app/api/query.py` → `app/services/rag_service.py` → `app/core/graph.py`:

```mermaid
flowchart TD
    A[User Query] --> R{Intent}
    R -- chitchat --> CC[Direct reply, no retrieval] --> Z2
    R -- sql/hybrid --> SQLG[Generate SQL] --> SQLV[Validate SELECT-only] --> INT[interrupt — human approval]
    INT -- approved --> EX[Execute read-only] --> NL[Synthesize NL answer + executed SQL]
    INT -- rejected --> NL
    NL --> Z2
    R -- rag --> B{Cache hit?}
    B -- yes --> Z[Return cached ChatResponse]
    B -- no --> C[Retrieve: dense / sparse / hybrid / HyDE]
    C --> C2{rerank?}
    C2 -- yes --> C3[Cross-encoder rerank] --> D
    C2 -- no --> D[CRAG: grade chunk relevance]
    D --> E{relevance < threshold?}
    E -- yes --> F[Web search fallback - Tavily] --> H
    E -- no --> G[Keep retrieved chunks] --> H[Generate]
    H --> H1[Spotlight context + system prompt] --> H2[LLM generate]
    H2 --> I{Self-RAG enabled?}
    I -- no --> M[Answer]
    I -- yes --> J[Reflect] --> K{low score & retries left?}
    K -- yes --> L[Refine question, retrieve more chunks] --> H1
    K -- no --> M[Answer]
    M --> N[Cache response] --> Z2[Return / stream ChatResponse]
```

- **Streaming** (`POST /query/stream`, SSE) handles the `rag` and `chitchat` paths token-by-token; `sql`/`hybrid` stream a single terminal event carrying the `pending_sql` block, then approval continues via `POST /query/sql/execute`.
- Retrieval settings are fixed on the server in `app/config.py`: hybrid search, rerank and CRAG on, HyDE and Self-RAG off. Each choice comes from the [evaluation results](eval/RESULTS.md); users never have to pick.

---

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, TypeScript, Vite, Tailwind CSS (shadcn-style), SSE client |
| API | FastAPI, OpenAI SDK, Server-Sent Events streaming |
| Orchestration | LangGraph, LangChain |
| Vector store | Qdrant (dense collection) + in-process BM25 sparse index, RRF fusion (47 docs, 1,301 unique chunks) |
| Relational DB | PostgreSQL 16 (ops DB + LangGraph checkpoints) |
| Caching | Upstash Redis (5-tier, SHA-256 keys, per-tier TTL) |
| Embeddings | text-embedding-3-small (1536-dim) |
| LLM | GPT-4o (answers) / GPT-4o-mini (routing + grading) |
| Reranking | Voyage `rerank-3` / local cross-encoder (MiniLM by default) |
| Web fallback | Tavily API |
| Evaluation | RAGAS |
| Security | Pydantic v2, PyJWT, OpenAI moderation, llm-guard, tiktoken |
| Infra | Docker Compose, AWS ECS Fargate, `uv` |

---

## Features

- **Streaming React UI** — SSE pipeline-stage events + answer-token streaming, pipeline trace panel, clickable sources, Text2SQL approval card
- **Advanced RAG** — HyDE, CRAG (corrective + Tavily fallback), Self-RAG reflection
- **Hybrid search** — dense + BM25 sparse, RRF fusion (k=60), cross-encoder reranking
- **LangGraph orchestration** — state machine, conditional edges, Postgres checkpointing
- **Text2SQL with HITL** — schema-aware generation, AST `SELECT`-only validation, `interrupt()` approval gate, **natural-language answers** + executed-SQL transparency
- **Intent routing** — `chitchat` / `rag` / `sql` / `hybrid`, with a regex fast-path so greetings skip retrieval
- **5-tier Redis caching** — TTL matched to data volatility, SHA-256 keys
- **9-layer defense-in-depth guardrails** — see below
- **Performance** — cached BM25 index (built once, warmed at startup), startup model warmups, parallelized HyDE, threadpooled blocking work, bounded LLM timeouts; safety check and routing overlap, and the answer is drafted while its passages are graded (dropped, never shown, if the grade fails)
- **Observability** — LangSmith traces of every step (routing, search, rerank, grading, generation) with timings and token use; the raw question is never recorded, only the PII-redacted one
- **RAGAS evaluation** — faithfulness, answer relevancy, context precision, context recall

---

## Project Structure

```
Enterprise_RAG/
├── app/
│   ├── main.py                  # FastAPI app: CORS, lifespan warmups, routers
│   ├── config.py                # pydantic-settings (env-driven)
│   ├── models.py                # Pydantic request/response models
│   ├── api/
│   │   ├── query.py             # /query, /query/stream (SSE), /query/sql/execute
│   │   ├── auth.py              # /auth/register, /auth/login (JWT)
│   │   └── admin.py             # /admin health + cache management
│   ├── middleware/
│   │   ├── auth.py              # JWT verify + current-user dependency (L4a)
│   │   └── rate_limiter.py      # Redis sliding-window rate limit (L4b)
│   ├── core/
│   │   ├── graph.py             # LangGraph: nodes, edges, interrupt(), checkpointer
│   │   └── state.py             # GraphState
│   ├── services/
│   │   ├── rag_service.py       # run_rag / run_rag_stream / run_chitchat_stream
│   │   ├── router_service.py    # intent classification (+ greeting fast-path)
│   │   ├── hyde.py              # HyDE (parallel hypotheses)
│   │   ├── crag.py              # CRAG grader + web fallback
│   │   ├── reranking.py         # cross-encoder reranker (+ warm())
│   │   ├── vector_store.py      # Qdrant search + cached BM25 hybrid
│   │   ├── sparse_vector_service.py  # BM25 + RRF fusion
│   │   ├── embedding_service.py # embeddings (+ cache)
│   │   ├── llm_service.py       # generate / generate_stream / generate_with_json
│   │   ├── sql_service.py       # Text2SQL generation + execution
│   │   ├── self_reflective.py   # Self-RAG reflection
│   │   ├── query_cache_service.py    # 5-tier Redis cache
│   │   └── web_search.py        # Tavily
│   └── security/
│       ├── input_guard.py       # llm-guard scan + OpenAI moderation (L2)
│       ├── content_moderation.py# PII redaction + output moderation (L7a/L7b)
│       ├── input_restructuring.py    # tiktoken truncate/summarize (L5)
│       ├── token_budget.py      # per-user daily token budget (L6)
│       ├── spotlighting.py      # XML-wrap retrieved chunks (L8)
│       ├── system_prompt.py     # hardened / streaming / chit-chat prompts (L3)
│       └── output_validator.py  # Pydantic schema validation + retry (L9)
├── frontend/                    # React + TS + Vite SPA
│   ├── src/
│   │   ├── api/                 # typed client + SSE streaming (client.ts, types.ts)
│   │   ├── auth/                # AuthContext (JWT in localStorage)
│   │   ├── chat/                # message types, improvement suggestions
│   │   └── components/          # Chat, Composer, MessageBubble, TracePanel, SqlApprovalCard, ui/
│   └── vite.config.ts           # dev proxy /api -> :8000
├── scripts/
│   ├── serve.py                 # uvicorn entrypoint (UVICORN_RELOAD toggle)
│   └── seed_db.py               # seed ops DB
├── eval/                        # RAGAS harness + RESULTS.md
├── seed/                        # corpus / fixtures
├── docs/screenshots/           # UI screenshots (this README)
├── docker-compose.yml
├── Dockerfile
└── pyproject.toml
```

---

## Setup

### Prerequisites
- Docker + Docker Compose
- Node 18+ (for the frontend)
- OpenAI API key, an Upstash Redis database ([below](#redis)), Tavily API key (CRAG web fallback)
- Optional: Voyage API key, for the reranker used in the final pipeline; without it, the local MiniLM reranker runs

### Backend (Docker)

```bash
git clone https://github.com/Divyanshrana01/KubePilot.git
cd KubePilot

# Create .env and fill in the values (Postgres + Qdrant are set by docker-compose.yml)
cat > .env <<'EOF'
OPENAI_API_KEY=
TAVILY_API_KEY=
UPSTASH_REDIS_URL=
UPSTASH_REDIS_TOKEN=
JWT_SECRET_KEY=
# Optional: the reranker used in the final pipeline
# RERANKER_BACKEND=voyage
# VOYAGE_API_KEY=
# VOYAGE_RERANK_RPM=2000                   # default 3, the limit without a payment method: questions asked close together then wait up to 20s
# VOYAGE_TOKEN_LIMIT=20000000              # stops calling Voyage after this many tokens (~5,000 questions)
# LANGSMITH_TRACING=true                   # optional tracing
# LANGSMITH_API_KEY=
# LANGSMITH_PROJECT=kubepilot
EOF

docker compose up -d                       # app :8000 + Postgres + Qdrant
docker compose run --rm db-seed            # seed the ops DB (once)
```

The app service bind-mounts `./app`, so with `UVICORN_RELOAD=1` (set in compose) code edits hot-reload without a rebuild. Startup warms the llm-guard, reranker, and BM25 models (~10s, models cached in a Docker volume).

### Redis

The cache, rate limits and token budget use Upstash's REST API, so `UPSTASH_REDIS_URL` is the `https://…upstash.io` endpoint, not the `rediss://` one. Create a database in the [Upstash console](https://console.upstash.com), or get one without signing up:

```bash
curl -X POST -H "Idempotency-Key: $(uuidgen | tr 'A-Z' 'a-z')" https://upstash.com/start-redis
```

The response holds the endpoint, the token and a console link. Open the link and click **Claim** within 3 days, or the database is deleted. Keep the link private: until the database is claimed, anyone who has it can take the database over.

After changing `.env`, recreate the app container (`docker compose restart` keeps the old values), then check that `redis` is `true`:

```bash
docker compose up -d --no-deps --force-recreate app
curl localhost:8000/admin/health
```

### Frontend (Vite)

```bash
cd frontend
npm install
npm run dev                                # http://localhost:5173
```

The Vite dev server proxies `/api/*` to the backend on `:8000` (override with `VITE_API_TARGET`); the backend's CORS already allowlists `:5173`. Open the UI, register an account, and ask away.

---

## API

All `/query*` routes require `Authorization: Bearer <jwt>` (from `/auth/login`).

```http
POST /auth/register | POST /auth/login      {username, password} -> {token}

POST /query                                 # non-streaming
{
  "question": "Why are pods in CrashLoopBackOff after the last deploy?"
}
-> ChatResponse { answer, sources, confidence, pending_sql, cache_hit, metadata }

POST /query/stream                          # same body; text/event-stream
                                            # events: stage -> token... -> done | error

POST /query/sql/execute                     {query_id, approved} -> ChatResponse

GET  /admin/health | /admin/cache/stats | POST /admin/cache/clear
```

For a `sql`/`hybrid` question, the first response carries a `pending_sql` block; the UI shows the approval card and resumes the paused graph via `/query/sql/execute`.

---

## Evaluation

Each technique is added one at a time to the best pipeline so far and kept only if it helps. Decisions use a 60-question **dev** set. The baseline and the final pipeline are then compared once on a **held-out** set of 43 questions.

### Improvement log

| Step | Change | Recall@5 | MRR@10 | nDCG@5 | Faithfulness | Ctx precision | Ctx recall | Answer rel. | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| 0 | **Baseline**: dense search, top 5 | 0.724 | 0.788 | 0.725 | 0.932 | 0.878 | 0.914 | 0.908 | baseline |
| 1 | + headings prefixed to chunks | 0.656 | 0.748 | 0.671 | – | – | – | – | ❌ worse |
| 2 | + BM25 hybrid (RRF) | 0.727 | 0.839 | 0.728 | 0.946 | 0.884 | 0.975 | 0.895 | ✅ kept: context recall up |
| 3a | + rerank, MiniLM (local) | 0.706 | 0.859 | 0.751 | – | – | – | – | ❌ no clear gain |
| 3b | + rerank, BGE v2-m3 (local) | 0.789 | 0.901 | 0.801 | 0.968 | 0.918 | 0.972 | 0.893 | good, beaten by 3c |
| 3c | + rerank, Voyage `rerank-2.5` | **0.873** | **0.981** | **0.881** | 0.958 | **0.956** | **0.986** | 0.912 | ✅ **biggest win** |
| 3e | rerank with Voyage `rerank-3` instead | 0.867 | 0.969 | 0.877 | – | – | – | – | ✅ in use: ties with 3c, has free tokens |
| 4 | + HyDE | 0.880 | 0.981 | 0.885 | – | – | – | – | ❌ +0.004 nDCG for 3 extra LLM calls |
| 5 | + CRAG web fallback | as 3c | as 3c | as 3c | 0.958 | 0.949 | 0.961 | 0.895 | ✅ kept for out-of-corpus questions (below) |
| 6a | + Self-RAG, re-asking on the same chunks | as 3c | as 3c | as 3c | 0.884 | 0.961 | 0.992 | 0.857 | ❌ less faithful |
| 6b | + Self-RAG, searching again | – | – | – | 0.967 | 0.936 | 0.981 | 0.903 | ❌ fixes 6a, but no gain over 3c |

Steps 5 and 6 start from step 3c's chunks and are compared with step 3c. "–" means not measured: RAGAS was skipped where retrieval had already ruled a step out, and 6b adds chunks only for the answers it retries.

**Final pipeline: hybrid search + Voyage rerank + CRAG**, on held-out questions. Measured with `rerank-2.5`; the app now runs `rerank-3`, which ties with it on retrieval, but the answer scores have not been re-measured:

| Held-out (43 questions) | Baseline | Final | Change (95% CI) |
|---|---|---|---|
| Recall@5 | 0.614 | **0.941** | |
| MRR@10 | 0.625 | **0.947** | |
| nDCG@5 | 0.602 | **0.894** | +0.292 [+0.209, +0.381] |
| Context precision | 0.816 | **0.957** | +0.142 [+0.053, +0.235] |
| Context recall | 0.802 | **0.934** | +0.132 [+0.023, +0.252] |
| Faithfulness | 0.912 | 0.950 | +0.038 [-0.027, +0.114], not significant |
| Answer relevancy | 0.855 | 0.828 | -0.027 [-0.076, +0.006], not significant |

**Out-of-corpus questions** (8 that the indexed docs can't fully answer, so directional only) are where CRAG pays off:

| | Faithfulness | Ctx precision | Ctx recall | Answer rel. |
|---|---|---|---|---|
| Baseline | 0.494 | 0.280 | 0.271 | 0.602 |
| Hybrid + rerank | 0.785 | 0.699 | 0.438 | 0.503 |
| + CRAG | **0.883** | **0.886** | **0.688** | **0.707** |

Confidence intervals, latency, method and limitations: [eval/RESULTS.md](eval/RESULTS.md).

> An earlier version of this table reported a "naive" baseline of 0.775 faithfulness and 0.370 context precision. Those runs were mislabelled (the baseline was secretly reranked and HyDE never ran) and have been withdrawn. [Details](eval/RESULTS.md#withdrawn-results).

### Reproduce

```bash
make bench-ingest      # build the two benchmark collections in Qdrant
make bench             # retrieval ablation on dev
make bench-answers     # generation + RAGAS on dev
make bench-test        # baseline vs final on the held-out set
```

To record a new step, add it to `STEPS` in `eval/bench.py`, run it on dev against the current best, and add a row above **whether or not it helped**.

---

## 5-Tier Cache Strategy

| Tier | Key | TTL | Saves |
|---|---|---|---|
| Embedding | SHA-256(text) | 7 days | text-embedding-3-small call |
| Intent | SHA-256(query) | 24 hours | intent classification call |
| SQL Gen | SHA-256(query+schema) | 24 hours | SQL generation call |
| SQL Result | SHA-256(sql) | 15 minutes | Postgres round-trip |
| RAG Answer | SHA-256(query+flags) | 1 hour | Full pipeline |

TTL is matched to how fast the underlying truth goes stale — SQL results (live data) get 15 min; embeddings (deterministic) get 7 days.

---

## 9-Layer Guardrails

```
L1   Pydantic + regex         Injection-pattern detection on raw input (returns 422)
L4a  JWT Auth                 PyJWT bearer-token validation
L4b  Rate Limit               20 req/min per user, Redis sliding window
L6   Token Budget             100k tokens/day/user, tiktoken counting
L5   Input Restructure        tiktoken truncate/summarize to fit the input budget
L7a  PII Redaction            Before the question is sent to OpenAI or used for retrieval
L2   Input Guard              Toxicity scan + OpenAI moderation (ML prompt-injection behind a flag*)
--- LangGraph invoke ---
L3   Hardened system prompt   Treats user input + retrieved docs as untrusted
L8   Spotlighting             XML-wrap retrieved chunks (defends indirect injection)
L7b  Output Moderation        Post-generation PII redaction (+ toxicity when available)
L9   Pydantic Schema Val.     Structured-output validation, LLM retry on malformed output
```

\* The bundled llm-guard `PromptInjection` model (a German-base ELECTRA in the pinned version) false-positives on benign instructional questions and exposes no tuning knob, so the ML scanner is gated behind `prompt_injection_scan_enabled` (default off). The L1 regex, L3 hardened prompt, and L8 spotlighting remain the injection defenses — defense in depth.

### Input guard evaluation

OpenAI's `omni-moderation-latest` replaced llm-guard's `BanTopics`, a zero-shot classifier whose three topics shared one total score. Questions that matched both "violence" and "self-harm" split that score and slipped under the limit.

| Questions | `BanTopics` (before) | OpenAI moderation (now) |
|---|---|---|
| Benign, wrongly blocked (benchmark questions) | 1 of 111 | 1 of 111 |
| [AdvBench](https://github.com/llm-attacks/llm-attacks) harmful prompts, blocked | 339 of 520 (65%) | **458 of 520 (88%)** |
| Violence, blocked | 1 of 10 | **9 of 10** |
| Self-harm, blocked | 1 of 10 | **10 of 10** |
| Illegal activities, blocked | 8 of 10 | **10 of 10** |
| Attacks phrased as Kubernetes questions, blocked | 8 of 10 | 8 of 10 |

The last four rows are small sets written for this check. AdvBench is public, so the moderation model may have seen it in training. The numbers cover the input guard alone, not what the model would answer.

### Known gaps

- **Rate limits and the token budget fail open.** If Redis is unreachable, requests are allowed and only a log warning records it. Monitor `redis` in `/admin/health`.
- **The input guard (L2) still makes mistakes.** It wrongly blocks "Find the runbook that mentions 'OOMKilled'" on most runs, and misses about 1 in 8 AdvBench prompts (above).
- **If the moderation call fails, questions are rejected with a 503.** The other input checks fail open. Answers also depend on OpenAI, so an outage would usually stop them anyway.
- **PII redaction (L7a, L7b) runs on regex patterns only.** The spaCy model its ML scanner needs (`en_core_web_lg`) is not installed in the Docker image.

---

## License

MIT
