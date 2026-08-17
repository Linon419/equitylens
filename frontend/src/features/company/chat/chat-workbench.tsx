"use client";

import { useEffect, useRef, useState } from "react";

import type { ChatLocale, SelectedChatContext } from "@/lib/chat/types";
import {
  liveCitations,
  liveSections,
  liveStage,
  messageText,
  timestampMilliseconds,
  type ResearchUIMessage,
} from "@/lib/chat/ui-messages";
import type { CompanyChatCopy } from "../copy";
import { AnswerSections } from "./answer-sections";
import { ContextChips } from "./context-chips";
import { ConversationHistory } from "./conversation-history";
import { ReadinessPanel } from "./readiness-panel";
import { useCompanyChat } from "./use-company-chat";
import type { CompanyEvidencePreparation } from "../use-company-evidence-preparation";

export function ChatWorkbench({
  authenticated,
  copy,
  locale,
  onClose,
  onContextConsumed,
  onReadinessNavigate,
  open,
  pendingContext,
  evidencePreparation,
  symbol,
}: {
  authenticated: boolean;
  copy: CompanyChatCopy;
  locale: ChatLocale;
  onClose: () => void;
  onContextConsumed?: () => void;
  onReadinessNavigate?: (action: "company_analysis" | "supply_chain_graph") => void;
  open: boolean;
  pendingContext?: SelectedChatContext | null;
  evidencePreparation?: CompanyEvidencePreparation;
  symbol: string;
}) {
  const chat = useCompanyChat({
    locale,
    loadReadiness: evidencePreparation === undefined,
    open,
    symbol,
  });
  const preparation = evidencePreparation ?? {
    failed: false,
    indexJob: null,
    preparing: false,
    readiness: chat.readiness,
    prepare: () => undefined,
    refresh: async () => null,
  } satisfies CompanyEvidencePreparation;
  const addContext = chat.addContext;
  const [draft, setDraft] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const messageEnd = useRef<HTMLDivElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const panel = useRef<HTMLElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (
      (chat.streaming || chat.messages.length > 0) &&
      typeof messageEnd.current?.scrollIntoView === "function"
    ) {
      messageEnd.current.scrollIntoView({ block: "end" });
    }
  }, [chat.messages, chat.streaming]);

  useEffect(() => {
    if (!open || !pendingContext) return;
    addContext(pendingContext);
    onContextConsumed?.();
  }, [addContext, onContextConsumed, open, pendingContext]);

  useEffect(() => {
    if (!open) return;
    const origin = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
    const focusTimer = window.setTimeout(() => closeButton.current?.focus(), 0);
    const trapFocus = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeButton.current?.click();
        return;
      }
      if (event.key !== "Tab" || !panel.current) return;
      const controls = focusableElements(panel.current);
      const first = controls[0];
      const last = controls.at(-1);
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    };
    document.addEventListener("keydown", trapFocus);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener("keydown", trapFocus);
      window.setTimeout(() => origin?.focus(), 0);
    };
  }, [open]);

  if (!open) return null;
  const quotaEmpty = chat.quota?.remaining === 0;
  const composerDisabled =
    chat.loading || chat.streaming || quotaEmpty;
  const tail = chat.messages.at(-1) ?? null;
  const liveAssistant =
    chat.streaming && tail?.role === "assistant" ? tail : null;
  const threadMessages = liveAssistant
    ? chat.messages.slice(0, -1)
    : chat.messages;

  function submit() {
    const question = draft.trim();
    if (!question || composerDisabled) return;
    setDraft("");
    resizeComposer(composer.current, true);
    void chat.send(question);
  }

  return (
    <>
    <button
      aria-hidden="true"
      className="chat-workbench__backdrop"
      tabIndex={-1}
      type="button"
      onClick={onClose}
    />
    <aside
      aria-label={copy.title}
      aria-modal="true"
      className="chat-workbench"
      ref={panel}
      role="dialog"
    >
      <header className="chat-workbench__header">
        <div>
          <p>{copy.eyebrow}</p>
          <div className="chat-workbench__identity">
            <span>{symbol}</span>
            <h2>{chat.selectedConversation?.title ?? copy.title}</h2>
          </div>
        </div>
        <div className="chat-workbench__tools">
          <button
            aria-expanded={historyOpen}
            type="button"
            onClick={() => setHistoryOpen((current) => !current)}
          >
            {historyOpen ? copy.hideHistory : copy.history}
          </button>
          <button
            aria-label={copy.close}
            ref={closeButton}
            type="button"
            onClick={onClose}
          >×</button>
        </div>
      </header>

      {historyOpen ? (
        <ConversationHistory
          authenticated={authenticated}
          conversations={chat.conversations}
          copy={copy}
          onArchive={(id) => void chat.archiveConversation(id)}
          onNew={() => void chat.createConversation()}
          onRename={(id, title) => void chat.renameConversation(id, title)}
          onSelect={(id) => {
            setHistoryOpen(false);
            void chat.selectConversation(id);
          }}
          onStartFresh={() => void chat.startFresh()}
          selectedId={chat.selectedId}
        />
      ) : null}

      {preparation.readiness ? (
        <ReadinessPanel
          copy={copy}
          key={symbol}
          onNavigate={(action) => onReadinessNavigate?.(action)}
          failed={preparation.failed}
          indexJob={preparation.indexJob}
          onPrepare={preparation.prepare}
          preparing={preparation.preparing}
          readiness={preparation.readiness}
        />
      ) : null}

      <div className="chat-workbench__messages">
        <div className="chat-thread" role="log">
        {chat.loading && chat.messages.length === 0 ? (
          <p className="chat-workbench__empty">{copy.loadingHistory}</p>
        ) : null}
        {chat.nextCursor ? (
          <button className="chat-workbench__more" type="button" onClick={() => void chat.loadMore()}>
            {copy.loadMore}
          </button>
        ) : null}
        {chat.messages.length === 0 && !chat.loading ? (
          <EmptyPrompt copy={copy} onSelect={setDraft} />
        ) : null}
        {threadMessages.map((message) => (
          <MessageBubble
            copy={copy}
            key={message.id}
            locale={locale}
            message={message}
            onRetry={() => void chat.retry(message.id)}
          />
        ))}
        {chat.streaming ? (
          <article className="chat-message chat-message--assistant chat-message--live">
            <MessageIdentity label={copy.agent} />
            <div className="chat-message__body">
            {liveAssistant && liveStage(liveAssistant) ? (
              <p aria-live="polite" className="chat-message__stage">
                {copy.stages[liveStage(liveAssistant)!]}
              </p>
            ) : (
              <p aria-live="polite" className="chat-message__stage">{copy.sending}</p>
            )}
            {liveAssistant ? (
              <AnswerSections
                citations={liveCitations(liveAssistant)}
                copy={copy}
                sections={liveSections(liveAssistant)}
              />
            ) : null}
            </div>
          </article>
        ) : null}
        {chat.error && !chat.error.retryable ? (
          <p className="chat-workbench__error" role="alert">
            {errorCopy(chat.error.code, copy)}
          </p>
        ) : null}
        <div ref={messageEnd} />
        </div>
      </div>

      <footer className="chat-composer">
        <ContextChips
          copy={copy}
          items={chat.contexts}
          onClear={chat.clearContexts}
          onRemove={chat.removeContext}
        />
        <form
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          <label className="chat-composer__label" htmlFor="company-chat-question">
            {copy.question}
          </label>
          <textarea
            aria-label={copy.question}
            disabled={composerDisabled}
            id="company-chat-question"
            maxLength={2_000}
            onChange={(event) => {
              setDraft(event.target.value);
              resizeComposer(event.currentTarget);
            }}
            onKeyDown={(event) => {
              // Enter sends, Shift+Enter breaks the line — the convention
              // every modern chat UI trains people on.
              if (event.key !== "Enter" || event.shiftKey) return;
              if (event.nativeEvent.isComposing) return;
              event.preventDefault();
              submit();
            }}
            placeholder={copy.placeholder}
            ref={composer}
            rows={1}
            value={draft}
          />
          {chat.streaming ? (
            <button
              aria-label={copy.stop}
              className="chat-composer__stop"
              onClick={() => chat.stop()}
              title={copy.stop}
              type="button"
            >
              <span aria-hidden="true">■</span>
            </button>
          ) : (
            <button
              aria-label={copy.send}
              disabled={composerDisabled || !draft.trim()}
              title={copy.send}
              type="submit"
            >
              <span aria-hidden="true">↑</span>
            </button>
          )}
        </form>
        <div className="chat-composer__meta">
          <span className="chat-composer__web" title={copy.webAutomatic}>WEB · AUTO</span>
          <QuotaLine copy={copy} quota={chat.quota} />
        </div>
        <p className="chat-composer__disclaimer">{copy.disclaimer}</p>
      </footer>
    </aside>
    </>
  );
}

function MessageBubble({
  copy,
  locale,
  message,
  onRetry,
}: {
  copy: CompanyChatCopy;
  locale: ChatLocale;
  message: ResearchUIMessage;
  onRetry: () => void;
}) {
  const metadata = message.metadata ?? {};
  if (message.role === "user") {
    return (
      <article className="chat-message chat-message--user">
        <MessageIdentity label={copy.you} />
        <div className="chat-message__body">
          <p>{messageText(message) || metadata.content}</p>
        </div>
        <MessageTime copy={copy} locale={locale} value={metadata.createdAt} />
      </article>
    );
  }
  if (metadata.state === "failed") {
    return (
      <article className="chat-message chat-message--assistant chat-message--failed">
        <MessageIdentity label={copy.agent} />
        <div className="chat-message__body">
          <p>{errorCopy(metadata.errorCode ?? null, copy)}</p>
          <button type="button" onClick={onRetry}>{copy.retry}</button>
        </div>
        <MessageTime copy={copy} locale={locale} value={metadata.createdAt} />
      </article>
    );
  }
  if (
    metadata.responseKind === "conversation" ||
    metadata.responseKind === "clarification"
  ) {
    return (
      <article className="chat-message chat-message--assistant chat-message--plain">
        <MessageIdentity label={copy.agent} />
        <div className="chat-message__body">
          <p>{metadata.content}</p>
          <MessageActions copy={copy} text={metadata.content ?? ""} />
        </div>
        <MessageTime copy={copy} locale={locale} value={metadata.createdAt} />
      </article>
    );
  }
  return (
    <article className="chat-message chat-message--assistant">
      <MessageIdentity label={copy.agent} />
      <div className="chat-message__body">
        <AnswerSections
          citations={metadata.citations ?? []}
          content={metadata.content ?? ""}
          copy={copy}
          coverage={metadata.coverage}
        />
        <MessageActions copy={copy} text={metadata.content ?? ""} />
      </div>
      <MessageTime copy={copy} locale={locale} value={metadata.createdAt} />
    </article>
  );
}

/**
 * Who is speaking is conveyed visually by alignment and surface, the way
 * Claude and ChatGPT do it. Assistive tech still needs the label, so it stays
 * in the accessibility tree rather than on screen.
 */
function MessageIdentity({ label }: { label: string }) {
  return <span className="sr-only">{label}</span>;
}

/**
 * Per-message timestamp: a quiet clock under each bubble, formatted in the
 * viewer's locale so the same thread reads naturally in either UI.
 */
function MessageTime({
  copy,
  locale,
  value,
}: {
  copy: CompanyChatCopy;
  locale: ChatLocale;
  value?: string;
}) {
  if (!value) return null;
  const milliseconds = timestampMilliseconds(value);
  if (milliseconds === null) return null;
  const date = new Date(milliseconds);
  const time = formatMessageTime(date, locale);
  return (
    <time
      aria-label={`${copy.sentAt} ${time}`}
      className="chat-message__time"
      dateTime={value}
      title={`${copy.sentAt} ${date.toLocaleString(locale)}`}
    >
      {time}
    </time>
  );
}

function formatMessageTime(date: Date, locale: ChatLocale): string {
  return date.toLocaleTimeString(locale, {
    hour: "2-digit",
    minute: "2-digit",
  });
}

function MessageActions({
  copy,
  text,
}: {
  copy: CompanyChatCopy;
  text: string;
}) {
  const [copied, setCopied] = useState(false);
  if (!text) return null;
  return (
    <div className="chat-message__actions">
      <button
        aria-label={copy.copy}
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(text);
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1_600);
          } catch {
            setCopied(false);
          }
        }}
        type="button"
      >
        {copied ? copy.copied : copy.copy}
      </button>
    </div>
  );
}

/** Grow the composer with its content, the way every modern chat input does. */
function resizeComposer(node: HTMLTextAreaElement | null, reset = false): void {
  if (!node) return;
  node.style.height = "auto";
  if (reset) return;
  node.style.height = `${Math.min(node.scrollHeight, 200)}px`;
}

function EmptyPrompt({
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

function QuotaLine({
  copy,
  quota,
}: {
  copy: CompanyChatCopy;
  quota: ReturnType<typeof useCompanyChat>["quota"];
}) {
  if (!quota) return <p className="chat-composer__quota">{copy.quotaUnavailable}</p>;
  if (quota.remaining === 0) return <p className="chat-composer__quota is-empty">{copy.quotaUsed}</p>;
  const unit = quota.remaining === 1 ? copy.quotaRemaining : copy.quotaRemainingPlural;
  return (
    <p className="chat-composer__quota">
      <span className="chat-composer__quota-count">{quota.remaining} {unit}</span>
      <span>{copy.quotaReset} {quota.resets_at.slice(0, 10)}</span>
    </p>
  );
}

function errorCopy(code: string | null, copy: CompanyChatCopy): string {
  if (code?.includes("QUOTA")) return copy.errors.quota;
  if (code === "CHAT_LOAD_FAILED") return copy.errors.load;
  if (code === "CHAT_STREAM_INTERRUPTED") return copy.errors.stream;
  return copy.errors.generic;
}

function focusableElements(container: HTMLElement): HTMLElement[] {
  return [...container.querySelectorAll<HTMLElement>(
    'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])',
  )].filter((element) => !element.hasAttribute("hidden"));
}
