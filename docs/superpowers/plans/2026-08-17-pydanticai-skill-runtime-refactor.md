# PydanticAI Skill Runtime Refactor Decision Map

**Status:** Implemented and locally validated on 2026-08-17.

**Measured result:** Plain async orchestration p95 is 0.018 ms across 100 local
fake-provider runs, versus the frozen LangGraph p95 baseline of 3.366 ms. The
real PydanticAI ambiguous-router plus selected-skill answer path with two
`TestModel` calls, registry compilation, validators, and prompt metrics has a
7.527 ms p95 and 27,408 prompt bytes per request. Warm registry lookup p95 is
below 1 ms. Backend and frontend full suites pass.

**Goal:** Replace the LangGraph chat core and hand-maintained skill prompt layer
with one PydanticAI runtime, a typed `finance-skills` registry, deterministic
evidence providers, and a plain async orchestrator while preserving every public
API, persistence, citation, quota, and AI SDK streaming contract.

**Architecture:** FastAPI -> `ResearchOrchestrator` -> PydanticAI intent agent ->
Skill Registry -> deterministic SEC/Yahoo/Web providers -> PydanticAI answer agent
-> output validators -> existing citation binding and AI SDK stream.

**Migration rule:** Use a strangler migration behind dependency injection. Keep
the current runtime available until behavior, performance, and stream parity pass.
Remove LangGraph only in the final cleanup ticket.

**Scope boundary:** The company research chatbot is in scope. Supply-chain jobs,
ingestion workers, database schema, frontend message protocol, authentication, and
quota policy retain their current architecture.

## Performance Gates

These gates apply to every implementation ticket:

- Known greetings, overview requests, and deterministic finance intents: zero
  routing LLM calls.
- Standard research request: at most one answer-model call. Ambiguous request: at
  most one routing call plus one answer call. Output repair: one additional call
  only after validator failure.
- Skill discovery runs once at application startup. Warm registry lookup p95 is
  below 1 ms in an in-process benchmark.
- Fake-provider orchestration overhead p95 is at most 10 ms and no more than 5%
  slower than the frozen LangGraph baseline.
- Time to the first `stage` stream event is at most 50 ms in an in-process API
  benchmark.
- SEC, Yahoo, and independent internal retrieval remain concurrent. Web search
  keeps the existing evidence-completeness gate.
- Only selected skill instructions enter the prompt. Selected skill context has a
  configurable hard cap, initially 16 KiB, with deterministic truncation by
  section priority.
- Provider call counts, prompt bytes, model calls, stage duration, and validation
  retries are recorded per request.
- Fixed replay fixtures keep orchestration overhead within 5% of the frozen legacy
  graph baseline. The full PydanticAI replay enforces two model calls, p95 below
  25 ms with local transports, and a 32 KiB prompt-byte ceiling.

The frozen legacy fixture captured graph overhead and collaborator call counts. It
did not capture a realistic model transport or selected-skill prompt, so model-path
latency and token deltas cannot be reconstructed as a valid relative comparison.
The separate absolute replay gate prevents that historical measurement gap from
being presented as an A/B result.

## #1: Freeze Behavior And Performance Baseline

Status: Complete

Blocked by: none
Type: Prototype

### Question

What exact behavior and latency must the replacement preserve?

### Answer

Before dependency changes:

1. Separate and commit the current router, excerpt, web-query, and price-scenario
   fixes; preserve unrelated `.superpowers/` and hardening documents.
2. Add a bilingual golden matrix covering greeting, company overview, filing fact,
   complete internal evidence, current web fact, DCF, earnings, liquidity, options,
   SEPA, and short-horizon price scenarios.
3. Add an in-process benchmark with deterministic fake models/providers. Record
   route calls, answer calls, provider calls, prompt bytes, stage timestamps, and
   total duration.
4. Save the measured baseline as a small JSON fixture and document the hardware and
   command used. Compare relative values in CI; keep absolute gates for local
   orchestration only.

Acceptance: current full backend/frontend suites pass, the benchmark is repeatable,
and all Performance Gates have a measurable assertion.

## #2: Define Typed Skill Contracts

Status: Complete

Blocked by: #1
Type: Prototype

### Question

How does a vendored skill declare routing, inputs, execution, and output without a
second hand-maintained prompt catalog?

### Answer

Create `app/chat/skills/contracts.py` with:

- `SkillDefinition`: id, description, source path, trigger hints, required
  providers, required evidence fields, output contract, context limits.
- `SkillExecution`: selected skill, available inputs, missing inputs, evidence IDs,
  execution duration, status.
- `SkillSelection`: selected IDs, confidence, resolved question, retrieval strategy.

Store EquityLens-specific metadata in one compact sidecar manifest keyed by the
upstream skill ID. Treat each upstream `SKILL.md` as the instruction source of truth.
The sidecar contains application wiring only: provider mapping, preconditions, and
output schema.

Acceptance: all 11 vendored skills validate at startup; duplicate IDs, missing files,
unknown providers, and unresolved references fail with actionable errors.

## #3: Implement Cached Progressive Skill Loader

Status: Complete

Blocked by: #2
Type: Prototype

### Question

How can the full upstream skill content load with minimal latency and prompt cost?

### Answer

Create `app/chat/skills/registry.py`:

1. Parse and validate the manifest once through a cached FastAPI dependency.
2. Index only id, description, trigger hints, and requirements for routing.
3. Read full `SKILL.md` content only for selected skills.
4. Resolve referenced files inside the vendored skill directory with path-boundary
   checks and section-priority limits.
5. Cache immutable compiled prompts by `(upstream_commit, skill_ids, locale)`.

Delete `_SKILL_SUMMARIES` and `_SKILL_PLAYBOOKS` after parity. Keep provenance in
evidence metadata.

Acceptance: warm lookup p95 <1 ms, selected context <=16 KiB, unselected skill text
never appears in the answer prompt, and all loader security tests pass.

## #4: Introduce PydanticAI Intent Agent Behind Existing Protocol

Status: Complete

Blocked by: #2, #3
Type: Prototype

### Question

Can PydanticAI improve semantic selection while preserving the fast paths?

### Answer

Add PydanticAI as a pinned dependency and implement the existing `IntentRouter`
protocol:

- Keep deterministic greeting, overview, and high-confidence finance rules ahead of
  the model.
- Give the model only the lightweight registry index and conversation context.
- Use `SkillSelection` as the structured output type.
- Add an output validator for known skill IDs, maximum skill count, required paired
  skills, and valid retrieval strategy.
- Fall back to the deterministic router after timeout or provider failure.

Acceptance: golden routing accuracy is 100% for required skills, known intents make
zero routing calls, ambiguous intents make one call, and routing latency stays within
the baseline gate.

## #5: Build Deterministic Skill Executor

Status: Complete

Blocked by: #2, #3
Type: Prototype

### Question

How should selected skills obtain trustworthy data without an open-ended tool loop?

### Answer

Use the evidence pipeline as the deduplicated provider coordinator for existing SEC,
Yahoo, structured-context, and web services. Create `app/chat/skills/executor.py` to
evaluate every selected skill against the resulting approved evidence. Preserve these
rules:

- Start independent market and filing providers concurrently.
- Reuse current Yahoo TTL cache and filing/web artifact stores.
- Skip web when internal evidence satisfies the skill contract and the question has
  no recency/external marker.
- Emit explicit missing-input records instead of silently dropping a skill.
- Keep provider calculations in Python and expose assumptions/results as evidence.

Acceptance: every skill produces `SkillExecution`; provider coordination tests prove
concurrency; current evidence/citation contracts remain unchanged.

## #6: Introduce PydanticAI Answer Agent And Validators

Status: Complete

Blocked by: #3, #5
Type: Prototype

### Question

How can answers consistently execute the selected methodology?

### Answer

Implement the existing `AnswerAgent` protocol with PydanticAI:

- Dynamic instructions contain only selected compiled skills.
- `ResearchAnswerPlan` remains the public structured output.
- Skill-specific validators check required sections, evidence IDs, assumptions,
  calculations, units, scenario labels, and missing-input disclosure.
- A validator may request one model retry. Deterministic calculated fields remain
  authoritative and can repair presentation-only omissions locally.
- Citation binding stays in the service boundary.

Acceptance: refusal-style outputs fail relevant skill contracts, unsupported evidence
IDs fail validation, all golden answers meet their skill rubric, and normal answers use
one model call.

## #7: Replace LangGraph With Plain Async Orchestrator

Status: Complete

Blocked by: #4, #5, #6
Type: Prototype

### Question

Can a small orchestrator preserve graph behavior and stream semantics?

### Answer

Create `app/chat/orchestrator.py` with explicit typed stages:

`route -> retrieve/execute -> optional web -> compose/validate`.

The orchestrator yields the current stage names and final state through an async
iterator. Keep `ChatService` ownership of quota, persistence, replay, cancellation,
citations, error mapping, and AI SDK encoding. Run both orchestrators against the same
fake collaborators in parity tests; enable the new path through dependency injection.

Acceptance: event order, cancellation, retry, error codes, citations, persistence, and
frontend stream frames match current behavior; orchestration overhead satisfies the
10 ms and 5% gates.

## #8: Shadow Comparison And Cutover

Status: Complete

Blocked by: #7
Type: Prototype

### Question

When is the new runtime safe to make primary?

### Answer

Use fixture/replay shadowing in test and staging environments. Compare route decision,
selected skills, provider calls, evidence IDs, answer schema, citations, model calls,
tokens, and stage timing. Avoid duplicate live web/model calls: shadow runs consume
recorded model and provider responses.

Cut over when:

- Golden behavior passes 100%.
- Full test and coverage gates pass.
- p95 latency and token budgets pass.
- No public API, database, AI SDK stream, or citation snapshot changes appear.
- A rollback dependency switch has been exercised once.

## #9: Remove Legacy Runtime And Update Documentation

Status: Complete

Blocked by: #8
Type: Prototype

### Question

Which legacy components can be removed after cutover?

### Answer

Remove LangGraph, `app/chat/graph.py`, legacy router/planning adapters, duplicated skill
summaries/playbooks, the unused JSON recovery parser, feature switches, and parity-only
tests. Remove `langgraph` and any unused LangChain dependencies through `uv remove`,
then regenerate the lockfile. Package the vendored skills in Docker images and update
architecture, operations, skill provenance, performance baseline, and troubleshooting
documentation.

Acceptance: dependency scan shows one Agent runtime, full backend/frontend/e2e suites
pass, coverage remains >=80%, production build passes, and the final benchmark report
meets every Performance Gate.

## Delivery Order

Execute one ticket per focused change set: `#1 -> #2 -> #3 -> #4 -> #5 -> #6 -> #7
-> #8 -> #9`. Tickets #4 and #5 may be developed independently after #3, then integrated
before #6. Keep dependency and lockfile changes isolated in #4 and #9.

## Principal Risks

- Full skill text increases prompt size: progressive loading, section limits, and prompt
  byte metrics enforce the budget.
- Two runtimes during migration increase temporary complexity: existing protocols and a
  short-lived DI switch bound the overlap.
- Model validators can increase latency: deterministic repair handles calculated fields,
  and model retry remains capped at one.
- Provider duplication increases latency and rate-limit pressure: execution planning
  deduplicates requirements before concurrent dispatch.
- Dependency removal can affect unrelated modules: remove only imports proven unused by
  repository-wide search and full regression.
