# AI SDK + LangGraph Refactor Plan

**Goal:** Remove the legacy template runtime, move chat streaming to the Vercel
AI SDK UI Message Stream protocol, and rebuild backend agent orchestration on
LangGraph with agentic retrieval — while keeping the 753-test baseline green.

**Division of labor:** Vercel AI SDK owns the browser chat state and the wire
protocol. Python/FastAPI keeps RAG, pgvector retrieval, SEC ingestion, quota,
and citation binding. LangGraph replaces the hand-rolled tool-calling loops.

**Branch:** `refactor/ai-sdk-langgraph`. No commits unless explicitly requested.

---

## Phase 0 — Legacy cleanup (from hardening plan Tasks 1–4)

Delete verified-dead template code inherited from `fastapi-langchain-rag`:

- `backend/app/api/routes/qa.py` (registered at `/qa`; module-level shared
  `chat_history` leaks conversation across users — P0)
- `backend/app/api/routes/qa copy.py`, `backend/app/api/routes/login.py`
- `backend/app/config/chat.yml`, `backend/app/config/ingestion.yml`
- `backend/app/schemas/chat_schema.py`, `backend/app/schemas/ingestion_schema.py`
- `backend/app/ingestion/` (replaced by `app/chat/indexing.py`)
- `backend/app/utils/general_helpers.py`, `backend/app/init_db.py`
- `backend/app/core/db.py` (unused async engine) + `ASYNC_DATABASE_URI` setting

Keep: `user_crud.authenticate` + tests, `auth_schema.py` (used by registered
auth routes), password helpers, Alembic as the only bootstrap path.

Dependencies: drop `langchain`, `langchain-community`, `asyncpg`, and
`python-multipart` (if no form imports remain); promote `langchain-core` to a
direct dependency. Use `uv remove` / `uv add`, never hand-edit the lock.

Verify: `ruff check app tests`, full `pytest` (baseline 753 passed / 4 skipped),
`python -c "import app.app; import app.jobs.tasks"`.

## Phase 1 — FastAPI emits AI SDK UI Message Stream

- New `backend/app/chat/ai_sdk_stream.py`: translate internal
  `ChatStreamEvent`s into AI SDK stream parts
  (`start` / `text-delta` / `data-*` / `source-document` / `finish` / `error`,
  `[DONE]` terminator, `x-vercel-ai-ui-message-stream: v1` header).
- Map pipeline stages to `data-stage` parts; citations to `source-document` +
  `data-citation`; quota + readiness to `data-*` parts.
- Rewire `routes/chat.py` streaming endpoints to the new encoder; retire
  `app/chat/sse.py` once parity tests pass.
- Verify exact part shapes against current AI SDK docs (context7) before coding.

Verify: unit tests for the encoder; updated `tests/api/test_chat.py`;
integration journey `tests/integration/test_company_chat_journey.py`.

## Phase 2 — LangGraph agent + agentic retrieval

- Add `langgraph` dependency.
- Rebuild the chat agent loop (`app/chat/openai_agent.py` routing → planning →
  answer) as a `StateGraph`: route → gather evidence → compose cited answer.
- Expose retrieval as tools the graph chooses between:
  - `search_filing_chunks` — existing hybrid pgvector HNSW + FTS retriever;
  - `read_filing_section` — new whole-section read path for summary intents.
- Keep `chat/service.py` responsibilities (quota, persistence, replay,
  citation binding) outside the graph; the graph is the LLM-facing core only.
- `supply_chain/` pipeline stays as-is this round (already staged + tested);
  candidate for a later graph migration.

Verify: existing `tests/chat/*` suites adapted; deterministic fake models; no
live provider calls in tests.

## Phase 3 — Frontend `useChat`

- Add `ai` + `@ai-sdk/react`; pin exact versions from the registry.
- Replace hand-rolled `src/lib/chat/sse.ts` parsing and
  `use-company-chat.ts` state machine with `useChat` + a transport pointed at
  the existing BFF proxy (`/api/research/...`).
- Map `data-*` parts to the readiness panel, stage chips, and citation drawer;
  keep retry, quota display, and history hydration behavior.
- Delete dead SSE parsing code once vitest suites pass.

Verify: `pnpm lint`, `pnpm test`, `pnpm build`; Playwright chat journey if the
local fixture stack is available.

## Phase 4 — Full regression

- Backend: `uv lock --check`, `ruff`, `pytest --cov` (≥80%).
- Frontend: lint, unit, build, e2e.
- `git diff --check`; confirm `.superpowers/` untouched.

## Risks

- AI SDK protocol version drift → verify against live docs before Phase 1/3.
- Citation binding depends on evidence ordering → parity tests before removing
  the old SSE path.
- `useChat` owns message state → history hydration and retry need explicit
  mapping tests.

## Out of scope

- Supply-chain pipeline graph migration, embedding endpoint override (hardening
  Task 5), Postgres index proof (Task 6), release-gate automation (Task 8),
  docs drift (Task 7). These remain in the hardening plan.
