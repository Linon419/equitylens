import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { companyPageCopy } from "../copy";
import { ChatWorkbench } from "./chat-workbench";

const UUIDS = {
  conversation: "11111111-1111-4111-8111-111111111111",
  user: "22222222-2222-4222-8222-222222222222",
  assistant: "33333333-3333-4333-8333-333333333333",
  citation: "44444444-4444-4444-8444-444444444444",
};

describe("ChatWorkbench", () => {
  afterEach(() => {
    cleanup();
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it("describes refresh bootstrap as conversation loading", () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(
      () => new Promise<Response>(() => undefined),
    );

    render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.zh.chat}
        locale="zh-CN"
        onClose={vi.fn()}
        open
        symbol="SNDK"
      />,
    );

    expect(screen.getByText(companyPageCopy.zh.chat.loadingHistory)).toBeVisible();
    expect(screen.queryByText(companyPageCopy.zh.chat.sending)).toBeNull();
  });

  it("keeps conversation bootstrap independent from session and auxiliary requests", async () => {
    let conversationRequests = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      if (path.includes("chat-readiness") || path.endsWith("/chat-quota")) {
        return new Promise<Response>(() => undefined);
      }
      if (path.endsWith("/conversations") && method === "GET") {
        conversationRequests += 1;
        return Response.json([conversation()]);
      }
      if (path.includes("/messages") && method === "GET") {
        return Response.json({
          items: [historicalMessage(UUIDS.user, "Restored research")],
          next_cursor: null,
        });
      }
      throw new Error(`Unexpected request: ${method} ${path}`);
    });

    const view = render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        open
        symbol="AAPL"
      />,
    );

    expect(await screen.findByText("Restored research")).toBeVisible();
    view.rerender(
      <ChatWorkbench
        authenticated
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        open
        symbol="AAPL"
      />,
    );
    await waitFor(() => expect(conversationRequests).toBe(1));
  });

  it("renders a localized timestamp on each restored message", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      if (path.endsWith("/conversations") && method === "GET") {
        return Response.json([conversation()]);
      }
      if (path.includes("/messages") && method === "GET") {
        return Response.json({
          items: [
            historicalMessage(UUIDS.user, "Restored research", "2026-07-15T00:00:00Z"),
            historicalMessage(UUIDS.assistant, "Restored answer", "2026-07-15T00:00:00Z"),
          ],
          next_cursor: null,
        });
      }
      throw new Error(`Unexpected request: ${method} ${path}`);
    });

    render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        open
        symbol="AAPL"
      />,
    );

    expect(await screen.findByText("Restored research")).toBeVisible();
    const stamps = [...document.querySelectorAll<HTMLTimeElement>(
      "time.chat-message__time",
    )];
    expect(stamps.length).toBe(2);
    expect(stamps.every((stamp) => stamp.dateTime === "2026-07-15T00:00:00Z")).toBe(true);
  });

  it("creates the guest conversation on the first message", async () => {
    const user = userEvent.setup();
    let finish!: () => void;
    const completed = new Promise<void>((resolve) => {
      finish = resolve;
    });
    vi.spyOn(globalThis, "fetch").mockImplementation(
      chatFetch({ conversations: [], stream: answerStream(completed) }),
    );
    const onClose = vi.fn();

    render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={onClose}
        open
        symbol="AAPL"
      />,
    );

    expect(await screen.findByText(companyPageCopy.en.chat.title)).toBeVisible();
    await user.type(
      screen.getByRole("textbox", { name: companyPageCopy.en.chat.question }),
      "Why did margins rise?",
    );
    await user.click(
      screen.getByRole("button", { name: companyPageCopy.en.chat.send }),
    );

    const progress = await screen.findByRole("region", {
      name: companyPageCopy.en.chat.progress.label,
    });
    const routeStep = screen.getByText(companyPageCopy.en.chat.stages.route).closest("li");
    const retrievalStep = screen.getByText(
      companyPageCopy.en.chat.stages.retrieval,
    ).closest("li");
    expect(progress).toBeVisible();
    expect(progress).toHaveTextContent(/Researching for \d+s/);
    expect(routeStep).toHaveClass("is-complete");
    expect(retrievalStep).toHaveAttribute("aria-current", "step");
    expect(await screen.findByText(companyPageCopy.en.chat.stages.retrieval)).toBeVisible();
    expect(
      await screen.findByRole("heading", {
        name: companyPageCopy.en.chat.sections.directConclusion,
      }),
    ).toBeVisible();
    expect(screen.getByText("Margins benefited from services mix.")).toBeVisible();
    expect(screen.getByText("1 research question remaining")).toBeVisible();
    expect(screen.getByRole("textbox")).toBeDisabled();

    finish();
    const sourceLink = await screen.findByRole("link", {
      name: /Apple 2025 Form 10-K/,
    });
    expect(sourceLink).toHaveAttribute(
      "href",
      "https://www.sec.gov/Archives/aapl-10-k.htm",
    );
    expect(
      screen.queryByRole("region", { name: companyPageCopy.en.chat.progress.label }),
    ).toBeNull();
    expect(screen.getByText("Evidence coverage: Complete source coverage")).toBeVisible();
    const sourcesSummary = screen.getByText(companyPageCopy.en.chat.sources);
    expect(sourcesSummary.closest("details")).not.toBeNull();
    expect(screen.getByText("Primary source")).not.toBeVisible();
    await user.click(sourcesSummary);
    expect(screen.getByText("Primary source")).toBeVisible();
    await waitFor(() => expect(screen.getByRole("textbox")).toBeEnabled());

    await user.click(screen.getByRole("button", { name: companyPageCopy.en.chat.close }));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("renders model-directed conversation without research coverage", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(
      chatFetch({
        onMessage() {
          return eventResponse(
            frame({ type: "start", messageId: UUIDS.assistant }) +
              frame({ type: "data-accepted", data: acceptedQuota() }) +
              frame({
                type: "data-stage",
                data: { stage: "route", status_key: "chat.stage.route" },
              }) +
              frame({ type: "data-complete", data: plainCompletePayload() }) +
              frame({ type: "finish" }) +
              "data: [DONE]\n\n",
          );
        },
      }),
    );

    render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        open
        symbol="AAPL"
      />,
    );
    await screen.findByText("AAPL research");
    await user.type(screen.getByRole("textbox"), "Hello");
    await user.click(screen.getByRole("button", { name: companyPageCopy.en.chat.send }));

    expect(await screen.findByText("Hello, I can help you research Apple.")).toBeVisible();
    expect(screen.queryByText(/Evidence coverage/)).toBeNull();
    expect(
      screen.queryByRole("heading", {
        name: companyPageCopy.en.chat.sections.directConclusion,
      }),
    ).toBeNull();
  });

  it("replays a transport failure with the same request UUID", async () => {
    const user = userEvent.setup();
    const requestBodies: string[] = [];
    let sendAttempts = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(
      chatFetch({
        onMessage(body) {
          requestBodies.push(body);
          sendAttempts += 1;
          if (sendAttempts === 1) return new Response(null, { status: 503 });
          return completedStream();
        },
      }),
    );

    render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        open
        symbol="AAPL"
      />,
    );
    await screen.findByText("AAPL research");
    await user.type(screen.getByRole("textbox"), "Explain services margins");
    await user.click(screen.getByRole("button", { name: companyPageCopy.en.chat.send }));

    await screen.findByText("Margins benefited from services mix.");
    expect(sendAttempts).toBe(2);
    expect(JSON.parse(requestBodies[0]).client_request_id).toBe(
      JSON.parse(requestBodies[1]).client_request_id,
    );
  });

  it("uses a fresh request UUID when retrying a failed answer", async () => {
    const user = userEvent.setup();
    const bodies: Array<{ path: string; body: string }> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(
      chatFetch({
        onMessage(body, path) {
          bodies.push({ path, body });
          if (path.endsWith("/retry")) {
            return completedStream();
          }
          return eventResponse(
            frame({ type: "start", messageId: UUIDS.assistant }) +
              frame({ type: "data-accepted", data: acceptedQuota() }) +
              frame({
                type: "data-chat-error",
                data: {
                  code: "CHAT_ANSWER_FAILED",
                  retryable: true,
                  assistant_message_id: UUIDS.assistant,
                  quota: quota(0, 2),
                },
              }) +
              frame({ type: "error", errorText: "CHAT_ANSWER_FAILED" }) +
              "data: [DONE]\n\n",
          );
        },
      }),
    );

    render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        open
        symbol="AAPL"
      />,
    );
    await screen.findByText("AAPL research");
    await user.type(screen.getByRole("textbox"), "What changed?");
    await user.click(screen.getByRole("button", { name: companyPageCopy.en.chat.send }));
    await user.click(await screen.findByRole("button", { name: companyPageCopy.en.chat.retry }));

    await screen.findByText("Margins benefited from services mix.");
    expect(bodies[1].path).toContain(`/messages/${UUIDS.assistant}/retry`);
    expect(JSON.parse(bodies[0].body).client_request_id).not.toBe(
      JSON.parse(bodies[1].body).client_request_id,
    );
  });

  it("loads cursor-paginated historical messages", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(
      chatFetch({
        messagePages: {
          initial: {
            items: [historicalMessage(UUIDS.user, "Earlier question")],
            next_cursor: "next-page",
          },
          next: {
            items: [
              historicalMessage(
                "55555555-5555-4555-8555-555555555555",
                "Later question",
              ),
            ],
            next_cursor: null,
          },
        },
      }),
    );

    render(
      <ChatWorkbench
        authenticated
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        open
        symbol="AAPL"
      />,
    );

    expect(await screen.findByText("Earlier question")).toBeVisible();
    await user.click(
      screen.getByRole("button", { name: companyPageCopy.en.chat.loadMore }),
    );
    expect(await screen.findByText("Later question")).toBeVisible();
    expect(screen.queryByRole("button", { name: companyPageCopy.en.chat.loadMore })).toBeNull();
  });

  it("keeps the active question beside its live answer after historical messages", async () => {
    const user = userEvent.setup();
    let finish!: () => void;
    const completed = new Promise<void>((resolve) => {
      finish = resolve;
    });
    vi.spyOn(globalThis, "fetch").mockImplementation(
      chatFetch({
        messagePages: {
          initial: {
            items: [
              historicalMessage(
                "55555555-5555-4555-8555-555555555555",
                "Existing research question",
                "2099-07-15T00:00:00Z",
              ),
            ],
            next_cursor: null,
          },
          next: { items: [], next_cursor: null },
        },
        stream: answerStream(completed),
      }),
    );

    render(
      <ChatWorkbench
        authenticated
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        open
        symbol="AAPL"
      />,
    );

    expect(await screen.findByText("Existing research question")).toBeVisible();
    await user.type(screen.getByRole("textbox"), "What changed most recently?");
    await user.click(screen.getByRole("button", { name: companyPageCopy.en.chat.send }));
    expect(await screen.findByText(companyPageCopy.en.chat.stages.retrieval)).toBeVisible();

    const messages = screen.getAllByRole("article").map((item) => item.textContent);
    expect(messages[0]).toContain("Existing research question");
    expect(messages[1]).toContain("What changed most recently?");
    expect(messages[2]).toContain(companyPageCopy.en.chat.stages.retrieval);

    finish();
    await waitFor(() => expect(screen.getByRole("textbox")).toBeEnabled());
  });

  it("keeps context labels outside the validated message payload", async () => {
    const user = userEvent.setup();
    let requestBody = "";
    vi.spyOn(globalThis, "fetch").mockImplementation(
      chatFetch({
        onMessage(body) {
          requestBody = body;
          return completedStream();
        },
      }),
    );
    const onContextConsumed = vi.fn();

    render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        onContextConsumed={onContextConsumed}
        open
        pendingContext={{
          key: "financial_metric:revenue:FY2025",
          label: "Revenue · FY 2025",
          selection: {
            kind: "financial_metric",
            metric_key: "revenue",
            period_key: "FY2025",
          },
        }}
        symbol="AAPL"
      />,
    );

    expect(await screen.findByText("Revenue · FY 2025")).toBeVisible();
    await user.type(screen.getByRole("textbox"), "Why did revenue change?");
    await user.click(screen.getByRole("button", { name: companyPageCopy.en.chat.send }));
    await screen.findByText("Margins benefited from services mix.");

    expect(JSON.parse(requestBody).context).toEqual([
      { kind: "financial_metric", metric_key: "revenue", period_key: "FY2025" },
    ]);
    expect(requestBody).not.toContain("Revenue · FY 2025");
    expect(onContextConsumed).toHaveBeenCalledOnce();
  });

  it("uses a modal sheet boundary and restores focus after close", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(chatFetch());
    render(<WorkbenchHarness />);

    const origin = screen.getByRole("button", { name: "Open research" });
    await user.click(origin);
    expect(await screen.findByRole("dialog", { name: companyPageCopy.en.chat.title })).toBeVisible();
    const first = screen.getByRole("button", { name: companyPageCopy.en.chat.history });
    first.focus();
    await user.keyboard("{Shift>}{Tab}{/Shift}");
    expect(screen.getByRole("textbox")).toHaveFocus();
    await user.keyboard("{Escape}");

    expect(screen.queryByRole("dialog", { name: companyPageCopy.en.chat.title })).toBeNull();
    await waitFor(() => expect(origin).toHaveFocus());
  });

  it("preserves HTTP 429 quota error codes instead of reporting stream interruption", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(
      chatFetch({
        onMessage: () =>
          Response.json({ code: "CHAT_QUOTA_EXCEEDED" }, { status: 429 }),
      }),
    );

    render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        open
        symbol="AAPL"
      />,
    );

    await screen.findByText("AAPL research");
    await user.type(screen.getByRole("textbox"), "Check margins");
    await user.click(screen.getByRole("button", { name: companyPageCopy.en.chat.send }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      companyPageCopy.en.chat.errors.quota,
    );
  });

  it("hides Retry on non-retryable failed turns and restores draft when conversation creation fails", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      if (path.includes("chat-readiness")) return Response.json(readiness());
      if (path.endsWith("/chat-quota")) return Response.json(quota(0, 2));
      if (path.endsWith("/conversations") && method === "GET") {
        return Response.json([]);
      }
      if (path.endsWith("/conversations") && method === "POST") {
        return Response.json({ code: "CHAT_QUOTA_EXCEEDED" }, { status: 429 });
      }
      return Response.json({ items: [], next_cursor: null });
    });

    render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        open
        symbol="AAPL"
      />,
    );

    const textbox = await screen.findByRole("textbox");
    await user.type(textbox, "Preserve this draft");
    await user.click(screen.getByRole("button", { name: companyPageCopy.en.chat.send }));

    expect(await screen.findByRole("alert")).toBeVisible();
    await waitFor(() => expect(textbox).toHaveValue("Preserve this draft"));
  });

  it("ignores Escape while IME composition is active", async () => {
    const onClose = vi.fn();
    vi.spyOn(globalThis, "fetch").mockImplementation(chatFetch());

    render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.zh.chat}
        locale="zh-CN"
        onClose={onClose}
        open
        symbol="AAPL"
      />,
    );

    await screen.findByRole("dialog", { name: companyPageCopy.zh.chat.title });
    const composingEscape = new KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
      cancelable: true,
    });
    Object.defineProperty(composingEscape, "isComposing", { value: true });
    document.dispatchEvent(composingEscape);

    expect(onClose).not.toHaveBeenCalled();
  });

  it("hides Retry on non-retryable failed messages", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(
      chatFetch({
        messagePages: {
          initial: {
            items: [
              {
                ...historicalMessage("11111111-1111-4111-8111-111111111199", ""),
                role: "assistant",
                state: "failed",
                error_code: "CHAT_UNAVAILABLE",
                retryable: false,
              } as unknown as ReturnType<typeof historicalMessage>,
            ],
            next_cursor: null,
          },
          next: { items: [], next_cursor: null },
        },
      }),
    );

    render(
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={vi.fn()}
        open
        symbol="AAPL"
      />,
    );

    expect(await screen.findByText(companyPageCopy.en.chat.errors.generic)).toBeVisible();
    expect(screen.queryByRole("button", { name: companyPageCopy.en.chat.retry })).toBeNull();
  });
});

function WorkbenchHarness() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>Open research</button>
      <ChatWorkbench
        authenticated={false}
        copy={companyPageCopy.en.chat}
        locale="en-US"
        onClose={() => setOpen(false)}
        open={open}
        symbol="AAPL"
      />
    </>
  );
}

function chatFetch({
  conversations = [conversation()],
  stream,
  onMessage,
  messagePages,
}: {
  conversations?: ReturnType<typeof conversation>[];
  stream?: Response;
  onMessage?: (body: string, path: string) => Response;
  messagePages?: {
    initial: { items: ReturnType<typeof historicalMessage>[]; next_cursor: string | null };
    next: { items: ReturnType<typeof historicalMessage>[]; next_cursor: string | null };
  };
} = {}) {
  return async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    if (path.includes("chat-readiness")) return Response.json(readiness());
    if (path.endsWith("/chat-quota")) return Response.json(quota(0, 2));
    if (path.endsWith("/conversations") && method === "GET") {
      return Response.json(conversations);
    }
    if (path.endsWith("/conversations") && method === "POST") {
      return Response.json(conversation(), { status: 201 });
    }
    if (path.includes("/messages") && method === "GET") {
      if (messagePages) {
        return Response.json(path.includes("cursor=") ? messagePages.next : messagePages.initial);
      }
      return Response.json({ items: [], next_cursor: null });
    }
    if (path.includes("/messages") && method === "POST") {
      const body = String(init?.body ?? "");
      return onMessage?.(body, path) ?? stream ?? eventResponse("");
    }
    throw new Error(`Unexpected request: ${method} ${path}`);
  };
}

function historicalMessage(
  id: string,
  content: string,
  createdAt?: string,
) {
  return {
    id,
    conversation_id: UUIDS.conversation,
    reply_to_message_id: null,
    role: "user" as const,
    state: "completed" as const,
    content,
    locale: "en-US" as const,
    response_kind: null,
    evidence_coverage: null,
    error_code: null,
    attempt_count: 0,
    created_at: createdAt ?? (id === UUIDS.user
      ? "2026-07-15T00:00:00Z"
      : "2026-07-15T00:01:00Z"),
    completed_at: "2026-07-15T00:01:00Z",
    citations: [],
  };
}

function answerStream(completed: Promise<void>) {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode(
            frame({ type: "start", messageId: UUIDS.assistant }) +
              frame({ type: "data-accepted", data: acceptedQuota() }) +
              frame({
                type: "data-stage",
                data: { stage: "route", status_key: "chat.stage.route" },
              }) +
              frame({
                type: "data-stage",
                data: { stage: "retrieval", status_key: "chat.stage.retrieval" },
              }) +
              frame({
                type: "data-section",
                id: "direct_conclusion",
                data: {
                  section: "direct_conclusion",
                  text: "Margins benefited from services mix.",
                },
              }),
          ),
        );
        void completed.then(() => {
          controller.enqueue(
            encoder.encode(
              frame({ type: "data-citation", data: citation() }) +
                frame({ type: "data-complete", data: completePayload() }) +
                frame({ type: "finish" }) +
                "data: [DONE]\n\n",
            ),
          );
          controller.close();
        });
      },
    }),
    { headers: streamHeaders() },
  );
}

function eventResponse(body: string) {
  return new Response(body, { headers: streamHeaders() });
}

function streamHeaders() {
  return {
    "content-type": "text/event-stream",
    "x-vercel-ai-ui-message-stream": "v1",
  };
}

function frame(part: Record<string, unknown>) {
  return `data: ${JSON.stringify(part)}\n\n`;
}

function completedStream() {
  return eventResponse(
    frame({ type: "start", messageId: UUIDS.assistant }) +
      frame({ type: "data-accepted", data: acceptedQuota() }) +
      frame({ type: "data-complete", data: completePayload() }) +
      frame({ type: "finish" }) +
      "data: [DONE]\n\n",
  );
}

function conversation() {
  return {
    id: UUIDS.conversation,
    company_id: 1,
    title: "AAPL research",
    locale: "en-US",
    expires_at: "2026-07-22T00:00:00Z",
    archived_at: null,
    created_at: "2026-07-15T00:00:00Z",
    updated_at: "2026-07-15T00:00:00Z",
  };
}

function quota(used: number, remaining: number) {
  return {
    limit: 2,
    used,
    remaining,
    resets_at: "2026-07-16T00:00:00Z",
  };
}

function acceptedQuota() {
  return {
    user_message_id: UUIDS.user,
    assistant_message_id: UUIDS.assistant,
    conversation_id: UUIDS.conversation,
    quota: quota(1, 1),
  };
}

function citation() {
  return {
    id: UUIDS.citation,
    ordinal: 0,
    source_kind: "filing",
    source_id: "10-k:item-7",
    title: "Apple 2025 Form 10-K",
    source_url: "https://www.sec.gov/Archives/aapl-10-k.htm",
    source_anchor: "Item 7",
    excerpt: "Services mix increased gross margin.",
    published_at: "2025-10-31T00:00:00Z",
    retrieved_at: "2026-07-15T00:00:00Z",
    source_tier: "primary",
    verification: "verified",
  };
}

function completePayload() {
  return {
    message: {
      id: UUIDS.assistant,
      conversation_id: UUIDS.conversation,
      reply_to_message_id: UUIDS.user,
      role: "assistant",
      state: "completed",
      content:
        "## Conclusion\n\nMargins benefited from services mix.\n\n## Key evidence\n\n- Services grew.\n\n## Risks and uncertainties\n\n- Mix can reverse.\n\n## Sources\n\n- [1] Apple 2025 Form 10-K",
      locale: "en-US",
      response_kind: "research",
      evidence_coverage: "complete",
      error_code: null,
      attempt_count: 0,
      created_at: "2026-07-15T00:00:00Z",
      completed_at: "2026-07-15T00:00:02Z",
      citations: [citation()],
    },
    citations: [citation()],
    evidence_coverage: "complete",
    quota: quota(1, 1),
  };
}

function plainCompletePayload() {
  return {
    message: {
      id: UUIDS.assistant,
      conversation_id: UUIDS.conversation,
      reply_to_message_id: UUIDS.user,
      role: "assistant",
      state: "completed",
      content: "Hello, I can help you research Apple.",
      locale: "en-US",
      response_kind: "conversation",
      evidence_coverage: null,
      error_code: null,
      attempt_count: 0,
      created_at: "2026-07-15T00:00:00Z",
      completed_at: "2026-07-15T00:00:01Z",
      citations: [],
    },
    citations: [],
    evidence_coverage: null,
    quota: quota(1, 1),
  };
}

function readiness() {
  const ready = { state: "ready", action: null };
  return {
    company_symbol: "AAPL",
    intelligence: ready,
    filing_text: ready,
    filing_index: ready,
    supply_chain_graph: ready,
    web_recency: ready,
  };
}
