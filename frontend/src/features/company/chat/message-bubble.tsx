"use client";

import { useState } from "react";

import type { ChatLocale } from "@/lib/chat/types";
import {
  messageText,
  timestampMilliseconds,
  type ResearchUIMessage,
} from "@/lib/chat/ui-messages";
import type { CompanyChatCopy } from "../copy";
import { AnswerSections } from "./answer-sections";

export function MessageBubble({
  copy,
  locale,
  message,
  onRetry,
}: {
  copy: CompanyChatCopy;
  locale: ChatLocale;
  message: ResearchUIMessage;
  onRetry?: () => void;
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
    const canRetry = Boolean(onRetry) && metadata.retryable !== false;
    return (
      <article className="chat-message chat-message--assistant chat-message--failed">
        <MessageIdentity label={copy.agent} />
        <div className="chat-message__body">
          <p>{errorCopy(metadata.errorCode ?? null, copy)}</p>
          {canRetry ? (
            <button type="button" onClick={onRetry}>
              {copy.retry}
            </button>
          ) : null}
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
export function MessageIdentity({ label }: { label: string }) {
  return <span className="sr-only">{label}</span>;
}

export function errorCopy(code: string | null, copy: CompanyChatCopy): string {
  if (code?.includes("QUOTA")) return copy.errors.quota;
  if (code === "CHAT_LOAD_FAILED") return copy.errors.load;
  if (code === "CHAT_STREAM_INTERRUPTED") return copy.errors.stream;
  return copy.errors.generic;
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
  const time = date.toLocaleTimeString(locale, {
    hour: "2-digit",
    minute: "2-digit",
  });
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
