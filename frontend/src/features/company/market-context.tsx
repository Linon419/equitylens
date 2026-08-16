import { AskContextButton } from "./ask-context-button";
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
              <AskContextButton
                label={`${copy.ask}: ${label}`}
                onClick={() => onAskContext({
                  key: `market_metric:${key}`,
                  label,
                  selection: {
                    kind: "market_metric",
                    metric_key: key,
                    observed_at: data.observed_at,
                  },
                })}
              />
            ) : null}
          </article>
        ))}
      </div>
    </section>
  );
}

function formatMetric(
  metric: MarketMetric,
  format: "money" | "compact" | "multiple",
  locale: "en-US" | "zh-CN",
) {
  if (metric.value === null) return "N/M";
  const value = Number(metric.value);
  if (!Number.isFinite(value)) return "N/M";
  if (format === "multiple") return `${value.toFixed(1)}×`;
  if (format === "compact") return formatCompactCurrency(value, locale);
  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  }).format(value);
}

function formatCompactCurrency(value: number, locale: "en-US" | "zh-CN") {
  const absoluteValue = Math.abs(value);
  const unit = [
    { threshold: 1e12, suffix: "T" },
    { threshold: 1e9, suffix: "B" },
    { threshold: 1e6, suffix: "M" },
    { threshold: 1e3, suffix: "K" },
  ].find(({ threshold }) => absoluteValue >= threshold);

  if (!unit) {
    return new Intl.NumberFormat(locale, {
      style: "currency",
      currency: "USD",
      maximumFractionDigits: 2,
    }).format(value);
  }

  const scaledValue = value / unit.threshold;
  const currencySymbol = new Intl.NumberFormat(locale, {
    style: "currency",
    currency: "USD",
    currencyDisplay: "symbol",
    maximumFractionDigits: 0,
  })
    .formatToParts(0)
    .find((part) => part.type === "currency")?.value ?? "$";

  return `${currencySymbol}${new Intl.NumberFormat(locale, {
    maximumFractionDigits: scaledValue >= 100 ? 1 : 2,
  }).format(scaledValue)}${unit.suffix}`;
}

function formatDateTime(value: string, locale: "en-US" | "zh-CN") {
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC",
  }).format(new Date(value));
}
