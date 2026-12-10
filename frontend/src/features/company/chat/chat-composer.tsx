"use client";

import type { RefObject } from "react";

import type { ChatQuotaStatus, SelectedChatContext } from "@/lib/chat/types";
import type { CompanyChatCopy } from "../copy";
import { ContextChips } from "./context-chips";

export function ChatComposer({
  composerRef,
  contexts,
  copy,
  disabled,
  draft,
  onClearContexts,
  onDraftChange,
  onRemoveContext,
  onStop,
  onSubmit,
  quota,
  streaming,
}: {
  composerRef: RefObject<HTMLTextAreaElement | null>;
  contexts: SelectedChatContext[];
  copy: CompanyChatCopy;
  disabled: boolean;
  draft: string;
  onClearContexts: () => void;
  onDraftChange: (value: string) => void;
  onRemoveContext: (key: string) => void;
  onStop: () => void;
  onSubmit: () => void;
  quota: ChatQuotaStatus | null;
  streaming: boolean;
}) {
  return (
    <footer className="chat-composer">
      <ContextChips
        copy={copy}
        items={contexts}
        onClear={onClearContexts}
        onRemove={onRemoveContext}
      />
      <form
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit();
        }}
      >
        <label className="chat-composer__label" htmlFor="company-chat-question">
          {copy.question}
        </label>
        <textarea
          aria-label={copy.question}
          disabled={disabled}
          id="company-chat-question"
          maxLength={2_000}
          onChange={(event) => {
            onDraftChange(event.target.value);
            resizeComposer(event.currentTarget);
          }}
          onKeyDown={(event) => {
            // Enter sends, Shift+Enter breaks the line — the convention
            // every modern chat UI trains people on.
            if (event.key !== "Enter" || event.shiftKey) return;
            if (event.nativeEvent.isComposing) return;
            event.preventDefault();
            onSubmit();
          }}
          placeholder={copy.placeholder}
          ref={composerRef}
          rows={1}
          value={draft}
        />
        {streaming ? (
          <button
            aria-label={copy.stop}
            className="chat-composer__stop"
            onClick={onStop}
            title={copy.stop}
            type="button"
          >
            <span aria-hidden="true">■</span>
          </button>
        ) : (
          <button
            aria-label={copy.send}
            disabled={disabled || !draft.trim()}
            title={copy.send}
            type="submit"
          >
            <span aria-hidden="true">↑</span>
          </button>
        )}
      </form>
      <div className="chat-composer__meta">
        <span className="chat-composer__web" title={copy.webAutomatic}>
          WEB · AUTO
        </span>
        <QuotaLine copy={copy} quota={quota} />
      </div>
      <p className="chat-composer__disclaimer">{copy.disclaimer}</p>
    </footer>
  );
}

export function EmptyPrompt({
  copy,
  onSelect,
}: {
  copy: CompanyChatCopy;
  onSelect: (question: string) => void;
}) {
  return (
    <section className="chat-workbench__empty">
      <p>{copy.empty}</p>
      <span>{copy.suggestedLabel}</span>
      <div>
        {copy.suggestedQuestions.map((question) => (
          <button key={question} type="button" onClick={() => onSelect(question)}>
            {question}
          </button>
        ))}
      </div>
    </section>
  );
}

/** Grow the composer with its content, the way every modern chat input does. */
export function resizeComposer(
  node: HTMLTextAreaElement | null,
  reset = false,
): void {
  if (!node) return;
  node.style.height = "auto";
  if (reset) return;
  node.style.height = `${Math.min(node.scrollHeight, 200)}px`;
}

function QuotaLine({
  copy,
  quota,
}: {
  copy: CompanyChatCopy;
  quota: ChatQuotaStatus | null;
}) {
  if (!quota) {
    return <p className="chat-composer__quota">{copy.quotaUnavailable}</p>;
  }
  if (quota.remaining === 0) {
    return <p className="chat-composer__quota is-empty">{copy.quotaUsed}</p>;
  }
  const unit =
    quota.remaining === 1 ? copy.quotaRemaining : copy.quotaRemainingPlural;
  return (
    <p className="chat-composer__quota">
      <span className="chat-composer__quota-count">
        {quota.remaining} {unit}
      </span>
      <span>
        {copy.quotaReset} {quota.resets_at.slice(0, 10)}
      </span>
    </p>
  );
}
