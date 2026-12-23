/**
 * Envelope types, slice 1 (owner, 2026-12-22), in a browser.
 *
 * - The new form dialog (the demo's new document type form before it; owner, 2026-12-07): a
 *   click outside never loses typed work; Cancel and the close button ask before discarding
 *   it; Save marks each field that is not valid, beside that field, and asks nothing of the
 *   API.
 * - Upload: an envelope type chosen for the batch is sent as that type's ID, and a retired
 *   type is not offered.
 * - Ingestion history: the envelope type filter asks for a type, or for documents with none.
 */

import { expect, type Page, test } from "@playwright/test";

import { open, signIn } from "./fixtures";

const ELOAN = "5e0d9a7b-1c2e-4f3a-8b4c-6d7e8f9a0b1c";

/** Every request that is not a GET under these API paths, as method, path and body. */
function writes(page: Page, prefix: string): { method: string; path: string; body: unknown }[] {
  const seen: { method: string; path: string; body: unknown }[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() !== "GET" && path.startsWith(prefix)) seen.push({ method: request.method(), path, body: request.postDataJSON() as unknown });
  });
  return seen;
}

test("the new form dialog keeps typed work and marks each field that is not valid", async ({ page, context }) => {
  await signIn(context, "tenant-admin");
  const sent = writes(page, "/api/forms");
  await open(page, "tenant-admin", "/settings");
  await page.getByRole("button", { name: "New form" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();

  // Nothing typed: a click outside closes it.
  await page.mouse.click(5, 400);
  await expect(dialog).toBeHidden();

  await page.getByRole("button", { name: "New form" }).click();
  // A code an envelope type has: forms and envelope types share one set of codes.
  await dialog.getByLabel("Form code", { exact: true }).fill("ELOAN");
  await dialog.getByLabel("Form title", { exact: true }).fill("Loan packet");
  await dialog.getByLabel("Title hints", { exact: true }).fill("Promissory note; Loan disclosure statement");
  await dialog.getByRole("button", { name: /Field 1/ }).click();
  await page.getByRole("option", { name: /^Loan amount/ }).first().click();
  await dialog.getByRole("button", { name: "Add field" }).click();
  await dialog.getByRole("button", { name: /Field 2/ }).click();
  await page.getByRole("option", { name: /^Loan amount/ }).first().click();

  // Typed work: a click outside does not close it.
  await page.mouse.click(5, 400);
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel("Form title", { exact: true })).toHaveValue("Loan packet");

  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog.getByText("Correct the fields marked below.", { exact: true })).toBeVisible();
  await expect(dialog.getByText("A form or an envelope type already has this code.", { exact: true })).toBeVisible();
  await expect(dialog.getByText("Separate hints with commas.", { exact: true })).toBeVisible();
  await expect(dialog.getByText("Field 2 is already in this form.", { exact: true })).toBeVisible();
  expect(sent, "nothing is sent while a field is not valid").toEqual([]);

  // Cancel asks; keeping the work leaves it as it was.
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog.getByText("Discard your changes to this form?", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Keep editing" }).click();
  await expect(dialog.getByLabel("Form title", { exact: true })).toHaveValue("Loan packet");

  // The close button asks too; Discard closes it.
  await dialog.getByRole("button", { name: "Close modal" }).click();
  await expect(dialog.getByText("Discard your changes to this form?", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Discard" }).click();
  await expect(dialog).toBeHidden();
});

test("an envelope type chosen for a batch on Upload is sent by its ID, and a retired type is not offered", async ({ page, context }) => {
  await signIn(context, "tenant-admin");
  const sent = writes(page, "/api/batches");
  await open(page, "tenant-admin", "/upload");
  await page.getByText("garcia-package.json", { exact: true }).first().waitFor();
  const choice = page.getByRole("button", { name: /^Envelope type/ });
  await expect(choice).toHaveText("No type");
  await expect(page.getByText("Optional. Every PDF in this batch is given this envelope type. The forms in each PDF are still found as usual.", { exact: true })).toBeVisible();
  await choice.click();
  await expect(page.getByRole("option", { name: /ECARD/ })).toBeVisible();
  await expect(page.getByRole("option", { name: /EOLD/ })).toHaveCount(0);
  await page.getByRole("option", { name: /ELOAN · Loan packet/ }).click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0]?.method).toBe("PUT");
  expect(sent[0]?.path.endsWith("/envelope-type")).toBe(true);
  expect(sent[0]?.body).toEqual({ envelope_type_id: ELOAN });
});

test("the history's envelope type filter asks for a type, or for documents with none", async ({ page, context }) => {
  await signIn(context, "tenant-user");
  const asked: (string | null)[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname === "/api/documents") asked.push(url.searchParams.get("envelope_type"));
  });
  await open(page, "tenant-user", "/ingestion");
  await page.getByText("application-package-1.pdf", { exact: true }).first().waitFor();
  expect(asked.at(-1), "any type until one is chosen").toBeNull();

  await page.getByRole("button", { name: /^Envelope type/ }).click();
  await page.getByRole("option", { name: "None assigned" }).click();
  await page.locator("[data-testid=filter-apply] button").click();
  await expect.poll(() => asked.at(-1)).toBe("none");

  await page.getByRole("button", { name: /^Envelope type/ }).click();
  await page.getByRole("option", { name: /ELOAN · Loan packet/ }).click();
  await page.locator("[data-testid=filter-apply] button").click();
  await expect.poll(() => asked.at(-1)).toBe(ELOAN);
});
