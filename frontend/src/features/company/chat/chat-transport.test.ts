import { afterEach, describe, expect, it, vi } from "vitest";

import {
  activeConversationStorageKey,
  extractChatErrorCode,
  extractMessageText,
  replayingFetch,
} from "./chat-transport";

describe("chat-transport helpers", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("replays a 5xx response exactly once and returns non-5xx immediately", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValueOnce(new Response("ok", { status: 200 }));

    const retried = await replayingFetch("/api/research/conversations/c1/messages", {
      method: "POST",
    });
    expect(retried.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(2);

    fetchMock.mockClear();
    fetchMock.mockResolvedValueOnce(new Response("bad", { status: 400 }));
    const clientError = await replayingFetch("/api/research/conversations/c1/messages");
    expect(clientError.status).toBe(400);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("extracts text parts, JSON error codes, and per-symbol storage keys", () => {
    expect(
      extractMessageText({
        id: "m1",
        role: "user",
        parts: [
          { type: "text", text: "What drove " },
          { type: "text", text: "gross margin?" },
        ],
      }),
    ).toBe("What drove gross margin?");
    expect(
      extractChatErrorCode(new Error(JSON.stringify({ code: "CHAT_QUOTA_EXCEEDED" }))),
    ).toBe("CHAT_QUOTA_EXCEEDED");
    expect(extractChatErrorCode(new Error("plain error"))).toBe(
      "CHAT_STREAM_INTERRUPTED",
    );
    expect(activeConversationStorageKey("AAPL")).toBe(
      "equitylens:chat:AAPL:active",
    );
  });
});
