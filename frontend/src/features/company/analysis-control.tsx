"use client";

import { useEffect, useState } from "react";

import { analysisCopy } from "./copy";
import type { AnalysisCopy } from "./copy";
import { useSession } from "@/components/session-provider";
import type { Locale } from "@/lib/i18n";
import {
  parseResearchResponse,
  type IngestionJob,
  type IntelligenceResponse,
  type JobStatus,
  type QuotaStatus,
} from "@/lib/research/types";

export { analysisCopy };

export function AnalysisControl({
  copy,
  initialQuota,
  locale,
  onCompleted,
  symbol,
}: {
  copy: AnalysisCopy;
  initialQuota: QuotaStatus;
  locale: Locale;
  onCompleted: (intelligence: IntelligenceResponse, quota: QuotaStatus) => void;
  symbol: string;
}) {
  const { user } = useSession();
  const [quotaOverride, setQuotaOverride] = useState<{
    baseline: QuotaStatus;
    value: QuotaStatus;
  } | null>(null);
  const [job, setJob] = useState<IngestionJob | null>(null);
  const [activity, setActivity] = useState<"idle" | "retrying">("idle");
  const [pending, setPending] = useState(false);
  const [limitReached, setLimitReached] = useState(false);
  const [requestError, setRequestError] = useState<string | null>(null);
  const jobId = job?.id;
  const jobState = job?.state;
  const quota = quotaOverride?.baseline === initialQuota
    ? quotaOverride.value
    : initialQuota;

  useEffect(() => {
    if (!jobId || !jobState || ["completed", "failed"].includes(jobState)) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const response = await fetch(`/api/research/jobs/${jobId}`, {
          cache: "no-store",
          signal: controller.signal,
        });
        if (!response.ok) {
          setRequestError(await responseErrorCode(response));
          return;
        }
        const nextJob = parseResearchResponse("job", await response.json());
        if (nextJob.state === "completed") {
          await refreshCompletedResearch(symbol, locale, controller.signal, (data, nextQuota) => {
            setQuotaOverride({ baseline: initialQuota, value: nextQuota });
            onCompleted(data, nextQuota);
          });
        }
        setJob(nextJob);
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") return;
        setRequestError("ANALYSIS_REQUEST_FAILED");
      }
    }, 2_000);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [initialQuota, jobId, jobState, locale, onCompleted, symbol]);

  async function startAnalysis() {
    if (pending) return;
    setPending(true);
    setRequestError(null);
    setLimitReached(false);
    try {
      const response = await fetch(`/api/research/companies/${symbol}/sync`, {
        method: "POST",
      });
      if (response.status === 429) {
        setLimitReached(true);
        return;
      }
      if (!response.ok) {
        setRequestError(await responseErrorCode(response));
        return;
      }
      const payload = parseResearchResponse("sync", await response.json());
      setQuotaOverride({ baseline: initialQuota, value: payload.quota });
      if (payload.job) setJob(payload.job);
      if (payload.status === "reused_snapshot") {
        await refreshCompletedResearch(symbol, locale, undefined, onCompleted);
      }
    } catch {
      setRequestError("ANALYSIS_REQUEST_FAILED");
    } finally {
      setPending(false);
    }
  }

  async function retryAnalysis() {
    if (!job || pending) return;
    setActivity("retrying");
    setPending(true);
    setRequestError(null);
    try {
      const response = await fetch(`/api/research/jobs/${job.id}/retry`, {
        method: "POST",
      });
      if (!response.ok) {
        setRequestError(await responseErrorCode(response));
        return;
      }
      setJob(parseResearchResponse("job", await response.json()));
    } catch {
      setRequestError("ANALYSIS_REQUEST_FAILED");
    } finally {
      setActivity("idle");
      setPending(false);
    }
  }

  const state: JobStatus | "idle" | "retrying" =
    activity === "retrying" ? "retrying" : (job?.state ?? "idle");
  const visibleError = requestError ?? (
    job?.state === "failed" ? job.error_code : null
  );
  return (
    <section className="analysis-control">
      <div>
        <p>{copy.eyebrow}</p>
        <h2>{copy.title}</h2>
        <span>{copy.description}</span>
      </div>
      <div className="analysis-control__status">
        <strong>{copy.states[state]}</strong>
        <span>{quota.remaining} {copy.remaining}</span>
        {job ? <progress max={7} value={progressFor(job.state)} /> : null}
      </div>
      {limitReached ? (
        <div className="analysis-control__limit" role="alert">
          <p>{copy.limit}. {copy.reset}: {formatReset(quota.resets_at, locale)}</p>
          {user ? null : (
            <a href={`/${locale}/login?returnTo=${encodeURIComponent(`/${locale}/companies/${symbol}`)}`}>
              {copy.signIn}
            </a>
          )}
        </div>
      ) : null}
      {visibleError ? (
        <p className="analysis-control__error" role="alert">
          <span>{analysisErrorCopy(visibleError, copy)}</span>
          <code>{visibleError}</code>
        </p>
      ) : null}
      {job?.state === "failed" && job.retry_eligible ? (
        <button disabled={pending} type="button" onClick={retryAnalysis}>
          {copy.retry}
        </button>
      ) : (
        <button disabled={pending || Boolean(job && !["completed", "failed"].includes(job.state))} type="button" onClick={startAnalysis}>
          {pending ? copy.pending : copy.start}
        </button>
      )}
    </section>
  );
}

async function refreshCompletedResearch(
  symbol: string,
  locale: Locale,
  signal: AbortSignal | undefined,
  complete: (intelligence: IntelligenceResponse, quota: QuotaStatus) => void,
) {
  const language = locale === "zh-CN" ? "zh" : "en";
  const [intelligenceResponse, quotaResponse] = await Promise.all([
    fetch(`/api/research/companies/${symbol}/intelligence?locale=${language}`, {
      cache: "no-store",
      signal,
    }),
    fetch("/api/research/agent-quota", { cache: "no-store", signal }),
  ]);
  if (!intelligenceResponse.ok || !quotaResponse.ok) {
    throw new Error("completed research refresh failed");
  }
  complete(
    parseResearchResponse("intelligence", await intelligenceResponse.json()),
    parseResearchResponse("quota", await quotaResponse.json()),
  );
}

function progressFor(state: JobStatus) {
  return ["queued", "downloading", "parsing", "analyzing", "verifying", "localizing", "completed"].indexOf(state) + 1;
}

function formatReset(value: string, locale: Locale) {
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC",
  }).format(new Date(value));
}

async function responseErrorCode(response: Response): Promise<string> {
  try {
    const payload = await response.json() as unknown;
    if (
      typeof payload === "object" &&
      payload !== null &&
      "code" in payload &&
      typeof payload.code === "string"
    ) {
      return payload.code;
    }
  } catch {
    // The HTTP status still provides a stable fallback below.
  }
  return `HTTP_${response.status}`;
}

function analysisErrorCopy(code: string, copy: AnalysisCopy): string {
  if (["ANNUAL_FILING_NOT_FOUND", "TEN_K_NOT_FOUND"].includes(code)) {
    return copy.errors.annualFiling;
  }
  if (code.startsWith("SEC_") || code.startsWith("FILING_DOWNLOAD")) {
    return copy.errors.secUnavailable;
  }
  if (code === "RESEARCH_UPSTREAM_UNAVAILABLE" || code === "HTTP_502") {
    return copy.errors.upstream;
  }
  if (code === "JOB_DISPATCH_FAILED") return copy.errors.dispatch;
  return copy.errors.request;
}
