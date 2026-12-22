import { expect, test } from "@playwright/test";

const ROUTES = [
  "/",
  "/screener",
  "/gods-eye",
  "/signals",
  "/ipos",
  "/derivatives",
  "/stock/NVDA",
  "/calibration",
];

for (const route of ROUTES) {
  test(`renders ${route} without runtime errors`, async ({ page }, testInfo) => {
    const errors: string[] = [];
    page.on("pageerror", (err) => errors.push(String(err)));
    page.on("console", (msg) => {
      if (msg.type() === "error") {
        const text = msg.text();
        // Ignore expected WebGL software-rasterizer warnings in headless Chromium
        if (!text.toLowerCase().includes("webgl")) {
          errors.push(text);
        }
      }
    });

    await page.goto(route, { waitUntil: "networkidle" });
    await expect(page.locator("body")).not.toBeEmpty();
    await expect(page.locator("main")).toBeVisible();
    await page.screenshot({
      path: `e2e-artifacts/${testInfo.project.name}_${route === "/" ? "home" : route.slice(1).replace(/\//g, "_")}.png`,
      fullPage: true,
    });
    expect(errors, `Console/page errors on ${route}: ${errors.join(" | ")}`).toEqual([]);
  });
}

test("derivatives displays live chain provenance badge and switches to NSE", async ({ page }) => {
  await page.goto("/derivatives", { waitUntil: "networkidle" });
  await expect(page.getByText(/LIVE US CHAIN|LIVE NSE CHAIN|MODELED FIXTURE/i)).toBeVisible();
  const select = page.getByLabel("Select symbol");
  await select.selectOption("^NSEI");
  await expect(page.getByText(/LIVE NSE CHAIN|MODELED FIXTURE/i)).toBeVisible({ timeout: 15_000 });
});

test("ipos displays T1 live filings and disclaimer on signals", async ({ page }) => {
  await page.goto("/ipos", { waitUntil: "networkidle" });
  await expect(page.getByRole("heading", { name: "IPO Stress Lab" })).toBeVisible();
  await expect(page.getByText(/DELAYED_15M|EOD|SYNTHETIC_FIXTURE/).first()).toBeVisible();

  await page.goto("/signals", { waitUntil: "networkidle" });
  await expect(page.getByText(/Not SEBI\/SEC Registered Advice/i)).toBeVisible();
});
