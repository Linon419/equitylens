<div align="center">

# EquityLens

**Evidence-backed US equity research for individual investors.**

Connect a company's business model, value-chain position, SEC filings,
financial performance, market price, and valuation in one research workspace.

![Project Status](https://img.shields.io/badge/status-Phase%202%20beta-2563EB)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.139-009688?logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-16-000000?logo=next.js&logoColor=white)
![GPT-5.6](https://img.shields.io/badge/GPT--5.6-ready-111827?logo=openai&logoColor=white)
![Languages](https://img.shields.io/badge/UI-English%20%7C%20简体中文-2563EB)

Vercel hosts the Next.js web app. A long-lived Sydney VPS hosts FastAPI, Redis,
and the RQ Agent worker.

**[Live demo](https://equitylens-nu.vercel.app/en-US/dashboard)** · [Architecture walkthrough](docs/interview-walkthrough.md) · [Run it locally](#quick-start) · [Tests](#quality-gates)

</div>

![EquityLens supply-chain graph and company research Agent](docs/assets/equitylens-overview.png)

<p align="center"><em>Evidence-backed supply-chain mapping alongside a cited company research Agent.</em></p>

> [!IMPORTANT]
> **Phase 2 Beta.** Public company search, compact valuation context, four-year
> SEC financials, automated 10-K analysis, an AI-generated supply-chain graph,
> citation-backed research chat, guest quotas, Google authentication, and
> persistent watchlists are implemented.
> Market-data licensing review and production infrastructure remain launch gates.

## Key technical decisions

| Decision | Why it matters | Decision record |
|---|---|---|
| AI proposes; deterministic services publish | Model judgment remains useful while source, quota, schema, and persistence guarantees stay testable | [Platform design](docs/superpowers/specs/2026-07-13-us-equity-research-platform-design.md) |
| Every important claim carries a durable excerpt | Readers can inspect the evidence behind an answer | [Research chat design](docs/superpowers/specs/2026-07-14-company-research-chat-design.md) |
| Graph edges separate verified relationships from potential leads | Sparse corporate disclosures can be represented without overstating confidence | [Agentic graph design](docs/superpowers/specs/2026-07-14-agentic-supply-chain-graph-design.md) |

## Architecture

```mermaid
flowchart LR
    investor["Investor browser"] --> web["Next.js web app"]
    web --> bff["Same-origin research BFF"]
    bff --> api["Sydney VPS FastAPI API"]
    api --> db
    db[("PostgreSQL + pgvector")]
    api --> storage["Document storage"]
    api --> jobs["Durable job record"]
    jobs --> graphAgent["Supply-chain graph Agent"]
    api --> chat["Company research chat Agent"]
    jobs --> worker["RQ worker"]
    api --> sec["SEC EDGAR"]
    api --> market["Yahoo adapter"]
    api --> search["Tavily Search"]
    api --> llm["Structured LLM generation"]
    worker --> sec
    worker --> llm
    worker --> db
    graphAgent --> storage
    graphAgent --> llm
    chat --> db
    chat --> storage
    chat --> llm
    chat --> search
    db --> api
```

The project started from the open-source
[`fastapi-langchain-rag`](https://github.com/mazzasaverio/fastapi-langchain-rag) template in July 2026;
see [Acknowledgements](#acknowledgements) for what was retained.

## Why EquityLens

Retail investors often assemble company research across filings, quote pages,
spreadsheets, and disconnected notes. EquityLens is designed around one company
and six connected questions:

1. What does the company sell, and which businesses drive revenue?
2. Where does it sit in the industry value chain?
3. What does its 10-K filing actually say?
4. How are revenue, margins, cash flow, and balance-sheet quality changing?
5. How does the current price compare with earnings and peer valuations?
6. Which primary source supports each conclusion?

## Quick tour

| Goal | Fastest path | Evidence produced |
|---|---|---|
| See the product | Open the [live demo](https://equitylens-nu.vercel.app/en-US/dashboard), or start the Docker profile | Bilingual company search, financials, valuation, graph, and research chat |
| Exercise the full research flow | Search `AAPL`, run company analysis, generate the graph, then ask a filing question | Durable jobs, official-source excerpts, citations, and persisted conversation state |
| Evaluate without provider credentials | Use `MARKET_DATA_PROVIDER=synthetic` or run the deterministic integration journey below | Real routes and persistence with fabricated market values plus checked-in SEC, graph, and chat fixtures |
| Review engineering quality | Run the backend and frontend quality gates | Lint, unit, integration, coverage, type, build, and browser-test results |

The live path fetches company and market data on demand. The deterministic path
uses the same application contracts with local fixtures, making the core system
reviewable without spending model or search credits.

## Project status

| Capability | Status |
|---|---|
| Localized Next.js shell with browser language detection | Available |
| FastAPI application factory, provider contracts, and health endpoints | Available |
| PostgreSQL / pgvector schema managed by Alembic | Available |
| Reproducible Python and Node.js dependency locks | Available |
| Docker and Vercel deployment profiles | Available |
| Public bilingual dashboard and company search | Available |
| Current price, market cap, EPS, trailing P/E, and forward P/E | Available |
| Four fiscal years plus TTM from SEC Company Facts | Available |
| Automated annual and post-annual SEC filing retrieval | Available |
| AI-generated supply-chain graph with verified and potential edges | Available |
| Relationship evidence drawers with official-source excerpts | Available |
| Guest two/day and authenticated ten/day shared Agent job quotas | Available |
| Guest ten/day and authenticated ten/day independent chat quotas | Available |
| Google sign-in, rotating sessions, and persistent watchlists | Available |
| Citation-backed company research chat with durable citations | Available |
| Configurable GPT-5.6 conversation, clarification, and research routing | Available |
| Agent-directed Tavily or OpenAI web discovery | Available |
| Agent-selected market-analysis playbooks with Yahoo evidence | Available |
| Manual filing upload and editable valuation workbench | Planned |

The architecture walkthrough, request flows, quota semantics, and black-box
boundaries live in [`docs/interview-walkthrough.md`](docs/interview-walkthrough.md).
The detailed product design lives in
[`docs/superpowers/specs/2026-07-13-us-equity-research-platform-design.md`](docs/superpowers/specs/2026-07-13-us-equity-research-platform-design.md).
The shipped surface and launch gates are tracked in
[`docs/product-status.md`](docs/product-status.md).
The graph-specific decisions and implementation sequence live in the
[`agentic graph design`](docs/superpowers/specs/2026-07-14-agentic-supply-chain-graph-design.md)
and [`agentic graph plan`](docs/superpowers/plans/2026-07-14-agentic-supply-chain-graph.md).
The research-chat retrieval, citation, streaming, and lifecycle decisions live
in the [`company research chat design`](docs/superpowers/specs/2026-07-14-company-research-chat-design.md)
and [`company research chat plan`](docs/superpowers/plans/2026-07-14-company-research-chat.md).

## Deployment profiles and research flows

The provider contracts keep deployment-specific infrastructure at the edges:

| Profile | Web / API | Storage | Jobs |
|---|---|---|---|
| Vercel + VPS | Next.js on Vercel; API on Sydney VPS | VPS PostgreSQL / pgvector + private Vercel Blob | Redis + RQ on VPS |
| Docker | Next.js + FastAPI containers | PostgreSQL + private MinIO evidence bucket | Redis + RQ |

Graph generation uses deterministic source selection by default
(`select_deterministic_sources` in
[`backend/app/supply_chain/source_planner.py`](backend/app/supply_chain/source_planner.py))
to bound inputs from cached filings, latest SEC filings, and issuer official
sources, then runs `collect → extract → resolve → preview → conditional enrich → publish`
with AI extraction, entity interpretation, verification, and localization.
After publication, the RQ worker runs inline reverse verification to corroborate
`potential` edges from seller filings without blocking first paint.
Deterministic publication gates enforce source allowlists, evidence excerpts,
confidence thresholds, graph size (default `8–18` nodes; `deploy/vps/.env.example`
shows a `12–40` node override), and schema invariants. The shared guest pool
permits two accepted graph jobs per UTC day when devoted to graph research;
company intelligence uses the same pool. Authenticated users receive ten
accepted Agent jobs per UTC day. Active jobs and cached snapshots reuse the
existing result at zero quota cost.

Citation-backed company research chat combines an annual filing baseline
(`10-K` for domestic issuers or `20-F` for foreign private issuers), up to three
post-annual `10-Q` filings, up to four material `8-K`/`6-K` updates, the latest
available earnings-release exhibit, structured company context, and bounded
Agent-selected web evidence. Hybrid full-text and vector retrieval searches the
filing bundle with one query embedding and keeps citations grounded in exact
excerpts. The answer streams through the same-origin BFF. Guests receive ten
chat messages per UTC day and authenticated users receive ten chat messages per
UTC day, and guest conversations are retained for seven days. This message quota
is independent from the Agent job quota; filing-index preparation costs zero
units.

The configured reasoning model first reads the current message, company context, and conversation
history. It can answer conversational messages directly, ask one focused
clarification question, or resolve a follow-up into a standalone research
question. Only the research route enters filing retrieval, Tavily discovery,
and citation-source binding. Deterministic controls remain responsible for
quota, source policy, timeouts, persistence, and replay.

With `CHAT_WEB_SEARCH_PROVIDER=tavily`, the model decides whether external
evidence is material and generates up to three focused queries. Tavily discovers
candidate sources; the API independently validates, fetches, archives, and cites
approved pages. The default `basic` search depth uses one Tavily credit per query.
With a blank `TAVILY_API_KEY`, Tavily's rate-limited keyless mode keeps local
search available without an additional paid account.

For valuation, earnings, estimates, ETF, options, correlation, liquidity, SaaS,
SEPA, and direct Yahoo-data questions, the router selects up to three specialized
market-analysis playbooks. The API fetches skill-scoped data through `yfinance`,
computes deterministic market metrics where practical, and supplies those results
as citable evidence before the model writes the investor-facing explanation.

## GPT-5.6 integration

EquityLens uses GPT-5.6 as a configurable research-reasoning and structured-
generation layer. OpenAI's current model guide states that the `gpt-5.6` alias
routes to `gpt-5.6-sol`, the flagship GPT-5.6 model. The Responses API and
`pydantic-ai` handle agentic routing and answer planning, while a thin native
`AsyncOpenAI` adapter (`backend/app/core/ai_clients.py`) handles
schema-constrained generation, embeddings, and tool-bound research stages.

| Workflow | GPT-5.6 responsibility | Deterministic application responsibility |
|---|---|---|
| Company intelligence | Draft business analysis, verify claims, and localize verified findings | Fetch SEC filings, preserve excerpts, validate schemas, and publish snapshots |
| Supply-chain graph | Extract relationships, interpret entities, enrich/verify claims, and localize labels | Deterministically select bounded official sources, enforce allowlists, evidence thresholds, graph limits, artifact storage, and inline post-publish reverse verification |
| Research chat | Classify intent, resolve follow-ups, choose research tools, and plan the final answer | Apply quotas, retrieve filing chunks, bind citations, persist streams, and recover partial answers |
| Market analysis | Select up to three specialized playbooks and explain computed evidence | Fetch Yahoo payloads and calculate valuation, liquidity, earnings, options, and financial metrics |

Use this profile to run every reasoning stage through GPT-5.6:

```dotenv
OPENAI_API_KEY=replace-with-openai-key
OPENAI_BASE_URL=
LLM_API_KEY=
LLM_BASE_URL=
LLM_STRUCTURED_OUTPUT_METHOD=json_schema
RESEARCH_MODEL=gpt-5.6
CHAT_MODEL_OVERRIDE=gpt-5.6
SUPPLY_CHAIN_GRAPH_MODEL_OVERRIDE=gpt-5.6
CHAT_WEB_SEARCH_PROVIDER=openai
CHAT_EMBEDDING_MODEL=nvidia/nemotron-3-embed-1b
CHAT_EMBEDDING_DIMENSIONS=2048
CHAT_EMBEDDING_API_KEY=
CHAT_EMBEDDING_BASE_URL=
CHAT_EMBEDDING_ORGANIZATION=
CHAT_INDEX_SCHEMA_VERSION=filing-chunk.v2
```

Model selection remains explicit through environment variables. The checked-in
templates use `gpt-5-mini` as a cost-aware local fallback, while the GPT-5.6
profile above selects GPT-5.6 for every stage without changing provider
contracts or business logic.

Implementation entry points:

- [`backend/app/core/ai_clients.py`](backend/app/core/ai_clients.py) creates the
  OpenAI-compatible chat, embedding, and Responses clients.
- [`backend/app/research/openai_generator.py`](backend/app/research/openai_generator.py)
  runs structured company-intelligence generation.
- [`backend/app/supply_chain/openai_agent.py`](backend/app/supply_chain/openai_agent.py)
  drives graph research with bounded tools and schemas.
- [`backend/app/chat/agent/pydantic_agents.py`](backend/app/chat/agent/pydantic_agents.py)
  handles typed conversation routing and answer validation.
- [`backend/app/chat/orchestrator.py`](backend/app/chat/orchestrator.py) runs the
  low-overhead research stages and preserves the AI SDK stream contract.
- [`backend/app/chat/skills/registry.py`](backend/app/chat/skills/registry.py)
  loads selected vendored finance skills once and compiles bounded prompts.
- [`backend/app/chat/agent/citation_binding.py`](backend/app/chat/agent/citation_binding.py)
  keeps final claims attached to durable evidence.

Official reference: [OpenAI, GPT-5.6 model guide](https://developers.openai.com/api/docs/guides/latest-model.md).

## Further design notes

| Decision | Why it matters | Decision record |
|---|---|---|
| Market analysis uses bounded specialist playbooks | Tool selection stays interpretable and computed metrics remain reproducible | [`market_analysis_skills.py`](backend/app/chat/market/market_analysis_skills.py) |
| Deployment providers sit behind contracts | Docker and Vercel+VPS share domain logic and Redis/RQ workers while using different object-storage adapters | [Deployment guide](docs/deployment.md) |

The detailed specs and plans under [`docs/superpowers`](docs/superpowers) show
how product questions became implementation tasks, validation gates, and shipped
behavior.

## Repository layout

```text
.
├── frontend/          # Next.js 16 and React 19 web application
├── backend/           # FastAPI API, providers, tests, and Alembic migrations
├── deploy/            # Docker and Vercel operating guides
├── docs/              # Product design, engineering plans, and reference notes
└── scripts/           # Cross-deployment smoke checks
```

## Quick start

### Prerequisites

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Node.js 22 and Corepack
- PostgreSQL with pgvector, Redis, and S3-compatible object storage
- Docker with Compose for the full-stack container profile

### Run with Docker

```bash
cp .env.example .env
# Replace every credential placeholder in .env.
docker compose up --build --wait
./scripts/smoke.sh
```

Open `http://localhost:3000/en-US/dashboard`. The API is available at
`http://localhost:8000`, with liveness and readiness endpoints under
`/api/v1/health`.

Detailed operations: [`deploy/docker/README.md`](deploy/docker/README.md).

### Run the applications natively

Copy the local backend environment template and point it at your local
PostgreSQL, Redis, and S3-compatible services:

```bash
cp backend/.env.example backend/.env
cd backend
uv sync --frozen
uv run alembic upgrade head
uv run uvicorn app.app:app --reload
```

Run the RQ worker in another terminal:

```bash
cd backend
uv run rq worker --with-scheduler --worker-class rq.worker.SimpleWorker \
  --url redis://localhost:6379/0 company-intelligence
```

`SimpleWorker` keeps native development compatible with macOS process-safety
rules. The Docker worker continues to use RQ's fork-based worker.

Start the web application in a second terminal:

```bash
cd frontend
cp .env.example .env.local
corepack pnpm install --frozen-lockfile
corepack pnpm dev
```

Browser language detection selects `/en-US` or `/zh-CN`. The language selector
stores the user's choice in a cookie.

## Sample data and reproducible evaluation

Live mode retrieves companies, filings, and market data on demand. Reproducible
evaluation uses checked-in AAPL fixtures and synchronous providers, so reviewers
can exercise the real application routes and persistence model without external
API calls.

| Fixture group | Included evidence | Location |
|---|---|---|
| SEC | Company ticker universe, submissions, and Company Facts | [`backend/tests/fixtures/sec`](backend/tests/fixtures/sec) |
| Market mapper | Fabricated Yahoo-shaped search and quote payloads | [`backend/tests/fixtures/yahoo`](backend/tests/fixtures/yahoo) |
| Company research | Draft intelligence and verification verdicts | [`backend/tests/fixtures/research`](backend/tests/fixtures/research) |
| Supply chain | Official-source records, draft graph, and verification results | [`backend/tests/fixtures/supply_chain`](backend/tests/fixtures/supply_chain) |
| Research chat | Filing evidence, expected answers, and RAG evaluation cases | [`backend/tests/fixtures/chat`](backend/tests/fixtures/chat) |

Run the credential-free integration journey:

```bash
cd backend
uv run pytest tests/integration/test_company_research_journey.py \
  tests/integration/test_company_chat_journey.py \
  tests/chat/test_rag_evaluation.py -q
```

This test mode exercises the real routes, database models, quotas, pipeline,
citations, chat retrieval, Agent web decisions, streaming persistence, and
serializers with deterministic provider responses.

For a focused market-analysis check:

```bash
cd backend
uv run pytest \
  tests/chat/test_market_analysis_skills.py \
  tests/chat/test_yahoo_market_analysis.py -q
```

For the live product tour, start the full stack, open the dashboard, search
`AAPL` or `SNDK`, and use the company page to run analysis, inspect the graph,
and ask a research question. Live Agent stages require the configured OpenAI,
search, database, and storage credentials.

Research Agent deployment variables:

| Variable | Purpose |
|---|---|
| `SUPPLY_CHAIN_GRAPH_MODEL_OVERRIDE` | Optional graph-specific model; default `deepseek-v4-flash` |
| `SUPPLY_CHAIN_GRAPH_PRECOMPUTE_ENABLED` | Build a quota-free graph job after annual filing indexing; default `true` |
| `SUPPLY_CHAIN_GRAPH_STAGE_TIMEOUT_SECONDS` | Per-stage model timeout; default `120` |
| `SUPPLY_CHAIN_GRAPH_MAX_OUTPUT_TOKENS` | Graph model output ceiling; default `6000` |
| `BACKEND_URL` | Server-only VPS API origin used by the Vercel BFF |
| `REDIS_URL` | VPS Redis connection used by the API and RQ worker |
| `BLOB_READ_WRITE_TOKEN` | Private Vercel Blob access for official-source artifacts |
| `S3_ENDPOINT_URL`, `S3_BUCKET` | MinIO or S3-compatible graph artifact storage |
| `CHAT_WEB_ARTIFACT_PREFIX` | Private bounded web-evidence namespace; default `chat-web` |

Graph precompute does not consume a user's Agent quota. It still invokes the
configured graph model and therefore incurs provider usage; set
`SUPPLY_CHAIN_GRAPH_PRECOMPUTE_ENABLED=false` to disable it.

Chat defaults allocate ten guest messages and ten authenticated messages per
UTC day, retain guest conversations for seven days, retrieve at most eight
filing chunks, and fetch at most three bounded web pages when the Agent elects
to search. Every `CHAT_*` setting is documented in
[`docs/deployment.md`](docs/deployment.md) and both environment templates.

### Google authentication

Create an OAuth 2.0 Web application in Google Cloud Console and configure these
Authorized JavaScript origins:

- `http://localhost:3000`
- the Vercel Preview origin used for verification
- the Vercel Production origin
- the public Docker deployment origin

Set the same client ID as `GOOGLE_CLIENT_ID` for FastAPI and
`NEXT_PUBLIC_GOOGLE_CLIENT_ID` for Next.js. FastAPI validates the Google ID
token. Next.js stores the resulting EquityLens access and refresh tokens in
HttpOnly cookies. Set `FRONTEND_URL` to the exact public web origin used by each
environment so same-origin mutation checks remain valid behind a proxy.

## Deployment

### Vercel + VPS

[![Deploy EquityLens Web with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https%3A%2F%2Fgithub.com%2FLinon419%2Fequitylens&project-name=equitylens&env=BACKEND_URL%2CNEXT_PUBLIC_GOOGLE_CLIENT_ID%2CGUEST_SIGNING_SECRET%2CCOOKIE_SECURE&envDefaults=%7B%22COOKIE_SECURE%22%3A%22true%22%7D&envDescription=Deploy%20the%20Next.js%20web%20app%20after%20the%20VPS%20API%20is%20ready.&envLink=https%3A%2F%2Fgithub.com%2FLinon419%2Fequitylens%2Fblob%2Fmain%2Fdeploy%2Fvercel%2FREADME.md)

EquityLens uses a hybrid production profile:

1. Vercel builds only the `web` Service from `frontend/`.
2. A Sydney VPS runs PostgreSQL / pgvector, FastAPI, the RQ worker, Redis, and Caddy HTTPS.
3. The Vercel BFF calls the VPS through the server-only `BACKEND_URL`.
4. PostgreSQL uses a private Docker volume; verified daily dumps are retained
   locally for seven days and in private Vercel Blob for 30 days.
5. API and Agent containers remain warm between visits, removing Python
   serverless cold starts from ordinary company-page traffic.
6. Run Alembic through the VPS migration container before health checks.

The backend uses `DEPLOYMENT_TARGET=vps`, which combines private Vercel Blob
storage and Redis/RQ jobs.

The Deploy Button requests only the web runtime values: `BACKEND_URL`, the
Google browser client ID, shared request-signing secrets, and secure-cookie
mode. Database, model-provider, SEC, Blob, and quota values stay on the VPS.

VPS guide: [`deploy/vps/README.md`](deploy/vps/README.md). Vercel web guide:
[`deploy/vercel/README.md`](deploy/vercel/README.md).
The shared profile comparison and verification commands live in
[`docs/deployment.md`](docs/deployment.md).

### Docker

The Docker profile runs the web app, API, worker, PostgreSQL / pgvector, Redis,
and MinIO as one Compose project. See
[`deploy/docker/README.md`](deploy/docker/README.md) for lifecycle and
troubleshooting commands, including the SSE reverse-proxy contract.

## Health checks

| Service | Endpoint |
|---|---|
| Web | `GET /api/health` |
| API smoke alias | `GET /api/v1/health` |
| API liveness | `GET /api/v1/health/live` |
| API readiness | `GET /api/v1/health/ready` |

```bash
WEB_BASE_URL=https://web.example.com \
API_BASE_URL=https://api.example.com \
./scripts/smoke.sh
```

## Quality gates

```bash
cd backend
uv lock --check
uv run ruff check app tests
uv run pytest --cov=app --cov-report=term-missing --cov-fail-under=80
uv run alembic upgrade head
uv run alembic downgrade 20260714_0004
uv run alembic upgrade head

cd ../frontend
corepack pnpm install --frozen-lockfile
corepack pnpm test
corepack pnpm test:e2e
corepack pnpm exec tsc --noEmit
corepack pnpm lint
corepack pnpm build

cd ..
git diff --check
```

## How Codex accelerated development

Codex served as a repository-aware engineering collaborator across design,
implementation, validation, and delivery.

| Stage | Codex contribution | Developer-owned decision |
|---|---|---|
| Architecture discovery | Traced FastAPI dependencies, background jobs, Next.js BFF routes, persistence, and provider boundaries | Product scope and acceptable infrastructure complexity |
| Planning | Converted feature goals into scoped implementation plans, tests, and completion gates | Evidence policy, quota model, and release priorities |
| Implementation | Applied focused backend, frontend, test, and documentation patches across the monorepo | Final behavior, UX direction, and business rules |
| Debugging | Inspected processes, ports, logs, CSS output, browser DOM, and provider failures | Risk tolerance and operational tradeoffs |
| Verification | Ran pytest, Ruff, Vitest, TypeScript, production builds, health checks, and responsive browser checks | Acceptance criteria and release approval |
| Delivery | Reviewed staged scope, preserved local-only artifacts, and prepared intentional Git commits | Commit boundaries and publication timing |

This workflow shortened the loop from observation to verified change. Codex
handled repetitive repository navigation and cross-stack validation, while the
developer retained ownership of source trust, investment-domain semantics,
model/provider selection, and final product judgment.

The design and execution records under [`docs/superpowers`](docs/superpowers)
preserve key assumptions and implementation sequences for later review.

## Data-source boundaries

The complete source-by-source policy is recorded in
[`DATA_SOURCES.md`](DATA_SOURCES.md).

- SEC EDGAR supplies company identity, annual and incremental filing documents,
  earnings-release exhibits, and XBRL Company Facts. Set `SEC_USER_AGENT` to an
  application name and monitored contact email, and respect the SEC's published
  automated-access policy.
- `MARKET_DATA_PROVIDER=synthetic` is the credential-free profile. It serves
  deterministic fabricated quotes from repository code, labels every snapshot
  `synthetic-evaluation-v1`, and disables direct Yahoo market-analysis
  collection in research chat.
- `MARKET_DATA_PROVIDER=yahoo` enables the replaceable Yahoo / `yfinance`
  adapter for local research. Any public or commercial deployment using this
  profile requires its own data-license review against the
  [Yahoo Terms of Service](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html)
  and [Yahoo Developer Network Guidelines](https://legal.yahoo.com/us/en/yahoo/guidelines/ydn/index.html).
- Agent-selected web evidence is fetched through the configured OpenAI or Tavily
  provider and preserves the original page URL, bounded excerpt, retrieval time,
  and source classification.
- Company conclusions come from automated model output and retain citations to
  the underlying SEC filing excerpt.

## Engineering challenges and lessons

| Challenge | Engineering response | Lesson |
|---|---|---|
| Fluent answers can outrun their evidence | Citation binding, durable excerpts, answer recovery, and publication-time validation | Trust depends on the retrieval and validation system surrounding the model |
| Financial concepts vary across filings and providers | SEC-first definitions, provider adapters, deterministic calculations, and explicit provenance | Reviewable calculations create a stronger foundation for model explanations |
| Corporate relationships are sparse and ambiguously described | Verified and potential edge classes, confidence thresholds, and official-source artifacts | Uncertainty belongs in the product data model and interface |
| Long-running research crosses HTTP, queues, storage, and model providers | Durable job records, idempotent stages, retry eligibility, and replayable streams | Agent workflows require lifecycle engineering as much as prompt engineering |
| Docker and Vercel+VPS deployments use different infrastructure | Provider contracts isolate storage, model/search, and market-data adapters from domain logic | Deployment portability starts with explicit boundaries |

## Roadmap

- Manual filing upload and user-owned source libraries
- Saved research notes and exports
- Editable DCF, peer-multiple, and valuation-scenario workbench
- Licensed production market-data adapter
- Additional filing types and refresh policies

## Contributing

Issues and pull requests are welcome during the Phase 2 beta.

1. Open an [issue](https://github.com/Linon419/equitylens/issues) for a feature,
   defect, or design proposal.
2. Create a focused branch and include tests or documentation for the change.
3. Run the relevant quality gates locally.
4. Open a pull request that explains the user impact and verification evidence.

## Security

- Store credentials in `.env`, Vercel Environment Variables, or your secret
  manager.
- Keep `.env` files, API keys, database URLs, and tokens out of commits and
  Deploy Button defaults.
- Report sensitive findings privately to the repository owner before opening a
  public issue.

## License

EquityLens is distributed under the [MIT License](LICENSE). Retained upstream
copyright and license texts are listed in
[Third-party notices](THIRD_PARTY_NOTICES.md).

## Acknowledgements

EquityLens builds on the original FastAPI, LangChain, PostgreSQL / pgvector,
ingestion, and infrastructure foundation from
[mazzasaverio/fastapi-langchain-rag](https://github.com/mazzasaverio/fastapi-langchain-rag).
Thank you to Saverio Mazza and the project's contributors for sharing that work.

The research Agent's market-analysis playbooks are adapted from the MIT-licensed
[himself65/finance-skills](https://github.com/himself65/finance-skills), including
its valuation, earnings, estimates, ETF, options, SEPA, correlation, liquidity,
and `yfinance` workflows. Thank you to Alex Yang and the project's contributors.
The reviewed upstream snapshot is pinned in `vendor/finance-skills/manifest.json`.
Run `python scripts/sync_finance_skills.py --check` to detect an upstream update and
`python scripts/sync_finance_skills.py --update` to refresh the vendored snapshot
before reviewing the generated diff and running the backend regression tests.

This repository evolves the foundation into a product-specific US equity
research platform with a localized React interface, reproducible engineering
baseline, provider boundaries, database migration authority, and Vercel / Docker
deployment profiles.

## Disclaimer

EquityLens is research and educational software. Its outputs may contain errors,
delays, or incomplete information. Investment decisions require independent
verification and professional advice appropriate to the investor's situation.
