"use client";

import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport } from "ai";
import { useCallback, useEffect, useState } from "react";

import type {
  ChatConversation,
  ChatLocale,
  ChatQuotaStatus,
  ChatReadiness,
  SelectedChatContext,
} from "@/lib/chat/types";
import {
  reconcileTurn,
  sortChatMessages,
  toUIMessage,
  turnOutcome,
  type ResearchUIMessage,
} from "@/lib/chat/ui-messages";
import {
  createRemoteConversation,
  getJson,
  getMessagePage,
  isAbort,
  mutate,
  mutationJson,
} from "./chat-api";

export interface ChatErrorState {
  code: string;
  retryable: boolean;
  assistantMessageId: string | null;
}

export function useCompanyChat({
  locale,
  loadReadiness = true,
  open,
  symbol,
}: {
  locale: ChatLocale;
  loadReadiness?: boolean;
  open: boolean;
  symbol: string;
}) {
  const [conversations, setConversations] = useState<ChatConversation[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [readiness, setReadiness] = useState<ChatReadiness | null>(null);
  const [contexts, setContexts] = useState<SelectedChatContext[]>([]);
  const [quota, setQuota] = useState<ChatQuotaStatus | null>(null);
  const [chatError, setChatError] = useState<ChatErrorState | null>(null);
  const [loading, setLoading] = useState(open);

  // useChat reads the latest transport at request time, so rebuilding it per
  // render keeps the closures over the current conversation, locale, and
  // context chips fresh.
  const transport = new DefaultChatTransport<ResearchUIMessage>({
    fetch: replayingFetch,
    prepareSendMessagesRequest: ({ body, trigger, messageId, messages }) => {
      const conversationId = body?.conversation_id;
      if (typeof conversationId !== "string") {
        throw new Error("CHAT_CONVERSATION_REQUIRED");
      }
      if (trigger === "regenerate-message" && messageId) {
        return {
          api: `/api/research/conversations/${conversationId}/messages/${messageId}/retry`,
          body: { client_request_id: crypto.randomUUID() },
        };
      }
      const question = [...messages]
        .reverse()
        .find((message) => message.role === "user");
      return {
        api: `/api/research/conversations/${conversationId}/messages`,
        body: {
          client_request_id: crypto.randomUUID(),
          content: question ? textOf(question) : "",
          locale,
          context: contexts.map((item) => item.selection),
        },
      };
    },
  });

  const {
    messages,
    setMessages,
    sendMessage,
    regenerate,
    status,
    stop,
    clearError,
  } = useChat<ResearchUIMessage>({
    transport,
    onData: (part) => {
      if (
        part.type === "data-accepted" ||
        part.type === "data-complete" ||
        part.type === "data-chat-error"
      ) {
        setQuota(part.data.quota);
      }
    },
    onFinish: ({ message }) => {
      const { accepted, complete, failure } = turnOutcome(message);
      setMessages((current) => reconcileTurn(current, message));
      if (failure) {
        setChatError({
          code: failure.code,
          retryable: failure.retryable,
          assistantMessageId: failure.assistant_message_id,
        });
        return;
      }
      if (complete) {
        setChatError(null);
        return;
      }
      // Stream ended without a terminal part: the backend owns the truth, so
      // reload the page (mirrors the pre-AI SDK interrupted-stream behavior).
      setChatError({
        code: "CHAT_STREAM_INTERRUPTED",
        retryable: false,
        assistantMessageId: null,
      });
      if (accepted && selectedId) {
        void getMessagePage(selectedId).then((page) => {
          setNextCursor(page.next_cursor);
          setMessages(sortChatMessages(page.items).map(toUIMessage));
        });
      }
    },
    onError: (error) => {
      setChatError({
        code: errorCode(error),
        retryable: false,
        assistantMessageId: null,
      });
    },
  });

  useEffect(() => {
    if (!open) {
      stop();
      return;
    }
    const controller = new AbortController();
    void Promise.resolve().then(async () => {
      if (controller.signal.aborted) return;
      setLoading(true);
      void loadAuxiliary(controller.signal);
      await bootstrapHistory(controller.signal);
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => {
      controller.abort();
      stop();
    };

    async function bootstrapHistory(signal: AbortSignal) {
      try {
        const initialConversations = await getJson<ChatConversation[]>(
          `/api/research/companies/${symbol}/conversations`,
          signal,
        );
        const available = initialConversations;
        const stored = localStorage.getItem(storageKey(symbol));
        setConversations(available);
        if (available.length === 0) {
          setSelectedId(null);
          setNextCursor(null);
          setMessages([]);
          return;
        }
        const selected = available.find((item) => item.id === stored) ?? available[0];
        setSelectedId(selected.id);
        localStorage.setItem(storageKey(symbol), selected.id);
        const page = await getMessagePage(selected.id, null, signal);
        setNextCursor(page.next_cursor);
        setMessages(sortChatMessages(page.items).map(toUIMessage));
      } catch (error) {
        if (!isAbort(error)) {
          setChatError({
            code: "CHAT_LOAD_FAILED",
            retryable: false,
            assistantMessageId: null,
          });
        }
      }
    }

    async function loadAuxiliary(signal: AbortSignal) {
      const [quotaResult, readinessResult] = await Promise.allSettled([
        getJson<ChatQuotaStatus>("/api/research/chat-quota", signal),
        loadReadiness
          ? getJson<ChatReadiness>(
              `/api/research/companies/${symbol}/chat-readiness?locale=${locale}`,
              signal,
            )
          : Promise.resolve(null),
      ]);
      if (signal.aborted) return;
      if (quotaResult.status === "fulfilled") setQuota(quotaResult.value);
      if (readinessResult.status === "fulfilled" && readinessResult.value) {
        setReadiness(readinessResult.value);
      }
    }
  }, [loadReadiness, locale, open, setMessages, stop, symbol]);

  const selectConversation = useCallback(
    async (id: string) => {
      stop();
      setLoading(true);
      setChatError(null);
      try {
        setSelectedId(id);
        localStorage.setItem(storageKey(symbol), id);
        const page = await getMessagePage(id);
        setNextCursor(page.next_cursor);
        setMessages(sortChatMessages(page.items).map(toUIMessage));
      } catch (error) {
        if (!isAbort(error)) {
          setChatError({
            code: "CHAT_LOAD_FAILED",
            retryable: false,
            assistantMessageId: null,
          });
        }
      } finally {
        setLoading(false);
      }
    },
    [setMessages, stop, symbol],
  );

  const createConversation = useCallback(async () => {
    setLoading(true);
    try {
      const created = await createRemoteConversation(symbol, locale);
      setConversations((current) => [created, ...current]);
      setSelectedId(created.id);
      setNextCursor(null);
      localStorage.setItem(storageKey(symbol), created.id);
      setMessages([]);
    } finally {
      setLoading(false);
    }
  }, [locale, setMessages, symbol]);

  const renameConversation = useCallback(async (id: string, title: string) => {
    const renamed = await mutationJson<ChatConversation>(
      `/api/research/conversations/${id}`,
      { method: "PATCH", body: JSON.stringify({ title }) },
    );
    setConversations((current) =>
      current.map((item) => (item.id === id ? renamed : item)),
    );
  }, []);

  const archiveConversation = useCallback(
    async (id: string) => {
      await mutate(`/api/research/conversations/${id}`, { method: "DELETE" });
      const remaining = conversations.filter((item) => item.id !== id);
      setConversations(remaining);
      if (selectedId === id) {
        if (remaining[0]) await selectConversation(remaining[0].id);
        else {
          setSelectedId(null);
          setNextCursor(null);
          setMessages([]);
        }
      }
    },
    [conversations, selectConversation, selectedId, setMessages],
  );

  const startFresh = useCallback(async () => {
    if (selectedId) {
      await mutate(`/api/research/conversations/${selectedId}`, {
        method: "DELETE",
      });
    }
    setConversations([]);
    await createConversation();
  }, [createConversation, selectedId]);

  const loadMore = useCallback(async () => {
    if (!selectedId || !nextCursor) return;
    const page = await getMessagePage(selectedId, nextCursor);
    setNextCursor(page.next_cursor);
    const older = sortChatMessages(page.items).map(toUIMessage);
    setMessages((current) => {
      const known = new Set(current.map((message) => message.id));
      return [...older.filter((message) => !known.has(message.id)), ...current];
    });
  }, [nextCursor, selectedId, setMessages]);

  const refreshReadiness = useCallback(async () => {
    try {
      setReadiness(
        await getJson<ChatReadiness>(
          `/api/research/companies/${symbol}/chat-readiness?locale=${locale}`,
        ),
      );
    } catch (error) {
      if (!isAbort(error)) {
        setChatError({
          code: "CHAT_LOAD_FAILED",
          retryable: false,
          assistantMessageId: null,
        });
      }
    }
  }, [locale, symbol]);

  const streaming = status === "submitted" || status === "streaming";

  const send = useCallback(
    async (content: string) => {
      if (streaming) return;
      setChatError(null);
      clearError();
      let conversationId = selectedId;
      if (!conversationId) {
        setLoading(true);
        try {
          const created = await createRemoteConversation(symbol, locale);
          setConversations((current) => [created, ...current]);
          conversationId = created.id;
          setSelectedId(created.id);
          setNextCursor(null);
          localStorage.setItem(storageKey(symbol), created.id);
        } finally {
          setLoading(false);
        }
      }
      // The request is prepared against the transport from this render, which
      // still sees the selected context chips; clear them afterwards.
      const sent = sendMessage(
        {
          role: "user",
          parts: [{ type: "text", text: content }],
          metadata: { state: "completed", createdAt: new Date().toISOString() },
        },
        { body: { conversation_id: conversationId } },
      );
      setContexts([]);
      await sent;
    },
    [clearError, locale, selectedId, sendMessage, streaming, symbol],
  );

  const retry = useCallback(
    async (assistantMessageId: string) => {
      if (!selectedId || streaming) return;
      setChatError(null);
      clearError();
      await regenerate({
        messageId: assistantMessageId,
        body: { conversation_id: selectedId },
      });
    },
    [clearError, regenerate, selectedId, streaming],
  );

  const addContext = useCallback((context: SelectedChatContext) => {
    setContexts((current) =>
      current.some((item) => item.key === context.key)
        ? current
        : [...current, context],
    );
  }, []);

  return {
    addContext,
    archiveConversation,
    clearContexts: () => setContexts([]),
    contexts,
    conversations,
    createConversation,
    error: chatError,
    loading,
    loadMore,
    messages,
    nextCursor,
    quota,
    readiness,
    refreshReadiness,
    removeContext: (key: string) =>
      setContexts((current) => current.filter((item) => item.key !== key)),
    renameConversation,
    retry,
    selectedConversation:
      conversations.find((item) => item.id === selectedId) ?? null,
    selectedId,
    selectConversation,
    send,
    startFresh,
    stop,
    streaming,
  };
}

/**
 * Backend answers are idempotent per client_request_id, so one transparent
 * replay of a 5xx keeps the original request UUID (same as the old transport).
 */
async function replayingFetch(
  input: RequestInfo | URL,
  init?: RequestInit,
): Promise<Response> {
  const response = await fetch(input, init);
  if (response.status >= 500) {
    return fetch(input, init);
  }
  return response;
}

function textOf(message: ResearchUIMessage): string {
  return message.parts
    .filter((part) => part.type === "text")
    .map((part) => part.text)
    .join("");
}

function errorCode(error: unknown): string {
  if (error instanceof Error) {
    try {
      const parsed = JSON.parse(error.message) as { code?: string };
      if (parsed?.code) return parsed.code;
    } catch {
      // fall through to the generic code
    }
  }
  return "CHAT_STREAM_INTERRUPTED";
}

function storageKey(symbol: string) {
  return `equitylens:chat:${symbol}:active`;
}
