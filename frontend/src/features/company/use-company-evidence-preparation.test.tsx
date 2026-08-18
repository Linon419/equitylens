import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useCompanyEvidencePreparation } from "./use-company-evidence-preparation";

describe("useCompanyEvidencePreparation", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("starts core evidence preparation when the company page opens", async () => {
    const requests: Array<{ method: string; path: string }> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      requests.push({ method, path });
      if (path.includes("chat-readiness")) {
        return Response.json(readiness("missing"));
      }
      if (path.includes("chat-index/sync")) {
        return Response.json({
          status: "accepted",
          filing_id: null,
          job: {
            id: "11111111-1111-4111-8111-111111111111",
            company_symbol: "AAPL",
            state: "queued",
            current_step: "queued",
            attempt_count: 0,
            retry_eligible: true,
            error_code: null,
            result_kind: "filing_index",
            snapshot_id: null,
            graph_snapshot_id: null,
            provider_run_id: "filing-index-job",
            created_at: "2026-08-16T00:00:00Z",
            updated_at: "2026-08-16T00:00:00Z",
          },
        }, { status: 202 });
      }
      throw new Error(`Unexpected request: ${method} ${path}`);
    });

    const { result, unmount } = renderHook(() =>
      useCompanyEvidencePreparation({ locale: "en-US", symbol: "AAPL" }),
    );

    await waitFor(() => expect(requests).toContainEqual({
      method: "POST",
      path: "/api/research/companies/AAPL/chat-index/sync",
    }));
    expect(result.current.preparing).toBe(true);
    expect(result.current.indexJob?.state).toBe("queued");
    unmount();
  });

  it("checks for incremental filings while ready evidence stays usable", async () => {
    const requests: Array<{ method: string; path: string }> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      requests.push({ method, path });
      if (path.includes("chat-readiness")) {
        return Response.json(readiness("ready"));
      }
      if (path.includes("chat-index/sync")) {
        return Response.json({
          status: "accepted",
          filing_id: null,
          job: {
            id: "22222222-2222-4222-8222-222222222222",
            company_symbol: "AAPL",
            state: "queued",
            current_step: "queued",
            attempt_count: 0,
            retry_eligible: true,
            error_code: null,
            result_kind: "filing_index",
            snapshot_id: null,
            graph_snapshot_id: null,
            provider_run_id: "incremental-index-job",
            created_at: "2026-08-16T00:00:00Z",
            updated_at: "2026-08-16T00:00:00Z",
          },
        }, { status: 202 });
      }
      throw new Error(`Unexpected request: ${method} ${path}`);
    });

    const { result, unmount } = renderHook(() =>
      useCompanyEvidencePreparation({ locale: "en-US", symbol: "AAPL" }),
    );

    await waitFor(() => expect(requests).toContainEqual({
      method: "POST",
      path: "/api/research/companies/AAPL/chat-index/sync",
    }));
    expect(result.current.preparing).toBe(false);
    expect(result.current.readiness?.filing_index.state).toBe("ready");
    unmount();
  });
});

function readiness(filingIndex: "missing" | "ready") {
  const ready = { state: "ready" as const, action: null };
  return {
    company_symbol: "AAPL",
    intelligence: ready,
    filing_text: ready,
    filing_index: filingIndex === "ready"
      ? ready
      : { state: "missing" as const, action: "filing_index" as const },
    supply_chain_graph: ready,
    web_recency: { state: "missing" as const, action: null },
  };
}
