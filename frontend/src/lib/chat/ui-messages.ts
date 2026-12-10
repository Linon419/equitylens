import type { UIMessage } from "ai";

import type {
  AcceptedPayload,
  ChatCitation,
  ChatMessage,
  ChatResponseKind,
  ChatSectionName,
  ChatSections,
  CompletePayload,
  ErrorPayload,
  EvidenceCoverage,
  StagePayload,
} from "./types";

/** Domain fields carried on finalized messages (hydrated or reconciled). */
export interface ResearchMessageMetadata {
  conversationId?: string;
  replyTo?: string | null;
  state?: ChatMessage["state"];
  /** Rendered markdown answer for completed assistant messages. */
  content?: string;
  responseKind?: ChatResponseKind | null;
  coverage?: EvidenceCoverage | null;
  errorCode?: string | null;
  retryable?: boolean;
  createdAt?: string;
  citations?: ChatCitation[];
}

/** data-* stream parts emitted by the FastAPI AI SDK stream encoder. */
export type ResearchDataParts = {
  accepted: AcceptedPayload;
  stage: StagePayload;
  section: { section: ChatSectionName; text: string };
  citation: ChatCitation;
  complete: CompletePayload;
  "chat-error": ErrorPayload;
};

export type ResearchUIMessage = UIMessage<
  ResearchMessageMetadata,
  ResearchDataParts
>;

const EMPTY_SECTIONS: ChatSections = {
  direct_conclusion: "",
  key_evidence: "",
  risks_and_uncertainties: "",
  sources: "",
};

export function toUIMessage(message: ChatMessage): ResearchUIMessage {
  return {
    id: message.id,
    role: message.role,
    metadata: {
      conversationId: message.conversation_id,
      replyTo: message.reply_to_message_id,
      state: message.state,
      content: message.content,
      responseKind: message.response_kind,
      coverage: message.evidence_coverage,
      errorCode: message.error_code,
      retryable:
        message.state === "failed" ? (message.retryable ?? true) : false,
      createdAt: message.created_at,
      citations: message.citations,
    },
    parts:
      message.role === "user"
        ? [{ type: "text", text: message.content }]
        : [],
  };
}

export function messageText(message: ResearchUIMessage): string {
  return message.parts
    .filter((part) => part.type === "text")
    .map((part) => part.text)
    .join("");
}

export function liveStages(
  message: ResearchUIMessage,
): StagePayload["stage"][] {
  const seen = new Set<StagePayload["stage"]>();
  const stages: StagePayload["stage"][] = [];
  for (const part of message.parts) {
    if (part.type === "data-stage" && !seen.has(part.data.stage)) {
      seen.add(part.data.stage);
      stages.push(part.data.stage);
    }
  }
  return stages;
}

export function liveSections(message: ResearchUIMessage): ChatSections {
  const sections = { ...EMPTY_SECTIONS };
  for (const part of message.parts) {
    if (part.type === "data-section") {
      sections[part.data.section] = part.data.text;
    }
  }
  return sections;
}

export function liveCitations(message: ResearchUIMessage): ChatCitation[] {
  return message.parts
    .filter((part) => part.type === "data-citation")
    .map((part) => part.data);
}

export function timestampMilliseconds(value: string): number | null {
  const milliseconds = Date.parse(value);
  return Number.isFinite(milliseconds) ? milliseconds : null;
}

function findPart<K extends keyof ResearchDataParts>(
  message: ResearchUIMessage,
  kind: K,
): ResearchDataParts[K] | null {
  for (const part of message.parts) {
    if (part.type === `data-${kind}` && "data" in part) {
      return part.data as ResearchDataParts[K];
    }
  }
  return null;
}

export function turnOutcome(message: ResearchUIMessage): {
  accepted: AcceptedPayload | null;
  complete: CompletePayload | null;
  failure: ErrorPayload | null;
} {
  return {
    accepted: findPart(message, "accepted"),
    complete: findPart(message, "complete"),
    failure: findPart(message, "chat-error"),
  };
}

/**
 * Fold the finished turn's stream parts back into durable message metadata:
 * adopt server ids for the user message and mark the assistant message
 * completed or failed from the terminal payload.
 */
export function reconcileTurn(
  messages: ResearchUIMessage[],
  finished: ResearchUIMessage,
): ResearchUIMessage[] {
  const { accepted, complete, failure } = turnOutcome(finished);
  const index = messages.findIndex((item) => item.id === finished.id);
  return messages.map((message, position) => {
    if (
      accepted &&
      message.role === "user" &&
      position === index - 1 &&
      message.id !== accepted.user_message_id
    ) {
      return {
        ...message,
        id: accepted.user_message_id,
        metadata: {
          ...message.metadata,
          conversationId: accepted.conversation_id,
          state: "completed",
        },
      };
    }
    if (message.id !== finished.id) return message;
    if (complete) {
      const stored = complete.message;
      return {
        ...message,
        metadata: {
          conversationId: stored.conversation_id,
          replyTo: stored.reply_to_message_id,
          state: stored.state,
          content: stored.content,
          responseKind: stored.response_kind,
          coverage: complete.evidence_coverage,
          errorCode: null,
          retryable: false,
          createdAt: stored.created_at,
          citations: complete.citations,
        },
      };
    }
    if (failure) {
      return {
        ...message,
        metadata: {
          ...message.metadata,
          state: "failed",
          errorCode: failure.code,
          retryable: failure.retryable,
          citations: [],
        },
      };
    }
    return message;
  });
}

/**
 * Order server messages by conversation turn (user question then its answer),
 * deduplicated by id. Ported unchanged from the pre-AI SDK reducer.
 */
export function sortChatMessages(messages: ChatMessage[]): ChatMessage[] {
  const byId = new Map(messages.map((message) => [message.id, message]));
  const items = [...byId.values()];
  const turnTimes = new Map<string, number>();
  for (const message of items) {
    const id = turnId(message);
    const timestamp = timestampMilliseconds(message.created_at);
    if (timestamp === null) continue;
    const current = turnTimes.get(id);
    if (current === undefined || timestamp > current) {
      turnTimes.set(id, timestamp);
    }
  }
  return items.sort((left, right) => {
    const leftTurn = turnId(left);
    const rightTurn = turnId(right);
    const leftTimestamp = turnTimes.get(leftTurn);
    const rightTimestamp = turnTimes.get(rightTurn);
    const byTurn =
      leftTimestamp !== undefined && rightTimestamp !== undefined
        ? leftTimestamp - rightTimestamp
        : left.created_at.localeCompare(right.created_at);
    if (byTurn) return byTurn;
    if (leftTurn === rightTurn && left.role !== right.role) {
      return left.role === "user" ? -1 : 1;
    }
    const leftMessageTime = timestampMilliseconds(left.created_at);
    const rightMessageTime = timestampMilliseconds(right.created_at);
    if (leftMessageTime !== null && rightMessageTime !== null) {
      return leftMessageTime - rightMessageTime || left.id.localeCompare(right.id);
    }
    return left.created_at.localeCompare(right.created_at) || left.id.localeCompare(right.id);
  });
}

function turnId(message: ChatMessage): string {
  return message.role === "assistant" && message.reply_to_message_id
    ? message.reply_to_message_id
    : message.id;
}
