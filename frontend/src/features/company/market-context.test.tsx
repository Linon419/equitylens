import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { companyPageCopy } from "./copy";
import { MarketContext } from "./market-context";
import { marketFixture } from "@/test/company-fixtures";

describe("MarketContext", () => {
  afterEach(cleanup);

  it("keeps compact market capitalization in a short financial unit", () => {
    render(
      <MarketContext
        copy={companyPageCopy.zh.market}
        data={marketFixture}
        locale="zh-CN"
      />,
    );

    expect(screen.getByText("US$3.18T")).toBeVisible();
    expect(screen.queryByText(/万亿/)).not.toBeInTheDocument();
  });

  it("renders an unavailable metric as N/M", () => {
    render(
      <MarketContext
        copy={companyPageCopy.en.market}
        data={marketFixture}
        locale="en-US"
      />,
    );

    expect(screen.getByText("N/M")).toBeVisible();
  });

  it("keeps a long share price as a single readable metric", () => {
    render(
      <MarketContext
        copy={companyPageCopy.zh.market}
        data={{
          ...marketFixture,
          price: { value: "971.66", missing_reason: null },
        }}
        locale="zh-CN"
      />,
    );

    expect(screen.getByText("US$971.66")).toBeVisible();
  });
});
