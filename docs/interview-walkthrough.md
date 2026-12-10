# EquityLens Architecture Walkthrough

This guide maps the live codebase to one default deployment topology, four core request/worker flows, exact quota and failure semantics, and the boundary between owned domain guarantees and third-party black boxes.

## Default deployment topology

```mermaid
flowchart LR
    browser["Investor browser"] --> web["Vercel: Next.js web + same-origin BFF"]
    web --> api["Sydney VPS: FastAPI API"]
    api --> pg[("VPS PostgreSQL + pgvector")]
    api -. "enqueue (company-intelligence queue)" .-> redis["VPS Redis"]
    redis -. "execute jobs" .-> worker["VPS RQ worker"]
    worker --> pg
    api --> blob["Private Vercel Blob"]
    worker --> blob
```

- **Production hybrid profile (`DEPLOYMENT_TARGET=vps`)**: Vercel builds only `frontend/` (`vercel.json`, Sydney `syd1` functions). The same-origin BFF proxies `/api/research/*` and auth routes to the Sydney VPS FastAPI service via `BACKEND_URL`. PostgreSQL/pgvector, Redis, and the RQ worker live on the VPS; private research artifacts (`supply-chain/`, `chat-web/`) and daily database backups live in private Vercel Blob (`OBJECT_STORAGE_PROVIDER=vercel_blob`, `JOB_BACKEND=rq`).
- **Local / self-hosted Docker profile (`DEPLOYMENT_TARGET=docker`)**: Replaces only the hosting location and object store (`OBJECT_STORAGE_PROVIDER=s3` backed by private MinIO); the FastAPI routes, PostgreSQL schema, Redis/RQ queue (`company-intelligence`), and domain pipelines remain identical.
- **Verified RQ task types (3 dispatched entry points)**:
  1. `app.jobs.tasks.run_company_intelligence` (`job_id`)
  2. `app.jobs.tasks.run_supply_chain_graph` (`job_id`) — runs reverse verification inline after snapshot publication
  3. `app.jobs.tasks.run_filing_index` (`job_id`) — triggers optional quota-free graph precompute on completion

---

## Four core walkthroughs

### 1. Identity, sessions, and access boundaries

- **Entry**: `backend/app/api/routes/auth.py` (`google_login`, `refresh`, `logout`, `me`) and `backend/app/api/deps/auth.py` (`get_current_user`, `get_optional_current_user`, `get_agent_principal`).
- **Key decisions**:
  - `backend/app/auth/account_service.py` (`authenticate_google`) verifies Google identity collisions against legacy accounts (409 on unverified email collision), provisions `User` + `ExternalIdentity`, and issues rotating refresh sessions (`backend/app/auth/session_service.py`) without password login routes.
  - Anonymous visitors receive an HMAC-signed guest assertion from the Next.js BFF verified by `GUEST_SIGNING_SECRET`, mapped to `RequestPrincipal` and hashed via `QUOTA_HASH_SECRET`.
  - Authenticated users own persistent watchlist items (`backend/app/api/routes/watchlist.py`) and cross-device chat conversations; guests are isolated by signed principal hash with a 7-day chat retention window.
- **Observable outcome**: HttpOnly access/refresh cookies on the web origin, strict 401/403/409 error codes, and zero cross-principal leakage on jobs, watchlists, or conversations.
- **Verification**: `backend/tests/auth/test_account_service.py`, `backend/tests/api/test_auth.py`, `backend/tests/api/test_watchlist.py`, `backend/tests/api/test_dependency_identity.py`.

### 2. Company dossier and cached intelligence

- **Entry**: `frontend/src/features/company/company-page.tsx` (`useEffect` → `frontend/src/features/company/company-resources.ts`) → Next.js BFF → `backend/app/api/routes/companies.py` (`get_company`, `get_company_market`, `get_company_financials`, `get_company_intelligence`).
- **Key decisions**:
  - Page load splits requests into two non-blocking groups (`loadContextResources` and `loadCachedResearch`) with `cache: "no-store"`, per-cycle `AbortController`, and single bounded retry on 5xx (`500 ms` default, `Retry-After` capped at `5 s`).
  - A missing company returns `404` (not-found screen); a missing intelligence snapshot or supply-chain graph returns `404` and renders an Agent-ready empty state **without** calling `/sync` or reserving Agent quota.
  - Explicit sync (`POST /api/v1/companies/{symbol}/sync`) calls `backend/app/jobs/service.py` (`synchronize_company`), deduplicates active/cached work, reserves from the shared Agent pool, and enqueues the 6-stage RQ pipeline (`downloading → parsing → indexing → analyzing → verifying → localizing → completed` in `backend/app/jobs/pipeline.py` & `backend/app/jobs/tasks.py`).
- **Observable outcome**: Fast SSR/dossier paint backed by cached Yahoo/SEC data, deterministic financial tables (4 fiscal years + TTM), and durable cited intelligence snapshots when present.
- **Verification**: `frontend/src/features/company/company-resources.test.ts`, `frontend/src/features/company/company-page.test.tsx`, `backend/tests/integration/test_company_research_journey.py`, `frontend/e2e/company-intelligence.spec.ts`.

### 3. Supply-chain graph research and publication gates

- **Entry**: `POST /api/v1/companies/{symbol}/supply-chain-graph/sync` → `backend/app/jobs/_graph_sync.py` (`synchronize_supply_chain_graph`) → RQ `run_supply_chain_graph` (`backend/app/jobs/tasks.py`) → `backend/app/supply_chain/pipeline.py` (`SupplyChainGraphPipeline.run`).
- **Key decisions**:
  - **Deterministic source selection by default**: `backend/app/supply_chain/pipeline.py` calls `select_deterministic_sources` (`backend/app/supply_chain/source_planner.py`), bounding inputs across cached parsed filings, latest SEC filings, and issuer official sources (default config: `6` sources / `6 MB` / `8–18` nodes; `deploy/vps/.env.example` overrides to `24` sources / `64 MB` / `12–40` nodes).
  - **Staged pipeline with preview + conditional enrich**: `collect → extract → resolve → preview → conditional enrich → publish`, with publication gates in `backend/app/supply_chain/validator.py` + `backend/app/supply_chain/validation/{evidence,localization,topology}.py` enforcing allowlists, exact excerpts, confidence thresholds, and bilingual localization invariants.
  - **Inline reverse verification**: After a snapshot is published, `backend/app/jobs/tasks.py` (`_run_graph_pipeline`) runs `_run_reverse_verification(snapshot_id)` inline to corroborate `potential` edges from counterparty SEC filings without blocking first paint or dispatching a fourth queued job type.
- **Observable outcome**: Versioned `SupplyChainGraphSnapshot` distinguishing `verified` vs `potential` edges, backed by private compressed artifacts (`backend/app/supply_chain/artifacts.py`) and public capped excerpts.
- **Verification**: `backend/tests/supply_chain/test_pipeline.py`, `backend/tests/supply_chain/test_validator.py`, `backend/tests/supply_chain/test_collector.py`, `backend/tests/jobs/test_tasks.py`, `frontend/src/features/company/supply-chain/supply-chain-graph.test.tsx`.

### 4. Citation-backed company research chat

- **Entry**: `backend/app/api/routes/chat.py` (`get_chat_readiness`, `synchronize_chat_index`, `create_message`, `retry_message`) → `backend/app/chat/service.py` (`stream_message`, `stream_retry`) → `backend/app/chat/orchestrator.py` (`run`).
- **Key decisions**:
  - Opening chat triggers zero-quota filing-index preparation (`10-K`/`20-F` baseline + up to 3 post-annual `10-Q` + up to 4 material `8-K`/`6-K` + Exhibit 99.1) via `backend/app/jobs/_filing_index.py` and `backend/app/chat/rag/{chunker,indexing}.py`. When indexing completes (or is already ready), optional quota-free graph precompute runs in isolation so precompute failures never fail the index job.
  - Each turn routes through `backend/app/chat/agent/pydantic_agents.py` (`conversation` / `clarification` / `research`). Only `research` enters `backend/app/chat/evidence_pipeline.py`, combining:
    - Structured company context (`backend/app/chat/context/structured_context.py`)
    - Hybrid FTS + pgvector RRF filing retrieval (`backend/app/chat/rag/retrieval.py`)
    - Bounded specialist market-analysis playbooks (`backend/app/chat/market/market_analysis_skills.py`, `yahoo_market_analysis.py`, `backend/app/chat/skills/registry.py`)
    - Optional Agent-selected web evidence (`backend/app/chat/web/{web_discovery,tavily_discovery,web_fetcher,artifacts}.py`)
  - Final claims pass `backend/app/chat/agent/citation_binding.py`, persist messages + citations before stream completion, and stream via AI SDK SSE (`backend/app/chat/ai_sdk_stream.py`) with client-message replay safety.
- **Observable outcome**: Real-time bilingual SSE stream with durable inline citations, exact source excerpts, and idempotent reload/retry semantics.
- **Verification**: `backend/tests/chat/test_service.py`, `backend/tests/chat/test_rag_evaluation.py`, `backend/tests/chat/test_runtime_baseline.py`, `backend/tests/integration/test_company_chat_journey.py`, `backend/tests/integration/test_chat_postgres_retrieval.py`, `frontend/e2e/company-chat.spec.ts`.

---

## Quota pools and failure semantics

| Operation | Default daily allowance | Reuse, refund, and failure semantics | Source anchor |
|---|---|---|---|
| Company intelligence sync | Shared Agent pool: guest `2`, authenticated `10` / UTC day; guest with IP also capped at `10` / IP | Active jobs and reusable snapshots cost `0`. `reserve_analysis` updates the aggregate daily counter; unlike graph jobs, it does not maintain a per-job auto-refund lease on worker failure. | `backend/app/jobs/service.py`, `backend/app/quota/service.py` |
| User-triggered supply-chain graph sync | Same shared Agent pool (`2` guest / `10` user / UTC day), tracked as a per-job lease | Active jobs and valid cached snapshots cost `0`. Dispatch failure refunds immediately; successful publication consumes the lease; failed jobs idempotently refund still-`reserved` leases; RQ retries re-reserve the lease before resuming the prior stage. | `backend/app/jobs/_graph_sync.py`, `backend/app/supply_chain/_pipeline_lifecycle.py`, `backend/app/jobs/tasks.py` |
| Filing index & system graph precompute | `0` user quota units (still incurs model/embedding provider cost) | Ready or active indexes reuse existing work. Completing (or finding ready) an index can trigger quota-free system graph precompute; precompute exceptions are logged and isolated so indexing remains `completed`. | `backend/app/api/routes/chat.py`, `backend/app/jobs/tasks.py`, `backend/app/jobs/_graph_precompute.py` |
| Research chat message & retry | Independent Chat pool: guest `10`, authenticated `10` / UTC day; guest conversations retained `7` days | Completed `research`, `conversation`, and `clarification` turns consume `1` unit. Replaying an existing `client_message_id` never double-charges. Failures/cancellations before completion refund idempotently; a valid retry re-reserves; disconnects after commit do not refund. | `backend/app/chat/service.py`, `backend/app/chat/quota.py` |

---

## Black-box boundaries vs. owned invariants

Only third-party SDK and provider internals are treated as black boxes:

| Component | Input | Output | Failure handling |
|---|---|---|---|
| Google ID token verification (`google-auth`) | Browser ID token + `GOOGLE_CLIENT_ID` | Verified `sub`, email, email-verified flag, profile | Rejects login with `401`; never creates or links an account |
| Market & SEC adapters (`yfinance`, SEC EDGAR) | Ticker / CIK / accession + `SEC_USER_AGENT` | Quotes, profile metadata, XBRL Company Facts, filing HTML | Cached fallback where allowed, bounded timeouts, explicit `unavailable`/retryable error codes |
| LLM & structured output SDKs (`openai`, `langchain-openai`, `pydantic-ai`) | Bounded prompts, tool schemas, `LLM_*` / `OPENAI_*` config | Typed route decisions, graph candidates, grounded drafts | Per-stage timeouts, retry classification (`retryable` vs fatal), fallback responses without fabricating citations |
| Embedding & pgvector operators (`halfvec`, HNSW, PostgreSQL FTS) | Chunk text / query text + `CHAT_EMBEDDING_*` | 2048-dim vectors, FTS ranks, fused RRF candidates | Index job marks retryable failure; chat degrades gracefully or surfaces explicit readiness status |
| Object-storage SDKs (`vercel` Blob, `boto3` S3/MinIO) | Compressed bytes + scoped prefix (`supply-chain/`, `chat-web/`) | Private object key / URL, SHA-256 metadata, bounded reads | Domain stores map SDK errors to typed artifact errors without exposing private buckets |
| Graph canvas layout (`@xyflow/react`) | Published nodes/edges + deterministic layer coordinates (`supply-chain-layout.ts`) | Interactive pan/zoom canvas | Read-only visualization; relationship list and evidence inspector stay accessible independently |

**Never treated as black boxes (fully owned and unit/integration tested):** principal/guest identity isolation, PostgreSQL quota transactions and lease refunds, RQ retry state transitions, supply-chain publication gates and excerpt verification, chat citation-to-source binding, and SSE persistence/replay behavior.
