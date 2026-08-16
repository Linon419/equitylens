import type { MarketMetric, MarketResponse } from "@/lib/research/types";
import type { SelectedChatContext } from "@/lib/chat/types";

type MarketCopy = {
  eyebrow: string;
  title: string;
  ask: string;
  price: string;
  marketCap: string;
  trailingEps: string;
  trailingPe: string;
  forwardPe: string;
  stale: string;
  observed: string;
  provider: string;
};

export function MarketContext({
  copy,
  data,
  locale,
  onAskContext,
}: {
  copy: MarketCopy;
  data: MarketResponse;
  locale: "en-US" | "zh-CN";
  onAskContext?: (context: SelectedChatContext) => void;
}) {
  const cards: Array<[
    "price" | "market_cap" | "trailing_eps" | "trailing_pe" | "forward_pe",
    string,
    MarketMetric,
    "money" | "compact" | "multiple",
  ]> = [
    ["price", copy.price, data.price, "money"],
    ["market_cap", copy.marketCap, data.market_cap, "compact"],
    ["trailing_eps", copy.trailingEps, data.trailing_eps, "money"],
    ["trailing_pe", copy.trailingPe, data.trailing_pe, "multiple"],
    ["forward_pe", copy.forwardPe, data.forward_pe, "multiple"],
  ];
  return (
    <section className="company-section company-market">
      <header className="company-section__header">
        <div>
          <p>{copy.eyebrow}</p>
          <h2>{copy.title}</h2>
        </div>
        <div className="company-market__time">
          {data.freshness === "stale" ? <strong>{copy.stale}</strong> : null}
          <span>{copy.observed}: {formatDateTime(data.observed_at, locale)}</span>
          <small>{copy.provider}: {data.provider}</small>
        </div>
      </header>
      <div className="market-cards">
        {cards.map(([key, label, metric, format]) => (
          <article key={key}>
            <span>{label}</span>
            <strong>{formatMetric(metric, format, locale)}</strong>
            {metric.missing_reason ? <small>{metric.missing_reason}</small> : null}
            {onAskContext ? (
              <button
                aria-label={`${copy.ask}: ${label}`}
                className="metric-ask"
                title={`${copy.ask}: ${label}`}
                type="button"
                onClick={() => onAskContext({
                  key: `market_metric:${key}`,
                  label,
                  selection: {
                    kind: "market_metric",
                    metric_key: key,
                    observed_at: data.observed_at,
                  },
                })}
              >
                <AskGlyph />
              </button>
            ) : null}
          </article>
        ))}
      </div>
    </section>
  );
}

/**
 * The action repeats on every tile, so it reads as an icon rather than five
 * identical links. The accessible name still names the specific metric.
 */
function AskGlyph() {
  return (
    <svg aria-hidden="true" fill="none" height="15" viewBox="0 0 16 16" width="15">
      <path
        d="M2 3.4A1.4 1.4 0 0 1 3.4 2h9.2A1.4 1.4 0 0 1 14 3.4v6.2a1.4 1.4 0 0 1-1.4 1.4H6.6L3.2 13.8V11h-.2A1.4 1.4 0 0 1 2 9.6V3.4Z"
        stroke="currentColor"
        strokeLinejoin="round"
        strokeWidth="1.3"
      />
      <path d="M8 5v3.4M6.3 6.7h3.4" stroke="currentColor" strokeLinecap="round" strokeWidth="1.3" />
    </svg>
  );
}

function formatMetric(
  metric: MarketMetric,
  format: "money" | "compact" | "multiple",
  locale: "en-US" | "zh-CN",
) {
  if (metric.value === null) return "N/M";
  const value = Number(metric.value);
  if (format === "multiple") return `${value.toFixed(1)}×`;
  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency: "USD",
    notation: format === "compact" ? "compact" : "standard",
    maximumFractionDigits: format === "compact" ? 1 : 2,
  }).format(value);
}

function formatDateTime(value: string, locale: "en-US" | "zh-CN") {
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC",
  }).format(new Date(value));
}
