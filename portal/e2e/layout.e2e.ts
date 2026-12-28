/**
 * Rendered layout checks: every screen of both portals, in the real production build, at
 * 1280 and 1800 px wide (playwright.config.ts). Component tests run in jsdom, which has no
 * layout; these three defects passed them and were only visible in a browser:
 *
 * 1. Top banner: the product name cut to "Assay Insi..." and the mark too small to read.
 * 2. Row-action menus (and any dropdown) opened inside the table's scrolling container and
 *    were clipped by it.
 * 3. The left navigation far wider than its few short items.
 *
 * Each screen is also saved as a screenshot (`screens/` in the output directory), for a person
 * to look at.
 */

import { expect, type Locator, type Page, test, type TestInfo } from "@playwright/test";

import { ANALYSIS_DOCUMENT, open, type Persona, signIn, SUMMARY_TEXT } from "./fixtures";

interface Screen {
  id: string;
  persona: Persona;
  path: string;
  /** Text that shows once the screen has its data. */
  ready: string;
  /** Opens what the screen hides behind a click (a dialog, a detail panel). */
  setup?: (page: Page) => Promise<void>;
  /** The screen has the shell (banner and navigation). */
  shell?: boolean;
  /** The Audit history table: Time and Actor on one line. */
  audit?: boolean;
  /** The tenant's ingestion history: the File name column (see `checkFileNames`). */
  fileNames?: boolean;
}

const SCREENS: Screen[] = [
  { id: "tenant-admin-home", persona: "tenant-admin", path: "/", ready: "Welcome, Ada Lovelace" },
  { id: "tenant-admin-users", persona: "tenant-admin", path: "/users", ready: "User Number 9" },
  {
    id: "tenant-admin-users-invite",
    persona: "tenant-admin",
    path: "/users",
    ready: "User Number 9",
    setup: async (page) => {
      await page.getByRole("button", { name: "Invite user" }).click();
      await page.getByRole("dialog").waitFor();
    },
  },
  { id: "tenant-admin-settings", persona: "tenant-admin", path: "/settings", ready: "Claude Sonnet" },
  {
    // Envelope types, slice 1 (owner, 2026-12-22): the three panels on Settings. The envelope
    // types' table shows each type's forms in order; nothing stored shows as a code.
    id: "tenant-admin-settings-envelope-types",
    persona: "tenant-admin",
    path: "/settings",
    ready: "Claude Sonnet",
    setup: async (page) => {
      const types = page.getByTestId("envelope-types");
      await types.getByText("ELOAN", { exact: true }).waitFor();
      await types.scrollIntoViewIfNeeded();
      await expect(types.getByText("NOTE, DISC, Paystub, E-signature audit trail", { exact: true })).toBeVisible();
      await expect(page.getByTestId("forms").getByText("4 (2 required)", { exact: true })).toBeVisible();
      await expect(page.getByTestId("field-definitions").getByText("Deposit account number", { exact: true })).toBeVisible();
      expect(await page.getByText(/audit_trail|paystub|low_split_confidence|applicant_name/).count(), "no stored name shows").toBe(0);
    },
  },
  {
    // An envelope type opened for editing: its forms in order, each with its pages, and the
    // reasons for review it ignores.
    id: "tenant-admin-settings-envelope-type-edit",
    persona: "tenant-admin",
    path: "/settings",
    ready: "Claude Sonnet",
    setup: async (page) => {
      await page.getByRole("button", { name: "Edit envelope type ELOAN" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByText("Edit envelope type ELOAN", { exact: true })).toBeVisible();
      await expect(dialog.getByLabel("Envelope type title", { exact: true })).toHaveValue("Loan packet");
    },
  },
  {
    // A form opened for editing: its fields, the tenant's own and one of the platform's.
    id: "tenant-admin-settings-form-edit",
    persona: "tenant-admin",
    path: "/settings",
    ready: "Claude Sonnet",
    setup: async (page) => {
      await page.getByRole("button", { name: "Edit form NOTE" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByText("Edit form NOTE", { exact: true })).toBeVisible();
      await expect(dialog.getByLabel("Form title", { exact: true })).toHaveValue("Promissory note");
    },
  },
  {
    // The platform's own fields, shown in words and not editable.
    id: "tenant-admin-settings-platform-fields",
    persona: "tenant-admin",
    path: "/settings",
    ready: "Claude Sonnet",
    setup: async (page) => {
      await page.getByText("The platform's own fields (6)", { exact: true }).click();
      const table = page.getByTestId("platform-fields");
      await expect(table.getByText("Applicant SSN", { exact: true })).toBeVisible();
      await expect(table.getByText("Loan term months", { exact: true })).toBeVisible();
      await table.scrollIntoViewIfNeeded();
    },
  },
  {
    // "Save as a new envelope type" from a document with no type: the proposal, to edit.
    id: "tenant-admin-ingestion-envelope-proposal",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-1.pdf",
    setup: async (page) => {
      await page.getByRole("link", { name: "application-package-4.pdf" }).click();
      const pane = page.getByTestId("document-pane");
      await expect(pane.getByRole("button", { name: "Use suggestion: ELOAN" })).toBeVisible();
      await pane.getByRole("button", { name: "Save as a new envelope type" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByLabel("Envelope type code", { exact: true })).toBeVisible();
      await expect(dialog.getByText("Annual percentage rate with a long name for the layout check", { exact: true })).toBeVisible();
    },
  },
  {
    // Ask (the demo slice of 2026-12-07): a conversation opened, its cited answer shown.
    id: "tenant-user-ask",
    persona: "tenant-user",
    path: "/ask",
    ready: "Conversations",
    setup: async (page) => {
      await page.getByRole("button", { name: /Open the conversation of/ }).click();
      await page.getByText("just under the threshold", { exact: false }).waitFor();
    },
  },
  {
    // A model's prices in the Ingest model list (owner, 2026-11-29): two decimal places, or as
    // many as the price needs; never "$1.000000".
    id: "tenant-admin-settings-prices",
    persona: "tenant-admin",
    path: "/settings",
    ready: "Claude Sonnet",
    setup: async (page) => {
      await page.getByText("Claude Haiku", { exact: true }).first().click();
      await expect(page.getByText("$1.00 in / $5.00 out per million tokens").first()).toBeVisible();
      await expect(page.getByText("$3.00 in / $15.00 out per million tokens").first()).toBeVisible();
      expect(await page.getByText(SIX_PLACES).count(), "no price shows six decimal places").toBe(0);
    },
  },
  { id: "tenant-admin-upload", persona: "tenant-admin", path: "/upload", ready: "garcia-package.json" },
  {
    // Close with a rejected companion file asks what to do with its PDF (owner decision A1).
    id: "tenant-admin-upload-rejected-companion",
    persona: "tenant-admin",
    path: "/upload",
    ready: "garcia-package.json",
    setup: async (page) => {
      await page.getByRole("button", { name: "Close batch" }).click();
      await page.getByRole("dialog").getByText("Close without the companion file").waitFor();
    },
  },
  // A tenant admin's table has the selection checkboxes ("Process again"), which take width.
  { id: "tenant-admin-ingestion", persona: "tenant-admin", path: "/ingestion", ready: "application-package-1.pdf", fileNames: true },
  {
    // "Mark reviewed" for several documents (owner, 2026-12-03): the confirmation says how
    // many will be marked, how many are skipped, and each reason with its count, in the
    // panel's words; no stored code shows. Six of the page's ten rows can be selected (the
    // table offers only documents an action applies to), and one of them needs review.
    id: "tenant-admin-ingestion-mark-reviewed",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-1.pdf",
    setup: async (page) => {
      await page.getByRole("checkbox", { name: "Select every document on this page" }).check();
      await page.getByRole("button", { name: "Mark reviewed" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByText("Mark this document as reviewed?", { exact: true })).toBeVisible();
      await expect(dialog.getByTestId("review-plan-line")).toHaveText([
        "1 document will be marked as reviewed and becomes Ready.",
        "5 selected documents do not need review and will be skipped.",
      ]);
      await expect(dialog.getByTestId("review-plan-reasons").locator("li")).toHaveText([
        "Some values were not found on the page they were read from: 1 document",
        "Some pages could not be read: 1 document",
        "A page had more text than can be read at once, so its end was left out: 1 document",
      ]);
      await expect(dialog.getByTestId("review-plan-refused")).toHaveCount(0);
      await expect(dialog.getByText("Check each document against its PDF before you mark it.")).toBeVisible();
      await expect(dialog.getByRole("button", { name: "Mark reviewed" })).toBeVisible();
      expect(await dialog.getByText(/ungrounded_value|pages_unread|page_text_truncated|signature_modified/).count()).toBe(0);
    },
  },
  {
    id: "tenant-admin-ingestion-detail",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-1.pdf",
    setup: async (page) => {
      await page.getByRole("link", { name: "application-package-1.pdf" }).click();
      await page.getByTestId("document-pane").getByText("Fingerprint", { exact: true }).waitFor();
    },
  },
  {
    // The document pane (envelope types, slice 1; owner, 2026-12-06): it slides out from the
    // right, beside the table and not over it. The table keeps its key columns and every
    // selection checkbox can still be seen and clicked; nothing scrolls sideways.
    id: "tenant-admin-ingestion-pane",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-1.pdf",
    setup: async (page) => {
      await page.getByRole("link", { name: "application-package-1.pdf" }).click();
      const pane = page.getByTestId("document-pane");
      await pane.getByText("Fingerprint", { exact: true }).waitFor();
      await checkPane(page, { selectable: true });
    },
  },
  {
    // The pane's close button closes the document: the pane is gone, and the table has its
    // columns back, every one where it was.
    id: "tenant-admin-ingestion-pane-closed",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-1.pdf",
    setup: async (page) => {
      const before = await historyHeaders(page);
      expect(await navigationIsOpen(page), "the navigation is open before a document is").toBe(true);
      await page.getByRole("link", { name: "application-package-1.pdf" }).click();
      const pane = page.getByTestId("document-pane");
      await pane.getByText("Fingerprint", { exact: true }).waitFor();
      expect(await historyHeaders(page)).toEqual(PANE_COLUMNS);
      await pane.getByRole("button", { name: "Close document" }).click();
      await expect(page.getByText("Pipeline steps")).toHaveCount(0);
      await expect(pane.filter({ visible: true })).toHaveCount(0);
      expect(await historyHeaders(page), "the table has its columns back").toEqual(before);
      expect(await navigationIsOpen(page), "the navigation is open again").toBe(true);
      expect(await pageScrollsSideways(page), "the page does not scroll sideways").toBe(false);
    },
  },
  {
    // The pane on the document with forms, fields, signers and signing events: its widest
    // tables fit beside the closed navigation at 1280 px, or scroll inside their own box.
    id: "tenant-admin-ingestion-pane-extracted",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-2.pdf",
    setup: async (page) => {
      await page.getByRole("link", { name: "application-package-2.pdf" }).click();
      const pane = page.getByTestId("document-pane");
      await pane.getByText("Forms found", { exact: true }).waitFor();
      await checkPane(page, { selectable: true });
      await pane.getByText("Signing events", { exact: true }).first().scrollIntoViewIfNeeded();
    },
  },
  {
    // The same pane for a document that needs review, scrolled to its buttons and notice.
    id: "tenant-admin-ingestion-pane-needs-review",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-1.pdf",
    setup: async (page) => {
      await page.getByRole("link", { name: "smith-package-final-signed-2026-10-28-with-cosigner.pdf" }).nth(2).click();
      const pane = page.getByTestId("document-pane");
      await pane.getByTestId("needs-review").waitFor();
      await expect(pane.getByRole("button", { name: "Mark as reviewed" })).toBeVisible();
      await checkPane(page, { selectable: true });
    },
  },
  {
    // The same panel, scrolled to its companion uploads. Two were rejected: their problems
    // show in plain words, never as the stored codes (owner, 2026-11-25).
    id: "tenant-admin-ingestion-companion-uploads",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-1.pdf",
    setup: async (page) => {
      await page.getByRole("link", { name: "application-package-1.pdf" }).click();
      const dialog = page.getByTestId("document-pane");
      await dialog.getByText("LoanInterestRate must be a number").scrollIntoViewIfNeeded();
      await dialog.getByText("The file is not valid JSON").waitFor();
      expect(await dialog.getByText(/must_be_a_number|must_be_a_date|invalid_key|not_json/).count()).toBe(0);
    },
  },
  {
    // What was read from the PDF (stage 3b): each form with its fields. A masked value shows
    // as bullets and its last four characters; what to check shows in plain words; a long
    // value wraps; and no stored name or code is on the screen.
    id: "tenant-admin-ingestion-extracted",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-2.pdf",
    setup: async (page) => {
      const dialog = await openExtracted(page);
      await dialog.getByText("Loan application", { exact: true }).scrollIntoViewIfNeeded();
      await checkExtracted(dialog);
    },
  },
  {
    // The same panel, scrolled to a field whose page the code set (owner, 2026-12-04): its
    // row says which page the value was cited to, as a note.
    id: "tenant-admin-ingestion-page-cited",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-2.pdf",
    setup: async (page) => {
      const dialog = await openExtracted(page);
      const row = dialog.locator("tr").filter({ hasText: "Application date" });
      await row.scrollIntoViewIfNeeded();
      await expect(row.getByTestId("field-notes")).toBeInViewport();
      await expect(row.getByTestId("field-notes")).toHaveText("Cited to page 1; found on this page");
    },
  },
  {
    // The same panel, scrolled to the audit trail's signers, signing events and the signature
    // line, which claims no check that was not made.
    id: "tenant-admin-ingestion-signing",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-2.pdf",
    setup: async (page) => {
      const dialog = await openExtracted(page);
      await dialog.getByText("Signing events", { exact: true }).scrollIntoViewIfNeeded();
      await checkSigning(dialog);
    },
  },
  {
    // The steps of the same document: a line per new step with its counts, and each step's
    // reasons for review in plain words.
    id: "tenant-admin-ingestion-steps-6-to-8",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-2.pdf",
    setup: async (page) => {
      const dialog = await openExtracted(page);
      await dialog.getByText("Field extraction", { exact: true }).scrollIntoViewIfNeeded();
      await checkStepLines(dialog);
    },
  },
  {
    // The same panel, scrolled to what people did with the document (owner, 2026-11-29): an
    // opened PDF is under "Activity", below the steps, and never one of them.
    id: "tenant-admin-ingestion-activity",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-2.pdf",
    setup: async (page) => {
      const dialog = await openExtracted(page);
      await dialog.getByTestId("activity").scrollIntoViewIfNeeded();
      await checkActivity(dialog);
    },
  },
  {
    // A document with an e-signature audit trail and signature stamps on its pages that do
    // not agree (owner, 2026-12-01): which sources were found, the stamps' own table, and a
    // mark on each row that disagrees.
    id: "tenant-admin-ingestion-stamps",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-5.pdf",
    setup: async (page) => {
      await page.getByRole("link", { name: "application-package-5.pdf" }).click();
      const dialog = page.getByTestId("document-pane");
      await dialog.getByTestId("signing-sources").waitFor();
      await dialog.getByText("Signature stamps on the pages", { exact: true }).scrollIntoViewIfNeeded();
      await checkStamps(dialog);
      // For the screenshot: the stamps' rows with their marks, down to the last.
      await dialog.getByRole("row").filter({ hasText: "Nov 2, 2026 15:05 CET" }).scrollIntoViewIfNeeded();
    },
  },
  { id: "tenant-user-home", persona: "tenant-user", path: "/", ready: "Welcome, Ada Lovelace" },
  {
    // A document the pipeline finished as Needs review (stage 4b): the notice with every
    // reason in plain words, the Mark as reviewed button, and the Search index step's line.
    id: "tenant-admin-ingestion-needs-review",
    persona: "tenant-admin",
    path: "/ingestion",
    ready: "application-package-1.pdf",
    setup: async (page) => {
      // The seventh row: the third of the documents with the long file name.
      await page.getByRole("link", { name: "smith-package-final-signed-2026-10-28-with-cosigner.pdf" }).nth(2).click();
      const dialog = page.getByTestId("document-pane");
      await dialog.getByTestId("needs-review").waitFor();
      await checkNeedsReview(dialog);
    },
  },
  {
    // A tenant user sees the same forms and fields as a tenant admin.
    id: "tenant-user-ingestion-extracted",
    persona: "tenant-user",
    path: "/ingestion",
    ready: "application-package-2.pdf",
    setup: async (page) => {
      const dialog = await openExtracted(page);
      await dialog.getByText("General form", { exact: true }).scrollIntoViewIfNeeded();
      await checkExtracted(dialog);
    },
  },
  { id: "tenant-user-ingestion", persona: "tenant-user", path: "/ingestion", ready: "application-package-1.pdf", fileNames: true },
  {
    // A tenant user's pane: the same, with no admin's buttons and no selection column.
    id: "tenant-user-ingestion-pane",
    persona: "tenant-user",
    path: "/ingestion",
    ready: "application-package-1.pdf",
    setup: async (page) => {
      await page.getByRole("link", { name: "application-package-1.pdf" }).click();
      const pane = page.getByTestId("document-pane");
      await pane.getByText("Fingerprint", { exact: true }).waitFor();
      await expect(pane.getByRole("button", { name: "Open PDF" })).toBeVisible();
      await expect(pane.getByRole("button", { name: "Process again" })).toHaveCount(0);
      await checkPane(page, { selectable: false });
    },
  },
  { id: "master-admin-tenants", persona: "master-admin", path: "/tenants", ready: "Northwind Credit" },
  {
    // The optional Tenant ID column, turned on in Preferences as a viewer would.
    id: "master-admin-tenants-with-id",
    persona: "master-admin",
    path: "/tenants",
    ready: "Northwind Credit",
    setup: async (page) => {
      await page.getByRole("button", { name: "Preferences" }).click();
      const dialog = page.getByRole("dialog");
      await dialog.getByText("Tenant ID", { exact: true }).click();
      await dialog.getByRole("button", { name: "Confirm" }).click();
      await page.getByRole("columnheader", { name: "Tenant ID" }).waitFor();
    },
  },
  {
    id: "master-admin-tenant-detail",
    persona: "master-admin",
    path: "/tenants",
    ready: "Northwind Credit",
    setup: async (page) => {
      await page.getByRole("radio", { name: "Infinity Loans" }).check();
      await page.getByText("user1@example.test").first().waitFor();
    },
  },
  {
    // The same page, scrolled to the Limits panel (the tenant page limit; owner, 2026-11-28):
    // the ceiling the master admin sets, and the tenant's own limit beside it.
    id: "master-admin-tenant-limits",
    persona: "master-admin",
    path: "/tenants",
    ready: "Northwind Credit",
    setup: async (page) => {
      await page.getByRole("radio", { name: "Infinity Loans" }).check();
      await page.getByText("The tenant's page limit").waitFor();
      await page.getByRole("spinbutton", { name: "Page ceiling" }).scrollIntoViewIfNeeded();
      await expect(page.getByRole("spinbutton", { name: "Page ceiling" })).toHaveValue("250");
    },
  },
  {
    // The same page, scrolled to the Models panel: each catalog model with its prices.
    id: "master-admin-tenant-models",
    persona: "master-admin",
    path: "/tenants",
    ready: "Northwind Credit",
    setup: async (page) => {
      await page.getByRole("radio", { name: "Infinity Loans" }).check();
      const price = page.getByText("$15.00 in / $75.00 out per million tokens").first();
      await price.scrollIntoViewIfNeeded();
      await expect(price).toBeVisible();
      await expect(page.getByText("$1.00 in / $5.00 out per million tokens \u00b7 selected by the tenant").first()).toBeVisible();
      expect(await page.getByText(SIX_PLACES).count(), "no price shows six decimal places").toBe(0);
      // Each model's two request settings (the catalog deploy): the mark, and the threshold
      // only for the model that has one.
      await expect(page.getByText("Strict tools: on").first()).toBeVisible();
      await expect(page.getByText("Strict tools: off · Long-prompt threshold: 100,000 tokens").first()).toBeVisible();
      expect(await page.getByText("Long-prompt threshold").count(), "one model has a threshold, in two lists").toBe(2);
    },
  },
  {
    // The master user sees the same panel and can change nothing in it.
    id: "master-user-tenant-limits",
    persona: "master-user",
    path: "/tenants",
    ready: "Northwind Credit",
    setup: async (page) => {
      await page.getByRole("radio", { name: "Infinity Loans" }).check();
      const ceiling = page.getByRole("spinbutton", { name: "Page ceiling" });
      await ceiling.scrollIntoViewIfNeeded();
      await expect(ceiling).toBeDisabled();
    },
  },
  {
    id: "master-admin-add-tenant",
    persona: "master-admin",
    path: "/tenants",
    ready: "Northwind Credit",
    setup: async (page) => {
      await page.getByRole("button", { name: /add tenant/i }).click();
      await page.getByRole("dialog").waitFor();
    },
  },
  { id: "master-admin-audit", persona: "master-admin", path: "/audit", ready: "session_started", audit: true },
  // Billing (owner, 2026-12-07), with a range applied by `open`.
  { id: "master-admin-billing", persona: "master-admin", path: "/billing", ready: "Amazon Textract (pages)" },
  { id: "master-admin-ingestion", persona: "master-admin", path: "/ingestion", ready: "Northwind Credit" },
  {
    id: "master-admin-ingestion-detail",
    persona: "master-admin",
    path: "/ingestion",
    ready: "Northwind Credit",
    setup: async (page) => {
      await page.getByRole("row").nth(1).click();
      await page.getByRole("dialog").getByText("Fingerprint", { exact: true }).waitFor();
    },
  },
  {
    // The master view's lines for steps 6 to 8: counts only.
    id: "master-admin-ingestion-counts",
    persona: "master-admin",
    path: "/ingestion",
    ready: "Northwind Credit",
    setup: async (page) => {
      await page.getByRole("row").nth(1).click();
      const dialog = page.getByRole("dialog").filter({ visible: true });
      await dialog.getByText("Field extraction", { exact: true }).first().scrollIntoViewIfNeeded();
      await checkMasterCounts(dialog);
    },
  },
  { id: "master-user-tenants", persona: "master-user", path: "/tenants", ready: "Northwind Credit" },
  { id: "master-user-audit", persona: "master-user", path: "/audit", ready: "session_started", audit: true },
  { id: "master-user-ingestion", persona: "master-user", path: "/ingestion", ready: "Northwind Credit" },
  { id: "master-user-billing", persona: "master-user", path: "/billing", ready: "Amazon Textract (pages)" },
  {
    // Ask as a tenant admin: each answer says what it cost (owner, 2026-12-07).
    id: "tenant-admin-ask",
    persona: "tenant-admin",
    path: "/ask",
    ready: "Conversations",
    setup: async (page) => {
      await page.getByRole("button", { name: /Open the conversation of/ }).click();
      await page.getByTestId("answer-usage").waitFor();
    },
  },
  {
    // Contract Analysis (owner, 2026-12-25) as a tenant admin: opened from a document, an analysis
    // run, and its result: two conflicts and a concern, and what it cost.
    id: "tenant-admin-analysis",
    persona: "tenant-admin",
    path: `/analysis?document=${ANALYSIS_DOCUMENT}`,
    ready: "application-package-8.pdf",
    setup: async (page) => {
      await runAnalysis(page);
      await expect(page.getByTestId("analysis-usage")).toBeVisible();
    },
  },
  {
    // The same as a tenant user: the findings, and nothing of what it cost.
    id: "tenant-user-analysis",
    persona: "tenant-user",
    path: `/analysis?document=${ANALYSIS_DOCUMENT}`,
    ready: "application-package-8.pdf",
    setup: async (page) => {
      await runAnalysis(page);
      await expect(page.getByTestId("analysis-usage")).toHaveCount(0);
    },
  },
  {
    // The page as it opens: the fixed sentence, the draft package and the earlier analyses.
    id: "tenant-admin-analysis-opened",
    persona: "tenant-admin",
    path: "/analysis",
    ready: "Draft package",
    setup: async (page) => {
      await page.getByTestId("analysis-earlier").getByText("Not stored", { exact: true }).waitFor();
      await expect(page.getByTestId("analysis-disclaimer")).toBeVisible();
    },
  },
  {
    // Settings: the models a Contract Analysis may use, under the two model designations.
    id: "tenant-admin-settings-analysis-models",
    persona: "tenant-admin",
    path: "/settings",
    ready: "Claude Sonnet",
    setup: async (page) => {
      const block = page.getByTestId("analysis-models");
      await block.getByText("Allowed models", { exact: true }).waitFor();
      await block.scrollIntoViewIfNeeded();
      await expect(block.getByTestId("analysis-models-not-chosen")).toHaveText(
        "No choice has been made yet: Claude Haiku alone is allowed until you save one.",
      );
      await expect(block.getByRole("checkbox", { name: /^Claude Haiku/ })).toBeChecked();
      await expect(block.getByRole("checkbox", { name: /^Claude Opus/ })).not.toBeChecked();
    },
  },
  {
    // The Envelope summary (owner, 2026-12-27) as a tenant admin: a draft package chosen,
    // its summary made. The signer's box holds the API's sections and disclaimer and nothing
    // else; where each statement comes from, the counts and the cost stand outside it.
    id: "tenant-admin-summary",
    persona: "tenant-admin",
    path: "/summary",
    ready: "Draft package",
    setup: async (page) => {
      await expect(page.getByTestId("summary-not-delivered")).toContainText("Nothing is sent to a signer.");
      await page.getByTestId("package-choice").getByRole("button").click();
      await page.getByRole("option").click();
      await page.getByRole("button", { name: "Summarize the package" }).click();
      const box = page.getByTestId("summary-signer-box");
      await box.waitFor();
      const sent = SUMMARY_TEXT.sections.map((s) => s.heading + s.statements.join("")).join("") + SUMMARY_TEXT.disclaimer;
      expect(await box.evaluate((el) => el.textContent)).toBe(sent);
      // Markup in a statement is text, and nothing inside the box can be pressed.
      await expect(box.locator("b")).toHaveCount(0);
      await expect(box.getByRole("button")).toHaveCount(0);
      await expect(box.getByTestId("summary-sources")).toHaveCount(0);
      await expect(box.getByTestId("summary-record")).toHaveCount(0);
      await expect(box.getByTestId("summary-dropped")).toHaveCount(0);
      await expect(page.getByTestId("summary-dropped-line")).toHaveText("Page 4; Page 5: it used a word a summary may not use.");
      await expect(page.getByTestId("summary-sources").getByTestId("summary-quote")).toHaveCount(5);
      await expect(page.getByTestId("summary-record")).toContainText("The model gave 5 statements. 4 are shown.");
      await expect(page.getByTestId("summary-usage")).toBeVisible();
      await box.scrollIntoViewIfNeeded();
    },
  },
  {
    // The page as it opens: the line that nothing is sent, the draft package, the earlier summaries.
    id: "tenant-admin-summary-opened",
    persona: "tenant-admin",
    path: "/summary",
    ready: "Draft package",
    setup: async (page) => {
      await page.getByTestId("summary-earlier").getByText("Not made", { exact: true }).waitFor();
      await expect(page.getByTestId("summary-signer-box")).toHaveCount(0);
      await expect(page.getByTestId("summary-make-package").getByRole("button")).toBeDisabled();
    },
  },
  {
    // Settings: the summary model beside the two designations, and the Retention block. A
    // shorter period says what it will remove before it is saved.
    id: "tenant-admin-settings-retention",
    persona: "tenant-admin",
    path: "/settings",
    ready: "Claude Sonnet",
    setup: async (page) => {
      await expect(page.getByRole("button", { name: /Summary model/ })).toContainText("Claude Haiku");
      const block = page.getByTestId("retention");
      await block.getByRole("spinbutton", { name: "Envelope summaries, in days" }).fill("30");
      await block.getByTestId("retention-save").getByRole("button", { name: "Save" }).click();
      await expect(page.getByTestId("retention-effect")).toHaveText(
        "3 summaries are older than 30 days. Under the shorter period they are to be removed.",
      );
    },
  },
  {
    // Settings: how long a draft package's uploaded files are kept. A shorter period says
    // what it will remove before it is saved.
    id: "tenant-admin-settings-package-files",
    persona: "tenant-admin",
    path: "/settings",
    ready: "Claude Sonnet",
    setup: async (page) => {
      const block = page.getByTestId("package-files");
      await expect(block.getByRole("heading", { name: "Draft package files" })).toBeVisible();
      await expect(block).toContainText("They are never kept as documents");
      await block.getByRole("spinbutton", { name: "Uploaded files, in days" }).fill("1");
      await block.getByTestId("package-files-save").getByRole("button", { name: "Save" }).click();
      await expect(page.getByTestId("package-files-effect")).toHaveText(
        "4 uploaded files are older than 1 day. They are removed for good within a few minutes of saving, and the packages they belong to can no longer be used.",
      );
    },
  },
];

/** Choose a ready document on the Contract Analysis page, run an analysis and wait for its
 * result: two conflicts and one concern. */
async function runAnalysis(page: Page): Promise<void> {
  await page.getByRole("button", { name: "Run analysis" }).click();
  const result = page.getByTestId("analysis-result");
  await result.getByTestId("analysis-counts").waitFor();
  await expect(result.getByTestId("analysis-conflicts").getByTestId("analysis-finding")).toHaveCount(2);
  await expect(result.getByTestId("analysis-concerns").getByTestId("analysis-finding")).toHaveCount(1);
}

/** The history's columns beside an open document (`BESIDE_THE_PANE`). */
const PANE_COLUMNS = ["File name", "Status"];

/** The history table's column headers, in order (the pane has tables of its own). */
async function historyHeaders(page: Page): Promise<string[]> {
  const table = page.locator("table").filter({ has: page.getByRole("columnheader", { name: /File name/ }) }).first();
  return table.evaluate((t) =>
    [...t.querySelectorAll("thead th")].map((th) => th.textContent.trim()).filter((text) => text !== ""),
  );
}

async function pageScrollsSideways(page: Page): Promise<boolean> {
  return page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
}

/**
 * The open document pane: on the right of the window, wholly in it, beside the table and not
 * over it; the table keeps its key columns, and each of its selection checkboxes (a tenant
 * admin's) can be seen and clicked at its centre; the page does not scroll sideways.
 */
async function checkPane(page: Page, { selectable }: { selectable: boolean }): Promise<void> {
  const pane = page.getByTestId("document-pane");
  await expect(pane).toBeVisible();
  await checkPaneTables(page);
  const box = await pane.boundingBox();
  const width = page.viewportSize()?.width ?? 0;
  if (!box) throw new Error("the pane has no box");
  expect.soft(Math.abs(box.x + box.width - width), "the pane reaches the window's right edge").toBeLessThanOrEqual(2);
  // Under 1488 px the navigation closes while the pane is open, so the pane can be as wide as
  // its tables need; at 1800 px it stays open (owner, 2026-12-06).
  expect.soft(await navigationIsOpen(page), "the navigation is open only where the pane fits beside it").toBe(width >= NAVIGATION_CLOSES_BELOW);
  expect.soft(box.width, "the pane is as wide as it can be beside the table").toBeGreaterThanOrEqual(Math.min(770, width - 700));
  expect.soft(box.width, "the pane is wide enough to read").toBeGreaterThanOrEqual(320);
  const table = page.locator("table").filter({ has: page.getByRole("columnheader", { name: /File name/ }) }).first();
  const tableBox = await table.boundingBox();
  if (!tableBox) throw new Error("the table has no box");
  expect.soft(tableBox.x + tableBox.width, "the table ends where the pane begins, not under it").toBeLessThanOrEqual(box.x + 1);
  expect.soft(await historyHeaders(page), "beside the pane the table keeps its key columns").toEqual(PANE_COLUMNS);
  const boxes = table.getByRole("checkbox");
  const count = await boxes.count();
  if (selectable) {
    expect.soft(count, "the table has its selection checkboxes").toBeGreaterThan(1);
    for (let i = 0; i < count; i++) {
      const label = (await boxes.nth(i).getAttribute("aria-label")) ?? `checkbox ${i}`;
      // A row below the window's edge is scrolled to, as a viewer would; the pane stays put.
      await boxes.nth(i).scrollIntoViewIfNeeded();
      expect.soft(await unreachable(boxes.nth(i)), `"${label}" can be seen and clicked`).toBeNull();
    }
    // And one is clicked, which the page's own buttons then act on.
    await boxes.nth(1).check();
    await expect(boxes.nth(1)).toBeChecked();
    await boxes.nth(1).uncheck();
  } else {
    expect.soft(count, "a tenant user's table has no selection").toBe(0);
  }
  expect.soft(await pageScrollsSideways(page), "the page does not scroll sideways").toBe(false);
  expect.soft(await paneScrollsSideways(page), "the pane itself does not scroll sideways: only a table in it may").toBe(false);
}

/** The window width under which the navigation closes while the pane is open
 * (`navigationClosesBelow` for the tenant portal's 218 px navigation). */
const NAVIGATION_CLOSES_BELOW = 1488;

/** Whether the side navigation is open: its links take room on the screen. */
async function navigationIsOpen(page: Page): Promise<boolean> {
  return page.evaluate(() => [...document.querySelectorAll("nav a")].some((a) => a.getBoundingClientRect().width > 0));
}

/** Whether the pane's own body scrolls sideways (a table in it scrolls in its own box). A
 * table's sticky scrollbar, which only mirrors its own box, is part of that box. */
async function paneScrollsSideways(page: Page): Promise<boolean> {
  return page.getByTestId("document-pane").evaluate((pane) => {
    const scrolls = (el: Element) => ["auto", "scroll"].includes(getComputedStyle(el).overflowX);
    const mirrorsItsTable = (el: Element) => {
      let holder = el.parentElement;
      while (holder && holder !== pane && !holder.querySelector("table")) holder = holder.parentElement;
      const tables = holder ? [...holder.querySelectorAll("table")] : [];
      const [only] = tables;
      if (tables.length !== 1 || only === undefined) return false;
      let box = only.parentElement;
      while (box && !scrolls(box)) box = box.parentElement;
      return (
        box !== null &&
        Math.abs(box.scrollWidth - el.scrollWidth) <= 1 &&
        Math.abs(box.clientWidth - el.clientWidth) <= 1
      );
    };
    return [pane, ...pane.querySelectorAll<HTMLElement>("*")]
      .filter((el) => !el.closest("table") && !el.querySelector("table") && scrolls(el) && !mirrorsItsTable(el))
      .some((el) => el.scrollWidth > el.clientWidth + 1);
  });
}

/** Every table in the pane either fits or scrolls sideways inside its own box, which stays
 * within the pane, so no column is cut off by the pane's edge (owner, 2026-12-06). */
async function checkPaneTables(page: Page): Promise<void> {
  const pane = page.getByTestId("document-pane");
  const paneBox = await pane.boundingBox();
  if (!paneBox) throw new Error("the pane has no box");
  const tables = await pane.locator("table").evaluateAll((all) =>
    all.map((table) => {
      let box: HTMLElement | null = table.parentElement;
      while (box && !["auto", "scroll"].includes(getComputedStyle(box).overflowX)) box = box.parentElement;
      const frame = (box ?? table).getBoundingClientRect();
      return {
        headers: [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim()).join(", "),
        scrolls: box !== null,
        left: frame.left,
        right: frame.right,
        overflow: box ? box.scrollWidth - box.clientWidth : table.scrollWidth - table.clientWidth,
      };
    }),
  );
  expect.soft(tables.length, "the pane has tables").toBeGreaterThan(0);
  for (const table of tables) {
    expect.soft(table.left, `the box of [${table.headers}] starts inside the pane`).toBeGreaterThanOrEqual(paneBox.x - 1);
    expect.soft(table.right, `the box of [${table.headers}] ends inside the pane`).toBeLessThanOrEqual(paneBox.x + paneBox.width + 1);
    if (table.overflow > 1) expect.soft(table.scrolls, `[${table.headers}] scrolls sideways in its own box`).toBe(true);
  }
}

// A price as the API sends it: six decimal places. None may reach the screen.
const SIX_PLACES = /\$\d+\.\d{6}/;

// --- Steps 6 to 8 (stage 3b) -------------------------------------------------------------------

// What must never show as it is stored: a form's type, a field's name, a reason's code, a
// step's result code.
const STORED_NAMES =
  /loan_application|general_form|audit_trail|id_document|applicant_|loan_amount|loan_number|application_date|bank_account|employee_name|gross_pay|net_pay|reference_number|envelope_id|ungrounded_value|low_confidence|validation_failed|low_split_confidence|some_new_reason|text_reused|not_checked/;

/** Open the panel of the fixtures' document that went through steps 6 to 8. */
async function openExtracted(page: Page): Promise<Locator> {
  await page.getByRole("link", { name: "application-package-2.pdf" }).click();
  const dialog = page.getByTestId("document-pane");
  await dialog.getByText("Forms found", { exact: true }).waitFor();
  return dialog;
}

/** Every piece of text in `scope` that is wider than the box it is in: a value that neither
 * wraps nor is cut. */
async function overflowing(scope: Locator): Promise<string[]> {
  return scope.locator("td").evaluateAll((cells) =>
    cells.filter((cell) => cell.scrollWidth > cell.clientWidth + 1).map((cell) => cell.textContent.trim().slice(0, 60)),
  );
}

async function checkExtracted(dialog: Locator): Promise<void> {
  // Each form by its plain name, with its pages and how it was found.
  for (const text of ["Loan application", "Paystub", "General form", "E-signature audit trail"]) {
    await expect(dialog.getByText(text, { exact: true })).toBeVisible();
  }
  await expect(dialog.getByText("Pages 1-4 \u00b7 By rule")).toBeVisible();
  await expect(dialog.getByText("Pages 5-6 \u00b7 By the model (62%)")).toBeVisible();
  // A masked value: bullets and the last four characters, and where the rest is.
  await expect(dialog.getByText("\u2022\u2022\u2022\u2022 6789", { exact: true })).toBeVisible();
  await expect(dialog.getByText("\u2022\u2022\u2022\u2022 9012", { exact: true })).toBeVisible();
  await expect(dialog.getByText("The full value is in the PDF", { exact: false }).first()).toBeVisible();
  // What to check, in plain words.
  await expect(dialog.getByText("Not found on the page", { exact: true }).first()).toBeVisible();
  await expect(dialog.getByText("Low confidence", { exact: true }).first()).toBeVisible();
  await expect(dialog.getByText("Not in the page's text layer", { exact: true }).first()).toBeVisible();
  // A value kept as the page writes it says so on its own row, on one line (owner, 2026-11-30).
  const asWritten = dialog.locator("tr").filter({ hasText: "360 months" });
  await expect(asWritten).toHaveCount(1);
  const keptAsWritten = asWritten.getByText("Kept as the page writes it", { exact: true });
  await expect(keptAsWritten).toBeVisible();
  const keptLines = await keptAsWritten.evaluate((element) => {
    const tops = new Set<number>();
    const range = document.createRange();
    range.selectNodeContents(element);
    for (const r of range.getClientRects()) if (r.width > 0) tops.add(Math.round(r.top));
    return tops.size;
  });
  expect(keptLines, "the as-written mark is on one line").toBe(1);
  // A value the looser check found on the page says so on its own row, as a note and never
  // as something to check (owner, 2026-12-01).
  const loosely = dialog.locator("tr").filter({ hasText: "Net pay" });
  await expect(loosely).toHaveCount(1);
  await expect(loosely.getByTestId("field-notes").getByText("Found by a looser check", { exact: true })).toBeVisible();
  await expect(loosely.getByTestId("field-checks")).toHaveCount(0);
  // A value cited to the wrong page of its form says so on its own row, as a note (owner,
  // 2026-12-04), and its words wrap only between words.
  const cited = dialog.locator("tr").filter({ hasText: "Application date" });
  await expect(cited).toHaveCount(1);
  await expect(cited.getByTestId("field-notes").getByText("Cited to page 1; found on this page", { exact: true })).toBeVisible();
  await expect(cited.getByTestId("field-checks")).toHaveCount(0);
  // Notes are kept apart from what is to check (owner, 2026-11-30): a group of their own in
  // the cell, under the one warning, and not drawn in the warning's colour.
  const checks = dialog.getByTestId("field-checks");
  const fieldNotes = dialog.getByTestId("field-notes");
  expect(await checks.count(), "something is to check").toBeGreaterThan(0);
  expect(await fieldNotes.count(), "something is noted").toBeGreaterThan(0);
  for (const text of await checks.allInnerTexts()) expect(text.trim(), "only this is to check").toBe("Not found on the page");
  for (const text of await fieldNotes.allInnerTexts()) expect(text, "a note is never to check").not.toContain("Not found on the page");
  await expect(keptAsWritten.locator('xpath=ancestor::*[@data-testid="field-notes"]')).toHaveCount(1);
  const warningColour = await checks.first().locator("span").last().evaluate((element) => getComputedStyle(element).color);
  const noteColour = await fieldNotes.first().locator("span").last().evaluate((element) => getComputedStyle(element).color);
  expect(noteColour, "a field's note is not drawn in the warning's colour").not.toBe(warningColour);
  // A general form's field: the form's own label, and its kind.
  await expect(dialog.getByText("Policy number", { exact: true })).toBeVisible();
  await expect(dialog.getByText("Earnest money deposit", { exact: true })).toBeVisible();
  // A flag is on one line: it never breaks inside a word.
  const flagLines = await dialog.locator("td").evaluateAll((cells) =>
    cells
      .flatMap((cell) => [...cell.querySelectorAll("div")])
      .filter((div) => /^(Not found on the page|Low confidence|Not in the page's text layer)$/.test(div.textContent.trim()))
      .map((div) => {
        const tops = new Set<number>();
        const walker = document.createTreeWalker(div, NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          if (!node.textContent?.trim()) continue;
          const range = document.createRange();
          range.selectNodeContents(node);
          for (const r of range.getClientRects()) if (r.width > 0) tops.add(Math.round(r.top));
        }
        return tops.size;
      }),
  );
  expect(flagLines.length, "the fixtures' flags are on the screen").toBeGreaterThan(3);
  expect(flagLines.every((lines) => lines === 1), "every flag is on one line").toBe(true);
  // No stored name or code anywhere in the panel, and no value wider than its cell.
  expect(await dialog.getByText(STORED_NAMES).count(), "no stored name or code shows").toBe(0);
  expect(await overflowing(dialog), "every value wraps inside its cell").toEqual([]);
}

async function checkSigning(dialog: Locator): Promise<void> {
  await expect(dialog.getByText("Signers in the audit trail", { exact: true })).toBeVisible();
  await expect(dialog.getByText("Envelope sent", { exact: true })).toBeVisible();
  await expect(dialog.getByText("2001:db8:85a3:8d3:1319:8a2e:370:7348", { exact: true })).toBeVisible();
  const line = dialog.getByTestId("signature-line");
  await expect(line).toHaveText("Digital signatures were not checked when this document was processed.");
  // Which sources were found (owner, 2026-12-01). This document was processed before the
  // stamps on the pages were read: it says so, and never "none found".
  await expect(dialog.getByTestId("signing-sources").locator(":scope > *")).toHaveText([
    "E-signature audit trail: found (pages 11 and 12).",
    "Signature stamps on the pages: not read when this document was processed.",
  ]);
  await expect(dialog.getByText("Signature stamps on the pages", { exact: true })).toHaveCount(0);
  // The line never says who signed, and claims no check that was not made.
  expect(await line.innerText()).not.toMatch(/valid|trusted|verified|not modified|modified after|could not be checked/i);
  expect(await dialog.getByText(/\b(valid|trusted|verified)\b/i).count(), 'nothing in the panel says "valid", "trusted" or "verified"').toBe(0);
  expect(await overflowing(dialog), "every value wraps inside its cell").toEqual([]);
}

/** The Signing section of a document with an audit trail and stamps that do not agree
 * (owner, 2026-12-01): the list of sources, exactly; the stamps' table under words that say
 * what a stamp is; each disagreement on its own row; and nothing that calls a stamp a signer
 * or anything "valid", "trusted" or "verified". */
async function checkStamps(dialog: Locator): Promise<void> {
  const sources = dialog.getByTestId("signing-sources");
  await expect(sources.locator(":scope > *")).toHaveText([
    "E-signature audit trail: found (pages 11 and 12).",
    "Signature stamps on the pages: 7 found (pages 1-6 and 9). 1 page could not be read, so stamps on it are not known.",
    "The signature stamps on the pages and the audit trail do not agree on who signed.",
    "The signature stamps on the pages and the audit trail do not agree on when a signer signed.",
    "Envelope ID stamped on the pages: found on 10 pages (pages 1-10). It does not match the audit trail's envelope ID.",
  ]);
  await expect(dialog.getByText("What the pages show. A stamp is text on a page: it does not show who signed.")).toBeVisible();
  const row = (name: string) => dialog.getByRole("row").filter({ hasText: name });
  // A stamp: its name, the time as the page writes it, its pages and its platform.
  const other = row("Someone Otherperson");
  await expect(other.getByText("Nov 2, 2026 09:07 EST", { exact: true })).toBeVisible();
  await expect(other.getByText("Adobe Acrobat Sign", { exact: true })).toBeVisible();
  await expect(other.getByText("Not among the audit trail's signers", { exact: true })).toBeVisible();
  const late = row("Nov 2, 2026 10:05 EST");
  await expect(late.getByText("1-4 and 6", { exact: true })).toBeVisible();
  await expect(late.getByText("Time differs from the audit trail's", { exact: true })).toBeVisible();
  await expect(late.getByText("Not in the page's text layer", { exact: true })).toBeVisible();
  const zone = row("Nov 2, 2026 15:05 CET");
  await expect(zone.getByText("Time could not be compared", { exact: true })).toBeVisible();
  await expect(zone.getByText("Time zone not read: kept as the page writes it", { exact: true })).toBeVisible();
  // The audit trail's signers: one whose stamp gives another time, one with no stamp (a note).
  await expect(row("alexandra.richardson-whitfield@infinityloans.example").getByText("A stamp on the pages gives another time", { exact: true })).toBeVisible();
  await expect(row("cosigner@example.test").getByText("No stamp found on the pages", { exact: true })).toBeVisible();
  // A mark wraps between words, never inside one (owner, 2026-12-02: "Time zone not read:
  // kept as the page writes it" broke in the middle of a word). Every word of every mark of
  // the stamps' and the signers' tables is on one line.
  const marks = await dialog.getByTestId("row-mark").evaluateAll((items) =>
    items.map((item) => {
      const broken: string[] = [];
      const walker = document.createTreeWalker(item, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const text = node.textContent ?? "";
        for (const word of text.matchAll(/\S+/g)) {
          const range = document.createRange();
          range.setStart(node, word.index);
          range.setEnd(node, word.index + word[0].length);
          const tops = new Set<number>();
          for (const r of range.getClientRects()) if (r.width > 0) tops.add(Math.round(r.top));
          if (tops.size > 1) broken.push(word[0]);
        }
      }
      return { text: item.textContent.trim(), broken };
    }),
  );
  expect(marks.length, "the fixtures' marks are on the screen").toBeGreaterThan(6);
  expect(
    marks.filter((mark) => mark.broken.length > 0),
    "no mark breaks inside a word",
  ).toEqual([]);
  // The step's line counts the stamps, and the notice has the three reasons in words.
  await expect(dialog.getByText("Passed \u00b7 2 signers, 4 signing events, 7 signature stamps")).toBeVisible();
  const notice = dialog.getByTestId("needs-review");
  await expect(notice.getByText("The signature stamps on the pages and the audit trail do not agree on who signed.")).toBeVisible();
  await expect(notice.getByText("The signature stamps on the pages and the audit trail do not agree on when a signer signed.")).toBeVisible();
  await expect(
    notice.getByText("The envelope ID stamped on the pages does not match the audit trail's, or the pages carry more than one."),
  ).toBeVisible();
  await expect(dialog.getByTestId("signature-line")).toHaveText("Digital signatures were not checked when this document was processed.");
  expect(await dialog.getByText(/\b(valid|trusted|verified)\b/i).count(), 'nothing in the panel says "valid", "trusted" or "verified"').toBe(0);
  expect(await dialog.getByText(STORED_NAMES).count(), "no stored name or code shows").toBe(0);
  expect(await dialog.getByText(/acrobat_sign|not_comparable|signers_disagree|signing_times_disagree|envelope_ids_disagree/).count(), "no stored code shows").toBe(0);
  expect(await overflowing(dialog), "every value wraps inside its cell").toEqual([]);
}

async function checkStepLines(dialog: Locator): Promise<void> {
  await expect(dialog.getByText("Form split", { exact: true })).toBeVisible();
  await expect(dialog.getByText("Signers", { exact: true }).first()).toBeVisible();
  await expect(dialog.getByText("Passed \u00b7 4 forms found")).toBeVisible();
  await expect(dialog.getByText("Passed \u00b7 2 signers, 4 signing events")).toBeVisible();
  await expect(dialog.getByText("Passed \u00b7 27 fields, 3 to check")).toBeVisible();
  await expect(dialog.getByText("Text reused from an earlier attempt", { exact: false })).toBeVisible();
  // The reasons for review, in words; one with no wording has its underscores replaced.
  await expect(dialog.getByText("To check: Some values were not found on the page they were read from.")).toBeVisible();
  await expect(dialog.getByText("To check: Some pages may be assigned to the wrong form.")).toBeVisible();
  await expect(dialog.getByText("To check: Some new reason.")).toBeVisible();
  expect(await dialog.getByText(STORED_NAMES).count(), "no stored name or code shows").toBe(0);
  // Extract passed and the Search index step never ran: the document rests at Processing
  // from before that step existed, and the panel says so.
  await expect(dialog.getByText("was last processed before the search index was added", { exact: false })).toBeVisible();
}

/** What people did is under "Activity", below the pipeline's steps and never among them; and
 * a step's new reasons for review show in words (owner, 2026-11-29). */
/** The Needs review notice (stage 4b): its reasons in plain words, what to do next, and the
 * Search index step's own line below it. */
async function checkNeedsReview(dialog: Locator): Promise<void> {
  const notice = dialog.getByTestId("needs-review");
  await expect(notice.getByText("This document needs review", { exact: true })).toBeVisible();
  await expect(notice.getByText("Some values were not found on the page they were read from.")).toBeVisible();
  await expect(notice.getByText("Some pages could not be read.")).toBeVisible();
  await expect(
    notice.getByText("A page had more text than can be read at once, so its end was left out."),
  ).toBeVisible();
  await expect(notice.getByText("It is left out of search until it is marked as reviewed.", { exact: false })).toBeVisible();
  expect(await notice.getByText(STORED_NAMES).count(), "no stored name or code shows").toBe(0);
  await expect(dialog.getByRole("button", { name: "Mark as reviewed" })).toBeVisible();
  await dialog.getByText("Search index", { exact: true }).scrollIntoViewIfNeeded();
  await expect(dialog.getByText("Passed \u00b7 41 passages indexed")).toBeVisible();
  // A finished document is never one that rests at Processing.
  await expect(dialog.getByTestId("resting-at-processing")).toHaveCount(0);
  // This document has no e-signature audit trail page and no stamp (owner, 2026-12-01): the
  // Signing section says which sources were found and which were not, and lists no signer.
  const none = dialog.getByTestId("signing-sources");
  await none.scrollIntoViewIfNeeded();
  await expect(none.locator(":scope > *")).toHaveText([
    "E-signature audit trail: not found.",
    "Signature stamps on the pages: none of a kind that is read was found.",
  ]);
  await expect(dialog.getByText("Signers in the audit trail", { exact: true })).toHaveCount(0);
  await expect(dialog.getByText("Passed \u00b7 0 signers, 0 signing events")).toBeVisible();
  await expect(dialog.getByTestId("signature-line")).toHaveText("Digital signatures were not checked when this document was processed.");
  expect(await dialog.getByText(/\b(valid|trusted|verified)\b/i).count(), 'nothing in the panel says "valid", "trusted" or "verified"').toBe(0);
  expect(await overflowing(dialog), "every value wraps inside its cell").toEqual([]);
}

async function checkActivity(dialog: Locator): Promise<void> {
  const steps = dialog.getByTestId("pipeline-steps");
  const activity = dialog.getByTestId("activity");
  await expect(activity.getByText("Activity", { exact: true })).toBeVisible();
  await expect(
    activity.getByText("PDF opened by alexandra.richardson-whitfield@infinityloans.example", { exact: true }),
  ).toBeVisible();
  // The opened PDF is one row of its own table, with no attempt and no error beside it.
  expect(await activity.locator("tbody tr").count(), "one thing was done").toBe(1);
  expect(await activity.getByText(/^(Attempt|Error)$/).count(), "Activity has no Attempt or Error column").toBe(0);
  // "Pipeline steps" has the pipeline's steps and nothing a person did.
  await expect(steps.getByText("Pipeline steps", { exact: true })).toBeVisible();
  await expect(steps.getByText("Field extraction", { exact: true })).toBeVisible();
  expect(await steps.getByText(/PDF opened|Opened/).count(), "no opened PDF among the pipeline's steps").toBe(0);
  // The signers step left a value out: it says so in words, under its line.
  await expect(steps.getByText("To check: A value was not in a form that could be stored, and was left out.")).toBeVisible();
  expect(await dialog.getByText(/value_dropped|no_signer_read|no_signing_event_read/).count(), "no stored code shows").toBe(0);
  // A note is printed as a note, not as something to check, and not drawn as a warning
  // (owner, 2026-11-30).
  const note = steps.getByTestId("step-note");
  await expect(note).toHaveCount(1);
  await expect(note).toBeVisible();
  await expect(note).toHaveText(
    "Note: A date, an amount or a number could not be put in its standard form, so it is kept as the page writes it.",
  );
  const toCheck = steps.getByText("To check: A value was not in a form that could be stored, and was left out.");
  const noteColour = await note.evaluate((element) => getComputedStyle(element).color);
  const warningColour = await toCheck.evaluate((element) => getComputedStyle(element).color);
  expect(noteColour, "a note is not drawn in the warning's colour").not.toBe(warningColour);
  expect(await dialog.getByText(/To check: A date, an amount|value_as_written/).count(), "the note is no reason for review").toBe(0);
  // Activity comes after the steps, and the long address wraps inside its cell.
  const stepsBox = await steps.boundingBox();
  const activityBox = await activity.boundingBox();
  expect(stepsBox !== null && activityBox !== null, "both tables are drawn").toBe(true);
  expect(activityBox?.y ?? 0, "Activity is below the steps").toBeGreaterThanOrEqual((stepsBox?.y ?? 0) + (stepsBox?.height ?? 0));
  expect(await overflowing(activity), "what was done wraps inside its cell").toEqual([]);
}

async function checkMasterCounts(dialog: Locator): Promise<void> {
  await expect(dialog.getByText("Passed \u00b7 4 forms found, 1 reason for review, 1 model call")).toBeVisible();
  await expect(dialog.getByText("Passed \u00b7 2 signers, 4 signing events, 1 model call")).toBeVisible();
  await expect(dialog.getByText("Passed \u00b7 27 fields, 3 to check, 4 reasons for review, 4 model calls, 1 retried")).toBeVisible();
  // Counts only: no reason is named, in words or as a code, and no form or field.
  expect(await dialog.getByText(/To check:|ungrounded_value|low_split_confidence|some_new_reason|Loan application|Applicant/).count()).toBe(0);
  // A master admin does see a failed step's stored code and error type, as before.
  await expect(dialog.getByText("split_failed \u00b7 NoIngestModel")).toBeVisible();
  await expect(dialog.getByText("TextNotInHand", { exact: false }).first()).toBeVisible();
  await expect(dialog.getByText("attempt_cost_cap", { exact: true })).toBeVisible();
}

// Cloudscape draws the banner logo at most 32 px high (24 px below 688 px wide).
const LOGO_HEIGHT = 32;
// The navigation may be this much wider than its widest item, for padding and the collapse
// button. Cloudscape's default (280 px) leaves about 170 px empty beside "Audit history".
const NAV_SLACK = 90;
// The screens whose navigation is also saved by itself: one of each portal, each on a page
// that is not the first link, so the current link's colour and marker show among the others.
const NAVIGATION_SHOTS = new Set(["tenant-admin-ingestion", "master-admin-audit"]);

// What a dropdown shows: menu items and options, or (a date-range picker) its own buttons.
const POPUP_PARTS = ['[role="menuitem"]', '[role="menuitemradio"]', '[role="menuitemcheckbox"]', '[role="option"]', "button"];
const SEEN = "data-seen-before-open";

/** Where a screenshot goes: `screens/` in the output directory, one file per screen and width. */
function shot(info: TestInfo, file: string): string {
  return `${info.project.outputDir}/screens/${file}`;
}

async function waitForScreen(page: Page, screen: Screen): Promise<void> {
  await open(page, screen.persona, screen.path);
  await page.getByText(screen.ready, { exact: false }).first().waitFor();
  await screen.setup?.(page);
  // Fonts and images in place before anything is measured.
  await page.evaluate(() => document.fonts.ready);
}

/** Why the element cannot be seen and clicked at its centre, or null when it can. */
async function unreachable(item: Locator): Promise<string | null> {
  return item.evaluate((el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return "has no size";
    const x = r.left + r.width / 2;
    const y = r.top + r.height / 2;
    if (x < 0 || y < 0 || x > window.innerWidth || y > window.innerHeight) {
      return `is outside the window at (${Math.round(x)}, ${Math.round(y)})`;
    }
    // A clipping ancestor (overflow) or anything drawn on top wins the hit test instead.
    const hit = document.elementFromPoint(x, y);
    if (hit && (hit === el || el.contains(hit))) return null;
    return `is hidden under ${hit ? `${hit.tagName.toLowerCase()}.${(hit.getAttribute("class") ?? "").slice(0, 60)}` : "nothing"}`;
  });
}

/** A long list of options scrolls inside its own dropdown (the Reason filter has 17). Bring
 * the option into view there, and nowhere else: only the scroller that belongs to the
 * option's own listbox is moved, never the page, a table or a dialog, so a menu that a
 * container clips still fails the hit test. Returns why the list itself cannot be used, or
 * null. */
async function showInOwnList(item: Locator, trigger: Locator): Promise<string | null> {
  const opener = await trigger.elementHandle();
  return item.evaluate((el, from) => {
    const list = el.closest('[role="listbox"]');
    if (!list) return null;
    let box: HTMLElement | null = el.parentElement;
    while (box && !(["auto", "scroll"].includes(getComputedStyle(box).overflowY) && box.scrollHeight > box.clientHeight + 1)) {
      box = box.parentElement;
    }
    // No scroller, or one that is not the list's own (it also holds what opened the list).
    if (!box || box === document.documentElement || box === document.body) return null;
    if (box.contains(from)) return null;
    if (!(box === list || list.contains(box) || box.contains(list))) return null;
    const frame = box.getBoundingClientRect();
    if (frame.top < 0 || frame.left < 0 || frame.bottom > window.innerHeight + 1 || frame.right > window.innerWidth + 1) {
      return `scrolls in a box that is not wholly in the window (${Math.round(frame.top)} to ${Math.round(frame.bottom)})`;
    }
    const r = el.getBoundingClientRect();
    if (r.bottom > frame.bottom) box.scrollTop += r.bottom - frame.bottom;
    else if (r.top < frame.top) box.scrollTop -= frame.top - r.top;
    return null;
  }, opener);
}

/** Where the page stands, and every scroller that holds what opened a list (a table, a
 * dialog, a panel): none of them may move while a dropdown's options are looked at. */
async function scrollPositions(page: Page, trigger: Locator): Promise<number[]> {
  const opener = await trigger.elementHandle();
  return page.evaluate((from) => {
    const at = [window.scrollX, window.scrollY];
    for (let box = from.parentElement; box; box = box.parentElement) at.push(box.scrollLeft, box.scrollTop);
    return at;
  }, opener);
}

async function checkBanner(page: Page): Promise<void> {
  const banner = page.getByRole("banner");
  const title = banner.getByText("Assay Insights", { exact: true });
  await expect.soft(title, "the product name is shown").toBeVisible();
  const cut = await title.evaluate((el) => el.scrollWidth > el.clientWidth + 1);
  expect.soft(cut, "the product name is not cut off").toBe(false);

  const logo = banner.getByRole("img", { name: "Assay Insights logo" });
  await expect.soft(logo).toBeVisible();
  const box = await logo.boundingBox();
  expect.soft(box?.height ?? 0, "the logo uses the banner's logo height").toBeGreaterThanOrEqual(LOGO_HEIGHT);
  // The mark must be visible as drawn, not lost in the banner's colour: the share of the
  // logo's pixels that differ from the banner's background.
  const visible = await logo.evaluate(async (img: HTMLImageElement) => {
    await img.decode();
    const canvas = document.createElement("canvas");
    const size = 64;
    canvas.width = size;
    canvas.height = size;
    const ctx = canvas.getContext("2d");
    if (!ctx) return 0;
    const bg = getComputedStyle(img.closest("header") ?? document.body).backgroundColor;
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, size, size);
    ctx.drawImage(img, 0, 0, size, size);
    const { data } = ctx.getImageData(0, 0, size, size);
    ctx.fillRect(0, 0, size, size);
    const base = ctx.getImageData(0, 0, 1, 1).data;
    let differ = 0;
    for (let i = 0; i < data.length; i += 4) {
      const d =
        Math.abs((data[i] ?? 0) - (base[0] ?? 0)) +
        Math.abs((data[i + 1] ?? 0) - (base[1] ?? 0)) +
        Math.abs((data[i + 2] ?? 0) - (base[2] ?? 0));
      if (d > 60) differ += 1;
    }
    return differ / (size * size);
  });
  expect.soft(visible, "the mark stands out from the banner over a fair share of its area").toBeGreaterThan(0.35);
}

async function checkNavigation(page: Page): Promise<void> {
  const links = page.getByRole("navigation").getByRole("link");
  const count = await links.count();
  expect.soft(count, "the navigation has links").toBeGreaterThan(0);
  const facts = await links.first().evaluate((first) => {
    // The panel is the side navigation's widest ancestor short of the page layout.
    let panel: HTMLElement | null = first.closest("nav");
    for (let el = panel?.parentElement ?? null; el; el = el.parentElement) {
      if (el.getBoundingClientRect().width >= window.innerWidth * 0.9) break;
      panel = el;
    }
    const list = [...(first.closest("ul")?.querySelectorAll("a") ?? [])];
    const widest = Math.max(...list.map((a) => {
      const range = document.createRange();
      range.selectNodeContents(a);
      return range.getBoundingClientRect().right;
    }));
    const close = panel?.querySelector("button");
    const closeBox = close?.getBoundingClientRect();
    const overlaps = list.some((a) => {
      const range = document.createRange();
      range.selectNodeContents(a);
      const t = range.getBoundingClientRect();
      return closeBox ? !(t.right <= closeBox.left || t.left >= closeBox.right || t.bottom <= closeBox.top || t.top >= closeBox.bottom) : false;
    });
    const cut = list.filter((a) => a.scrollWidth > a.clientWidth + 1).map((a) => a.textContent);
    const r = panel?.getBoundingClientRect();
    // Each link as it is drawn: its weight, the lines its label takes, its colour, and the
    // marker of the current page's link, an underline in the link's own line (shell.css).
    const items = list.map((a) => {
      const range = document.createRange();
      range.selectNodeContents(a);
      const style = getComputedStyle(a);
      const underlined = style.textDecorationLine.includes("underline");
      return {
        text: a.textContent,
        weight: Number(style.fontWeight),
        lines: new Set([...range.getClientRects()].map((rect) => Math.round(rect.top))).size,
        current: a.getAttribute("aria-current") === "page",
        color: style.color,
        marker: underlined ? parseFloat(style.textDecorationThickness) || 0 : 0,
        markerColor: style.textDecorationColor,
        panelColor: getComputedStyle(panel ?? document.body).backgroundColor,
      };
    });
    return { panelLeft: r?.left ?? 0, panelWidth: r?.width ?? 0, widest, overlaps, cut, items };
  });
  expect.soft(facts.cut, "no navigation item is cut off").toEqual([]);
  expect.soft(facts.overlaps, "no navigation item runs under the collapse button").toBe(false);
  // Every link is bold and on one line (owner, 2026-11-28).
  for (const item of facts.items) {
    expect.soft(item.weight, `"${item.text}" is bold`).toBeGreaterThanOrEqual(700);
    expect.soft(item.lines, `"${item.text}" is on one line`).toBe(1);
  }
  // Weight no longer marks the current page's link, so colour and a marker must: exactly one
  // link is the current one, no other link has its colour, and only it has the marker.
  const current = facts.items.filter((item) => item.current);
  const others = facts.items.filter((item) => !item.current);
  expect.soft(current.map((item) => item.text), "exactly one link is the current page's").toHaveLength(1);
  for (const item of current) {
    expect.soft(others.map((other) => other.color), `no other link has the colour of "${item.text}"`).not.toContain(item.color);
    expect.soft(item.marker, `"${item.text}" has its marker`).toBeGreaterThanOrEqual(2);
    expect.soft(item.markerColor, "the marker stands out from the panel").not.toBe(item.panelColor);
    expect.soft(item.markerColor, "the marker is not the label's own colour").not.toBe(item.color);
  }
  for (const item of others) {
    expect.soft(item.marker, `"${item.text}" has no marker`).toBe(0);
  }
  const contentWidth = facts.widest - facts.panelLeft;
  expect.soft(
    facts.panelWidth,
    `the navigation (${Math.round(facts.panelWidth)} px) suits its widest item (${Math.round(contentWidth)} px)`,
  ).toBeLessThanOrEqual(contentWidth + NAV_SLACK);
}

/** Open every dropdown on the screen (inside the open dialog or pane, if there is one) and check
 * that the first and last things it shows can be seen and clicked. */
async function checkPopups(page: Page): Promise<number> {
  const dialog = page.getByRole("dialog").filter({ visible: true });
  // B (owner, 2026-12-06): the document's details are a pane, where they were a dialog.
  const pane = page.getByTestId("document-pane").filter({ visible: true });
  const scope =
    (await dialog.count()) > 0 ? dialog.first() : (await pane.count()) > 0 ? pane.first() : page.locator("body");
  const triggers = scope.locator('[aria-haspopup]:not([aria-haspopup="false"])');
  const total = await triggers.count();
  const revealed = page.locator(POPUP_PARTS.map((s) => `${s}:not([${SEEN}])`).join(", ")).filter({ visible: true });
  let opened = 0;
  for (let i = 0; i < total; i++) {
    const trigger = triggers.nth(i);
    if (!(await trigger.isVisible()) || !(await trigger.isEnabled())) continue;
    const name = (await trigger.getAttribute("aria-label")) ?? (await trigger.innerText()).trim();
    await page.evaluate(
      ([parts, seen]) => {
        for (const el of document.querySelectorAll(parts)) el.setAttribute(seen, "");
      },
      [POPUP_PARTS.join(", "), SEEN] as const,
    );
    await trigger.click();
    await expect(revealed.first(), `"${name}" opens`).toBeVisible();
    // Only a dropdown's own list of options may scroll (owner, 2026-12-03): the page and
    // every other scroller stay where they are while the options are looked at.
    const before = await scrollPositions(page, trigger);
    for (const item of [revealed.first(), revealed.last()]) {
      const label = (await item.innerText()).trim() || ((await item.getAttribute("aria-label")) ?? "?");
      expect.soft(await showInOwnList(item, trigger), `the list of "${name}" that holds "${label}"`).toBeNull();
      expect.soft(await unreachable(item), `"${label}" in "${name}" can be seen and clicked`).toBeNull();
    }
    expect.soft(await scrollPositions(page, trigger), `nothing but the list of "${name}" scrolled`).toEqual(before);
    await page.keyboard.press("Escape");
    await expect(revealed).toHaveCount(0);
    await page.evaluate((seen) => {
      for (const el of document.querySelectorAll(`[${seen}]`)) el.removeAttribute(seen);
    }, SEEN);
    opened += 1;
  }
  return opened;
}

/** Every table on the screen fits its container: no column starts off screen. A table in the
 * document pane may instead scroll sideways in its own box, which lies inside the pane; the
 * page itself, and the pane, never scroll sideways (C, owner, 2026-12-06). */
async function checkTables(page: Page): Promise<number> {
  const tables = page.locator("table").filter({ visible: true });
  const count = await tables.count();
  let inPane = 0;
  for (let i = 0; i < count; i++) {
    if (await tables.nth(i).evaluate((table) => table.closest('[data-testid="document-pane"]') !== null)) {
      inPane += 1;
      continue;
    }
    const facts = await tables.nth(i).evaluate((table) => {
      // The container that scrolls the table sideways when it is too wide.
      let box: HTMLElement | null = table.parentElement;
      while (box && !["auto", "scroll"].includes(getComputedStyle(box).overflowX)) box = box.parentElement;
      const frame = (box ?? document.documentElement).getBoundingClientRect();
      const headers = [...table.querySelectorAll("thead th")].map((th) => ({
        text: th.textContent.trim(),
        right: th.getBoundingClientRect().right,
      }));
      return {
        overflow: box ? box.scrollWidth - box.clientWidth : 0,
        frameRight: frame.right,
        offscreen: headers.filter((h) => h.right > frame.right + 1).map((h) => h.text),
        headers: headers.map((h) => h.text),
      };
    });
    expect.soft(facts.offscreen, `no column of [${facts.headers.join(", ")}] starts or ends off screen`).toEqual([]);
    expect.soft(facts.overflow, `the table [${facts.headers.join(", ")}] does not scroll sideways`).toBeLessThanOrEqual(1);
  }
  if (inPane > 0) {
    await checkPaneTables(page);
    expect.soft(await paneScrollsSideways(page), "the pane itself does not scroll sideways: only a table in it may").toBe(false);
  }
  expect.soft(await pageScrollsSideways(page), "the page does not scroll sideways").toBe(false);
  return count;
}

/** Audit history: Time, Actor and Outcome stay on one line in every row. */
async function checkAuditLines(page: Page): Promise<void> {
  const wrapped = await page.locator("table").filter({ visible: true }).first().evaluate((table) => {
    const names = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
    const columns = ["Time", "Actor", "Outcome"].map((name) => names.findIndex((n) => n.startsWith(name)));
    const out: string[] = [];
    for (const row of table.querySelectorAll("tbody tr")) {
      for (const index of columns) {
        const cell = row.children[index];
        if (!cell) continue;
        // The lines the text itself occupies (not the boxes around it).
        const tops = new Set<number>();
        const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          if (!node.textContent?.trim()) continue;
          const range = document.createRange();
          range.selectNodeContents(node);
          for (const r of range.getClientRects()) if (r.width > 0) tops.add(Math.round(r.top));
        }
        if (tops.size > 1) out.push(cell.textContent.trim());
      }
    }
    return out;
  });
  expect.soft(wrapped, "Time, Actor and Outcome each fit on one line").toEqual([]);
}

/**
 * Ingestion history's File name column (owner, 2026-11-25: with the selection checkboxes
 * the names had wrapped into many short lines at 1280 px). Every name is on one line in a
 * column at least 180 px wide; a name too long for it is cut with an ellipsis, and its full
 * text is the tooltip.
 */
const FILE_NAME_COLUMN_MIN = 180;
async function checkFileNames(page: Page): Promise<void> {
  const cells = await page.locator("table").filter({ visible: true }).first().evaluate((table) => {
    const names = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
    const index = names.findIndex((n) => n.startsWith("File name"));
    const out: { text: string; title: string | null; width: number; lines: number; cut: boolean }[] = [];
    for (const row of table.querySelectorAll("tbody tr")) {
      const cell = row.children[index];
      if (!cell) continue;
      const name = cell.querySelector("span[title]");
      const tops = new Set<number>();
      const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (!node.textContent?.trim()) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        for (const r of range.getClientRects()) if (r.width > 0) tops.add(Math.round(r.top));
      }
      out.push({
        text: cell.textContent.trim(),
        title: name ? name.getAttribute("title") : null,
        width: cell.getBoundingClientRect().width,
        lines: tops.size,
        cut: name ? name.scrollWidth > name.clientWidth + 1 : false,
      });
    }
    return out;
  });
  expect(cells.length, "the history has rows").toBeGreaterThan(0);
  for (const cell of cells) {
    expect.soft(cell.lines, `"${cell.text}" is on one line`).toBe(1);
    expect.soft(cell.width, `the File name column is at least ${FILE_NAME_COLUMN_MIN} px wide`).toBeGreaterThanOrEqual(FILE_NAME_COLUMN_MIN);
    expect.soft(cell.title, "the full name is the tooltip").toBe(cell.text);
  }
  // The fixtures' long name does not fit at either width: it must be cut, not wrapped.
  expect.soft(cells.some((cell) => cell.cut), "a name too long for the column is cut with an ellipsis").toBe(true);
  expect.soft(cells.some((cell) => !cell.cut), "a short name is shown whole").toBe(true);
}

for (const screen of SCREENS) {
  test(screen.id, async ({ page, context }, info) => {
    await signIn(context, screen.persona);
    await waitForScreen(page, screen);
    await page.screenshot({ path: shot(info, `${info.project.name}-${screen.id}.png`), animations: "disabled" });
    if (screen.shell !== false) {
      await checkBanner(page);
      // A (owner, 2026-12-06): the navigation is closed while the document pane is open on a
      // window under 1488 px. It is checked where it is open, and is closed only beside the pane.
      if (await navigationIsOpen(page)) await checkNavigation(page);
      else
        expect
          .soft(await page.getByTestId("document-pane").isVisible(), "the navigation is closed only beside the document pane")
          .toBe(true);
      // The navigation alone, one picture per portal and width, for a person to look at.
      if (NAVIGATION_SHOTS.has(screen.id)) {
        await page
          .getByRole("navigation")
          .screenshot({ path: shot(info, `${info.project.name}-navigation-${screen.persona}.png`), animations: "disabled" });
      }
    }
    await checkTables(page);
    if (screen.audit) await checkAuditLines(page);
    if (screen.fileNames) await checkFileNames(page);
    const opened = await checkPopups(page);
    // Outside a dialog every screen has at least the banner's user menu; a dialog may have none.
    if (!screen.setup || !(await page.locator('[role="dialog"], [data-testid="document-pane"]').filter({ visible: true }).count())) {
      expect(opened, "at least one dropdown was opened and checked").toBeGreaterThan(0);
    }
  });
}

test("tenant-admin-users: the last row's actions menu, open", async ({ page, context }, info) => {
  await signIn(context, "tenant-admin");
  await waitForScreen(page, SCREENS[1] as Screen);
  await page.getByRole("button", { name: "Actions for User Number 9" }).click();
  const items = page.getByRole("menuitem").filter({ visible: true });
  await expect(items.first()).toBeVisible();
  // Cloudscape fades a menu in; the screenshot and the checks wait for it to finish.
  await page.waitForTimeout(400);
  await page.screenshot({ path: shot(info, `${info.project.name}-users-last-row-menu.png`), animations: "disabled" });
  for (let i = 0; i < (await items.count()); i++) {
    const item = items.nth(i);
    expect(await unreachable(item)).toBeNull();
    // Drawn as an enabled item, at full opacity (not faded, not greyed out).
    await expect(item).not.toHaveAttribute("aria-disabled", "true");
    const opacity = await item.evaluate((el) => {
      let value = 1;
      for (let e: Element | null = el; e; e = e.parentElement) value *= Number(getComputedStyle(e).opacity);
      return value;
    });
    expect(opacity).toBe(1);
  }
});

test("mfa-setup and sign-in screens render", async ({ browser }, info) => {
  const mfa = await browser.newContext({ viewport: info.project.use.viewport ?? null });
  const mfaPage = await mfa.newPage();
  await signIn(mfa, "tenant-admin", { mfaRequired: true });
  await open(mfaPage, "tenant-admin", "/");
  await mfaPage.getByText("Set up multi-factor authentication").waitFor();
  await mfaPage.screenshot({ path: shot(info, `${info.project.name}-mfa-setup.png`), animations: "disabled" });
  await mfa.close();

  const out = await browser.newContext({ viewport: info.project.use.viewport ?? null });
  const outPage = await out.newPage();
  await signIn(out, "master-admin", { signedIn: false });
  await open(outPage, "master-admin", "/");
  await outPage.getByRole("button", { name: "Sign in" }).waitFor();
  await outPage.screenshot({ path: shot(info, `${info.project.name}-start.png`), animations: "disabled" });
  await out.close();
});

test("tenant-admin-users: an invited user's menu offers a resent invitation, with its reason", async ({ page, context }, info) => {
  await signIn(context, "tenant-admin");
  await waitForScreen(page, SCREENS[1] as Screen);
  // User Number 3 is invited (fixtures.ts).
  await page.getByRole("button", { name: "Actions for User Number 3" }).click();
  const resend = page.getByRole("menuitem", { name: /Resend invitation/ });
  await expect(resend).toBeVisible();
  await expect(resend).toContainText("Forgot password can't reach them until they first sign in.");
  await expect(page.getByRole("menuitem", { name: /Reset password/ })).toHaveCount(0);
  await page.waitForTimeout(400);
  await page.screenshot({ path: shot(info, `${info.project.name}-users-invited-menu.png`), animations: "disabled" });
  expect(await unreachable(resend)).toBeNull();
});
