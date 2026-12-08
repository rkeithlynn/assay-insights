/**
 * The new document type form (owner, 2026-12-07): a click outside never loses typed work;
 * Cancel and the close button ask before discarding it; Save marks each field that is not
 * valid, beside that field, and asks nothing of the API.
 */

import { expect, test } from "@playwright/test";

import { open, signIn } from "./fixtures";

test("the new document type form keeps typed work and marks each field that is not valid", async ({ page, context }) => {
  await signIn(context, "tenant-admin");
  const posted: string[] = [];
  page.on("request", (request) => {
    if (request.method() !== "GET" && new URL(request.url()).pathname.startsWith("/api/document-types")) posted.push(request.url());
  });
  await open(page, "tenant-admin", "/settings");
  await page.getByRole("button", { name: "New document type" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();

  // Nothing typed: a click outside closes it.
  await page.mouse.click(5, 400);
  await expect(dialog).toBeHidden();

  await page.getByRole("button", { name: "New document type" }).click();
  await dialog.getByLabel("Code", { exact: true }).fill("LOAN");
  await dialog.getByLabel("Title", { exact: true }).fill("Loan packet");
  await dialog.getByLabel("Title hints", { exact: true }).fill("Promissory note; Loan disclosure statement");
  await dialog.getByLabel("Field 1 name", { exact: true }).fill("Loan amount");
  await dialog.getByRole("button", { name: "Add field" }).click();
  await dialog.getByLabel("Field 2 name", { exact: true }).fill("loan amount");

  // Typed work: a click outside does not close it.
  await page.mouse.click(5, 400);
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel("Title", { exact: true })).toHaveValue("Loan packet");

  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog.getByText("Correct the fields marked below.", { exact: true })).toBeVisible();
  await expect(dialog.getByText("Another document type already has this code.", { exact: true })).toBeVisible();
  await expect(dialog.getByText("Separate hints with commas.", { exact: true })).toBeVisible();
  await expect(dialog.getByText("Field 1 already has this name.", { exact: true })).toBeVisible();
  expect(posted, "nothing is sent while a field is not valid").toEqual([]);

  // Cancel asks; keeping the work leaves it as it was.
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog.getByText("Discard your changes to this document type?", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Keep editing" }).click();
  await expect(dialog.getByLabel("Title", { exact: true })).toHaveValue("Loan packet");

  // The close button asks too; Discard closes it.
  await dialog.getByRole("button", { name: "Close modal" }).click();
  await expect(dialog.getByText("Discard your changes to this document type?", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Discard" }).click();
  await expect(dialog).toBeHidden();
});
