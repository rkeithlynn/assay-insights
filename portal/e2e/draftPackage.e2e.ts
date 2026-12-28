/**
 * A draft package on the two pages that take one (owner, 2026-12-27), in the built portal,
 * for a tenant admin and, where it is theirs, a tenant user: files are added and each is said to be something; a package whose
 * files were read is chosen, analysed and summarised; Settings has the commentary's period.
 * Made-up packages; nothing here reaches AWS and no file is sent anywhere.
 *
 * Each page is also saved whole as a screenshot (`screens/` in the output directory).
 */

import { expect, type Page, test, type TestInfo } from "@playwright/test";

import { open, PACKAGE_ID, signIn, SUMMARY_TEXT } from "./fixtures";

const shot = (info: TestInfo, file: string) => `${info.project.outputDir}/screens/${info.project.name}-${file}`;
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
const LONG = "a-made-up-pay-stub-with-a-rather-long-file-name-for-the-layout-check-2026-12-15.jpg";
const buffer = Buffer.from("made up");

async function addFiles(page: Page) {
  await page.locator('input[type="file"]').setInputFiles([
    { name: "note.pdf", mimeType: "application/pdf", buffer },
    { name: LONG, mimeType: "image/jpeg", buffer },
    { name: "notes.docx", mimeType: "application/octet-stream", buffer },
  ]);
}

async function choosePackage(page: Page) {
  await page.getByTestId("package-choice").getByRole("button").click();
  await expect(page.getByRole("option")).toHaveCount(1);
  await page.getByRole("option").click();
}

test("Contract Analysis: files are added to a package, and a read package is analysed", async ({ page, context }, info) => {
  await signIn(context, "tenant-admin");
  await page.route("**/api/analyses", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    expect(route.request().postDataJSON()).toMatchObject({ package_id: PACKAGE_ID });
    expect(route.request().postDataJSON()).not.toHaveProperty("document_ids");
    return route.fulfill({
      json: {
        id: "9d2e4f6a-1b3c-4d5e-8f70-a1b2c3d4e5aa", requested_at: "2026-12-28T15:00:00Z", status: "complete", error: null, documents: 2, findings: 1,
        requested_by: "ada@example.test", model: "Claude Haiku 5.5", package_id: PACKAGE_ID,
        document_list: [
          { seq: 1, document_id: PACKAGE_ID, file_name: "Loan application", received_at: null },
          { seq: 2, document_id: PACKAGE_ID, file_name: "Photo ID, back", received_at: null },
        ],
        finding_list: [
          {
            seq: 1, code: "applicant_name_differs", subject: "applicant_name", kind: "conflict", source: "code",
            statement: "One name is Mia Testperson and another is Ned Otherperson.",
            places: [
              { document: 1, page: 1, quote: "Applicant: Mia Testperson" },
              { document: 2, page: 1, quote: "NED OTHERPERSON", barcode: true },
            ],
          },
        ],
        findings_code: 1, findings_model: 0, not_shown: {}, checks_run: 13, check_version: 2, model_answered: true, disclaimer: "", usage: null,
      },
    });
  });
  await open(page, "tenant-admin", "/analysis");
  const block = page.getByTestId("analysis-package");
  await expect(block.getByTestId("package-never-kept")).toContainText("Files added here are never kept as documents");
  // One is being read; the one that ended is not offered and not listed.
  await expect(block.getByTestId("package-states").getByRole("listitem")).toHaveCount(1);
  await expect(block.getByTestId("package-states")).toContainText("its files are being read.");
  await addFiles(page);
  const files = block.getByTestId("package-files");
  await expect(files.getByText(LONG, { exact: true })).toBeVisible();
  await expect(files.getByText("Only PDF, JPEG and PNG files can be added.")).toBeVisible();
  await expect(block.getByTestId("package-upload").getByRole("button")).toBeDisabled();
  await files.getByRole("button", { name: "Leave out notes.docx" }).click();
  await files.getByRole("button", { name: /What note\.pdf is/ }).click();
  await page.getByRole("option", { name: "The envelope to be signed" }).click();
  await files.getByRole("button", { name: /What a-made-up-pay-stub/ }).click();
  await page.getByRole("option", { name: "Pay stub" }).click();
  await expect(block.getByTestId("package-upload").getByRole("button")).toBeEnabled();

  await choosePackage(page);
  await expect(block.getByRole("button", { name: "Remove its files now", exact: true }).last()).toBeVisible();
  await block.getByTestId("analysis-run-package").getByRole("button").click();
  const result = page.getByTestId("analysis-result");
  await expect(result.getByText("Files analysed")).toBeVisible();
  await expect(result.getByRole("button")).toHaveCount(0);
  await expect(result.getByTestId("analysis-barcode")).toHaveText("(read from the barcode)");
  expect(await sideways(page), "the page does not scroll sideways").toBeLessThanOrEqual(1);
  await page.screenshot({ path: shot(info, "tenant-admin-analysis-package-whole.png"), fullPage: true, animations: "disabled" });
});

test("a tenant user analyses a package they made, and sees no cost, model or Settings", async ({ page, context }, info) => {
  await signIn(context, "tenant-user");
  await open(page, "tenant-user", "/analysis");
  const block = page.getByTestId("analysis-package");
  await expect(block.getByTestId("package-never-kept")).toContainText("Files added here are never kept as documents");
  await expect(block.getByTestId("package-never-kept")).not.toContainText("Settings");
  await expect(page.getByRole("link", { name: "Envelope summary" })).toHaveCount(0);
  await addFiles(page);
  await expect(block.getByTestId("package-files").getByText(LONG, { exact: true })).toBeVisible();
  await choosePackage(page);
  await block.getByTestId("analysis-run-package").getByRole("button").click();
  const result = page.getByTestId("analysis-result");
  await expect(result).toBeVisible();
  await expect(page.getByTestId("analysis-usage")).toHaveCount(0);
  expect(await sideways(page), "the page does not scroll sideways").toBeLessThanOrEqual(1);
  await page.screenshot({ path: shot(info, "tenant-user-analysis-package-whole.png"), fullPage: true, animations: "disabled" });
});

test("the Envelope summary: a read package is summarised, in the signer's box as for a document", async ({ page, context }, info) => {
  await signIn(context, "tenant-admin");
  await page.route("**/api/summaries", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    expect(route.request().postDataJSON()).toEqual({ package_id: PACKAGE_ID });
    return route.fulfill({
      json: {
        id: "9d2e4f6a-1b3c-4d5e-8f70-a1b2c3d4e5bb", requested_at: "2026-12-28T15:00:00Z", status: "complete", error: null, document: null, package_id: PACKAGE_ID,
        pages: 6, statements_given: 1, statements_shown: 1, not_shown: {}, by_topic: { parties: 1 }, places_corrected: 0, wording_version: 1,
        model: "Claude Haiku 5.5", requested_by: "ada@example.test", usage: null, summary: SUMMARY_TEXT,
        sources: [{ topic: SUMMARY_TEXT.sections[0]?.topic, statement: 1, places: [{ page: 2, quote: "Borrower: Mia Testperson" }] }],
      },
    });
  });
  await open(page, "tenant-admin", "/summary");
  await choosePackage(page);
  await page.getByTestId("summary-make-package").getByRole("button").click();
  await expect(page.getByTestId("summary-signer-box").getByTestId("summary-disclaimer")).toHaveText(SUMMARY_TEXT.disclaimer);
  await expect(page.getByTestId("summary-kept")).toContainText("is kept for your organization's period");
  await expect(page.getByTestId("summary-sources").getByRole("button")).toHaveCount(0);
  expect(await sideways(page), "the page does not scroll sideways").toBeLessThanOrEqual(1);
  await page.screenshot({ path: shot(info, "tenant-admin-summary-package-whole.png"), fullPage: true, animations: "disabled" });
});

test("the Envelope summary: stored documents, empty until a filter is applied, one summary at a time", async ({ page, context }, info) => {
  await signIn(context, "tenant-admin");
  const asked: string[] = [];
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => (release = resolve));
  page.on("request", (request) => {
    if (request.url().includes("/documents")) asked.push(`${request.method()} ${new URL(request.url()).pathname}${new URL(request.url()).search}`);
  });
  await page.route("**/api/summaries", async (route) => {
    if (route.request().method() === "POST") await held;
    return route.fallback();
  });
  await open(page, "tenant-admin", "/summary");
  const list = page.getByTestId("summary-documents");
  await expect(list).toContainText("then select Apply");
  expect(asked).toEqual([]);
  await page.getByLabel("File name contains").fill("package");
  await page.getByTestId("filter-apply").getByRole("button").click();
  const actions = list.getByRole("button", { name: /^Make the summary/ });
  await expect(actions).toHaveCount(2);
  // The words are in the request's body, never in its address.
  expect(asked).toEqual(["POST /api/documents/search"]);
  expect(await sideways(page), "the page does not scroll sideways").toBeLessThanOrEqual(1);
  await page.screenshot({ path: shot(info, "tenant-admin-summary-documents.png"), fullPage: true, animations: "disabled" });
  await actions.first().click();
  await expect(actions.nth(1)).toBeDisabled();
  await page.screenshot({ path: shot(info, "tenant-admin-summary-documents-making.png"), fullPage: true, animations: "disabled" });
  release();
  await expect(page.getByTestId("summary-signer-box").getByTestId("summary-disclaimer")).toHaveText(SUMMARY_TEXT.disclaimer);
  await expect(actions.nth(1)).toBeEnabled();
  await expect(page.getByTestId("summary-kept")).toContainText("are not kept");
  await page.screenshot({ path: shot(info, "tenant-admin-summary-documents-made.png"), fullPage: true, animations: "disabled" });
});

test("Settings: the commentary's period, and what a shorter one removes before it is saved", async ({ page, context }, info) => {
  await signIn(context, "tenant-admin");
  await open(page, "tenant-admin", "/settings");
  const block = page.getByTestId("commentary-period");
  await block.getByRole("spinbutton").fill("30");
  await block.getByTestId("commentary-period-save").getByRole("button").click();
  await expect(page.getByTestId("commentary-period-effect")).toHaveText(
    "The commentary of 5 analyses is older than 30 days. It is removed for good within a few minutes of saving.",
  );
  await page.screenshot({ path: shot(info, "tenant-admin-settings-commentary-period.png"), animations: "disabled" });
});
