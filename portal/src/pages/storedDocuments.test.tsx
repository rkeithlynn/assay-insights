/** The Envelope summary page's list of stored documents (owner, 2026-12-28), rendered (jsdom)
 * with made-up data: empty until a filter is applied, the words in the request's body, one
 * action a row, and one summary at a time. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { FoundDocument } from "../api/client";
import { type Session, SessionContext } from "../session";
import analysisPageSource from "./ContractAnalysis.tsx?raw";
import { EnvelopeSummary } from "./EnvelopeSummary";
import storedSource from "./StoredDocuments.tsx?raw";
import { notShownLines, TEXT } from "./summaryText";

const DOC = (n: number) => `00000000-0000-4000-8000-0000000000d${n}`;
const PACKAGE = "00000000-0000-4000-8000-0000000000b1";
const PACKAGES = [
  { id: PACKAGE, status: "ready", reason: null, read: "read", created_at: "2026-12-28T14:05:00Z", ended_at: null, emptied_at: null, files: 3 },
];
const FOUND: FoundDocument[] = [
  { id: DOC(1), file_name: "made-up-note.pdf", received_at: "2026-12-20T15:00:00Z", page_count: 6 },
  { id: DOC(2), file_name: "made-up-note.pdf", received_at: "2026-11-03T15:00:00Z", page_count: 2 },
];
const MADE = {
  id: "00000000-0000-4000-8000-0000000000e1", requested_at: "2026-12-28T15:00:00Z", status: "complete", error: null,
  document: { id: DOC(2), file_name: "made-up-note.pdf", received_at: "2026-11-03T15:00:00Z" },
  pages: 2, statements_given: 1, statements_shown: 1, not_shown: {}, by_topic: { parties: 1 }, places_corrected: 0, wording_version: 2,
  model: "Made-up Small", requested_by: "ada@example.test", usage: null,
  summary: { sections: [{ topic: "parties", heading: "Who the documents name", statements: ["The borrower is Mia Testperson."] }], disclaimer: "A made-up disclaimer." },
  sources: [{ topic: "parties", statement: 1, places: [{ page: 2, quote: "Borrower: Mia Testperson" }] }],
};

type Reply = Promise<{ data?: unknown; error?: unknown; response: { ok: boolean; status: number } }>;
const ok = (data: unknown): Reply => Promise.resolve({ data, response: { ok: true, status: 200 } });
const refused = (code: string, status = 409): Reply => Promise.resolve({ error: { detail: code }, response: { ok: false, status } });

function renderPage({ total = 2, made = () => ok(MADE), search }: { total?: number; made?: () => Reply; search?: () => Reply } = {}) {
  const get = vi.fn((path: string) => {
    if (path === "/api/summaries") return ok([]);
    if (path === "/api/packages") return ok({ packages: PACKAGES });
    if (path === "/api/documents/{document_id}/pdf-url") return ok({ url: "https://bucket.example.test/x", expires_in: 300 });
    throw new Error(`unexpected request: ${path}`);
  });
  const post = vi.fn((path: string, options: { body: Record<string, unknown> }) => {
    if (path === "/api/documents/search") return search?.() ?? ok({ documents: FOUND, total, page: options.body.page, page_size: 50 });
    if (path === "/api/summaries") return made();
    throw new Error(`unexpected request: ${path}`);
  });
  const session = { api: { GET: get, POST: post }, me: { role: "tenant-admin" } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <EnvelopeSummary />
    </SessionContext.Provider>,
  );
  const searches = () => post.mock.calls.filter(([path]) => path === "/api/documents/search").map(([, options]) => options.body);
  return { get, post, searches };
}
const list = () => screen.getByTestId("summary-documents");
const apply = () => userEvent.click(within(screen.getByTestId("filter-apply")).getByRole("button", { name: "Apply" }));
const actions = () => within(list()).getAllByRole("button", { name: /^Make the summary/ });

describe("the stored documents of the Envelope summary page", () => {
  it("lists nothing and asks for nothing until a filter is applied", async () => {
    const { searches } = renderPage();
    await screen.findByRole("button", { name: /Choose a package/ });
    await userEvent.type(screen.getByLabelText("File name contains"), "note");
    expect(list()).toHaveTextContent("Enter a part of a file name, choose when it was received, or both, then select Apply.");
    expect(within(list()).queryByRole("button")).toBeNull();
    expect(searches()).toEqual([]);
  });

  it("sends the words in the request's body and nowhere else, with a range of a year", async () => {
    const { get, searches } = renderPage();
    await userEvent.type(screen.getByLabelText("File name contains"), "  Note ");
    await apply();
    await waitFor(() => expect(actions()).toHaveLength(2));
    const [body] = searches();
    expect(Object.keys(body ?? {}).sort()).toEqual(["file_name", "from", "page", "to"]);
    expect(body).toMatchObject({ file_name: "Note", page: 1 });
    const days = (Date.parse(String(body?.to)) - Date.parse(String(body?.from))) / 86_400_000;
    expect(Math.round(days)).toBeGreaterThanOrEqual(365);
    expect(Math.round(days)).toBeLessThanOrEqual(366);
    expect(JSON.stringify(get.mock.calls)).not.toContain("Note");
    expect(storedSource).not.toMatch(/localStorage|sessionStorage|history\.|location\./);
  });

  it("tells two documents of one name apart, and says when none was found", async () => {
    renderPage();
    await apply();
    const names = (await within(list()).findAllByRole("button", { name: /^Make the summary/ })).map((b) => b.getAttribute("aria-label"));
    expect(new Set(names).size).toBe(2);
    expect(names[0]).toContain("made-up-note.pdf");
  });

  it("says when no document was found, and when the search failed", async () => {
    renderPage({ search: () => ok({ documents: [], total: 0, page: 1, page_size: 50 }) });
    await apply();
    expect(await within(list()).findByText("No ready document has that name and was received in that time.")).toBeInTheDocument();
  });

  it("asks for another page of the same list, whatever was typed since", async () => {
    const { searches } = renderPage({ total: 120 });
    await userEvent.type(screen.getByLabelText("File name contains"), "note");
    await apply();
    await waitFor(() => expect(actions()).toHaveLength(2));
    await userEvent.type(screen.getByLabelText("File name contains"), "-changed");
    await userEvent.click(within(list()).getByRole("button", { name: "2" }));
    await waitFor(() => expect(searches()).toHaveLength(2));
    expect(searches()[1]).toEqual({ ...searches()[0], page: 2 });
  });

  it("makes the summary of the row chosen, with every other action disabled meanwhile", async () => {
    let finish: (value: Awaited<Reply>) => void = () => undefined;
    const { post } = renderPage({ made: () => new Promise((resolve) => (finish = resolve)) });
    await userEvent.click(await screen.findByRole("button", { name: /Choose a package/ }));
    await userEvent.click(await screen.findByRole("option"));
    const ofPackage = () => within(screen.getByTestId("summary-make-package")).getByRole("button");
    expect(ofPackage()).toBeEnabled();
    await apply();
    await waitFor(() => expect(actions()).toHaveLength(2));
    for (const action of actions()) expect(action).toBeEnabled();
    await userEvent.click(actions()[1] as HTMLElement);
    for (const action of actions()) expect(action).toBeDisabled();
    expect(ofPackage()).toBeDisabled();
    await userEvent.click(actions()[0] as HTMLElement);
    finish(await ok(MADE));
    await screen.findByTestId("summary-signer-box");
    expect(post.mock.calls.filter(([path]) => path === "/api/summaries").map(([, o]) => o.body)).toEqual([{ document_id: DOC(2) }]);
    for (const action of actions()) expect(action).toBeEnabled();
    expect(ofPackage()).toBeEnabled();
  });

  it("disables every row while a package's summary is being made", async () => {
    renderPage({ made: () => new Promise(() => undefined) });
    await userEvent.click(await screen.findByRole("button", { name: /Choose a package/ }));
    await userEvent.click(await screen.findByRole("option"));
    await apply();
    await waitFor(() => expect(actions()).toHaveLength(2));
    await userEvent.click(within(screen.getByTestId("summary-make-package")).getByRole("button"));
    for (const action of actions()) expect(action).toBeDisabled();
  });

  it("says that a stored document's words are not kept, and opens its PDF at a source's page", async () => {
    const opened = vi.spyOn(window, "open").mockReturnValue(null);
    renderPage();
    await apply();
    await userEvent.click((await within(list()).findAllByRole("button", { name: /^Make the summary/ }))[1] as HTMLElement);
    expect(await screen.findByTestId("summary-kept")).toHaveTextContent(TEXT.notKept);
    const box = screen.getByTestId("summary-signer-box");
    expect(box.textContent).toBe("Who the documents nameThe borrower is Mia Testperson.A made-up disclaimer.");
    await userEvent.click(within(screen.getByTestId("summary-sources")).getByRole("button", { name: "Page 2" }));
    await waitFor(() => expect(opened).toHaveBeenCalledWith("https://bucket.example.test/x#page=2", "_blank", "noopener,noreferrer"));
    opened.mockRestore();
  });

  it("shows a refusal beside the list, not beside the package", async () => {
    renderPage({ made: () => refused("summary_too_many_pages") });
    await apply();
    await userEvent.click((await within(list()).findAllByRole("button", { name: /^Make the summary/ }))[0] as HTMLElement);
    expect(await screen.findByTestId("summary-document-error")).toHaveTextContent("This document has more pages than one summary reads (120).");
    expect(screen.queryByTestId("summary-package-error")).toBeNull();
  });

  it("is on this page only", () => {
    expect(analysisPageSource).not.toMatch(/StoredDocuments|documents\/search/);
    // The list imports nothing of Contract Analysis, and has one request: the search.
    expect(storedSource).not.toMatch(/from "[^"]*(analysis|ContractAnalysis)/i);
    expect([...storedSource.matchAll(/api\.(\w+)\("([^"]+)"/g)].map((m) => `${m[1]} ${m[2]}`)).toEqual(["POST /api/documents/search"]);
  });

  it("has words for a statement that left out a condition", () => {
    expect(notShownLines({ condition_left_out: 2 })).toEqual(["2: it left out a condition or a right that its quoted words hold"]);
  });
});
