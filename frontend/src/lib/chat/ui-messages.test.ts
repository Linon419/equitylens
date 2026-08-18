import { describe, expect, it } from "vitest";

import {
  liveStages,
  sortChatMessages,
  timestampMilliseconds,
  type ResearchUIMessage,
} from "./ui-messages";
import type { ChatMessage } from "./types";

const message = (overrides: Partial<ChatMessage>): ChatMessage => ({
  id: "00000000-0000-4000-8000-000000000001",
  conversation_id: "00000000-0000-4000-8000-000000000002",
  reply_to_message_id: null,
  role: "user",
  state: "completed",
  content: "Question",
  locale: "en-US",
  response_kind: null,
  evidence_coverage: null,
  error_code: null,
  attempt_count: 0,
  created_at: "2026-07-16T02:00:00Z",
  completed_at: null,
  citations: [],
  ...overrides,
});

describe("chat timestamps", () => {
  it("compares timestamps by absolute time across offsets", () => {
    const earlier = message({
      id: "00000000-0000-4000-8000-000000000010",
      created_at: "2026-07-16T02:00:00Z",
    });
    const later = message({
      id: "00000000-0000-4000-8000-000000000011",
      created_at: "2026-07-15T23:30:00-04:00",
    });

    expect(timestampMilliseconds(later.created_at)).toBeGreaterThan(
      timestampMilliseconds(earlier.created_at) ?? 0,
    );
    expect(sortChatMessages([later, earlier]).map((item) => item.id)).toEqual([
      earlier.id,
      later.id,
    ]);
  });

  it("keeps the user message before its assistant reply", () => {
    const user = message({
      id: "00000000-0000-4000-8000-000000000020",
      created_at: "2026-07-16T02:00:00Z",
    });
    const assistant = message({
      id: "00000000-0000-4000-8000-000000000021",
      role: "assistant",
      reply_to_message_id: user.id,
      created_at: "2026-07-16T02:00:01Z",
    });

    expect(sortChatMessages([assistant, user]).map((item) => item.role)).toEqual([
      "user",
      "assistant",
    ]);
  });
});

describe("live research stages", () => {
  it("keeps arrival order and removes repeated stage events", () => {
    const liveMessage: ResearchUIMessage = {
      id: "00000000-0000-4000-8000-000000000030",
      role: "assistant",
      metadata: {},
      parts: [
        {
          type: "data-stage",
          data: { stage: "route", status_key: "chat.stage.route" },
        },
        {
          type: "data-stage",
          data: { stage: "retrieval", status_key: "chat.stage.retrieval" },
        },
        {
          type: "data-stage",
          data: { stage: "retrieval", status_key: "chat.stage.retrieval" },
        },
      ],
    };

    expect(liveStages(liveMessage)).toEqual(["route", "retrieval"]);
  });
});
