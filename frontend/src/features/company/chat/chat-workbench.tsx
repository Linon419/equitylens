"use client";

import { useEffect, useRef, useState } from "react";

import type { ChatLocale, SelectedChatContext } from "@/lib/chat/types";
import {
  liveCitations,
  liveSections,
  liveStages,
} from "@/lib/chat/ui-messages";
import type { CompanyChatCopy } from "../copy";
import type { CompanyEvidencePreparation } from "../use-company-evidence-preparation";
import { AnswerSections } from "./answer-sections";
import { ChatComposer, EmptyPrompt, resizeComposer } from "./chat-composer";
import { ConversationHistory } from "./conversation-history";
import { errorCopy, MessageBubble, MessageIdentity } from "./message-bubble";
import { ReadinessPanel } from "./readiness-panel";
import { ResearchProgress } from "./research-progress";
import { useCompanyChat } from "./use-company-chat";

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
  onReadinessNavigate?: (action: "supply_chain_graph") => void;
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
    const origin =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    const focusTimer = window.setTimeout(() => closeButton.current?.focus(), 0);
    const trapFocus = (event: KeyboardEvent) => {
      if (event.isComposing || event.keyCode === 229) return;
      if (event.key === "Escape") {
        if (event.defaultPrevented || document.querySelector(".citation-panel")) {
          return;
        }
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
  const composerDisabled = chat.loading || chat.streaming || quotaEmpty;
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
    void chat.send(question).then((started) => {
      if (!started) {
        setDraft((current) => current || question);
      }
    });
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
            >
              ×
            </button>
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
              <button
                className="chat-workbench__more"
                type="button"
                onClick={() => void chat.loadMore()}
              >
                {copy.loadMore}
              </button>
            ) : null}
            {chat.messages.length === 0 && !chat.loading ? (
              <EmptyPrompt copy={copy} onSelect={setDraft} />
            ) : null}
            {threadMessages.map((message, index) => (
              <MessageBubble
                copy={copy}
                key={message.id}
                locale={locale}
                message={message}
                onRetry={
                  index === threadMessages.length - 1
                    ? () => void chat.retry(message.id)
                    : undefined
                }
              />
            ))}
            {chat.streaming ? (
              <article className="chat-message chat-message--assistant chat-message--live">
                <MessageIdentity label={copy.agent} />
                <div className="chat-message__body">
                  <ResearchProgress
                    copy={copy}
                    stages={liveAssistant ? liveStages(liveAssistant) : []}
                  />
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

        <ChatComposer
          composerRef={composer}
          contexts={chat.contexts}
          copy={copy}
          disabled={composerDisabled}
          draft={draft}
          onClearContexts={chat.clearContexts}
          onDraftChange={setDraft}
          onRemoveContext={chat.removeContext}
          onStop={() => chat.stop()}
          onSubmit={submit}
          quota={chat.quota}
          streaming={chat.streaming}
        />
      </aside>
    </>
  );
}

function focusableElements(container: HTMLElement): HTMLElement[] {
  return [
    ...container.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ].filter((element) => !element.hasAttribute("hidden"));
}
