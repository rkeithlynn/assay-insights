/** The Envelope summary page (owner, 2026-12-27), rendered (jsdom) with made-up data: what
 * an admin sees of a summary is exactly what a signer would be given, and everything else
 * stands outside the signer's box. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { EnvelopeSummaryOut, EnvelopeSummaryRecord } from "../api/client";
import { type Session, SessionContext } from "../session";
import { EnvelopeSummary } from "./EnvelopeSummary";

const DOC = "00000000-0000-4000-8000-0000000000d1";
const DOCUMENTS = {
  total: 2,
  documents: [
    { id: DOC, file_name: "made-up-note.pdf", received_at: "2026-11-03T15:00:00Z", status: "ready", page_count: 6 },
    { id: "00000000-0000-4000-8000-0000000000d2", file_name: "made-up-other.pdf", received_at: "2026-11-02T15:00:00Z", status: "ready", page_count: 2 },
  ],
};

const RECORD: EnvelopeSummaryRecord = {
  id: "00000000-0000-4000-8000-0000000000e1",
  requested_at: "2026-12-27T15:00:00Z",
  status: "complete",
  error: null,
  document: { id: DOC, file_name: "made-up-note.pdf", received_at: "2026-11-03T15:00:00Z" },
  pages: 6,
  statements_given: 4,
  statements_shown: 3,
  not_shown: { wording: 1 },
  by_topic: { parties: 1, payments: 2 },
  places_corrected: 1,
  wording_version: 1,
  model: "Made-up Small",
  requested_by: "ada@example.test",
  usage: { model: "Made-up Small", tokens_in: 3120, tokens_out: 4318, cost: "0.002718", duration_ms: 14400 },
};

const SUMMARY: EnvelopeSummaryOut = {
  ...RECORD,
  summary: {
    sections: [
      { topic: "parties", heading: "Who the documents name", statements: ["The borrower is Mia Testperson."] },
      {
        topic: "payments",
        heading: "What is paid, and when",
        statements: ["The borrower pays $462.71 each month.", "There are 48 monthly payments."],
      },
    ],
    disclaimer: "A made-up disclaimer the API sent.",
  },
  sources: [
    { topic: "parties", statement: 1, places: [{ page: 1, quote: "Borrower: Mia Testperson" }] },
    { topic: "payments", statement: 1, places: [{ page: 2, quote: "monthly payments of $462.71" }] },
    { topic: "payments", statement: 2, places: [{ page: 2, quote: "48 monthly payments" }] },
  ],
};

type Reply = Promise<{ data?: unknown; error?: unknown; response: { ok: boolean; status: number } }>;
const ok = (data: unknown): Reply => Promise.resolve({ data, response: { ok: true, status: 200 } });
const refused = (code: string, status = 409): Reply => Promise.resolve({ error: { detail: code }, response: { ok: false, status } });

function renderPage(made: () => Reply = () => ok(SUMMARY), earlier: EnvelopeSummaryRecord[] = []) {
  const listed = [...earlier];
  const get = vi.fn((path: string) => {
    if (path === "/api/documents") return ok(DOCUMENTS);
    if (path === "/api/summaries") return ok(listed);
    if (path === "/api/packages") return ok({ packages: [] });
    if (path === "/api/documents/{document_id}/pdf-url") return ok({ url: "https://files.example.test/made-up.pdf" });
    throw new Error(`unexpected request: ${path}`);
  });
  const post = vi.fn((path: string, options: { body: { document_id: string } }) => {
    if (path !== "/api/summaries" || !options.body.document_id) throw new Error(`unexpected request: ${path}`);
    return made();
  });
  const session = { api: { GET: get, POST: post }, me: { role: "tenant-admin" } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <EnvelopeSummary />
    </SessionContext.Provider>,
  );
  return { get, post };
}

const makeButton = () => within(screen.getByTestId("summary-make")).getByRole("button", { name: "Make the summary" });
const choose = async (name: string) => userEvent.click(await screen.findByRole("radio", { name: new RegExp(`^Choose ${name}`) }));

afterEach(() => {
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

describe("the Envelope summary page", () => {
  it("says that nothing is sent to a signer, and makes nothing until a document is chosen", async () => {
    const { post } = renderPage();
    expect(screen.getByRole("heading", { name: "Envelope summary" })).toBeInTheDocument();
    expect(screen.getByTestId("summary-not-delivered")).toHaveTextContent(
      "Nothing is sent to a signer. This page shows a tenant admin exactly what a signer would be given, so that it can be checked.",
    );
    await screen.findByRole("radio", { name: /^Choose made-up-note\.pdf/ });
    expect(makeButton()).toBeDisabled();
    expect(post).not.toHaveBeenCalled();
    expect(screen.queryByTestId("summary-signer-box")).toBeNull();
  });

  it("asks for a summary of the one chosen document", async () => {
    const { post } = renderPage();
    await choose("made-up-note\\.pdf");
    await userEvent.click(makeButton());
    await screen.findByTestId("summary-signer-box");
    expect(post).toHaveBeenCalledTimes(1);
    expect(post.mock.calls[0]?.[1]).toEqual({ body: { document_id: DOC } });
  });

  it("shows in the signer's box exactly what the API sent, and nothing else", async () => {
    renderPage();
    await choose("made-up-note\\.pdf");
    await userEvent.click(makeButton());
    const box = await screen.findByTestId("summary-signer-box");
    // Every character inside the box is the API's: each heading, each statement, the disclaimer.
    const sent = SUMMARY.summary ?? { sections: [], disclaimer: "" };
    const expected = sent.sections.map((s) => s.heading + s.statements.join("")).join("") + sent.disclaimer;
    expect(box.textContent).toBe(expected);
    expect(within(box).getAllByTestId("summary-statement").map((li) => li.textContent)).toEqual([
      "The borrower is Mia Testperson.",
      "The borrower pays $462.71 each month.",
      "There are 48 monthly payments.",
    ]);
    expect(within(box).getByTestId("summary-disclaimer")).toHaveTextContent("A made-up disclaimer the API sent.");
    // Nothing to press inside it, and no quote, count, model or cost.
    expect(within(box).queryByRole("button")).toBeNull();
    expect(within(box).queryByRole("link")).toBeNull();
    expect(box.textContent).not.toContain("Made-up Small");
    expect(box.textContent).not.toContain("Borrower: Mia Testperson");
  });

  it("shows where each statement comes from, the counts and the cost outside the box", async () => {
    renderPage();
    await choose("made-up-note\\.pdf");
    await userEvent.click(makeButton());
    const box = await screen.findByTestId("summary-signer-box");
    const sources = screen.getByTestId("summary-sources");
    const record = screen.getByTestId("summary-record");
    expect(box.contains(sources)).toBe(false);
    expect(box.contains(record)).toBe(false);
    expect(within(sources).getByText("For checking. A signer is not given this part.")).toBeInTheDocument();
    expect(within(sources).getAllByTestId("summary-quote").map((q) => q.textContent)).toEqual([
      "“Borrower: Mia Testperson”",
      "“monthly payments of $462.71”",
      "“48 monthly payments”",
    ]);
    expect(record).toHaveTextContent("The model gave 4 statements. 3 are shown.");
    expect(within(record).getByTestId("summary-not-shown")).toHaveTextContent("1: it used a word a summary may not use");
    expect(record).toHaveTextContent("1 statement named a page that does not hold its quoted words; the page that does is shown.");
    expect(within(record).getByTestId("summary-usage")).toHaveTextContent(
      "Made-up Small · 3,120 tokens in · 4,318 tokens out · $0.0027 · 14.4 s",
    );
    expect(screen.getByText("The words of a summary are not kept. To read this one again, make it again.")).toBeInTheDocument();
  });

  it("opens the PDF at a source's page", async () => {
    const opened = vi.fn();
    vi.stubGlobal("open", opened);
    renderPage();
    await choose("made-up-note\\.pdf");
    await userEvent.click(makeButton());
    const sources = await screen.findByTestId("summary-sources");
    const [first] = within(sources).getAllByRole("button", { name: "Page 2" });
    if (!first) throw new Error("no source on page 2");
    await userEvent.click(first);
    await waitFor(() => expect(opened).toHaveBeenCalledWith("https://files.example.test/made-up.pdf#page=2", "_blank", "noopener,noreferrer"));
  });

  it("puts a statement in as text, never as markup", async () => {
    const hostile: EnvelopeSummaryOut = {
      ...SUMMARY,
      summary: {
        sections: [{ topic: "other", heading: "Other things the documents say", statements: ['<img src=x onerror="alert(1)"> **bold**'] }],
        disclaimer: "<b>d</b>",
      },
      sources: [],
    };
    renderPage(() => ok(hostile));
    await choose("made-up-note\\.pdf");
    await userEvent.click(makeButton());
    const box = await screen.findByTestId("summary-signer-box");
    expect(box.querySelector("img")).toBeNull();
    expect(box.querySelector("b")).toBeNull();
    expect(within(box).getByTestId("summary-statement").textContent).toBe('<img src=x onerror="alert(1)"> **bold**');
  });

  it("shows no box at all when no summary could be made", async () => {
    const failed: EnvelopeSummaryOut = {
      ...RECORD,
      status: "failed",
      error: "no_statement_shown",
      statements_given: 2,
      statements_shown: 0,
      not_shown: { not_grounded: 2 },
      places_corrected: 0,
      summary: null,
      sources: [],
    };
    renderPage(() => ok(failed));
    await choose("made-up-note\\.pdf");
    await userEvent.click(makeButton());
    expect(await screen.findByTestId("summary-failed")).toHaveTextContent(
      "There is no summary: no statement the model gave could be found in the document on the page it named. Nothing is shown in its place.",
    );
    expect(screen.queryByTestId("summary-signer-box")).toBeNull();
    expect(screen.queryByTestId("summary-sources")).toBeNull();
    expect(screen.getByTestId("summary-record")).toHaveTextContent("The model gave 2 statements. 0 are shown.");
  });

  it("says when no summary model is selected", async () => {
    renderPage(() => refused("summary_model_not_selected"));
    await choose("made-up-note\\.pdf");
    await userEvent.click(makeButton());
    expect(await screen.findByTestId("summary-run-error")).toHaveTextContent(
      "No summary model is selected for your organization. Choose one under Settings, Models.",
    );
    expect(screen.queryByTestId("summary-signer-box")).toBeNull();
  });

  it("lists the earlier summaries of stored documents as counts, with nothing to open", async () => {
    renderPage(undefined, [RECORD, { ...RECORD, id: "00000000-0000-4000-8000-0000000000e2", status: "failed", statements_shown: 0 }]);
    const earlier = await screen.findByTestId("summary-earlier");
    await within(earlier).findByText("Not made");
    expect(within(earlier).getAllByText("made-up-note.pdf")).toHaveLength(2);
    expect(within(earlier).getByText("Complete")).toBeInTheDocument();
    expect(within(earlier).getAllByText("Made-up Small")).toHaveLength(2);
    expect(within(earlier).queryByRole("button")).toBeNull();
    expect(screen.getByText(/Of a stored document's only the counts are kept\.$/)).toBeInTheDocument();
  });

  it("has no control that sends, shares or exports", async () => {
    renderPage();
    await choose("made-up-note\\.pdf");
    await userEvent.click(makeButton());
    await screen.findByTestId("summary-signer-box");
    for (const button of screen.getAllByRole("button")) {
      expect(button.textContent).not.toMatch(/send|share|export|download|email|copy/i);
    }
  });
});
