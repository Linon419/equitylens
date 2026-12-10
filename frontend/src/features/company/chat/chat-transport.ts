import { DefaultChatTransport } from "ai";

import type { ChatLocale, SelectedChatContext } from "@/lib/chat/types";
import type { ResearchUIMessage } from "@/lib/chat/ui-messages";

export function createCompanyChatTransport({
  locale,
  contexts,
}: {
  locale: ChatLocale;
  contexts: SelectedChatContext[];
}): DefaultChatTransport<ResearchUIMessage> {
  return new DefaultChatTransport<ResearchUIMessage>({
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
          content: question ? extractMessageText(question) : "",
          locale,
          context: contexts.map((item) => item.selection),
        },
      };
    },
  });
}

/**
 * Backend answers are idempotent per client_request_id, so one transparent
 * replay of a 5xx keeps the original request UUID (same as the old transport).
 */
export async function replayingFetch(
  input: RequestInfo | URL,
  init?: RequestInit,
): Promise<Response> {
  const response = await fetch(input, init);
  const canReplay =
    init?.body === undefined ||
    typeof init.body === "string" ||
    init.body instanceof URLSearchParams ||
    init.body instanceof ArrayBuffer ||
    ArrayBuffer.isView(init.body);
  if (response.status >= 500 && canReplay && !init?.signal?.aborted) {
    await response.body?.cancel().catch(() => undefined);
    return fetch(input, init);
  }
  return response;
}

export function extractMessageText(message: ResearchUIMessage): string {
  return message.parts
    .filter((part) => part.type === "text")
    .map((part) => part.text)
    .join("");
}

export function extractChatErrorCode(error: unknown): string {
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

export function activeConversationStorageKey(symbol: string): string {
  return `equitylens:chat:${symbol}:active`;
}
