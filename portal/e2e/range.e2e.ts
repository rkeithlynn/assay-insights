/**
 * The histories start with no time range and ask for nothing until Apply (owner, 2026-12-07).
 * For the tenant's and the master's: no history request when the page opens, a line asking
 * for a range, Export CSV unavailable; Apply with no range asks for one; then the rows.
 */

import { expect, test } from "@playwright/test";

import { applyRange, HOSTS, signIn, type Persona } from "./fixtures";

const CASES: { persona: Persona; host: string; api: string; row: string }[] = [
  { persona: "tenant-admin", host: HOSTS.tenant, api: "/api/documents", row: "application-package-1.pdf" },
  { persona: "master-admin", host: HOSTS.admin, api: "/api/admin/ingestion", row: "Northwind Credit" },
];

for (const c of CASES) {
  test(`${c.persona}: the history asks for nothing until a range is applied`, async ({ page, context }) => {
    await signIn(context, c.persona);
    const asked: string[] = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (url.pathname === c.api) asked.push(url.search);
    });
    await page.goto(`http://${c.host}/ingestion`);
    await expect(page.getByText("Choose a time range for Received, then select Apply.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Export CSV" })).toBeDisabled();
    await page.locator("[data-testid=filter-apply] button").click();
    await expect(page.getByText("Choose a time range.", { exact: true })).toBeVisible();
    expect(asked, "nothing asked before a range is applied").toEqual([]);
    await applyRange(page);
    await expect(page.getByText(c.row).first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Export CSV" })).toBeEnabled();
    expect(asked.length, "asked once a range is applied").toBeGreaterThan(0);
    expect(asked.every((search) => new URLSearchParams(search).has("from")), "every request has the range").toBe(true);
  });
}
