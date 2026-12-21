/**
 * An answer on the Ask page (owner, 2026-12-20), for every user: the model's two-asterisk
 * bold shown as bold, what the answer drew on, and one link for each cited document, with
 * the day it was received, also where two documents have one file name and page.
 */

import { expect, test } from "@playwright/test";

import { open, signIn } from "./fixtures";

for (const persona of ["tenant-admin", "tenant-user"] as const) {
  test(`${persona}: an answer shows bold as bold, what it drew on, and a dated link a document`, async ({ page, context }) => {
    await signIn(context, persona);
    await open(page, persona, "/ask");
    await page.getByRole("button", { name: /Open the conversation of/ }).click();
    const answer = page.getByTestId("answer");
    await answer.waitFor();

    // Bold is an element; no asterisk is left on the page.
    await expect(answer.locator("strong")).toHaveText(["Maya Example", "Priya Example"]);
    await expect(answer).not.toContainText("**");
    await expect(answer).toContainText("the loan of Maya Example at 31.90% and the loan of Priya Example at 34.50%");
    const weight = await answer.locator("strong").first().evaluate((el) => Number(getComputedStyle(el).fontWeight));
    expect(weight).toBeGreaterThanOrEqual(600);

    // What it drew on, for a tenant user as for an admin.
    await expect(page.getByTestId("answer-drew-on")).toHaveText("Drew on 3 of 112 ready documents");

    // Three citations, three links: two of them one file name and page, each with its day.
    const links = page.getByRole("button", { name: /, page \d+$/ });
    await expect(links).toHaveCount(3);
    const names = await links.allTextContents();
    expect(new Set(names).size).toBe(3);
    for (const name of names) expect(name).toMatch(/\(received .*2026.*\), page \d+$/);
    expect(names.filter((name) => name.startsWith("03-loan-packet.pdf (received "))).toHaveLength(2);
  });
}
