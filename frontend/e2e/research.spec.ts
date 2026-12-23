import { expect, test } from "@playwright/test";

test("research filters and blocked forecasts keep sizing behind the evidence check", async ({ page }) => {
  await page.route("**/api/signals", route => route.fulfill({ json: [
    {
      signal_id: "sample-21d", symbol: "AAPL", company_name: "Sample equities", sector: "TECH", market: "US",
      action: "BULLISH", data_status: "VERIFIED", freshness_label: "EOD", conviction: 72, horizon: "21d",
      suggested_position_pct: 1.75, triangulation_score: 0.75, active_vectors: 4,
      reference_price: 100, expected_range_pct: [-1, 3], invalidation_price: 98, key_drivers: ["Quality"],
      xvary_pillars: { financial_health: 79, momentum: 64, stability: 61, upside: 68 },
      kill_criteria: ["Check earnings"], adversarial_case: "Weak demand", key_risks: [],
    },
    {
      signal_id: "sample-block", symbol: "M&M.NS", company_name: "Sample Motors", sector: "AUTO", market: "IN",
      action: "INSUFFICIENT_DATA", data_status: "STALE", freshness_label: "EOD", conviction: 0, horizon: "5d",
      suggested_position_pct: 7.99, reference_price: 100, key_risks: ["Expired bar"],
    },
  ] }));
  await page.goto("/signals");
  await page.getByLabel("Forecast filter").selectOption("21d");
  await page.getByRole("button", { name: "Review AAPL" }).click();
  await expect(page.getByText("XVARY pillars", { exact: false })).toBeVisible();
  await expect(page.getByText("1.75%").last()).toBeVisible();
  await expect(page.getByText("Weak demand")).toBeVisible();
  await expect(page.getByText("Check earnings")).toBeVisible();
  await page.getByLabel("Forecast filter").selectOption("BLOCKED");
  await page.getByLabel("Search signals").fill("Motors");
  await page.getByRole("button", { name: "Review M&M.NS" }).click();
  await expect(page.getByText("Expired bar")).toBeVisible();
  await expect(page.getByText("STALE")).toBeVisible();
  await expect(page.locator("main")).not.toContainText("7.99%");
  await expect(page.locator("main").getByRole("link")).toHaveAttribute("href", "/stock/M%26M.NS");
  await page.getByLabel("Market", { exact: true }).selectOption("US");
  await page.getByText("Clear filters").click();
  await expect(page.getByRole("button", {name: "Review AAPL"})).toBeVisible();
});

test("overview and calibration display the new analytics without overflowing", async ({ page }) => {
  for (const [path, headings] of [
    ["/", ["Regime probabilities", "NSE cash flows"]],
    ["/calibration", ["Adaptive coverage · ASACI", "Deflated Sharpe probability", "21d factor bands · Offline"]],
  ] as const) {
    await page.goto(path);
    for (const name of headings) await expect(page.getByRole("heading", {name})).toBeVisible();
    expect(await page.locator("main").evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  }
});

test("opening options preserves the selected stock and distinguishes unavailable volatility", async ({ page }) => {
  await page.route("**/api/derivatives/*", async route => {
    const observed = route.request().url().endsWith("SPY");
    await route.fulfill({json: {
      spot_price: 100, max_pain: 102, gamma_flip: 104, call_wall: 110, put_wall: 90, pcr_oi: 1.1,
      futures_basis_pct: 0.25, strikes: [], freshness_label: observed ? "EOD" : "SYNTHETIC_FIXTURE",
      chain_source: observed ? "yfinance_live" : "modeled_fixture", spot_status: "VERIFIED",
      atm_iv_pct: 20, atm_iv_observed: observed, realized_vol_63d_pct: 17,
      skew_25d_pct: observed ? -0.22 : null, vrp_pct: observed ? 3 : null,
    }});
  });
  await page.goto("/stock/SPY");
  await page.getByRole("link", {name:"Options chain"}).click();
  await expect(page.getByLabel("Select symbol")).toHaveValue("SPY");
  await expect(page.getByText("+3.00 pts")).toBeVisible();
  await expect(page.getByText("-0.22 pts")).toBeVisible();
  await page.getByLabel("Select symbol").selectOption("NVDA");
  await expect(page.getByText("ATM IV estimate")).toBeVisible();
  await expect(page.getByText("+3.00 pts")).toHaveCount(0);
  await expect(page.getByText(/SYNTHETIC_FIXTURE/).first()).toBeVisible();
});
