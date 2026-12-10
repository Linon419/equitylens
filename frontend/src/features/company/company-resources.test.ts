import { afterEach, describe, expect, it, vi } from "vitest";

import {
  companyFixture,
  financialsFixture,
  intelligenceFixture,
  marketFixture,
  supplyChainGraphCachedFixture,
} from "@/test/company-fixtures";

import {
  ResearchResponseError,
  loadCachedResearch,
  loadContextResources,
  loadResource,
  mergeResourceGroup,
  retryDelay,
  type Resources,
} from "./company-resources";

describe("company-resources", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("retries a 5xx response once after the default 500ms delay with cache no-store", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValueOnce(Response.json(companyFixture));

    const controller = new AbortController();
    const promise = loadResource(
      "company",
      "/api/research/companies/AAPL",
      controller.signal,
    );

    await vi.advanceTimersByTimeAsync(499);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith("/api/research/companies/AAPL", {
      cache: "no-store",
      signal: controller.signal,
    });

    await vi.advanceTimersByTimeAsync(1);
    const company = await promise;
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(company).toEqual(companyFixture);
  });

  it("caps Retry-After at 5 seconds and only retries once on persistent 5xx", async () => {
    vi.useFakeTimers();
    expect(
      retryDelay(new Response(null, { status: 503, headers: { "retry-after": "30" } })),
    ).toBe(5_000);
    expect(
      retryDelay(new Response(null, { status: 503, headers: { "retry-after": "2" } })),
    ).toBe(2_000);
    expect(retryDelay(new Response(null, { status: 503 }))).toBe(500);

    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(null, { status: 503, headers: { "retry-after": "12" } }),
      )
      .mockResolvedValueOnce(new Response(null, { status: 502 }));

    const controller = new AbortController();
    const promise = loadResource(
      "company",
      "/api/research/companies/AAPL",
      controller.signal,
    );
    const assertion = expect(promise).rejects.toMatchObject({
      status: 502,
    });

    await vi.advanceTimersByTimeAsync(4_999);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1);
    await assertion;
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("does not retry 4xx responses and rejects with ResearchResponseError", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(null, { status: 404 }));

    const controller = new AbortController();
    await expect(
      loadResource("company", "/api/research/companies/MISSING", controller.signal),
    ).rejects.toSatisfy(
      (error: unknown) =>
        error instanceof ResearchResponseError && error.status === 404,
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("cancels an in-flight retry backoff when the AbortSignal aborts", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(null, { status: 503, headers: { "retry-after": "4" } }),
      );

    const controller = new AbortController();
    const promise = loadResource(
      "company",
      "/api/research/companies/AAPL",
      controller.signal,
    );
    const assertion = expect(promise).rejects.toMatchObject({ name: "AbortError" });

    await vi.advanceTimersByTimeAsync(100);
    controller.abort();
    await assertion;
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("requests locale and verified,potential graph params and treats graph 404 as an expected empty state", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (input) => {
        const url = String(input);
        if (url.endsWith("/market")) return Response.json(marketFixture);
        if (url.endsWith("/financials")) return Response.json(financialsFixture);
        if (url.includes("/supply-chain-graph")) {
          return new Response(null, { status: 404 });
        }
        return new Response(null, { status: 404 });
      });

    const controller = new AbortController();
    const result = await loadContextResources("AAPL", "zh", controller.signal);

    expect(fetchMock.mock.calls.map(([url]) => String(url))).toEqual([
      "/api/research/companies/AAPL/market",
      "/api/research/companies/AAPL/financials",
      "/api/research/companies/AAPL/supply-chain-graph?locale=zh&evidence=verified%2Cpotential",
    ]);
    expect(result.market).toEqual(marketFixture);
    expect(result.financials).toEqual(financialsFixture);
    expect(result.supplyChainGraph).toBeUndefined();
    expect(result.unavailable).toEqual([]);
  });

  it("treats missing intelligence as empty without marking unavailable or triggering sync", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(null, { status: 404 }));

    const controller = new AbortController();
    const result = await loadCachedResearch("AAPL", "zh", controller.signal);

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/research/companies/AAPL/intelligence?locale=zh",
      { cache: "no-store", signal: controller.signal },
    );
    expect(result.intelligence).toBeUndefined();
    expect(result.unavailable).toEqual([]);
  });

  it("preserves both resource groups cleanly when secondary groups finish out of order", async () => {
    let resolveIntelligence!: (response: Response) => void;
    const intelligencePending = new Promise<Response>((resolve) => {
      resolveIntelligence = resolve;
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/intelligence")) return intelligencePending;
      if (url.endsWith("/market")) return new Response(null, { status: 400 });
      if (url.endsWith("/financials")) return Response.json(financialsFixture);
      if (url.includes("/supply-chain-graph")) {
        return Response.json(supplyChainGraphCachedFixture);
      }
      return new Response(null, { status: 404 });
    });

    const controller = new AbortController();
    let state: Resources = {
      loading: false,
      notFound: false,
      company: companyFixture,
      unavailable: [],
    };

    const cachedPromise = loadCachedResearch("AAPL", "en", controller.signal);
    const contextPromise = loadContextResources("AAPL", "en", controller.signal);

    // Context group finishes first (with market unavailable).
    const contextUpdate = await contextPromise;
    state = mergeResourceGroup(state, contextUpdate, [
      "market",
      "financials",
      "supplyChainGraph",
    ]);
    expect(state.financials).toEqual(financialsFixture);
    expect(state.supplyChainGraph).toEqual(supplyChainGraphCachedFixture);
    expect(state.unavailable).toEqual(["market"]);
    expect(state.intelligence).toBeUndefined();

    // Cached intelligence group finishes second and must not clobber context group or unavailable.
    resolveIntelligence(Response.json(intelligenceFixture));
    const cachedUpdate = await cachedPromise;
    state = mergeResourceGroup(state, cachedUpdate, ["intelligence"]);
    expect(state.intelligence).toEqual(intelligenceFixture);
    expect(state.financials).toEqual(financialsFixture);
    expect(state.supplyChainGraph).toEqual(supplyChainGraphCachedFixture);
    expect(state.unavailable).toEqual(["market"]);
  });
});
