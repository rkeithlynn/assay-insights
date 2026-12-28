/**
 * Contract Analysis (owner, 2026-12-25), in the built portal: running an analysis shows its
 * findings, as text; a tenant admin sees what it cost and a tenant user does not; the
 * document pane's button opens the page with that document chosen; Settings has the block
 * for the models an analysis may use. Made-up documents; nothing here reaches AWS.
 *
 * Each page is also saved whole as a screenshot (`screens/` in the output directory).
 */

import { expect, type Page, test, type TestInfo } from "@playwright/test";

import { ANALYSIS_DOCUMENT, open, signIn } from "./fixtures";

const DISCLAIMER =
  "This commentary lists what the documents state and where they disagree or raise a concern. It makes no decision and no recommendation about the loan, and it does not judge the applicant or any document's origin.";
// Words the page never uses in its own words; the fixed sentence alone says "recommendation".
const NEVER = /\b(approv|declin|deny|denie|fraud|forged|fake|verified|authentic|genuine|valid|invalid|trusted|score|rating|suspicio)/i;

function shot(info: TestInfo, file: string): string {
  return `${info.project.outputDir}/screens/${file}`;
}

async function sidewaysScroll(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}

for (const persona of ["tenant-admin", "tenant-user"] as const) {
  test(`${persona}: running an analysis shows its findings, and what it cost only to an admin`, async ({ page, context }, info) => {
    await signIn(context, persona);
    await open(page, persona, "/analysis");
    await expect(page.getByRole("link", { name: "Contract Analysis" })).toBeVisible();
    await expect(page.getByTestId("analysis-disclaimer")).toHaveText(DISCLAIMER);
    // The picker opens on the last 12 months (owner, 2026-12-27), not on the histories' 7 days.
    await expect(page.getByText("Last 12 months", { exact: true })).toBeVisible();
    await expect(page.getByText("Last 7 days", { exact: true })).toHaveCount(0);
    // No document is added on this page (owner, 2026-12-27), by an admin or a user. An
    // admin's one file input is the draft package's, whose files are never documents.
    await expect(page.getByTestId("analysis-only-history")).toHaveText("This page analyses ready documents from Ingestion history.");
    await expect(page.locator('input[type="file"]')).toHaveCount(persona === "tenant-admin" ? 1 : 0);
    await expect(page.getByTestId("analysis-package").locator('input[type="file"]')).toHaveCount(persona === "tenant-admin" ? 1 : 0);
    await expect(page.getByText(/add files/i)).toHaveCount(0);

    // Only ready documents are offered: two of the ten the list answered.
    const picker = page.getByTestId("analysis-picker");
    await expect(picker.getByRole("checkbox")).toHaveCount(2);
    const run = page.getByRole("button", { name: "Run analysis" });
    await expect(run).toBeDisabled();
    await picker.getByRole("checkbox", { name: /^Choose application-package-8\.pdf/ }).check();
    await expect(page.getByTestId("analysis-chosen")).toContainText("application-package-8.pdf");
    await expect(page.getByRole("button", { name: /Model/ })).toContainText("Claude Haiku");
    await expect(run).toBeEnabled();
    await run.click();

    const result = page.getByTestId("analysis-result");
    await expect(result.getByRole("heading", { name: /^Analysis of / })).toBeVisible();
    // The documents by number; the two of one file name are told apart by their time.
    const documents = result.getByTestId("analysis-documents").getByRole("listitem");
    await expect(documents).toHaveCount(3);
    const names = await documents.allTextContents();
    expect(names[0]).toMatch(/^smith-package-final-signed-2026-10-28-with-cosigner\.pdf \(received Nov 24, 2026\)$/);
    expect(names[1]).toMatch(/^application-package-8\.pdf \(received Nov 24, 2026, \d{2}:\d{2} [AP]M\)$/);
    expect(names[2]).toMatch(/^application-package-8\.pdf \(received Nov 24, 2026, \d{2}:\d{2} [AP]M\)$/);
    expect(names[1]).not.toBe(names[2]);

    const conflicts = result.getByTestId("analysis-conflicts").getByTestId("analysis-finding");
    const concerns = result.getByTestId("analysis-concerns").getByTestId("analysis-finding");
    await expect(conflicts).toHaveCount(2);
    await expect(concerns).toHaveCount(1);
    await expect(conflicts.nth(0).getByTestId("analysis-source")).toHaveText("Found by a check in code");
    await expect(conflicts.nth(1).getByTestId("analysis-source")).toHaveText("Found by the model");
    await expect(concerns.nth(0).getByTestId("analysis-source")).toHaveText("Found by the model");
    // A statement is text: its markup and its asterisks show as they were written.
    await expect(conflicts.nth(1).getByTestId("analysis-statement")).toHaveText(
      "The employer is <b>Example Employer, Inc.</b> on the application and **Example Staffing, LLC** on the pay stub.",
    );
    await expect(result.locator("b, strong")).toHaveCount(0);
    // Each place: the document, the page, and the quoted words. A masked number stays masked.
    await expect(conflicts.nth(0).getByRole("button", { name: /, page 1$/ })).toHaveCount(1);
    await expect(conflicts.nth(0).getByRole("button", { name: /, page 4$/ })).toHaveCount(1);
    await expect(concerns.nth(0).getByTestId("analysis-quote")).toHaveText("\u201cDeposit account \u2022\u2022\u2022\u2022 9917\u201d");
    await expect(result.getByTestId("analysis-counts")).toHaveText("3 findings: 1 from checks in code, 2 from the model.");
    const hidden = result.getByTestId("analysis-not-shown");
    await expect(hidden).toContainText("2 findings of the model's are not shown:");
    await expect(hidden.getByRole("listitem")).toHaveText([
      "1: its quoted words were not found on the page it named",
      "1: its statement used a word a finding may not use",
    ]);

    // The overview code wrote, above the findings: what each document holds, and for each
    // thing compared one of three words.
    const overview = result.getByTestId("analysis-overview");
    await expect(overview.getByTestId("analysis-overview-holds").getByRole("listitem")).toHaveText([
      /^smith-package-final-signed-2026-10-28-with-cosigner\.pdf \(received .*\): a loan application, a pay stub$/,
      /^application-package-8\.pdf \(received .*\): a loan application, an e-signature audit trail$/,
      /^application-package-8\.pdf \(received .*\): a pay stub$/,
    ]);
    const compared = overview.getByTestId("analysis-overview-compared").locator("tbody tr");
    await expect(compared.locator("td:last-child")).toHaveText(["agree", "differ", "not compared", "agree", "not compared"]);
    await expect(compared.nth(1).locator("td").first()).toHaveText("The employer");
    // The group checked against an envelope type, between the overview and the findings:
    // each form with one of two words, each required field with one of two.
    const checked = result.getByTestId("analysis-type-check");
    await expect(checked.getByTestId("analysis-type-heading")).toHaveText("ELOAN · Loan packet (version 4)");
    await expect(checked.getByTestId("analysis-type-counts")).toHaveText(
      "2 of 3 expected forms are present. 2 of 3 required fields are filled.",
    );
    const forms = checked.getByTestId("analysis-type-forms").locator("tbody tr");
    await expect(forms.locator("td:first-child")).toHaveText([
      "Promissory note and disclosure statement",
      "Loan application",
      "Identity document",
      "E-signature audit trail",
    ]);
    await expect(forms.locator("td:nth-child(2)")).toHaveText(["expected", "expected", "expected", "optional"]);
    await expect(forms.locator("td:last-child")).toHaveText(["present", "present", "not found", "present"]);
    const fields = checked.getByTestId("analysis-type-fields").locator("tbody tr");
    await expect(fields.locator("td:last-child")).toHaveText(["filled", "not filled", "filled"]);
    await expect(fields.nth(1).locator("td:nth-child(3)")).toHaveText("none");
    // Neither table is wider than the block that holds it.
    for (const table of ["analysis-type-forms", "analysis-type-fields"]) {
      const fits = await checked.getByTestId(table).evaluate((el) => el.scrollWidth <= (el.parentElement?.clientWidth ?? 0) + 1);
      expect(fits, `${table} fits its block`).toBe(true);
    }
    // The choice of a type is offered to whoever runs the analysis.
    await expect(page.getByText("Check against an envelope type (optional)")).toBeVisible();

    // The one thing on the screen that says "summary" is the navigation's link to the
    // Envelope summary's own page (owner, 2026-12-27). Contract Analysis calls nothing a summary.
    // A tenant admin has that link; a tenant user has none.
    await expect(page.locator("main").getByText(/summar/i)).toHaveText(persona === "tenant-admin" ? ["Envelope summary"] : []);
    if (persona === "tenant-admin") {
      await expect(page.locator("main").getByRole("link", { name: "Envelope summary" })).toHaveAttribute("href", "/summary");
    }
    await expect(result.getByText(/summar/i)).toHaveCount(0);

    // What it cost: for a tenant admin only.
    const usage = page.getByTestId("analysis-usage");
    if (persona === "tenant-admin") await expect(usage).toHaveText("Claude Haiku 5.5 · 48,210 in / 1,304 out · $0.0060 · took 21.4 s");
    else await expect(usage).toHaveCount(0);

    // Earlier analyses: a status in words, and who asked for a tenant admin only.
    const earlier = page.getByTestId("analysis-earlier");
    await expect(earlier.getByRole("button", { name: /^Open the analysis of / })).toHaveCount(3);
    await expect(earlier.getByText("Complete", { exact: true })).toHaveCount(2);
    await expect(earlier.getByText("Not stored", { exact: true })).toHaveCount(1);
    await expect(earlier.getByText(/record_not_stored|failed/)).toHaveCount(0);
    await expect(earlier.getByRole("columnheader", { name: "Requested by" })).toHaveCount(persona === "tenant-admin" ? 1 : 0);
    // The model each was asked of: for a tenant admin only.
    await expect(earlier.getByRole("columnheader", { name: "Model" })).toHaveCount(persona === "tenant-admin" ? 1 : 0);
    await expect(earlier.getByText("Claude Sonnet 5.5")).toHaveCount(persona === "tenant-admin" ? 1 : 0);

    // The page's own words judge nothing: outside the fixed sentence and the documents' own
    // words, none of the words it may not use.
    const own = await page.locator("main").evaluate((main) => {
      const copy = main.cloneNode(true) as HTMLElement;
      for (const el of copy.querySelectorAll('[data-testid="analysis-disclaimer"], [data-testid="analysis-statement"], [data-testid="analysis-quote"]')) el.remove();
      return copy.textContent;
    });
    expect(own).not.toMatch(NEVER);
    expect(own).not.toMatch(/recommend/i);

    expect(await sidewaysScroll(page), "the page does not scroll sideways").toBeLessThanOrEqual(1);
    await page.screenshot({ path: shot(info, `${info.project.name}-${persona}-analysis-whole.png`), fullPage: true, animations: "disabled" });
  });

  test(`${persona}: the pane's button opens Contract Analysis with the document chosen`, async ({ page, context }, info) => {
    await signIn(context, persona);
    await open(page, persona, "/ingestion");
    // A document that is not ready has no such button.
    await page.getByRole("link", { name: "application-package-1.pdf" }).click();
    const pane = page.getByTestId("document-pane");
    await pane.getByText("Fingerprint", { exact: true }).waitFor();
    await expect(pane.getByRole("button", { name: "Contract analysis" })).toHaveCount(0);
    // A ready one has it, for an admin and for a user.
    await page.getByRole("link", { name: "application-package-8.pdf" }).click();
    const button = pane.getByRole("button", { name: "Contract analysis" });
    await expect(button).toBeVisible();
    await page.screenshot({ path: shot(info, `${info.project.name}-${persona}-ingestion-pane-contract-analysis.png`), animations: "disabled" });
    await button.click();
    await expect(page).toHaveURL(new RegExp(`/analysis\\?document=${ANALYSIS_DOCUMENT}$`));
    await expect(page.getByTestId("analysis-chosen")).toContainText("application-package-8.pdf");
    await expect(page.getByRole("checkbox", { name: /^Choose application-package-8\.pdf/ })).toBeChecked();
    await expect(page.getByRole("button", { name: "Run analysis" })).toBeEnabled();
    await expect(page.getByTestId("analysis-result")).toHaveCount(0);
  });
}

test("an earlier analysis opens again, with its findings", async ({ page, context }) => {
  await signIn(context, "tenant-user");
  await open(page, "tenant-user", "/analysis");
  await page.getByRole("button", { name: /^Open the analysis of / }).first().click();
  const result = page.getByTestId("analysis-result");
  await expect(result.getByTestId("analysis-counts")).toHaveText("3 findings: 1 from checks in code, 2 from the model.");
  await expect(result).toBeInViewport();
  await expect(page.getByTestId("analysis-usage")).toHaveCount(0);
});

test("Settings: the models a Contract Analysis may use, and when the choice can be saved", async ({ page, context }, info) => {
  await signIn(context, "tenant-admin");
  await open(page, "tenant-admin", "/settings");
  const block = page.getByTestId("analysis-models");
  await block.getByText("Allowed models", { exact: true }).waitFor();
  await block.scrollIntoViewIfNeeded();
  await expect(block.getByRole("heading", { name: "Contract Analysis" })).toBeVisible();
  await expect(block).toContainText(
    "Whoever runs a Contract Analysis picks one of the allowed models; the default is chosen for them to begin with.",
  );
  await expect(block.getByTestId("analysis-models-not-chosen")).toHaveText(
    "No choice has been made yet: Claude Haiku alone is allowed until you save one.",
  );
  // Each catalog model with its prices, as the other model lists show them.
  await expect(block.getByText("$1.00 in / $5.00 out per million tokens").first()).toBeVisible();
  await expect(block.getByText("$15.00 in / $75.00 out per million tokens")).toBeVisible();
  const save = block.getByTestId("analysis-models-save").getByRole("button", { name: "Save" });
  await expect(save).toBeEnabled();
  // Nothing allowed: no Save.
  await block.getByRole("checkbox", { name: /^Claude Haiku/ }).uncheck();
  await expect(save).toBeDisabled();
  await expect(block.getByText("Allow at least one model.")).toBeVisible();
  // Another model allowed, and the default not among the allowed: still no Save.
  await block.getByRole("checkbox", { name: /^Claude Sonnet/ }).check();
  await expect(save).toBeDisabled();
  await expect(block.getByText("Choose the default among the allowed models.")).toBeVisible();
  await block.getByRole("button", { name: /Default model/ }).click();
  await page.getByRole("option", { name: /^Claude Sonnet/ }).click();
  await expect(save).toBeEnabled();
  await save.click();
  await expect(page.getByText("Contract Analysis models saved.")).toBeVisible();
  // The two model designations above it are as they were.
  await expect(page.getByRole("button", { name: /Ingest model/ })).toContainText("Claude Haiku");
  await expect(page.getByRole("button", { name: /AI query model/ })).toContainText("Claude Sonnet");
  await page.screenshot({ path: shot(info, `${info.project.name}-tenant-admin-settings-analysis-models-whole.png`), fullPage: true, animations: "disabled" });
});
