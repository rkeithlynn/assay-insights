/** The statements a summary leaves out (owner, 2026-12-28), rendered (jsdom) with made-up
 * data: each with its page and why, under the signer's box and never in it. */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { EnvelopeSummaryOut } from "../api/client";
import { type Session, SessionContext } from "../session";
import { EnvelopeSummary } from "./EnvelopeSummary";
import { droppedLine, droppedTitle } from "./summaryText";

const PACKAGE = "00000000-0000-4000-8000-0000000000b1";
const SUMMARY: EnvelopeSummaryOut = {
  id: "00000000-0000-4000-8000-0000000000e1",
  requested_at: "2026-12-28T15:00:00Z",
  status: "complete",
  error: null,
  document: null,
  package_id: PACKAGE,
  pages: 3,
  statements_given: 3,
  statements_shown: 1,
  not_shown: { number_not_in_quotes: 1, not_valid: 1 },
  by_topic: { parties: 1 },
  places_corrected: 0,
  wording_version: 3,
  model: "Made-up Small",
  requested_by: "ada@example.test",
  usage: null,
  summary: {
    sections: [{ topic: "parties", heading: "Who the documents name", statements: ["The borrower is Mia Testperson."] }],
    disclaimer: "A made-up disclaimer the API sent.",
  },
  sources: [{ topic: "parties", statement: 1, places: [{ page: 1, quote: "Borrower: Mia Testperson" }] }],
  dropped_statements: [
    { reason: "number_not_in_quotes", pages: [{ page: 2 }, { page: 3 }] },
    { reason: "not_valid", pages: [] },
  ],
};

async function shown(made: EnvelopeSummaryOut): Promise<void> {
  const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });
  const packages = [
    { id: PACKAGE, status: "ready", reason: null, read: "read", created_at: "2026-12-28T14:05:00Z", ended_at: null, emptied_at: null, files: 3 },
  ];
  const api = { GET: (path: string) => ok(path === "/api/packages" ? { packages } : []), POST: () => ok(made) };
  render(
    <SessionContext.Provider value={{ api, me: { role: "tenant-admin" } } as unknown as Session}>
      <EnvelopeSummary />
    </SessionContext.Provider>,
  );
  await userEvent.click(await screen.findByRole("button", { name: /Choose a package/ }));
  await userEvent.click(await screen.findByRole("option"));
  await userEvent.click(within(screen.getByTestId("summary-make-package")).getByRole("button"));
  await screen.findByTestId("summary-record");
}

describe("the statements a summary leaves out", () => {
  it("are named under the signer's box, each with its page and why, and never in it", async () => {
    await shown(SUMMARY);
    const box = screen.getByTestId("summary-signer-box");
    const dropped = screen.getByTestId("summary-dropped");
    expect(box.contains(dropped)).toBe(false);
    expect(box.compareDocumentPosition(dropped) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(box.textContent).toBe("Who the documents nameThe borrower is Mia Testperson.A made-up disclaimer the API sent.");
    expect(within(dropped).getByText("2 statements were left out")).toBeInTheDocument();
    expect(dropped).toHaveTextContent("A signer is not given this part.");
    expect(within(dropped).getAllByTestId("summary-dropped-line").map((li) => li.textContent)).toEqual([
      "Page 2; Page 3: it gave a number that its quoted words do not show.",
      "Page not known: not in a form that could be read.",
    ]);
    // Said once: the counts by reason stand only where the statements are not named.
    expect(screen.queryByTestId("summary-not-shown")).toBeNull();
  });

  it("are not spoken of when every statement is shown", async () => {
    await shown({ ...SUMMARY, statements_given: 1, not_shown: {}, dropped_statements: [] });
    expect(screen.queryByTestId("summary-dropped")).toBeNull();
  });

  it("are counted by reason where their pages are not known", async () => {
    await shown({ ...SUMMARY, dropped_statements: undefined });
    expect(screen.queryByTestId("summary-dropped")).toBeNull();
    expect(screen.getByTestId("summary-not-shown")).toHaveTextContent("1: it gave a number that its quoted words do not show");
  });

  it("are named also when there is no summary", async () => {
    await shown({ ...SUMMARY, status: "failed", error: "no_statement_shown", summary: null, sources: [], statements_shown: 0 });
    expect(screen.queryByTestId("summary-signer-box")).toBeNull();
    expect(screen.getAllByTestId("summary-dropped-line")).toHaveLength(2);
  });

  it("are said in words, with the envelope file where there are several", () => {
    expect(droppedTitle(1)).toBe("1 statement was left out");
    expect(droppedLine({ reason: "wording", pages: [{ page: 4, envelope_file: 2 }] })).toBe(
      "Envelope file 2, page 4: it used a word a summary may not use.",
    );
    expect(droppedLine({ reason: "a_new_code", pages: [] })).toBe("Page not known: another reason.");
  });
});
