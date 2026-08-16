import { useCallback, useEffect, useState } from "react";

import type { Locale } from "@/lib/i18n";
import {
  parseResearchResponse,
  type GraphSyncResponse,
  type IngestionJob,
  type JobStatus,
  type QuotaStatus,
  type SupplyChainGraphResponse,
} from "@/lib/research/types";

const POLL_INTERVAL_MS = 2_000;
const GRAPH_EVIDENCE = "verified,potential";
type PollMode = "job" | "graph" | null;

class GraphNotFoundError extends Error {}

export function useSupplyChainResearch({
  initialGraph,
  initialQuota,
  locale,
  onQuotaChange,
  symbol,
}: {
  initialGraph: SupplyChainGraphResponse | null;
  initialQuota?: QuotaStatus;
  locale: Locale;
  onQuotaChange?: (quota: QuotaStatus) => void;
  symbol: string;
}) {
  const [graph, setGraph] = useState(initialGraph);
  const [quota, setQuota] = useState(initialGraph?.quota ?? initialQuota ?? null);
  const [job, setJob] = useState<IngestionJob | null>(initialGraph?.refresh_job ?? null);
  const [pollMode, setPollMode] = useState<PollMode>(() =>
    initialPollMode(initialGraph),
  );
  const [pollVersion, setPollVersion] = useState(0);
  const [pending, setPending] = useState(false);
  const [requestError, setRequestError] = useState(false);
  const [limitReached, setLimitReached] = useState(false);
  const [syncedInitialGraph, setSyncedInitialGraph] = useState(initialGraph);
  const [syncedInitialQuota, setSyncedInitialQuota] = useState(initialQuota);
  const language = locale === "zh-CN" ? "zh" : "en";

  if (initialGraph !== syncedInitialGraph) {
    setSyncedInitialGraph(initialGraph);
    setGraph(initialGraph);
    setJob(initialGraph?.refresh_job ?? null);
    setPollMode(initialPollMode(initialGraph));
    setRequestError(false);
    setLimitReached(false);
    if (initialGraph) setQuota(initialGraph.quota);
  }

  if (initialQuota !== syncedInitialQuota) {
    setSyncedInitialQuota(initialQuota);
    if (initialQuota) setQuota(initialQuota);
  }

  const updateQuota = useCallback((nextQuota: QuotaStatus) => {
    setQuota(nextQuota);
    onQuotaChange?.(nextQuota);
  }, [onQuotaChange]);

  const reloadGraph = useCallback(async (signal?: AbortSignal) => {
    const params = new URLSearchParams({ locale: language, evidence: GRAPH_EVIDENCE });
    const response = await fetch(
      `/api/research/companies/${symbol}/supply-chain-graph?${params}`,
      { cache: "no-store", signal },
    );
    if (response.status === 404) throw new GraphNotFoundError();
    if (!response.ok) throw new Error("graph reload failed");
    const next = parseResearchResponse("supplyChainGraph", await response.json());
    setGraph(next);
    updateQuota(next.quota);
    return next;
  }, [language, symbol, updateQuota]);

  /**
   * Corroborate one potential edge against the seller's own SEC filing.
   * Deterministic and quota-free on the backend, so the only cost is the
   * round trip; the graph is reloaded so an upgraded edge restyles itself.
   */
  const verifyEdge = useCallback(async (edgeId: string) => {
    const response = await fetch(
      `/api/research/companies/${symbol}/supply-chain-graph/edges/${edgeId}/reverse-verify`,
      { method: "POST", headers: { "content-type": "application/json" } },
    );
    if (!response.ok) throw new Error("reverse verification failed");
    const outcome = (await response.json()) as { status: string };
    if (outcome.status === "upgraded" || outcome.status === "corroborated") {
      await reloadGraph();
    }
    return outcome.status;
  }, [reloadGraph, symbol]);

  const reloadQuota = useCallback(async (signal?: AbortSignal) => {
    const response = await fetch("/api/research/agent-quota", {
      cache: "no-store",
      signal,
    });
    if (!response.ok) throw new Error("quota reload failed");
    const next = parseResearchResponse("quota", await response.json());
    updateQuota(next);
    return next;
  }, [updateQuota]);

  useEffect(() => {
    if (!pollMode) return;
    if (pollMode === "job" && (!job || isTerminalGraphJob(job.state))) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        if (pollMode === "graph") {
          let nextGraph: SupplyChainGraphResponse;
          try {
            nextGraph = await reloadGraph(controller.signal);
          } catch (error) {
            if (error instanceof GraphNotFoundError) {
              setRequestError(true);
              setPollMode(null);
              return;
            }
            throw error;
          }
          setJob(nextGraph.refresh_job);
          if (nextGraph.snapshot.enrichment_status === "pending") {
            setPollVersion((current) => current + 1);
          } else {
            setPollMode(null);
          }
          return;
        }
        const response = await fetch(`/api/research/jobs/${job!.id}`, {
          cache: "no-store",
          signal: controller.signal,
        });
        if (!response.ok) throw new Error("job poll failed");
        const nextJob = parseResearchResponse("job", await response.json());
        if (nextJob.state === "completed" && nextJob.graph_snapshot_id) {
          const nextGraph = await reloadGraph(controller.signal);
          setJob(nextGraph.refresh_job);
          setPollMode(initialPollMode(nextGraph));
        } else if (nextJob.state === "failed") {
          let nextGraph: SupplyChainGraphResponse | null = null;
          try {
            nextGraph = await reloadGraph(controller.signal);
          } catch (error) {
            if (isAbortError(error)) throw error;
            try {
              await reloadQuota(controller.signal);
            } catch (quotaError) {
              if (isAbortError(quotaError)) throw quotaError;
              setRequestError(true);
            }
          }
          setJob(nextGraph?.refresh_job ?? nextJob);
          setPollMode(nextGraph ? initialPollMode(nextGraph) : null);
        } else {
          setJob(nextJob);
        }
      } catch (error) {
        if (isAbortError(error)) return;
        setRequestError(true);
        setPollMode(null);
      }
    }, POLL_INTERVAL_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [graph?.snapshot.id, job, pollMode, pollVersion, reloadGraph, reloadQuota]);

  async function startGraph(forceRefresh: boolean) {
    if (pending) return;
    setPending(true);
    setRequestError(false);
    setLimitReached(false);
    try {
      const response = await fetch(`/api/research/companies/${symbol}/supply-chain-graph/sync`, {
        body: JSON.stringify({ force_refresh: forceRefresh }),
        headers: { "content-type": "application/json" },
        method: "POST",
      });
      if (response.status === 429) {
        setLimitReached(true);
        return;
      }
      if (!response.ok) throw new Error("graph sync failed");
      const payload = parseResearchResponse("graphSync", await response.json());
      updateQuota(payload.quota);
      await handleSyncResponse(payload);
    } catch {
      setRequestError(true);
    } finally {
      setPending(false);
    }
  }

  async function handleSyncResponse(payload: GraphSyncResponse) {
    if (payload.status === "reused_snapshot") {
      const nextGraph = await reloadGraph();
      setJob(nextGraph.refresh_job);
      setPollMode(initialPollMode(nextGraph));
      return;
    }
    setJob(payload.job);
    setPollMode("job");
    setPollVersion((current) => current + 1);
  }

  async function retryGraph() {
    if (!job || pending) return;
    setPending(true);
    setRequestError(false);
    try {
      const response = await fetch(`/api/research/jobs/${job.id}/retry`, { method: "POST" });
      if (!response.ok) throw new Error("graph retry failed");
      setJob(parseResearchResponse("job", await response.json()));
      setPollMode("job");
    } catch {
      setRequestError(true);
    } finally {
      setPending(false);
    }
  }

  return {
    graph,
    job,
    limitReached,
    pending,
    quota,
    requestError,
    retryGraph,
    startGraph,
    verifyEdge,
  };
}

export function isTerminalGraphJob(state: JobStatus) {
  return state === "completed" || state === "failed";
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

function initialPollMode(graph: SupplyChainGraphResponse | null): PollMode {
  if (graph?.snapshot.enrichment_status === "pending") return "graph";
  if (graph?.refresh_job && !isTerminalGraphJob(graph.refresh_job.state)) {
    return "job";
  }
  return null;
}
