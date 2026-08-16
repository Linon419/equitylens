"use client";

import { type ReactNode } from "react";

import type { ChatReadiness, ChatReadinessResource } from "@/lib/chat/types";
import type { IngestionJob } from "@/lib/research/types";
import type { CompanyChatCopy } from "../copy";

type ReadinessAction = "company_analysis" | "filing_index" | "supply_chain_graph";
export function ReadinessPanel({
  copy,
  failed,
  indexJob,
  onNavigate,
  onPrepare,
  preparing,
  readiness,
}: {
  copy: CompanyChatCopy;
  failed: boolean;
  indexJob: IngestionJob | null;
  onNavigate: (action: Exclude<ReadinessAction, "filing_index">) => void;
  onPrepare: () => void;
  preparing: boolean;
  readiness: ChatReadiness;
}) {
  const shouldAutoPrepare = [readiness.filing_text, readiness.filing_index]
    .some((resource) => resource.state === "missing");

  const preparationFailed = failed
    || indexJob?.state === "failed"
    || [readiness.filing_text, readiness.filing_index]
      .some((resource) => resource.state === "failed");
  const preparationActive = preparing
    || [readiness.filing_text, readiness.filing_index]
      .some((resource) => resource.state === "running")
    || (shouldAutoPrepare && !preparationFailed);
  const filingText = effectiveFiling(
    readiness.filing_text,
    preparationActive,
    preparationFailed,
  );
  const filingIndex = effectiveFiling(
    readiness.filing_index,
    preparationActive,
    preparationFailed,
  );
  const coreRows: Array<[string, ChatReadinessResource]> = [
    [copy.readiness.resources.filingText, filingText],
    [copy.readiness.resources.filingIndex, filingIndex],
  ];
  const enrichmentRows: Array<[string, ChatReadinessResource]> = [
    [copy.readiness.resources.intelligence, readiness.intelligence],
    [copy.readiness.resources.graph, readiness.supply_chain_graph],
  ];
  const coreState = coreRows.every(([, resource]) => resource.state === "ready")
    ? "ready"
    : coreRows.some(([, resource]) => resource.state === "failed")
      ? "failed"
      : "running";

  return (
    <details className="chat-readiness" aria-label={copy.readiness.title}>
      <summary>
        <span>{copy.readiness.title}</span>
        <strong className={`is-${coreState}`}>
          {copy.readiness.coreStates[coreState]}
        </strong>
      </summary>
      <div className="chat-readiness__body">
        <ReadinessGroup
          label={copy.readiness.groups.core}
          rows={coreRows}
          renderAction={(resource) => resource.state === "failed" ? (
            <button
              disabled={preparing || indexJob?.retry_eligible === false}
              type="button"
              onClick={onPrepare}
            >
              {copy.readiness.prepareIndex}
            </button>
          ) : null}
          stateCopy={copy.readiness.states}
        />
        <ReadinessGroup
          label={copy.readiness.groups.enrichment}
          rows={enrichmentRows}
          renderAction={(resource) => {
            if (resource.action === "company_analysis") {
              return (
                <button type="button" onClick={() => onNavigate("company_analysis")}>
                  {copy.readiness.startAnalysis}
                </button>
              );
            }
            if (resource.action === "supply_chain_graph") {
              return (
                <button type="button" onClick={() => onNavigate("supply_chain_graph")}>
                  {copy.readiness.generateGraph}
                </button>
              );
            }
            return null;
          }}
          stateCopy={copy.readiness.states}
        />
        <section className="chat-readiness__group" aria-label={copy.readiness.groups.live}>
          <h3>{copy.readiness.groups.live}</h3>
          <ul>
            <li>
              <span>{copy.readiness.resources.web}</span>
              <strong className="is-automatic">{copy.readiness.automatic}</strong>
            </li>
          </ul>
        </section>
        <p>{copy.readiness.zeroQuota}</p>
      </div>
    </details>
  );
}

function ReadinessGroup({
  label,
  renderAction,
  rows,
  stateCopy,
}: {
  label: string;
  renderAction: (resource: ChatReadinessResource) => ReactNode;
  rows: Array<[string, ChatReadinessResource]>;
  stateCopy: Record<ChatReadinessResource["state"], string>;
}) {
  return (
    <section className="chat-readiness__group" aria-label={label}>
      <h3>{label}</h3>
      <ul>
        {rows.map(([rowLabel, resource]) => (
          <li key={rowLabel}>
            <span>{rowLabel}</span>
            <strong className={`is-${resource.state}`}>
              {stateCopy[resource.state]}
            </strong>
            {renderAction(resource)}
          </li>
        ))}
      </ul>
    </section>
  );
}

function effectiveFiling(
  resource: ChatReadinessResource,
  active: boolean,
  failed: boolean,
): ChatReadinessResource {
  if (resource.state === "ready") return resource;
  if (failed) return { state: "failed", action: "filing_index" };
  if (active) return { state: "running", action: null };
  return resource;
}
