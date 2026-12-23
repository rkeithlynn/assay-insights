/**
 * A list answer on the Ask page (owner, 2026-12-22), for every user: the rows code wrote as
 * a list, the answer's own line (the fields that were treated as the asked thing, the
 * counts, what is not covered) where "Drew on" stands for any other answer, and a link a
 * row. The API is a stand-in; every name and number is made up.
 */

import { expect, test } from "@playwright/test";

import { open, signIn } from "./fixtures";

const LIST_ANSWER = {
  id: "5d2e9c10-7a41-4b63-9c0e-1f2a3b4c5d6e",
  asked_at: "2026-12-22T15:39:00Z",
  question: "Which loan applications ask for more than $300,000?",
  answered: true,
  answer:
    "Loan applications that ask for more than 300,000. 3 of 136 ready documents match.\n\n" +
    "- 01-loan-packet-with-a-long-file-name-for-the-layout-check.pdf: loan amount 350000.00\n" +
    "- 03-loan-packet.pdf (received 3 Dec 2026 UTC): loan amount 400000.00; loan amount about 4\n" +
    "- 03-loan-packet.pdf (received 5 Dec 2026 UTC): loan amount 512500.00",
  citations: [
    { document_id: "7c1f0a52-3b9d-4e6a-8f21-5d4c3b2a1e01", file_name: "01-loan-packet-with-a-long-file-name-for-the-layout-check.pdf", page: 1, received_at: "2026-12-01T15:05:00Z" },
    { document_id: "7c1f0a52-3b9d-4e6a-8f21-5d4c3b2a1e03", file_name: "03-loan-packet.pdf", page: 2, received_at: "2026-12-03T15:40:00Z" },
    { document_id: "7c1f0a52-3b9d-4e6a-8f21-5d4c3b2a1e04", file_name: "03-loan-packet.pdf", page: 2, received_at: "2026-12-05T15:05:00Z" },
  ],
  drew_on: { documents: 10, ready_documents: 136 },
  listing: {
    fields: ["Loan application: loan amount"],
    ready_documents: 136,
    matched: 3,
    no_field: 96,
    not_compared: 2,
    not_covered: 20,
    shown: 3,
    not_matched: 35,
    conditions: ["Loan application: loan amount is above 300000"],
    sorted_by: null,
    first_only: false,
  },
  usage: null,
};

for (const persona of ["tenant-admin", "tenant-user"] as const) {
  test(`${persona}: a list answer shows its rows, its own line and a link a row`, async ({ page, context }, info) => {
    await signIn(context, persona);
    // This page's own answer, in place of the fixture's: a page's route comes before the context's.
    await page.route("**/api/chat/conversations/*/messages", (route) => route.fulfill({ json: [LIST_ANSWER] }));
    await open(page, persona, "/ask");
    await page.getByRole("button", { name: /Open the conversation of/ }).click();
    const answer = page.getByTestId("answer");
    await answer.waitFor();

    // The sentence and the count, then one list item a row.
    await expect(answer).toContainText("3 of 136 ready documents match.");
    await expect(answer.locator("li")).toHaveCount(3);
    await expect(answer.locator("li").nth(1)).toHaveText("03-loan-packet.pdf (received 3 Dec 2026 UTC): loan amount 400000.00; loan amount about 4");

    // The answer's own line, for a tenant user as for an admin, where "Drew on" stands otherwise.
    await expect(page.getByTestId("answer-listing")).toHaveText(
      "Searched all 136 ready documents by this field: Loan application: loan amount. " +
        "Condition: Loan application: loan amount is above 300000. " +
        "3 matched; 35 did not match; 96 had no such field; 2 had a value that could not be compared. " +
        "General forms are not covered: 20 of the 136 have no built-in form.",
    );
    await expect(page.getByTestId("answer-drew-on")).toHaveCount(0);

    // A link a row.
    await expect(page.getByRole("button", { name: /, page \d+$/ })).toHaveCount(3);

    // Nothing makes the page scroll sideways.
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({ path: `${info.project.outputDir}/screens/${persona}-ask-list-answer-${info.project.name}.png`, fullPage: true });
  });
}

const SIGNED_ANSWER = {
  ...LIST_ANSWER,
  id: "5d2e9c10-7a41-4b63-9c0e-1f2a3b4c5d6f",
  question: "Which documents were signed in November 2026?",
  answer:
    "Documents signed in November 2026. 2 of 136 ready documents match.\n\n" +
    "- 01-loan-packet-with-a-long-file-name-for-the-layout-check.pdf: signed 2026-11-03 (UTC)\n" +
    "- 03-loan-packet.pdf: signed 2026-11-19 (UTC)",
  citations: LIST_ANSWER.citations.slice(0, 2),
  listing: {
    fields: ["Signed date (from the e-signature audit trail)"],
    ready_documents: 136,
    matched: 2,
    no_field: 54,
    no_audit_trail: 54,
    not_compared: 0,
    not_covered: 20,
    shown: 2,
    not_matched: 80,
    conditions: ["Signed date (from the e-signature audit trail) is from 2026-11-01 to 2026-11-30, both days included"],
    sorted_by: null,
    first_only: false,
  },
};

test("tenant-user: a list by the signed date says how many documents have no audit trail", async ({ page, context }, info) => {
  await signIn(context, "tenant-user");
  await page.route("**/api/chat/conversations/*/messages", (route) => route.fulfill({ json: [SIGNED_ANSWER] }));
  await open(page, "tenant-user", "/ask");
  await page.getByRole("button", { name: /Open the conversation of/ }).click();
  await page.getByTestId("answer").waitFor();
  // In those words, and never as "no such field" (owner, 2026-12-22).
  await expect(page.getByTestId("answer-listing")).toHaveText(
    "Searched all 136 ready documents by this field: Signed date (from the e-signature audit trail). " +
      "Condition: Signed date (from the e-signature audit trail) is from 2026-11-01 to 2026-11-30, both days included. " +
      "2 matched; 80 did not match; 54 had no audit trail. " +
      "The signed date is read from any document's audit trail, a general form's included.",
  );
  await expect(page.getByTestId("answer-listing")).not.toContainText("no such field");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: `${info.project.outputDir}/screens/tenant-user-ask-list-signed-${info.project.name}.png`, fullPage: true });
});
