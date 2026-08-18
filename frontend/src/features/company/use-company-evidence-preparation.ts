"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import type { ChatLocale, ChatReadiness } from "@/lib/chat/types";
import type { IngestionJob } from "@/lib/research/types";
import { getJson } from "./chat/chat-api";

type IndexResponse = {
  status: "accepted" | "active_job" | "ready";
  job: IngestionJob | null;
  filing_id: string | null;
};

export interface CompanyEvidencePreparation {
  failed: boolean;
  indexJob: IngestionJob | null;
  preparing: boolean;
  readiness: ChatReadiness | null;
  prepare: () => void;
  refresh: () => Promise<ChatReadiness | null>;
}

export function useCompanyEvidencePreparation({
  locale,
  symbol,
}: {
  locale: ChatLocale;
  symbol: string;
}): CompanyEvidencePreparation {
  const [readiness, setReadiness] = useState<ChatReadiness | null>(null);
  const [indexJob, setIndexJob] = useState<IngestionJob | null>(null);
  const [preparing, setPreparing] = useState(false);
  const [failed, setFailed] = useState(false);
  const [runVersion, setRunVersion] = useState(0);
  const runKey = `${symbol}:${locale}:${runVersion}`;
  const [activeRunKey, setActiveRunKey] = useState<string | null>(null);
  const latestRequest = useRef(0);

  const refresh = useCallback(async () => {
    const request = ++latestRequest.current;
    try {
      const next = await getJson<ChatReadiness>(
        `/api/research/companies/${symbol}/chat-readiness?locale=${locale}`,
      );
      if (request === latestRequest.current) setReadiness(next);
      return next;
    } catch {
      return null;
    }
  }, [locale, symbol]);

  const prepare = useCallback(() => {
    setRunVersion((current) => current + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    let mounted = true;
    latestRequest.current += 1;

    void run();

    return () => {
      mounted = false;
      controller.abort();
    };

    async function run() {
      let current: ChatReadiness;
      try {
        current = await getJson<ChatReadiness>(
          `/api/research/companies/${symbol}/chat-readiness?locale=${locale}`,
          controller.signal,
        );
      } catch {
        if (mounted && !controller.signal.aborted) {
          setActiveRunKey(runKey);
          setFailed(true);
        }
        return;
      }
      if (!mounted || controller.signal.aborted) return;
      setActiveRunKey(runKey);
      setIndexJob(null);
      setPreparing(false);
      setFailed(false);
      setReadiness(current);
      const alreadyReady = coreReady(current);

      if (!alreadyReady) setPreparing(true);
      try {
        const response = await fetch(
          `/api/research/companies/${symbol}/chat-index/sync`,
          {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: "{}",
            signal: controller.signal,
          },
        );
        if (!response.ok) throw new Error("filing preparation submission failed");
        const result = await response.json() as IndexResponse;
        if (!mounted || controller.signal.aborted) return;
        setIndexJob(result.job);
        if (result.status === "ready" || result.job?.state === "completed") {
          setPreparing(false);
          await refreshWithSignal(controller.signal);
          return;
        }
        if (alreadyReady) return;
        if (result.job?.state === "failed") {
          setPreparing(false);
          setFailed(true);
          return;
        }
      } catch {
        if (mounted && !controller.signal.aborted) {
          if (alreadyReady) return;
          setPreparing(false);
          setFailed(true);
        }
        return;
      }

      let delay = 2_000;
      while (mounted && !controller.signal.aborted) {
        try {
          await abortableDelay(delay, controller.signal);
        } catch {
          return;
        }
        if (!mounted || controller.signal.aborted) return;
        try {
          current = await getJson<ChatReadiness>(
            `/api/research/companies/${symbol}/chat-readiness?locale=${locale}`,
            controller.signal,
          );
        } catch {
          delay = Math.min(delay * 2, 10_000);
          continue;
        }
        if (!mounted || controller.signal.aborted) return;
        setReadiness(current);
        if (coreReady(current)) {
          setPreparing(false);
          return;
        }
        if (coreFailed(current)) {
          setPreparing(false);
          setFailed(true);
          return;
        }
        delay = Math.min(delay * 2, 10_000);
      }
    }

    async function refreshWithSignal(signal: AbortSignal) {
      const next = await getJson<ChatReadiness>(
        `/api/research/companies/${symbol}/chat-readiness?locale=${locale}`,
        signal,
      );
      if (mounted && !signal.aborted) setReadiness(next);
    }
  }, [locale, refresh, runKey, symbol]);

  const active = activeRunKey === runKey;
  return {
    failed: active && failed,
    indexJob: active ? indexJob : null,
    preparing: active && preparing,
    readiness: active ? readiness : null,
    prepare,
    refresh,
  };
}

function coreReady(readiness: ChatReadiness) {
  return readiness.filing_text.state === "ready"
    && readiness.filing_index.state === "ready";
}

function coreFailed(readiness: ChatReadiness) {
  return readiness.filing_text.state === "failed"
    || readiness.filing_index.state === "failed";
}

function abortableDelay(milliseconds: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const timer = window.setTimeout(resolve, milliseconds);
    signal.addEventListener("abort", () => {
      window.clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    }, { once: true });
  });
}
