/**
 * The document panel's "Download diagnostic file", rendered (owner, 2026-12-03).
 *
 * In the production build, at 1280 and 1800 px wide, for a tenant admin: the button is in
 * the panel's row of buttons, whole and on one line, and a click saves the file the API
 * sent, under the name the API gave it. A tenant user's panel has no such button (owner,
 * 2026-12-03: tenant admins only, for now). The API here is a stand-in: nothing reaches AWS.
 */

import { expect, test, type TestInfo } from "@playwright/test";

import { open, signIn, type Persona } from "./fixtures";

const NAME = "assay-diagnostic-made-up-attempt-1.json";
const FILE = JSON.stringify({ kind: "assay-document-diagnostic", version: 1, document: { id: "made-up" } });

function shot(info: TestInfo, file: string): string {
  return `${info.project.outputDir}/screens/${file}`;
}

test("tenant-user: the panel has no diagnostic file button", async ({ page, context }) => {
  await signIn(context, "tenant-user");
  await open(page, "tenant-user", "/ingestion");
  await page.getByRole("link", { name: "application-package-1.pdf" }).click();
  const dialog = page.getByRole("dialog").filter({ hasText: "Pipeline steps" });
  await dialog.getByText("Fingerprint", { exact: true }).waitFor();
  await expect(dialog.getByRole("button", { name: "Open PDF" })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Download diagnostic file" })).toHaveCount(0);
});

for (const persona of ["tenant-admin"] as Persona[]) {
  test(`${persona}: the panel's diagnostic file is whole in its row and is saved as the API sent it`, async ({ page, context }, info) => {
    await signIn(context, persona);
    const asked: string[] = [];
    await page.route("**/api/documents/*/diagnostic", async (route) => {
      asked.push(new URL(route.request().url()).pathname);
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: { "content-disposition": `attachment; filename="${NAME}"`, "cache-control": "no-store" },
        body: FILE,
      });
    });
    await open(page, persona, "/ingestion");
    await page.getByRole("link", { name: "application-package-1.pdf" }).click();
    const dialog = page.getByRole("dialog").filter({ hasText: "Pipeline steps" });
    await dialog.getByText("Fingerprint", { exact: true }).waitFor();

    const button = dialog.getByRole("button", { name: "Download diagnostic file" });
    await expect(button).toBeVisible();
    await expect(button).toBeEnabled();
    // Whole, on one line, and inside the panel: not cut off and not wrapped.
    const box = await button.boundingBox();
    const panel = await dialog.boundingBox();
    if (!box || !panel) throw new Error("the button or the panel has no box");
    expect(box.height, "one line").toBeLessThan(48);
    expect(box.x).toBeGreaterThanOrEqual(panel.x);
    expect(box.x + box.width).toBeLessThanOrEqual(panel.x + panel.width);
    const fits = await button.evaluate((element) => element.scrollWidth <= element.clientWidth + 1);
    expect(fits, "the button's words are not cut off").toBe(true);
    await button.scrollIntoViewIfNeeded();
    await page.screenshot({ path: shot(info, `${info.project.name}-${persona}-ingestion-diagnostic.png`), animations: "disabled" });

    const [download] = await Promise.all([page.waitForEvent("download"), button.click()]);
    expect(download.suggestedFilename()).toBe(NAME);
    const stream = await download.createReadStream();
    const chunks: Buffer[] = [];
    for await (const chunk of stream) chunks.push(chunk as Buffer);
    expect(Buffer.concat(chunks).toString("utf-8")).toBe(FILE);
    // One request, for the document the panel shows.
    expect(asked).toHaveLength(1);
    expect(asked[0]).toMatch(/^\/api\/documents\/[0-9a-f-]{36}\/diagnostic$/);
    // The panel is as it was: no error, and the button can be used again.
    await expect(dialog.getByText(/The request failed|Something went wrong/)).toHaveCount(0);
    await expect(button).toBeEnabled();
  });
}
