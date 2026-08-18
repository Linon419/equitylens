"use client";

import {
  useCallback,
  useEffect,
  useState,
  useSyncExternalStore,
  type CSSProperties,
} from "react";

import { useSession } from "@/components/session-provider";
import { BrandMark } from "@/components/brand-mark";
import { AgentLauncher } from "./agent-launcher";
import { BusinessSummary } from "./business-summary";
import { ChatWorkbench } from "./chat/chat-workbench";
import { CitationPanel } from "./citation-panel";
import { CompanyHeader } from "./company-header";
import { companyPageCopy } from "./copy";
import type { CompanyPageCopy } from "./copy";
import { FinancialTable } from "./financial-table";
import { MarketContext } from "./market-context";
import { SupplyChainGraph } from "./supply-chain-graph";
import { useCompanyEvidencePreparation } from "./use-company-evidence-preparation";
import type { Locale } from "@/lib/i18n";
import type { SelectedChatContext } from "@/lib/chat/types";
import {
  parseResearchResponse,
  type Citation,
  type Company,
  type FinancialsResponse,
  type IntelligenceResponse,
  type MarketResponse,
  type SupplyChainGraphResponse,
} from "@/lib/research/types";

export { companyPageCopy };

const DESKTOP_CHAT_QUERY = "(min-width: 1101px)";

type Resources = {
  loading: boolean;
  notFound: boolean;
  company?: Company;
  market?: MarketResponse;
  financials?: FinancialsResponse;
  intelligence?: IntelligenceResponse;
  supplyChainGraph?: SupplyChainGraphResponse;
  unavailable: string[];
};

export function CompanyPage({
  copy,
  initialCompany,
  locale,
  symbol,
}: {
  copy: CompanyPageCopy;
  initialCompany?: Company;
  locale: Locale;
  symbol: string;
}) {
  const { user } = useSession();
  const [resources, setResources] = useState<Resources>({
    loading: initialCompany === undefined,
    notFound: false,
    company: initialCompany,
    unavailable: [],
  });
  const [selectedCitation, setSelectedCitation] = useState<Citation | null>(null);
  const desktopChatDefault = useSyncExternalStore(
    subscribeToDesktopChat,
    getDesktopChatSnapshot,
    () => false,
  );
  const [chatOverride, setChatOverride] = useState<boolean | null>(null);
  const chatOpen = chatOverride ?? desktopChatDefault;
  const evidencePreparation = useCompanyEvidencePreparation({
    locale: locale === "zh-CN" ? "zh-CN" : "en-US",
    symbol,
  });
  const [pendingChatContext, setPendingChatContext] =
    useState<SelectedChatContext | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const language = locale === "zh-CN" ? "zh" : "en";
    if (initialCompany === undefined) {
      void loadResource<Company>(
        "company",
        `/api/research/companies/${symbol}`,
        controller.signal,
      ).then((company) => {
        if (controller.signal.aborted) return;
        setResources((current) => ({ ...current, loading: false, company }));
      }).catch((error: unknown) => {
        if (controller.signal.aborted) return;
        setResources((current) => ({
          ...current,
          loading: false,
          notFound: error instanceof ResearchResponseError && error.status === 404,
        }));
      });
    }

    void loadCachedResearch(symbol, language, controller.signal).then((secondary) => {
      if (controller.signal.aborted) return;
      setResources((current) => mergeResourceGroup(
        current,
        secondary,
        ["intelligence"],
      ));
    });
    void loadContextResources(symbol, language, controller.signal).then((secondary) => {
      if (controller.signal.aborted) return;
      setResources((current) => mergeResourceGroup(
        current,
        secondary,
        ["market", "financials", "supplyChainGraph"],
      ));
    });
    return () => controller.abort();
  }, [initialCompany, locale, symbol]);

  const handleAskContext = useCallback((context: SelectedChatContext) => {
    setPendingChatContext(context);
    setChatOverride(true);
  }, []);

  const handleReadinessNavigate = useCallback(
    () => {
      setChatOverride(false);
      window.setTimeout(() => {
        const target = document.querySelector<HTMLElement>(".supply-chain-section");
        if (typeof target?.scrollIntoView === "function") {
          target.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      }, 0);
    },
    [],
  );

  if (resources.loading) {
    return <CompanyLoadingShell copy={copy} locale={locale} symbol={symbol} />;
  }
  if (resources.notFound) {
    return (
      <main className="company-page-state company-page-state--not-found">
        <span>404 / {symbol}</span>
        <h1>{copy.notFoundTitle}</h1>
        <p>{copy.notFoundDescription}</p>
        <a href={`/${locale}/dashboard`}>{copy.back}</a>
        <CompanyFooter copy={copy.footer} locale={locale} />
      </main>
    );
  }
  if (!resources.company) {
    return (
      <main className="company-page-state">
        <p>{copy.primaryUnavailable}</p>
        <CompanyFooter copy={copy.footer} locale={locale} />
      </main>
    );
  }

  const intelligence = resources.intelligence;
  return (
    <main className={`company-page${chatOpen ? " company-page--chat-open" : ""}`}>
      <div className="company-dossier">
      <a className="company-page__back" href={`/${locale}/dashboard`}>← {copy.back}</a>
      <CompanyHeader
        company={resources.company}
        copy={copy.header}
        onOpenChat={() => setChatOverride(true)}
      />
      {resources.unavailable.length > 0 ? (
        <p className="company-page__partial">{copy.partialLoad}</p>
      ) : null}

      {resources.market ? (
        <MarketContext
          copy={copy.market}
          data={resources.market}
          locale={locale}
          onAskContext={handleAskContext}
        />
      ) : (
        <UnavailableSection title={copy.market.title} message={copy.unavailable} />
      )}

      <section className="company-section company-financials">
        <header className="company-section__header">
          <div><p>{copy.financials.eyebrow}</p><h2>{copy.financials.title}</h2></div>
        </header>
        {resources.financials ? (
          <FinancialTable
            askLabel={copy.financials.ask}
            data={resources.financials}
            locale={locale === "zh-CN" ? "zh" : "en"}
            onAskContext={handleAskContext}
          />
        ) : <p>{copy.unavailable}</p>}
      </section>

      {intelligence ? (
        <BusinessSummary
          citations={intelligence.citations}
          claims={intelligence.content.core_businesses}
          copy={copy.business}
          onAskContext={handleAskContext}
          onCitation={setSelectedCitation}
          snapshotId={intelligence.snapshot_id}
        />
      ) : null}

      <SupplyChainGraph
        copy={copy.graph}
        graph={resources.supplyChainGraph ?? null}
        locale={locale}
        onAskContext={handleAskContext}
        symbol={symbol}
        unavailable={resources.unavailable.includes("supplyChainGraph")}
      />

      {intelligence ? (
        <IntelligenceNotes
          copy={copy.insights}
          intelligence={intelligence}
          locale={locale}
        />
      ) : null}

      {selectedCitation ? (
        <CitationPanel
          citation={selectedCitation}
          copy={{
            title: copy.evidence.sourceDialog,
            open: copy.evidence.openFiling,
            close: copy.evidence.close,
          }}
          onClose={() => setSelectedCitation(null)}
        />
      ) : null}
      <CompanyFooter copy={copy.footer} locale={locale} />
      </div>
      <ChatWorkbench
        authenticated={Boolean(user)}
        copy={copy.chat}
        locale={locale}
        onClose={() => setChatOverride(false)}
        onContextConsumed={() => setPendingChatContext(null)}
        onReadinessNavigate={handleReadinessNavigate}
        open={chatOpen}
        pendingContext={pendingChatContext}
        evidencePreparation={evidencePreparation}
        symbol={symbol}
      />
      {!chatOpen ? (
        <AgentLauncher copy={copy.chat} onOpen={() => setChatOverride(true)} />
      ) : null}
    </main>
  );
}

function subscribeToDesktopChat(onChange: () => void) {
  if (typeof window.matchMedia !== "function") return () => undefined;
  const query = window.matchMedia(DESKTOP_CHAT_QUERY);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

function getDesktopChatSnapshot() {
  return typeof window.matchMedia !== "function"
    || window.matchMedia(DESKTOP_CHAT_QUERY).matches;
}

function CompanyLoadingShell({
  copy,
  locale,
  symbol,
}: {
  copy: CompanyPageCopy;
  locale: Locale;
  symbol: string;
}) {
  return (
    <main aria-busy="true" className="company-page company-page--loading">
      <div className="company-dossier">
        <a className="company-page__back" href={`/${locale}/dashboard`}>← {copy.back}</a>
        <header className="company-header company-header--loading">
          <div className="company-header__identity">
            <p>{copy.header.companyRecord} / DATA LINK</p>
            <div className="company-header__ticker">
              <span>{symbol}</span>
              <span>SEC / MARKET / EVIDENCE</span>
            </div>
            <h1>{symbol}</h1>
            <div className="company-loading-status" role="status">
              <span aria-hidden="true" />
              <p>{copy.loading}</p>
            </div>
          </div>
          <dl aria-hidden="true">
            <div><dt>{copy.header.sector}</dt><dd><span className="company-loading-line" /></dd></div>
            <div><dt>{copy.header.industry}</dt><dd><span className="company-loading-line company-loading-line--short" /></dd></div>
          </dl>
        </header>
        <section aria-hidden="true" className="company-loading-sections">
          {[copy.market.title, copy.financials.title, copy.graph.title].map((title, index) => (
            <article key={title} style={{ "--loading-index": index } as CSSProperties}>
              <p>0{index + 1}</p>
              <h2>{title}</h2>
              <span /><span /><span />
            </article>
          ))}
        </section>
        <CompanyFooter copy={copy.footer} locale={locale} />
      </div>
    </main>
  );
}

function CompanyFooter({
  copy,
  locale,
}: {
  copy: CompanyPageCopy["footer"];
  locale: Locale;
}) {
  return (
    <footer aria-label={copy.eyebrow} className="company-footer">
      <div className="company-footer__inner">
        <div className="company-footer__brand">
          <a className="company-footer__wordmark" href={`/${locale}/dashboard`}>
            <BrandMark className="company-footer__mark" />
            <span>EquityLens</span>
          </a>
          <p>{copy.eyebrow}</p>
          <small>{copy.description}</small>
        </div>
        <div className="company-footer__evidence">
          <span>{copy.sourceNote}</span>
          <span>{copy.disclaimer}</span>
        </div>
        <nav aria-label={copy.eyebrow} className="company-footer__nav">
          <a href={`/${locale}/dashboard#company-index`}>{copy.companySearch}</a>
          <a href={`/${locale}/dashboard`}>{copy.dashboard}</a>
          <small>{copy.copyright}</small>
        </nav>
      </div>
    </footer>
  );
}

function IntelligenceNotes({
  copy,
  intelligence,
  locale,
}: {
  copy: CompanyPageCopy["insights"];
  intelligence: IntelligenceResponse;
  locale: Locale;
}) {
  return (
    <section className="company-section intelligence-notes">
      <div>
        <h2>{copy.dependencies}</h2>
        {intelligence.content.material_dependencies.map((claim) => (
          <article key={claim.claim_id}><h3>{claim.title}</h3><p>{claim.explanation}</p></article>
        ))}
      </div>
      <div>
        <h2>{copy.competition}</h2>
        {intelligence.content.competitors.map((claim) => (
          <article key={claim.claim_id}><h3>{claim.title}</h3><p>{claim.explanation}</p></article>
        ))}
      </div>
      <aside>
        <h2>{copy.quality}</h2>
        <dl>
          <div><dt>{copy.confidence}</dt><dd>{intelligence.overall_confidence ?? "—"}</dd></div>
          <div><dt>{copy.generated}</dt><dd>{formatTimestamp(intelligence.generated_at, locale)}</dd></div>
          <div><dt>{copy.underlying}</dt><dd>{intelligence.filing_type} · {intelligence.filing_date}</dd></div>
        </dl>
        <h3>{copy.sources}</h3>
        <ol>
          {intelligence.citations.map((citation) => (
            <li key={citation.id}>
              <a href={citation.source_url} rel="noopener noreferrer" target="_blank">
                {citation.section} ↗
              </a>
            </li>
          ))}
        </ol>
      </aside>
    </section>
  );
}

function UnavailableSection({ title, message }: { title: string; message: string }) {
  return <section className="company-section company-unavailable"><h2>{title}</h2><p>{message}</p></section>;
}

class ResearchResponseError extends Error {
  constructor(public status: number) {
    super(`Research response failed: ${status}`);
  }
}

type ResourceKind = Parameters<typeof parseResearchResponse>[0];

async function loadResource<T>(
  kind: ResourceKind,
  url: string,
  signal: AbortSignal,
): Promise<T> {
  let response = await fetch(url, { cache: "no-store", signal });
  if (response.status >= 500) {
    await abortableDelay(retryDelay(response), signal);
    response = await fetch(url, { cache: "no-store", signal });
  }
  if (!response.ok) {
    throw new ResearchResponseError(response.status);
  }
  return parseResearchResponse(kind, await response.json()) as T;
}

function retryDelay(response: Response) {
  const seconds = Number(response.headers.get("retry-after"));
  return Number.isFinite(seconds) && seconds > 0 ? Math.min(seconds * 1_000, 5_000) : 500;
}

function abortableDelay(milliseconds: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const timer = window.setTimeout(resolve, milliseconds);
    signal.addEventListener("abort", () => {
      window.clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    }, { once: true });
  });
}

function fulfilled<T>(result: PromiseSettledResult<T>): T | undefined {
  return result.status === "fulfilled" ? result.value : undefined;
}

async function loadCachedResearch(
  symbol: string,
  language: "en" | "zh",
  signal: AbortSignal,
): Promise<Partial<Resources>> {
  const [intelligence] = await Promise.allSettled([
    loadResource<IntelligenceResponse>(
      "intelligence",
      `/api/research/companies/${symbol}/intelligence?locale=${language}`,
      signal,
    ),
  ]);
  return {
    intelligence: fulfilled(intelligence),
    unavailable: [],
  };
}

async function loadContextResources(
  symbol: string,
  language: "en" | "zh",
  signal: AbortSignal,
): Promise<Partial<Resources>> {
  const results = await Promise.allSettled([
    loadResource<MarketResponse>("market", `/api/research/companies/${symbol}/market`, signal),
    loadResource<FinancialsResponse>("financials", `/api/research/companies/${symbol}/financials`, signal),
    loadResource<SupplyChainGraphResponse>(
      "supplyChainGraph",
      `/api/research/companies/${symbol}/supply-chain-graph?locale=${language}&evidence=verified%2Cpotential`,
      signal,
    ),
  ]);
  const [market, financials, supplyChainGraph] = results;
  const graphMissing = rejectedWithStatus(supplyChainGraph, 404);
  const unavailable = results
    .map((result, index) => {
      const resource = ["market", "financials", "supplyChainGraph"][index];
      const expectedEmptyState =
        resource === "supplyChainGraph" && graphMissing;
      return result.status === "rejected" && !expectedEmptyState ? resource : null;
    })
    .filter((value): value is string => value !== null);
  return {
    market: fulfilled(market),
    financials: fulfilled(financials),
    supplyChainGraph: fulfilled(supplyChainGraph),
    unavailable,
  };
}

function mergeResourceGroup(
  current: Resources,
  update: Partial<Resources>,
  refreshedResources: readonly string[],
): Resources {
  const refreshed = new Set(refreshedResources);
  return {
    ...current,
    ...update,
    unavailable: [
      ...current.unavailable.filter((resource) => !refreshed.has(resource)),
      ...(update.unavailable ?? []),
    ],
  };
}

function rejectedWithStatus<T>(result: PromiseSettledResult<T>, status: number) {
  return result.status === "rejected"
    && result.reason instanceof ResearchResponseError
    && result.reason.status === status;
}


function formatTimestamp(value: string, locale: Locale) {
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC",
  }).format(new Date(value));
}
