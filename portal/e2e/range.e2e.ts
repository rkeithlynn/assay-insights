/**
 * The histories and Billing open with "Last 24 hours" chosen and ask for nothing until Apply
 * (owner, 2026-12-07 and 2026-12-08). For the tenant's history, the master's and Billing: no
 * request when the page opens, the range shown as chosen, a line asking to confirm it and
 * select Apply, Export CSV unavailable; then Apply alone shows the last 24 hours.
 *
 * With the range cleared, Apply asks for one ("Choose a time range.") and sends no request
 * (owner, 2026-12-07; the check head 4 dropped, put back on 2026-12-13 for all three pages).
 */

import { expect, test } from "@playwright/test";

import { HOSTS, signIn, type Persona } from "./fixtures";

const DAY_MS = 24 * 60 * 60 * 1000;

const CASES: { persona: Persona; host: string; path: string; api: string; line: string; row: string }[] = [
  {
    persona: "tenant-admin",
    host: HOSTS.tenant,
    path: "/ingestion",
    api: "/api/documents",
    line: "Confirm or change the time range for Received, then select Apply.",
    row: "application-package-1.pdf",
  },
  {
    persona: "master-admin",
    host: HOSTS.admin,
    path: "/ingestion",
    api: "/api/admin/ingestion",
    line: "Confirm or change the time range for Received, then select Apply.",
    row: "Northwind Credit",
  },
  {
    persona: "master-admin",
    host: HOSTS.admin,
    path: "/billing",
    api: "/api/admin/billing",
    line: "Confirm or change the time range, then select Apply.",
    row: "Amazon Textract (pages)",
  },
];

for (const c of CASES) {
  test(`${c.persona} ${c.path}: opens with the last 24 hours chosen and asks for nothing until Apply`, async ({ page, context }) => {
    await signIn(context, c.persona);
    const asked: string[] = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (url.pathname === c.api) asked.push(url.search);
    });
    await page.goto(`http://${c.host}${c.path}`);
    await expect(page.getByText(c.line, { exact: true })).toBeVisible();
    await expect(page.getByText("Last 24 hours", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Export CSV" })).toBeDisabled();
    expect(asked, "nothing asked when the page opens").toEqual([]);
    await page.locator("[data-testid=filter-apply] button").click();
    await expect(page.getByText(c.row).first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Export CSV" })).toBeEnabled();
    expect(asked.length, "asked once Apply is selected").toBeGreaterThan(0);
    for (const search of asked) {
      const params = new URLSearchParams(search);
      const from = Date.parse(params.get("from") ?? "");
      const to = Date.parse(params.get("to") ?? "");
      expect(Math.abs(to - from - DAY_MS), "the range asked for is the last 24 hours").toBeLessThan(60_000);
    }
  });

  test(`${c.persona} ${c.path}: with the range cleared, Apply asks for a range and sends no request`, async ({ page, context }) => {
    await signIn(context, c.persona);
    const asked: string[] = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (url.pathname === c.api) asked.push(url.search);
    });
    await page.goto(`http://${c.host}${c.path}`);
    await expect(page.getByText(c.line, { exact: true })).toBeVisible();
    // Clear the range with the picker's own button: the field then shows its placeholder.
    await page.getByText("Last 24 hours", { exact: true }).click();
    await page.locator('button[class*="awsui_clear-button"]').click();
    await expect(page.getByText("Last 24 hours", { exact: true })).toHaveCount(0);
    await expect(page.getByText("Choose a time range", { exact: true })).toBeVisible();
    await expect(page.getByText("Choose a time range.", { exact: true })).toHaveCount(0);

    await page.locator("[data-testid=filter-apply] button").click();
    await expect(page.getByText("Choose a time range.", { exact: true })).toBeVisible();
    await expect(page.getByText(c.row)).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Export CSV" })).toBeDisabled();
    // Long enough for a request to have left, had Apply sent one.
    await page.waitForTimeout(500);
    expect(asked, "nothing asked while no range is chosen").toEqual([]);

    // Choosing a range takes the message away, and Apply then asks: the listener was listening.
    await page.getByText("Choose a time range", { exact: true }).click();
    await page.getByText("Last 24 hours", { exact: true }).click();
    await page.locator('button[class*="awsui_apply-button"]').click();
    await expect(page.getByText("Choose a time range.", { exact: true })).toHaveCount(0);
    await page.locator("[data-testid=filter-apply] button").click();
    await expect(page.getByText(c.row).first()).toBeVisible();
    expect(asked.length, "asked once a range is chosen and applied").toBeGreaterThan(0);
  });
}
