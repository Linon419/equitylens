import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/components/session-provider", () => ({
  useSession: () => ({ user: null, loading: false }),
}));

import { FinancialTable } from "./financial-table";
import { CompanyPage, companyPageCopy } from "./company-page";
import {
  companyFixture,
  financialsFixture,
  intelligenceFixture,
  marketFixture,
  supplyChainGraphCachedFixture,
} from "@/test/company-fixtures";

describe("CompanyPage", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("renders the company dossier shell while primary data is pending", () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(
      () => new Promise<Response>(() => undefined),
    );

    render(<CompanyPage copy={companyPageCopy.en} locale="en-US" symbol="AAPL" />);

    expect(screen.getByRole("main")).toHaveAttribute("aria-busy", "true");
    expect(screen.getByRole("heading", { name: "AAPL" })).toBeVisible();
    expect(screen.getByText(companyPageCopy.en.loading)).toBeVisible();
  });

  it("renders server-prefetched company data without requesting it again", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(fetchFixture);

    render(
      <CompanyPage
        copy={companyPageCopy.en}
        initialCompany={companyFixture}
        locale="en-US"
        symbol="AAPL"
      />,
    );

    expect(screen.getByRole("heading", { name: "Apple Inc." })).toBeVisible();
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).endsWith("/companies/AAPL")),
    ).toBe(false);
  });

  it("starts secondary requests while primary company data is pending", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(
      () => new Promise<Response>(() => undefined),
    );

    render(<CompanyPage copy={companyPageCopy.en} locale="en-US" symbol="AAPL" />);

    await waitFor(() => {
      const urls = fetchMock.mock.calls.map(([url]) => String(url));
      expect(urls).toContain("/api/research/companies/AAPL/market");
      expect(urls).toContain("/api/research/companies/AAPL/financials");
    });
    expect(screen.getByText(companyPageCopy.en.loading)).toBeVisible();
  });

  it("reads a cached snapshot without starting missing research", async () => {
    const pending = new Promise<Response>(() => undefined);
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(
      async (input) => {
        const requestUrl = String(input);
        if (requestUrl.includes("/intelligence")) {
          return Response.json(
            { code: "INTELLIGENCE_NOT_FOUND" },
            { status: 404 },
          );
        }
        return pending;
      },
    );

    render(
      <CompanyPage
        copy={companyPageCopy.en}
        initialCompany={companyFixture}
        locale="en-US"
        symbol="AAPL"
      />,
    );

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/research/companies/AAPL/intelligence?locale=en",
      expect.objectContaining({ cache: "no-store" }),
    ));
    const urls = fetchMock.mock.calls.map(([url]) => String(url));
    expect(urls).not.toContain("/api/research/agent-quota");
    expect(urls).not.toContain("/api/research/companies/AAPL/sync");
  });

  it("loads independent company resources and marks stale market data", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(fetchFixture);

    render(
      <CompanyPage
        copy={companyPageCopy.en}
        locale="en-US"
        symbol="AAPL"
      />,
    );

    expect(await screen.findByRole("heading", { name: "Apple Inc." })).toBeVisible();
    const urls = fetchMock.mock.calls.map(([url]) => String(url));
    expect(urls).toEqual(
      expect.arrayContaining([
        "/api/research/companies/AAPL",
        "/api/research/companies/AAPL/market",
        "/api/research/companies/AAPL/financials",
        "/api/research/companies/AAPL/intelligence?locale=en",
        "/api/research/companies/AAPL/supply-chain-graph?locale=en&evidence=verified%2Cpotential",
      ]),
    );
    expect(screen.getByText(/Stale market data/)).toBeVisible();
    expect(screen.getByText(/USD · SEC XBRL Company Facts/)).toBeVisible();
    expect(screen.getByRole("heading", { name: "AI supply-chain graph" })).toBeVisible();
    expect(screen.getByText(supplyChainGraphCachedFixture.snapshot.thesis)).toBeVisible();

    expect(screen.getByRole("dialog", { name: companyPageCopy.en.chat.title })).toBeVisible();
    await user.click(screen.getByRole("button", { name: companyPageCopy.en.chat.close }));
    expect(screen.queryByRole("dialog", { name: companyPageCopy.en.chat.title })).toBeNull();
    const launcher = screen.getByRole("button", { name: companyPageCopy.en.chat.launcher });
    expect(launcher).toBeVisible();
    expect(launcher).toHaveTextContent("AGENT");
    await user.click(screen.getByRole("button", { name: companyPageCopy.en.chat.launcher }));
    expect(screen.getByRole("dialog", { name: companyPageCopy.en.chat.title })).toBeVisible();
    expect(screen.queryByRole("button", { name: companyPageCopy.en.chat.launcher })).toBeNull();
  });

  it("renders a cited research footer with working navigation", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(fetchFixture);

    render(
      <CompanyPage
        copy={companyPageCopy.en}
        initialCompany={companyFixture}
        locale="en-US"
        symbol="AAPL"
      />,
    );

    const footer = await screen.findByRole("contentinfo", {
      name: companyPageCopy.en.footer.eyebrow,
    });
    expect(footer).toHaveTextContent(companyPageCopy.en.footer.sourceNote);
    expect(footer).toHaveTextContent(companyPageCopy.en.footer.disclaimer);
    expect(footer.querySelectorAll("a")).toHaveLength(3);
    expect(footer.querySelector("a")).toHaveAttribute("href", "/en-US/dashboard");
  });

  it("starts with the research chat closed on a mobile viewport", async () => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({
      matches: false,
      media: "(min-width: 1101px)",
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })));
    vi.spyOn(globalThis, "fetch").mockImplementation(fetchFixture);

    render(
      <CompanyPage copy={companyPageCopy.en} locale="en-US" symbol="AAPL" />,
    );

    expect(await screen.findByRole("heading", { name: "Apple Inc." })).toBeVisible();
    expect(
      screen.queryByRole("dialog", { name: companyPageCopy.en.chat.title }),
    ).toBeNull();
    expect(screen.getByRole("button", { name: companyPageCopy.en.chat.launcher })).toBeVisible();
    expect(screen.getByRole("heading", { name: "AI supply-chain graph" })).toBeVisible();
  });

  it("renders a dedicated company-not-found state", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
      String(url).endsWith("/companies/AAPL")
        ? Response.json({ code: "COMPANY_NOT_FOUND" }, { status: 404 })
        : new Response(null, { status: 503 }),
    );

    render(
      <CompanyPage copy={companyPageCopy.en} locale="en-US" symbol="AAPL" />,
    );

    expect(await screen.findByRole("heading", { name: "Company not found" })).toBeVisible();
  });

  it("preserves financials when intelligence and market are unavailable", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const path = String(url);
      if (path.endsWith("/companies/AAPL")) return Response.json(companyFixture);
      if (path.endsWith("/financials")) return Response.json(financialsFixture);
      return new Response(null, { status: 404 });
    });

    render(
      <CompanyPage copy={companyPageCopy.en} locale="en-US" symbol="AAPL" />,
    );

    expect(await screen.findByText("Revenue")).toBeVisible();
    await waitFor(() =>
      expect(screen.getAllByText("Data unavailable").length).toBeGreaterThan(0),
    );
    expect(screen.queryByText(/Cited research/)).toBeNull();
    expect(screen.getByRole("heading", { name: "Build this company’s cited market map" })).toBeVisible();
  });

  it("treats a missing graph as an Agent-ready empty state", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const path = String(url);
      if (path.endsWith("/companies/AAPL")) return Response.json(companyFixture);
      if (path.endsWith("/market")) return Response.json(marketFixture);
      if (path.endsWith("/financials")) return Response.json(financialsFixture);
      if (path.includes("/intelligence")) return Response.json(intelligenceFixture);
      return new Response(null, { status: 404 });
    });

    render(<CompanyPage copy={companyPageCopy.en} locale="en-US" symbol="AAPL" />);

    expect(await screen.findByRole("heading", { name: "AI supply-chain graph" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Generate graph" })).toBeVisible();
    expect(screen.queryByText(companyPageCopy.en.partialLoad)).toBeNull();
  });

  it("treats missing intelligence as an Agent-ready empty state", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      const path = String(url);
      if (path.endsWith("/companies/AAPL")) return Response.json(companyFixture);
      if (path.endsWith("/market")) return Response.json(marketFixture);
      if (path.endsWith("/financials")) return Response.json(financialsFixture);
      if (path.includes("/intelligence")) {
        return Response.json({ code: "INTELLIGENCE_NOT_FOUND" }, { status: 404 });
      }
      if (path.includes("/supply-chain-graph")) {
        return Response.json(supplyChainGraphCachedFixture);
      }
      return new Response(null, { status: 500 });
    });

    render(<CompanyPage copy={companyPageCopy.en} locale="en-US" symbol="AAPL" />);

    expect(await screen.findByRole("heading", { name: "AI supply-chain graph" })).toBeVisible();
    const urls = fetchMock.mock.calls.map(([url]) => String(url));
    expect(urls).not.toContain("/api/research/agent-quota");
    expect(urls).not.toContain("/api/research/companies/AAPL/sync");
    expect(screen.queryByText(/Cited research/)).toBeNull();
    expect(screen.queryByText(companyPageCopy.en.partialLoad)).toBeNull();
  });

  it("opens and closes the source evidence dialog with safe SEC filing links", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(fetchFixture);

    render(
      <CompanyPage
        copy={companyPageCopy.en}
        initialCompany={companyFixture}
        locale="en-US"
        symbol="AAPL"
      />,
    );

    const citationButton = await screen.findByRole("button", { name: "Citation 2" });
    await user.click(citationButton);

    const dialog = screen.getByRole("dialog", { name: "Source evidence" });
    expect(dialog).toBeVisible();
    expect(dialog).toHaveTextContent("Form 10-K");
    const filingLink = screen.getByRole("link", { name: "Open SEC filing" });
    expect(filingLink).toHaveAttribute("rel", "noopener noreferrer");
    expect(filingLink).toHaveAttribute("target", "_blank");

    const closeButtons = within(dialog).getAllByRole("button", {
      name: "Close evidence",
    });
    await user.click(closeButtons[closeButtons.length - 1]);
    expect(screen.queryByRole("dialog", { name: "Source evidence" })).toBeNull();
  });
});

describe("FinancialTable", () => {
  it("renders four fiscal years plus TTM with metric units", () => {
    render(<FinancialTable data={financialsFixture} locale="en" />);

    expect(
      screen.getAllByRole("columnheader").map((node) => node.textContent),
    ).toEqual(["Metric", "FY 2022", "FY 2023", "FY 2024", "FY 2025", "TTM"]);
    expect(screen.getByText("Revenue")).toBeVisible();
    expect(screen.getByText("Free cash flow")).toBeVisible();
    expect(screen.getByText("USD · SEC XBRL Company Facts")).toBeVisible();
  });

  it("preserves negative values and displays missing values", () => {
    const data = structuredClone(financialsFixture);
    data.series[0].annual = [];
    data.series[0].ttm = null;
    render(<FinancialTable data={data} locale="en" />);

    expect(screen.getAllByText("—").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/−\$/).length).toBeGreaterThan(0);
  });
});

async function fetchFixture(input: RequestInfo | URL) {
  const url = String(input);
  if (url.endsWith("/companies/AAPL")) return Response.json(companyFixture);
  if (url.endsWith("/market")) return Response.json(marketFixture);
  if (url.endsWith("/financials")) return Response.json(financialsFixture);
  if (url.includes("/intelligence")) return Response.json(intelligenceFixture);
  if (url.includes("/supply-chain-graph")) return Response.json(supplyChainGraphCachedFixture);
  return new Response(null, { status: 404 });
}
