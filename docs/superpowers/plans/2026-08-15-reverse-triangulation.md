# Reverse Triangulation for Supply-Chain Edges

**Goal:** Corroborate `potential` graph edges with the counterparty's own SEC
filings. Customer-concentration disclosure is mandatory (ASC 280 / Reg S-K)
for the *seller* side of a relationship, so the seller's 10-K/20-F can confirm
an edge the focus company's filings only imply.

**Approach:** Deterministic, LLM-free. Pattern-extract customer-concentration
statements from the seller's cached filing sections and alias-match the buyer.
No Alembic migration: counterparty filings persist through the existing
`Filing`/`FilingSection` tables (which doubles as the cross-graph cache), and
reverse evidence lands in the existing `GraphOfficialSource` (+
`GraphEdgeCitation` with `support_role='corroborating'`).

**UX contract:** First-generation latency unchanged. Two triggers:
1. On-demand: "Verify from counterparty filing" button on a `potential` edge
   (sync endpoint, seconds).
2. Bulk: RQ background task after graph publication upgrades edges
   progressively.

---

## Phase 1 — Extractor (`backend/app/supply_chain/reverse_evidence.py`)

- `extract_customer_concentration(sections, buyer_aliases)`:
  regex family for formulaic disclosures ("one customer accounted for X% of
  net revenue", "sales to <NAME> represented X%", "our largest customer…"),
  sentence-scoped excerpts, buyer matched by name/symbol aliases;
  anonymous disclosures ("Customer A") yield `no_disclosure` (honest miss).
- Pure functions; unit tests with real-world-shaped fixture passages
  (named match, anonymous, no concentration, multi-customer).

## Phase 2 — Verifier service (same module)

`ReverseEdgeVerifier.verify(snapshot_id, edge_id)`:
1. Load edge + nodes from the published snapshot; seller = source node
   (direction check against relationship types; skip `serves_market`).
2. Seller node must carry `symbol`/`cik` → else `not_public`.
3. `get_or_create_company` for the seller; filing from
   `latest_filing(company_id)` or `download_latest_annual_filing`
   (persists Filing + sections — the cache shared by every graph).
4. Run extractor with buyer aliases (target node names + symbol).
5. On match, idempotently (content-hash unique constraint) insert
   `GraphOfficialSource` (`sec_filing`, canonical_url = SEC URL,
   `artifact_key = "filing:{filing_id}"` pointer) + corroborating citation,
   and upgrade edge `potential → verified`.
6. Statuses: `upgraded | corroborated | no_disclosure | not_public |
   unsupported_edge`.

## Phase 3 — On-demand API

- `POST /companies/{symbol}/supply-chain-graph/edges/{edge_id}/reverse-verify`
  (companies router; agent principal; **no quota** — zero LLM cost).
- Response: status + refreshed edge payload + new citation.
- Frontend BFF allowlist entry for the new path.

## Phase 4 — Post-publish bulk task

- RQ task `run_reverse_verification(snapshot_id)` iterating `potential`
  edges with public sellers; polite pacing between counterparties.
- Enqueued after graph publication in the graph pipeline completion path.

## Phase 5 — Frontend

- Inspector: for `potential` edges show "Verify from counterparty filing";
  on success re-fetch the graph (edge flips to verified styling, citation
  appears with the counterparty quote). en/zh copy.
- Vitest coverage for the button flow.

## Phase 6 — Gates

- Backend: ruff + pytest (768 baseline) + new suites.
- Frontend: pnpm lint/test/build; Playwright suite stays green (feature is
  additive; fixtures gain nothing mandatory).

## Risks / limits (stated in UI copy where relevant)

- Only public counterparties are verifiable; private suppliers stay
  `potential`.
- Anonymous disclosures ("Customer A") cannot corroborate an edge — recall is
  bounded by naming practice; an optional LLM pass could lift recall later.
- Buyer alias matching is conservative (exact name/symbol variants) to keep
  false corroboration near zero; precision over recall.
