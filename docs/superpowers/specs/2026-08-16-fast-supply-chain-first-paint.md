# Fast Supply-Chain Graph First-Paint Specification

Date: 2026-08-16

## 1. Objective

Reduce the first visible supply-chain graph for a company with a parsed annual
filing from the measured 87 seconds to 35 seconds or less in the local MU
benchmark. Preserve the evidence contract by publishing every preview edge as
`potential`, then upgrade the same snapshot after background verification and
Simplified Chinese localization.

Cache hits must remain effectively immediate. A company whose latest annual
filing has already been indexed should receive a quota-free, idempotent graph
precompute job so opening the company page normally reads an existing graph.

## 2. Baseline Evidence

The current MU run on `deepseek-v4-flash` completed in about 87 seconds:

- source planning: about 15 seconds;
- extraction: about 29 seconds;
- verification: about 18 seconds;
- localization: about 25 seconds.

The current pipeline executes all four model stages serially. Parsed filing
sections already exist locally and can be reused through
`backend/app/supply_chain/filing_cache.py`.

## 3. Scope

Implement all of the following:

1. deterministic source selection and concurrent source fetch;
2. preview publication immediately after extraction and deterministic entity
   resolution;
3. background verification and Chinese localization that atomically upgrade the
   preview;
4. frontend polling while enrichment is pending;
5. quota-free graph precomputation after a successful filing-index job;
6. equivalent behavior for the local RQ path and Vercel Workflow path;
7. regression tests and an MU timing check.

Database schema changes are outside scope. Store enrichment state in snapshot
JSON and expose it through the public API.

## 4. Required Public Contract

Add this field to `PublicGraphSnapshotSummary` and the matching frontend type:

```text
enrichment_status: "pending" | "complete"
```

Rules:

- preview snapshots expose `enrichment_status="pending"`;
- enriched snapshots expose `enrichment_status="complete"`;
- preview snapshots use public snapshot status `insufficient_evidence`;
- preview edges exposed to clients use `evidence_status="potential"`;
- the frontend displays a background-verification status while pending;
- the regular insufficient-evidence warning appears only after enrichment is
  complete;
- the frontend reloads the public graph every two seconds while pending and
  stops after completion or a request failure.

## 5. Deterministic Source Planner

Create a small planner module under `backend/app/supply_chain/`.

The planner must:

1. call `OfficialSourceTools.list_official_sources` once with all supported
   source types;
2. select at most three sources in this priority order:
   - the preloaded cached annual filing;
   - the newest remaining SEC annual filing;
   - one annual-report, IR, or official-release source;
3. avoid duplicate canonical URLs;
4. fetch selected sources concurrently with `asyncio.gather`;
5. retain successful documents when an individual optional source fails;
6. raise the existing empty-plan error when every source fails;
7. return a deterministic `SourcePlan` with stable ordering.

`SupplyChainGraphPipeline.collect` must use this planner. Keep
`OpenAISupplyChainAgent.plan_sources` available for compatibility and focused
unit tests, while the production graph pipeline makes zero planning-model calls.

## 6. Preview Construction and Publication

After extraction and deterministic entity resolution:

1. create a provisional `GraphVerification` containing exactly one `potential`
   decision per draft edge and preserving its evidence references;
2. run the existing validator so source integrity, topology, cycle, node-budget,
   and citation gates still execute;
3. force all externally visible preview edges to `potential`;
4. force graph status to `insufficient_evidence`;
5. append `BACKGROUND_VERIFICATION_PENDING` to reason codes;
6. create a fallback `GraphLocalization` by copying English text into the
   Chinese fields while preserving every invariant;
7. publish through a dedicated repository method that permits this fallback and
   sets:
   - `content_en.enrichment_status = "pending"`;
   - `content_zh.enrichment_status = "pending"`;
   - `verified_at = null`;
   - `completed_at = preview publication time`.

The job becomes `completed` and consumes its quota lease immediately after the
preview transaction commits. This is the first-paint boundary.

## 7. Background Enrichment

The worker continues after preview publication:

1. run semantic edge verification with `deepseek-v4-flash` in non-thinking mode;
2. run the existing validator with the real verification result;
3. run Simplified Chinese localization against the accepted graph;
4. atomically replace snapshot nodes, edges, citations, localized content, and
   summary fields in one transaction;
5. set both content payloads to `enrichment_status="complete"`;
6. set `verified_at` and `completed_at` to the enrichment completion time;
7. run reverse verification only after enrichment completes.

Repository replacement is allowed only when the current snapshot has
`enrichment_status="pending"`. Delete and recreate dependent node, edge, and
citation rows inside the same transaction; retain the snapshot and official
source rows. A failed transaction must leave the preview readable.

Transient enrichment failures return the existing bounded RQ retry. The graph
job remains completed and the preview remains public. On replay, the pipeline
detects a completed pending snapshot and resumes enrichment directly, skipping
collection, extraction, resolution, preview publication, and quota consumption.

For Vercel Workflow, replace the serial graph steps with this order:

```text
collect -> extract -> resolve -> preview -> enrich
```

Keep existing internal step endpoints when required for compatibility, and add
idempotent `preview` and `enrich` endpoints.

## 8. Filing-Index Precompute

After a filing-index job reaches `completed`, create or reuse one graph job for
the company and latest annual filing.

Precompute rules:

- use `requested_by_type="system"` and a stable system requester hash;
- create no quota reservation;
- graph lifecycle quota consume, refund, and re-reserve operations are skipped
  for system jobs;
- reuse the normal graph deduplication key, schema version, prompt version, and
  model ID so a later user request reuses the snapshot;
- return immediately when a reusable snapshot or active graph job exists;
- RQ executes the precompute after filing indexing;
- Vercel filing-index workflow invokes the same idempotent system-job creation
  and graph workflow steps;
- a precompute failure must not change a successfully completed filing-index
  job.

Add `SUPPLY_CHAIN_GRAPH_PRECOMPUTE_ENABLED`, default `true`, to settings and both
environment examples. Document the cost and disable switch.

## 9. Versioning

Bump the graph prompt version so existing completed snapshots cannot mask the
new execution path:

```text
supply-chain-graph.2026-08-16-fast-preview-v6
```

Use the official API model ID `deepseek-v4-flash`. Preserve the current explicit
DeepSeek non-thinking request body:

```json
{"thinking":{"type":"disabled"}}
```

## 10. Required Tests

Backend tests must prove:

- deterministic planning performs zero `plan_sources` calls;
- selected sources are stable, bounded to three, fetched concurrently, and
  tolerate one optional failure;
- preview publication marks every public edge potential and pending;
- preview completion consumes user quota exactly once;
- system precompute consumes no quota;
- public pending replay runs enrichment directly;
- enrichment replacement is atomic and idempotent;
- enrichment failure leaves the preview readable and retryable;
- final enrichment sets complete status and preserves graph invariants;
- RQ orphan recovery and delayed retry behavior remain correct;
- internal Vercel preview and enrich steps are idempotent;
- filing-index completion triggers at most one precompute job.

Frontend tests must prove:

- job completion loads the preview immediately;
- pending preview polls the graph endpoint;
- polling stops after enrichment completes;
- pending UI shows background verification and suppresses the final
  insufficient-evidence warning;
- cached complete graph performs no polling.

Run these completion gates:

```bash
cd backend
./.venv/bin/pytest -q
./.venv/bin/ruff check app tests

cd ../frontend
./node_modules/.bin/vitest run
./node_modules/.bin/tsc --noEmit
./node_modules/.bin/eslint .
```

## 11. End-to-End Acceptance

With FastAPI, RQ SimpleWorker, Redis, MinIO, and Next.js running:

1. trigger a force refresh for MU using a fresh guest session;
2. measure from the accepted sync response to the first public pending graph;
3. require first public graph in 35 seconds or less under the existing local
   environment;
4. require at least the focus node and one evidence-cited potential edge;
5. require the same snapshot ID to become `enrichment_status="complete"`;
6. require the page to update without a manual refresh;
7. require the next non-force request to reuse the snapshot without starting a
   new graph job.

Report actual timings for preview and enrichment separately. If the local model
provider is rate-limited, report that external limitation with the recorded
stage timings and retain all deterministic validation evidence.

## 12. Change Boundaries

- Preserve the existing untracked `.superpowers/` directory and the existing
  2026-08-15 hardening plan/spec files.
- Preserve unrelated user changes.
- Use `apply_patch` for repository edits.
- Do not commit, push, migrate the database, or rewrite Git history.
- Keep functions and files within repository quality heuristics; extract focused
  helpers when pipeline or repository files would become difficult to review.
