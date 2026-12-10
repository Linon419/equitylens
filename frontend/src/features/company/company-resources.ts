import {
  parseResearchResponse,
  type Company,
  type FinancialsResponse,
  type IntelligenceResponse,
  type MarketResponse,
  type SupplyChainGraphResponse,
} from "@/lib/research/types";

export type Resources = {
  loading: boolean;
  notFound: boolean;
  company?: Company;
  market?: MarketResponse;
  financials?: FinancialsResponse;
  intelligence?: IntelligenceResponse;
  supplyChainGraph?: SupplyChainGraphResponse;
  unavailable: string[];
};

export class ResearchResponseError extends Error {
  constructor(public status: number) {
    super(`Research response failed: ${status}`);
  }
}

export type ResourceKind = Parameters<typeof parseResearchResponse>[0];

export async function loadResource<T>(
  kind: ResourceKind,
  url: string,
  signal: AbortSignal,
): Promise<T> {
  let response = await fetch(url, { cache: "no-store", signal });
  if (response.status >= 500) {
    await abortableDelay(retryDelay(response), signal);
    response = await fetch(url, { cache: "no-store", signal });
  }
  if (!response.ok) {
    throw new ResearchResponseError(response.status);
  }
  return parseResearchResponse(kind, await response.json()) as T;
}

export function retryDelay(response: Response): number {
  const seconds = Number(response.headers.get("retry-after"));
  return Number.isFinite(seconds) && seconds > 0
    ? Math.min(seconds * 1_000, 5_000)
    : 500;
}

export function abortableDelay(
  milliseconds: number,
  signal: AbortSignal,
): Promise<void> {
  if (signal.aborted) {
    return Promise.reject(new DOMException("Aborted", "AbortError"));
  }
  return new Promise<void>((resolve, reject) => {
    const timer = globalThis.setTimeout(resolve, milliseconds);
    signal.addEventListener(
      "abort",
      () => {
        globalThis.clearTimeout(timer);
        reject(new DOMException("Aborted", "AbortError"));
      },
      { once: true },
    );
  });
}

function fulfilled<T>(result: PromiseSettledResult<T>): T | undefined {
  return result.status === "fulfilled" ? result.value : undefined;
}

function rejectedWithStatus<T>(
  result: PromiseSettledResult<T>,
  status: number,
): boolean {
  return (
    result.status === "rejected" &&
    result.reason instanceof ResearchResponseError &&
    result.reason.status === status
  );
}

export async function loadCachedResearch(
  symbol: string,
  language: "en" | "zh",
  signal: AbortSignal,
): Promise<Partial<Resources>> {
  const [intelligence] = await Promise.allSettled([
    loadResource<IntelligenceResponse>(
      "intelligence",
      `/api/research/companies/${symbol}/intelligence?locale=${language}`,
      signal,
    ),
  ]);
  return {
    intelligence: fulfilled(intelligence),
    unavailable: [],
  };
}

export async function loadContextResources(
  symbol: string,
  language: "en" | "zh",
  signal: AbortSignal,
): Promise<Partial<Resources>> {
  const results = await Promise.allSettled([
    loadResource<MarketResponse>(
      "market",
      `/api/research/companies/${symbol}/market`,
      signal,
    ),
    loadResource<FinancialsResponse>(
      "financials",
      `/api/research/companies/${symbol}/financials`,
      signal,
    ),
    loadResource<SupplyChainGraphResponse>(
      "supplyChainGraph",
      `/api/research/companies/${symbol}/supply-chain-graph?locale=${language}&evidence=verified%2Cpotential`,
      signal,
    ),
  ]);
  const [market, financials, supplyChainGraph] = results;
  const graphMissing = rejectedWithStatus(supplyChainGraph, 404);
  const unavailable = results
    .map((result, index) => {
      const resource = ["market", "financials", "supplyChainGraph"][index];
      const expectedEmptyState =
        resource === "supplyChainGraph" && graphMissing;
      return result.status === "rejected" && !expectedEmptyState
        ? resource
        : null;
    })
    .filter((value): value is string => value !== null);
  return {
    market: fulfilled(market),
    financials: fulfilled(financials),
    supplyChainGraph: fulfilled(supplyChainGraph),
    unavailable,
  };
}

export function mergeResourceGroup(
  current: Resources,
  update: Partial<Resources>,
  refreshedResources: readonly string[],
): Resources {
  const refreshed = new Set(refreshedResources);
  return {
    ...current,
    ...update,
    unavailable: [
      ...current.unavailable.filter((resource) => !refreshed.has(resource)),
      ...(update.unavailable ?? []),
    ],
  };
}
