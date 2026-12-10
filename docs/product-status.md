# Product status

Status date: 2026-07-15
Release stage: Phase 2 beta

## Implemented user journey

1. A visitor opens the English or Chinese public research dashboard.
2. Company search resolves a US ticker through a replaceable market provider.
3. The company dossier presents identity, sector, industry, current price,
   market cap, EPS, trailing P/E, forward P/E, and source timestamps.
4. SEC Company Facts supplies four fiscal years plus TTM for revenue, net
   income, operating cash flow, capital expenditure, and free cash flow.
5. The company page reads a cached research snapshot when one exists. A missing
   snapshot adds zero Agent-quota request and zero background generation job;
   market, financial, graph, filing, and chat evidence remain available.
6. Cached key-business research retains citation IDs, filing sections, capped
   excerpts, and source links without exposing a separate generation control.
7. The supply-chain pipeline deterministically selects bounded official sources
   (`select_deterministic_sources` across cached filings, latest SEC filings,
   and issuer official pages), runs `collect → extract → resolve → preview →
   conditional enrich → publish` with AI extraction, verification, and
   localization, publishes an `8–18` node graph by default (`12–40` in the
   `deploy/vps/.env.example` deployment override), and runs inline reverse
   verification after publication to corroborate `potential` edges.
8. Investors can inspect verified and potential relationships, exact official
   excerpts, evidence URLs, upstream/downstream layers, and related public
   companies that can become the next research center.
9. Visitors receive two accepted Agent jobs per UTC day across the shared
   intelligence and graph quota pool. Authenticated users receive ten. The
   browser requests this quota lazily after a graph action or from a cached graph.
10. Retryable graph failures refund quota idempotently and preserve the latest
    published graph during refresh.
11. Google users can persist and remove watchlist companies.
12. Investors can open a company-scoped research panel, prepare the latest
    annual-plus-incremental filing indexes at zero quota cost, synthesize company context on demand,
    and ask questions in English or Chinese.
13. DeepSeek routes conversation, clarification, and research turns, resolves
    follow-ups from history, selects relevant market-analysis playbooks, and
    sends research questions through filing full-text, vector retrieval, Yahoo
    analysis, and Agent-directed Tavily discovery.
14. Answers stream incrementally and persist with filing, market, financial,
    graph, and web citations that retain exact supporting excerpts.
15. Guests receive ten chat messages per UTC day in an independent quota pool;
    authenticated users receive ten. Guest conversations expire after seven
    days, and retryable system failures refund quota idempotently.

## Implemented engineering surface

| Surface | Current implementation |
|---|---|
| Frontend | Next.js 16, React 19, bilingual public dashboard and dossier |
| Backend | FastAPI, SQLModel, Alembic, provider contracts |
| Market context | Yahoo development adapter with cache and stale fallback |
| Financials | SEC XBRL Company Facts mapping with annual/TTM provenance |
| Filings | Annual baseline plus bounded post-annual 10-Q/8-K/6-K selection, compressed artifact persistence, section parsing |
| Intelligence | Structured generation, verification, localization invariants, citations |
| Supply-chain graph | Deterministic official-source selection + AI extraction/enrichment/verification/localization, deterministic publication gates, and inline post-publish reverse verification |
| Graph evidence | Private S3/MinIO or Vercel Blob artifacts with public capped excerpts |
| Research chat | Available: model-directed routing, 11 market-analysis playbooks, Yahoo-derived evidence, annual-plus-incremental hybrid filing retrieval, Agent-selected web evidence, SSE, and citation-source binding |
| Jobs | Database state machine with Redis/RQ worker queue |
| Identity | Signed guest principal, rotating Google sessions, same-origin BFF |
| Quality | Backend pytest + branch coverage gate (≥80%), Ruff, Vitest, ESLint, TypeScript, Next.js production build, and Playwright Chromium E2E |

## Historical release validation (2026-07-15)

The native and Vercel-build research surface passed the backend suite, Ruff,
deployment contract tests, frontend tests, TypeScript, ESLint, the Next.js
production build, and Chromium journeys on 2026-07-15. Docker descriptor
structure passed YAML and contract validation. Docker Compose config and image
builds remain a release-host gate.

The approved research-chat scope and implementation sequence are recorded in
the [company research chat design](superpowers/specs/2026-07-14-company-research-chat-design.md)
and [company research chat plan](superpowers/plans/2026-07-14-company-research-chat.md).

## Launch gates

- Licensed production market-data source and redistribution terms
- Production PostgreSQL, Redis, RQ worker monitoring, and secret management
- Object-storage adapter for large filing libraries and lifecycle policies
- Model evaluation set for business and value-chain claim quality
- Abuse telemetry, rate monitoring, privacy review, and incident runbooks
- Accessibility and cross-browser release audit
- Docker Compose config and image build on a Docker-enabled release host

## Planned product work

- Manual filing upload
- Editable DCF, peer-multiple, and valuation-scenario workbench
- Saved notes and research history
- 10-Q and additional source coverage
- Company refresh policies and change detection

The shipped interface focuses on business understanding, industry position,
financial context, and source evidence. Historical price charts remain outside
the current product scope.
