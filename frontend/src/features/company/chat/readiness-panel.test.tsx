import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { companyPageCopy } from "../copy";
import { ReadinessPanel } from "./readiness-panel";

describe("ReadinessPanel", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("shows core preparation state and exposes retry", async () => {
    const user = userEvent.setup();
    const onPrepare = vi.fn();
    render(
      <ReadinessPanel
        copy={companyPageCopy.en.chat}
        failed
        indexJob={null}
        onNavigate={vi.fn()}
        onPrepare={onPrepare}
        preparing={false}
        readiness={{
          company_symbol: "AAPL",
          intelligence: { state: "missing", action: "company_analysis" },
          filing_text: { state: "ready", action: null },
          filing_index: { state: "missing", action: "filing_index" },
          supply_chain_graph: { state: "failed", action: "supply_chain_graph" },
          web_recency: { state: "ready", action: null },
        }}
      />,
    );

    await user.click(screen.getByText(companyPageCopy.en.chat.readiness.title));
    expect(screen.getByText(companyPageCopy.en.chat.readiness.resources.intelligence)).toBeVisible();
    expect(screen.getByText(companyPageCopy.en.chat.readiness.states.on_demand)).toBeVisible();
    expect(screen.queryByRole("button", { name: /company analysis/i })).toBeNull();
    expect(screen.getAllByText(companyPageCopy.en.chat.readiness.states.failed).length).toBeGreaterThan(0);
    expect(screen.getByText(companyPageCopy.en.chat.readiness.automatic)).toBeVisible();
    expect(screen.getAllByText(companyPageCopy.en.chat.readiness.coreStates.failed).length)
      .toBeGreaterThan(0);
    expect(screen.getByText(companyPageCopy.en.chat.readiness.zeroQuota)).toBeVisible();
    await user.click(screen.getByRole("button", {
      name: companyPageCopy.en.chat.readiness.prepareIndex,
    }));
    expect(onPrepare).toHaveBeenCalledOnce();
  });
});
