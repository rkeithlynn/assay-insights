/**
 * What each answer cost, on the Ask page (owner, 2026-12-07): for tenant admins, the answer
 * model, the tokens of the answer and of the question's embedding, and the cost; nothing of
 * it for a tenant user. Billing's totals are shown with a range applied.
 */

import { expect, test } from "@playwright/test";

import { open, signIn } from "./fixtures";

test("a tenant admin sees what an answer cost, and a tenant user does not", async ({ browser }) => {
  for (const persona of ["tenant-admin", "tenant-user"] as const) {
    const context = await browser.newContext();
    const page = await context.newPage();
    await signIn(context, persona);
    await open(page, persona, "/ask");
    await page.getByRole("button", { name: /Open the conversation of/ }).click();
    await page.getByText("just under the threshold", { exact: false }).waitFor();
    const usage = page.getByTestId("answer-usage");
    if (persona === "tenant-admin") {
      await expect(usage).toHaveText(
        "Claude Haiku 5.5 · answer 12,480 tokens in, 214 out · question embedding 14 tokens in, 0 out · cost $0.001491",
      );
    } else {
      await expect(usage).toHaveCount(0);
    }
    // How long it took, beside the cost and for the same reader (owner, 2026-12-19).
    const timing = page.getByTestId("answer-timing");
    if (persona === "tenant-admin") {
      // The rest of the total is named too (owner, 2026-12-20).
      await expect(timing).toHaveText("took 4.2 s · database 0.1 s · search 0.5 s · answer model 3.4 s · storage and records 0.1 s");
    } else {
      await expect(timing).toHaveCount(0);
    }
    await context.close();
  }
});

test("billing shows each tenant's usage with its totals once a range is applied", async ({ page, context }) => {
  await signIn(context, "master-admin");
  await open(page, "master-admin", "/billing");
  await expect(page.getByText("Amazon Textract (pages)")).toBeVisible();
  await expect(page.getByTestId("billing-totals")).toContainText("10,954 calls");
  await expect(page.getByTestId("billing-totals")).toContainText("$1.31");
  // A row's cost has four decimal places and the total two (owner, 2026-12-13).
  await expect(page.getByText("$0.7113", { exact: true })).toBeVisible();
  await expect(page.getByText("$0.4770", { exact: true })).toBeVisible();
  await expect(page.getByText("$0.0562", { exact: true })).toBeVisible();
  await expect(page.getByText("$0.0614", { exact: true })).toBeVisible();
  await expect(page.getByText("$0.711348")).toHaveCount(0);
  await expect(page.getByTestId("billing-totals")).not.toContainText("$1.3059");
  await expect(page.getByRole("button", { name: "Export CSV" })).toBeEnabled();
});
