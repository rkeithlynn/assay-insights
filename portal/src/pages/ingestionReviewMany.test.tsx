/** "Mark reviewed" for several documents (owner, 2026-12-03).
 *
 * A tenant admin selects documents in Ingestion history and marks those that need review, in
 * one request. The confirmation says how many will be marked, how many are skipped, and each
 * reason involved with its count, in the panel's words. A document whose PDF was changed
 * after it was digitally signed is never marked here: it is named. The request carries each
 * document's attempt, and the result says what was marked and what was skipped, by cause.
 * Rendered (jsdom). Every name here is made up. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DocumentRow } from "../api/client";
import { type Session, SessionContext } from "../session";
import { Ingestion } from "./Ingestion";
import { applyRange } from "./testRange";
import {
  humanise,
  REASON_OPTIONS,
  REVIEW_CHECK_TEXT,
  REVIEW_REASONS,
  REVIEW_REFUSED_TEXT,
  reviewOutcome,
  reviewOutcomeIsMixed,
  reviewOutcomeLines,
  reviewPlan,
  reviewPlanLines,
  reviewReasonLine,
  reviewText,
  reviewTitle,
} from "./ingestionFormat";

const ID = (n: number) => `3f2d2180-2e99-4991-8cee-0000000000${String(n).padStart(2, "0")}`;

function row(n: number, over: Partial<DocumentRow> = {}): DocumentRow {
  return {
    id: ID(n),
    received_at: "2026-12-03T16:20:00Z",
    batch_id: "cfd08356-aac4-4dfe-a3f5-0000000003b1",
    batch_name: "Weekly upload",
    file_name: `document-${n}.pdf`,
    page_count: 3,
    size_bytes: 2048,
    has_companion: false,
    status: "needs_review",
    error_code: null,
    forms_found: 1,
    completed_at: "2026-12-03T16:21:00Z",
    duration_seconds: 60,
    uploaded_by: "Ada Lovelace",
    attempt: 1,
    review: ["ungrounded_value"],
    ...over,
  };
}

const ROWS: DocumentRow[] = [
  row(1, { review: ["ungrounded_value", "pages_unread"] }),
  row(2, { attempt: 3, review: ["ungrounded_value"] }),
  row(3, { status: "ready", review: [] }),
  row(4, { review: ["signature_modified", "ungrounded_value"], file_name: "changed-after-signing.pdf" }),
  row(5, { status: "failed", review: [] }),
];

function rowAt(index: number): DocumentRow {
  const found = ROWS[index];
  if (!found) throw new Error(`no row ${index}`);
  return found;
}

describe("what would be marked, before anything is sent", () => {
  it("marks what needs review, skips what does not, and never marks a changed PDF here", () => {
    const plan = reviewPlan(ROWS);
    expect(plan.mark).toEqual([
      { id: ID(1), attempt: 1 },
      { id: ID(2), attempt: 3 },
    ]);
    expect(plan.skipped).toBe(2);
    expect(plan.refused).toEqual(["changed-after-signing.pdf"]);
    // Each reason among the documents to be marked, with its count, the most common first.
    expect(plan.reasons).toEqual([
      { code: "ungrounded_value", text: "Some values were not found on the page they were read from", count: 2 },
      { code: "pages_unread", text: "Some pages could not be read", count: 1 },
    ]);
  });

  it("says it in these words", () => {
    const plan = reviewPlan(ROWS);
    expect(reviewTitle(plan)).toBe("Mark 2 documents as reviewed?");
    expect(reviewPlanLines(plan)).toEqual([
      "2 documents will be marked as reviewed and become Ready.",
      "2 selected documents do not need review and will be skipped.",
    ]);
    expect(plan.reasons.map(reviewReasonLine)).toEqual([
      "Some values were not found on the page they were read from: 2 documents",
      "Some pages could not be read: 1 document",
    ]);
    expect(REVIEW_REFUSED_TEXT).toBe(
      "Not marked here: the PDF was changed after it was digitally signed. Open each of these documents and mark it in its own panel.",
    );
    expect(REVIEW_CHECK_TEXT).toBe("Check each document against its PDF before you mark it.");
    const one = reviewPlan([rowAt(0), rowAt(2)]);
    expect(reviewTitle(one)).toBe("Mark this document as reviewed?");
    expect(reviewPlanLines(one)).toEqual([
      "1 document will be marked as reviewed and becomes Ready.",
      "1 selected document does not need review and will be skipped.",
    ]);
    const none = reviewPlan([rowAt(3)]);
    expect(reviewTitle(none)).toBe("No selected document can be marked here");
    expect(reviewPlanLines(none)).toEqual([]);
  });

  it("counts a reason once a document, and a document with no recorded reason still counts", () => {
    const plan = reviewPlan([row(1, { review: ["no_text", "no_text"] }), row(2, { review: undefined })]);
    expect(plan.mark).toHaveLength(2);
    expect(plan.reasons).toEqual([{ code: "no_text", text: reviewText("no_text"), count: 1 }]);
  });
});

describe("what was marked and what was skipped, by cause", () => {
  const none = { marked: 0, not_needs_review: 0, attempt_changed: 0, signature_modified: 0, not_found: 0 };

  it("adds what the screen itself skipped and did not send to what the API answered", () => {
    const plan = reviewPlan(ROWS);
    expect(reviewOutcome({ ...none, marked: 1, attempt_changed: 1 }, plan)).toEqual({
      marked: 1,
      not_needs_review: 2,
      attempt_changed: 1,
      signature_modified: 1,
      not_found: 0,
    });
  });

  it("says each cause in these words", () => {
    expect(reviewOutcomeLines({ ...none, marked: 3 })).toEqual(["3 documents were marked as reviewed."]);
    expect(reviewOutcomeLines({ ...none, marked: 1 })).toEqual(["1 document was marked as reviewed."]);
    expect(reviewOutcomeLines({ marked: 2, not_needs_review: 1, attempt_changed: 1, signature_modified: 1, not_found: 1 })).toEqual([
      "2 documents were marked as reviewed.",
      "Skipped: 1 document did not need review.",
      "Skipped: 1 document was processed again after this list was loaded. Look at it again before marking.",
      "Not marked: 1 document has a PDF that was changed after it was digitally signed. Mark it in its own panel.",
      "Not found: 1 document.",
    ]);
    expect(reviewOutcomeLines({ marked: 0, not_needs_review: 2, attempt_changed: 3, signature_modified: 2, not_found: 0 })).toEqual([
      "No document was marked as reviewed.",
      "Skipped: 2 documents did not need review.",
      "Skipped: 3 documents were processed again after this list was loaded. Look at them again before marking.",
      "Not marked: 2 documents have a PDF that was changed after it was digitally signed. Mark each in its own panel.",
    ]);
  });

  it("is a plain success only when everything asked for was marked or simply did not need it", () => {
    expect(reviewOutcomeIsMixed({ ...none, marked: 2 })).toBe(false);
    expect(reviewOutcomeIsMixed({ ...none, marked: 2, not_needs_review: 1 })).toBe(false);
    expect(reviewOutcomeIsMixed({ ...none, marked: 2, attempt_changed: 1 })).toBe(true);
    expect(reviewOutcomeIsMixed({ ...none, marked: 2, signature_modified: 1 })).toBe(true);
    expect(reviewOutcomeIsMixed({ ...none, not_needs_review: 1 })).toBe(true);
  });
});

describe("the Reason for review filter", () => {
  it("offers every reason in the panel's words, never a stored code, and no note", () => {
    expect(REASON_OPTIONS[0]).toEqual({ value: "", label: "Any reason" });
    expect(REASON_OPTIONS).toHaveLength(REVIEW_REASONS.length + 1);
    for (const code of REVIEW_REASONS) {
      // Its own wording, not the fallback made from the code.
      expect(reviewText(code)).not.toBe(humanise(code));
      expect(REASON_OPTIONS.find((o) => o.value === code)?.label).toBe(reviewText(code));
    }
    // A note never makes a document need review, so none is offered.
    for (const note of ["low_confidence", "empty_form", "value_as_written", "date_order_unclear", "grounded_loosely", "parts_disagreed"]) {
      expect(REVIEW_REASONS).not.toContain(note);
    }
    expect(new Set(REVIEW_REASONS).size).toBe(REVIEW_REASONS.length);
  });
});

interface Options {
  body?: unknown;
  params?: { query?: Record<string, unknown> };
}

function renderPage(role: "tenant-admin" | "tenant-user", answer?: () => Promise<unknown>) {
  const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });
  const get = vi.fn<(path: string, options?: Options) => Promise<unknown>>((path) => {
    if (path === "/api/batches") return ok({ batches: [] });
    if (path === "/api/documents") return ok({ documents: ROWS, total: ROWS.length, page: 1, page_size: 50, start: "", end: "" });
    throw new Error(`unexpected request: ${path}`);
  });
  const post = vi.fn<(path: string, options?: Options) => Promise<unknown>>((path) => {
    if (path === "/api/documents/reviewed" && answer) return answer();
    throw new Error(`unexpected request: ${path}`);
  });
  const session = { api: { GET: get, POST: post }, me: { role } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <MemoryRouter initialEntries={["/ingestion"]}>
        <Ingestion />
      </MemoryRouter>
    </SessionContext.Provider>,
  );
  applyRange();
  return { get, post };
}

async function select(names: string[]): Promise<void> {
  const table = await screen.findByRole("table");
  for (const name of names) await userEvent.click(within(table).getByRole("checkbox", { name: `Select ${name}` }));
}

afterEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe("Mark reviewed, on the page", () => {
  it("is beside Process again for a tenant admin, and waits for a document that needs review", async () => {
    renderPage("tenant-admin");
    const button = await screen.findByRole("button", { name: "Mark reviewed" });
    expect(screen.getByRole("button", { name: "Process again" })).toBeTruthy();
    expect(button.hasAttribute("disabled") || button.getAttribute("aria-disabled") === "true").toBe(true);
    await select(["document-3.pdf"]); // Ready: nothing to mark
    expect(button.hasAttribute("disabled") || button.getAttribute("aria-disabled") === "true").toBe(true);
    await select(["document-1.pdf"]);
    await waitFor(() => expect(button.hasAttribute("disabled") || button.getAttribute("aria-disabled") === "true").toBe(false));
  });

  it("is not there for a tenant user", async () => {
    renderPage("tenant-user");
    await screen.findByRole("table");
    expect(screen.queryByRole("button", { name: "Mark reviewed" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Process again" })).toBeNull();
  });

  it("says what it will do, sends each document with its attempt, and shows what happened", async () => {
    const answer = vi.fn(() =>
      Promise.resolve({
        data: {
          documents: [
            { id: ID(1), result: "marked" },
            { id: ID(2), result: "attempt_changed" },
          ],
          counts: { marked: 1, not_needs_review: 0, attempt_changed: 1, signature_modified: 0, not_found: 0 },
        },
        response: { ok: true, status: 200 },
      }),
    );
    const { post } = renderPage("tenant-admin", answer);
    await select(["document-1.pdf", "document-2.pdf", "document-3.pdf", "changed-after-signing.pdf"]);
    await userEvent.click(screen.getByRole("button", { name: "Mark reviewed" }));

    const dialog = (await screen.findByText("Mark 2 documents as reviewed?")).closest<HTMLElement>('[role="dialog"]');
    if (!dialog) throw new Error("no confirmation dialog");
    expect(within(dialog).getAllByTestId("review-plan-line").map((e) => e.textContent)).toEqual([
      "2 documents will be marked as reviewed and become Ready.",
      "1 selected document does not need review and will be skipped.",
    ]);
    expect(within(within(dialog).getByTestId("review-plan-reasons")).getAllByRole("listitem").map((e) => e.textContent)).toEqual([
      "Some values were not found on the page they were read from: 2 documents",
      "Some pages could not be read: 1 document",
    ]);
    // The changed PDF is named, and is not among what will be sent.
    expect(dialog.textContent).toContain(REVIEW_REFUSED_TEXT);
    expect(within(within(dialog).getByTestId("review-plan-refused")).getAllByRole("listitem").map((e) => e.textContent)).toEqual([
      "changed-after-signing.pdf",
    ]);
    // No stored code is shown.
    expect(dialog.textContent).not.toMatch(/ungrounded_value|pages_unread|signature_modified/);
    expect(post).not.toHaveBeenCalled();

    await userEvent.click(within(dialog).getByRole("button", { name: "Mark reviewed" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0]).toEqual([
      "/api/documents/reviewed",
      {
        body: {
          documents: [
            { id: ID(1), attempt: 1 },
            { id: ID(2), attempt: 3 },
          ],
        },
      },
    ]);
    await waitFor(() =>
      expect(screen.getAllByTestId("review-result-line").map((e) => e.textContent)).toEqual([
        "1 document was marked as reviewed.",
        "Skipped: 1 document did not need review.",
        "Skipped: 1 document was processed again after this list was loaded. Look at it again before marking.",
        "Not marked: 1 document has a PDF that was changed after it was digitally signed. Mark it in its own panel.",
      ]),
    );
  });

  it("sends nothing when only a changed PDF is selected, and says where to mark it", async () => {
    const { post } = renderPage("tenant-admin");
    await select(["changed-after-signing.pdf"]);
    await userEvent.click(screen.getByRole("button", { name: "Mark reviewed" }));
    const dialog = (await screen.findByText("No selected document can be marked here")).closest<HTMLElement>('[role="dialog"]');
    if (!dialog) throw new Error("no confirmation dialog");
    expect(dialog.textContent).toContain(REVIEW_REFUSED_TEXT);
    await userEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(post).not.toHaveBeenCalled();
  });

  it("asks the list for a reason when one is chosen", async () => {
    const { get } = renderPage("tenant-admin");
    await screen.findByRole("table");
    const before = get.mock.calls.filter(([path]) => path === "/api/documents").length;
    const first = get.mock.calls.find(([path]) => path === "/api/documents");
    expect(first?.[1]?.params?.query?.reason).toBeUndefined();
    await userEvent.click(screen.getByRole("button", { name: /Reason for review/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Some pages could not be read" }));
    await userEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(get.mock.calls.filter(([path]) => path === "/api/documents").length).toBeGreaterThan(before));
    const last = get.mock.calls.filter(([path]) => path === "/api/documents").at(-1);
    expect(last?.[1]?.params?.query?.reason).toBe("pages_unread");
  });
});
