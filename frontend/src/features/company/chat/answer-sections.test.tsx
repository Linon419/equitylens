import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import type { ChatCitation } from "@/lib/chat/types";
import { companyPageCopy } from "../copy";
import { AnswerSections } from "./answer-sections";

describe("AnswerSections", () => {
  afterEach(cleanup);

  it("replaces legacy financial JSON with a concise market-data description", async () => {
    const user = userEvent.setup();
    const rawJson = '{"data":{"annual_balance_sheet":{"Total Debt":[]}}}';
    render(
      <AnswerSections
        citations={[citation(rawJson)]}
        copy={companyPageCopy.zh.chat}
        sections={{
          direct_conclusion: "估值结论",
          key_evidence: "",
          risks_and_uncertainties: "",
          sources: "",
        }}
      />,
    );

    await user.click(screen.getByText(companyPageCopy.zh.chat.sources));
    expect(screen.getByText(companyPageCopy.zh.chat.structuredMarketExcerpt)).toBeVisible();
    expect(screen.queryByText(rawJson)).not.toBeInTheDocument();
  });

  it("previews long excerpts and expands the available source text", async () => {
    const user = userEvent.setup();
    const longExcerpt = `Market evidence ${"value ".repeat(100)}`;
    render(
      <AnswerSections
        citations={[citation(longExcerpt)]}
        copy={companyPageCopy.en.chat}
        sections={{
          direct_conclusion: "Valuation conclusion",
          key_evidence: "",
          risks_and_uncertainties: "",
          sources: "",
        }}
      />,
    );

    await user.click(screen.getByText(companyPageCopy.en.chat.sources));
    const disclosure = screen.getByText(companyPageCopy.en.chat.showFullExcerpt)
      .closest("details");
    expect(disclosure).not.toHaveAttribute("open");
    expect(disclosure?.querySelector("summary")?.textContent?.length).toBeLessThan(300);

    await user.click(screen.getByText(companyPageCopy.en.chat.showFullExcerpt));
    expect(disclosure).toHaveAttribute("open");
    expect(disclosure?.querySelector("p")?.textContent).toBe(longExcerpt.trim());
    expect(screen.getByText(companyPageCopy.en.chat.hideFullExcerpt)).toBeInTheDocument();
  });
});

function citation(excerpt: string): ChatCitation {
  return {
    id: "citation-1",
    ordinal: 0,
    source_kind: "financial",
    source_id: "company-valuation:MU",
    title: "MU Yahoo market analysis · company-valuation",
    source_url: "https://finance.yahoo.com/quote/MU",
    source_anchor: "company-valuation",
    excerpt,
    published_at: null,
    retrieved_at: "2026-08-16T00:00:00Z",
    source_tier: "trusted_secondary",
    verification: "supporting",
  };
}
