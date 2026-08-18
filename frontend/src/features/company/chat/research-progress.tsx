"use client";

import { useEffect, useState } from "react";

import type { StagePayload } from "@/lib/chat/types";
import type { CompanyChatCopy } from "../copy";

export function ResearchProgress({
  copy,
  stages,
}: {
  copy: CompanyChatCopy;
  stages: StagePayload["stage"][];
}) {
  const [elapsedSeconds, setElapsedSeconds] = useState(0);

  useEffect(() => {
    const startedAt = Date.now();
    const timer = window.setInterval(() => {
      setElapsedSeconds(Math.floor((Date.now() - startedAt) / 1_000));
    }, 1_000);
    return () => window.clearInterval(timer);
  }, []);

  const currentStage = stages.at(-1) ?? null;

  return (
    <section
      aria-label={copy.progress.label}
      className="chat-research-progress"
    >
      <div className="chat-research-progress__header">
        <strong>{copy.progress.label}</strong>
        <span>
          {copy.progress.elapsedPrefix} {elapsedSeconds}
          {copy.progress.elapsedSuffix}
        </span>
      </div>
      {currentStage ? (
        <ol className="chat-research-progress__steps">
          {stages.map((stage) => {
            const active = stage === currentStage;
            return (
              <li
                aria-current={active ? "step" : undefined}
                className={active ? "is-active" : "is-complete"}
                key={stage}
              >
                <span
                  aria-hidden="true"
                  className="chat-research-progress__marker"
                />
                <span>{copy.stages[stage]}</span>
                <span className="sr-only">
                  {active ? copy.progress.active : copy.progress.complete}
                </span>
              </li>
            );
          })}
        </ol>
      ) : (
        <p className="chat-research-progress__waiting">
          <span aria-hidden="true" />
          {copy.sending}
        </p>
      )}
    </section>
  );
}
