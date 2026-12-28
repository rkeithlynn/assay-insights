/** The Contract Analysis page (owner, 2026-12-25), rendered (jsdom): the fixed sentence, the
 * picker of ready documents, the model, a run and its refusals, a result with its findings
 * as text, what it cost for a tenant admin only, and earlier analyses. Made-up documents. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AnalysisModels, AnalysisOut, AnalysisSummary, DocumentRow, PackageSummary } from "../api/client";
import { type Session, SessionContext } from "../session";
import { AnalysisResult, ContractAnalysis } from "./ContractAnalysis";
import { DISCLAIMER, heldText, ownWords, STATE_TEXT, TEXT } from "./analysisText";

const DOC = (n: number) => `3f2d2180-2e99-4991-8cee-0000000000${String(n).padStart(2, "0")}`;
const ANALYSIS = "7c1f0a52-3b9d-4e6a-8f21-0000000000a1";
const HAIKU = "00000000-0000-4000-8000-00000000c001";
const SONNET = "00000000-0000-4000-8000-00000000c002";
const HOSTILE = '<b>bold</b> and **stars** <img src=x onerror="alert(1)"> [a link](https://example.test)';

function row(n: number, name: string, overrides: Partial<DocumentRow> = {}): DocumentRow {
  return {
    id: DOC(n),
    received_at: `2026-12-${String(n).padStart(2, "0")}T12:00:00Z`,
    batch_id: "cfd08356-aac4-4dfe-a3f5-0000000004c1",
    batch_name: "Made-up batch",
    file_name: name,
    page_count: 3,
    size_bytes: 4096,
    has_companion: false,
    status: "ready",
    error_code: null,
    forms_found: 0,
    completed_at: null,
    duration_seconds: null,
    uploaded_by: "Ada Lovelace",
    attempt: 1,
    review: [],
    ...overrides,
  };
}

const ROWS = [row(1, "made-up-note.pdf"), row(2, "made-up-paystub.pdf"), row(3, "made-up-waiting.pdf", { status: "needs_review" })];
const MODELS: AnalysisModels = {
  models: [
    { id: HAIKU, name: "Made-up Small" },
    { id: SONNET, name: "Made-up Large" },
  ],
  default: HAIKU,
};

function result(overrides: Partial<AnalysisOut> = {}): AnalysisOut {
  return {
    id: ANALYSIS,
    requested_at: "2026-12-25T14:05:00Z",
    requested_by: null,
    status: "complete",
    error: null,
    documents: 2,
    findings: 3,
    document_list: [
      { seq: 1, document_id: DOC(1), file_name: "made-up-note.pdf", received_at: "2026-12-01T12:00:00Z" },
      { seq: 2, document_id: DOC(2), file_name: "made-up-paystub.pdf", received_at: "2026-12-02T12:00:00Z" },
    ],
    finding_list: [
      {
        seq: 1,
        code: "amount_differs",
        subject: "loan_amount",
        kind: "conflict",
        source: "code",
        statement: "The loan amount is 25,000.00 in one document and 52,000.00 in another.",
        places: [
          { document: 1, page: 1, quote: "Loan amount: $25,000.00" },
          { document: 2, page: 3, quote: "Amount financed $52,000.00" },
        ],
      },
      {
        seq: 2,
        code: "model_conflict",
        subject: "employer",
        kind: "conflict",
        source: "model",
        statement: HOSTILE,
        places: [
          { document: 1, page: 2, quote: "Employer: Example Employer, Inc." },
          { document: 2, page: 1, quote: HOSTILE },
        ],
      },
      {
        seq: 3,
        code: "model_concern",
        subject: "account",
        kind: "concern",
        source: "model",
        statement: "The deposit account is given with its last four digits only.",
        places: [{ document: 2, page: 1, quote: "Deposit account •••• 9917" }],
      },
    ],
    findings_code: 1,
    findings_model: 2,
    not_shown: { not_grounded: 2, wording: 1 },
    checks_run: 9,
    check_version: 1,
    model_answered: true,
    disclaimer: DISCLAIMER,
    usage: null,
    ...overrides,
  };
}

const USAGE = { model: "Made-up Small", tokens_in: 12480, tokens_out: 914, cost: "0.021491", duration_ms: 8420 };
const SUMMARY: AnalysisSummary = {
  id: ANALYSIS,
  requested_at: "2026-12-24T09:30:00Z",
  status: "complete",
  error: null,
  documents: 2,
  findings: 3,
  requested_by: null,
};

interface Options {
  params?: { path?: { document_id?: string; analysis_id?: string }; query?: Record<string, unknown> };
  body?: unknown;
}
type Reply = Promise<{ data?: unknown; error?: unknown; response: { ok: boolean; status: number } }>;
const ok = (data: unknown): Reply => Promise.resolve({ data, response: { ok: true, status: 200 } });
const refused = (status: number, detail: string): Reply => Promise.resolve({ error: { detail }, response: { ok: false, status } });

function renderPage({
  role = "tenant-admin",
  entry = "/analysis",
  rows = ROWS,
  models = MODELS,
  earlier = [] as AnalysisSummary[],
  answer = () => ok(result({ usage: role === "tenant-admin" ? USAGE : null })),
  stored = result(),
  packages = [],
}: {
  role?: string;
  entry?: string;
  rows?: DocumentRow[];
  models?: AnalysisModels;
  earlier?: AnalysisSummary[];
  answer?: (options?: Options) => Reply;
  stored?: AnalysisOut;
  packages?: PackageSummary[];
} = {}) {
  const get = vi.fn<(path: string, options?: Options) => Reply>((path, options) => {
    if (path === "/api/documents") return ok({ documents: rows, total: rows.length, page: 1, page_size: 50, start: "", end: "" });
    if (path === "/api/documents/{document_id}") {
      const id = options?.params?.path?.document_id;
      if (id === DOC(40)) return ok({ ...row(40, "made-up-older.pdf"), received_at: "2026-10-05T12:00:00Z" });
      return refused(404, "document_not_found");
    }
    if (path === "/api/documents/{document_id}/pdf-url") return ok({ url: "https://files.example.test/made-up.pdf", expires_in: 300 });
    if (path === "/api/analysis/models") return ok(models);
    if (path === "/api/analyses") return ok(earlier);
    if (path === "/api/analyses/{analysis_id}") return ok(stored);
    if (path === "/api/packages") return ok({ packages });
    throw new Error(`unexpected request: ${path}`);
  });
  const post = vi.fn<(path: string, options?: Options) => Reply>((path, options) => {
    if (path === "/api/analyses") return answer(options);
    throw new Error(`unexpected request: ${path}`);
  });
  const session = { api: { GET: get, POST: post }, me: { role } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <MemoryRouter initialEntries={[entry]}>
        <ContractAnalysis />
      </MemoryRouter>
    </SessionContext.Provider>,
  );
  return { get, post };
}

const chooser = (name: string) => screen.findByRole("checkbox", { name: new RegExp(`^Choose ${name.replace(".", "\\.")},`) });
const runButton = () => screen.getByRole("button", { name: "Run analysis" });
const chosenNames = () => within(screen.getByTestId("analysis-chosen")).queryAllByText(/\.pdf$/).map((el) => el.textContent);

afterEach(() => {
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

describe("a result", () => {
  it("shows a statement and a quote as text: no markup and no markdown is read", () => {
    const { container } = render(<AnalysisResult result={result()} onOpen={() => undefined} />);
    expect(container.querySelector("b, strong, em, img, a[href], script")).toBeNull();
    const statements = [...container.querySelectorAll('[data-testid="analysis-statement"]')].map((el) => el.textContent);
    expect(statements).toContain(HOSTILE);
    const quotes = [...container.querySelectorAll('[data-testid="analysis-quote"]')].map((el) => el.textContent);
    expect(quotes).toContain(`\u201c${HOSTILE}\u201d`);
    // A masked number is shown as it came: its last four digits.
    expect(quotes).toContain("\u201cDeposit account •••• 9917\u201d");
  });

  it("lists the documents by number, then conflicts and concerns, each finding with its places and who made it", () => {
    render(<AnalysisResult result={result()} onOpen={() => undefined} />);
    const documents = within(screen.getByTestId("analysis-documents")).getAllByRole("listitem");
    expect(documents.map((li) => li.textContent)).toEqual([
      expect.stringMatching(/^made-up-note\.pdf \(received .*2026\)$/),
      expect.stringMatching(/^made-up-paystub\.pdf \(received .*2026\)$/),
    ]);
    const conflicts = within(screen.getByTestId("analysis-conflicts"));
    expect(conflicts.getByText("Conflicts")).toBeInTheDocument();
    expect(conflicts.getAllByTestId("analysis-finding")).toHaveLength(2);
    const concerns = within(screen.getByTestId("analysis-concerns"));
    expect(concerns.getByText("Concerns")).toBeInTheDocument();
    expect(concerns.getAllByTestId("analysis-finding")).toHaveLength(1);
    const first = within(conflicts.getAllByTestId("analysis-finding")[0] as HTMLElement);
    expect(first.getByText("The loan amount is 25,000.00 in one document and 52,000.00 in another.")).toBeInTheDocument();
    expect(first.getByRole("button", { name: /^made-up-note\.pdf \(received .*2026\), page 1$/ })).toBeInTheDocument();
    expect(first.getByRole("button", { name: /^made-up-paystub\.pdf \(received .*2026\), page 3$/ })).toBeInTheDocument();
    expect(first.getByText("\u201cLoan amount: $25,000.00\u201d")).toBeInTheDocument();
    expect(first.getByTestId("analysis-source")).toHaveTextContent("Found by a check in code");
    expect(within(concerns.getByTestId("analysis-finding")).getByTestId("analysis-source")).toHaveTextContent("Found by the model");
  });

  it("counts the findings, and says why some of the model's are not shown", () => {
    render(<AnalysisResult result={result()} onOpen={() => undefined} />);
    expect(screen.getByTestId("analysis-counts")).toHaveTextContent("3 findings: 1 from checks in code, 2 from the model.");
    const hidden = screen.getByTestId("analysis-not-shown");
    expect(hidden).toHaveTextContent("3 findings of the model's are not shown:");
    expect(within(hidden).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "2: its quoted words were not found on the page it named",
      "1: its statement used a word a finding may not use",
    ]);
  });

  it("says each reason in words", () => {
    render(
      <AnalysisResult
        result={result({ not_shown: { not_grounded: 1, one_place_only: 1, wording: 1, number_not_in_quotes: 1, duplicate: 1, not_valid: 1 } })}
        onOpen={() => undefined}
      />,
    );
    expect(within(screen.getByTestId("analysis-not-shown")).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "1: its quoted words were not found on the page it named",
      "1: a difference that rested on one place only",
      "1: its statement used a word a finding may not use",
      "1: its statement gave a number its quotes do not show",
      "1: the same as a finding that was already made",
      "1: it was not in the form a finding must have",
    ]);
  });

  it("says nothing of findings not shown when there are none", () => {
    render(<AnalysisResult result={result({ not_shown: {} })} onOpen={() => undefined} />);
    expect(screen.queryByTestId("analysis-not-shown")).toBeNull();
  });

  it("shows what it cost only when the API sent it", () => {
    const { unmount } = render(<AnalysisResult result={result({ usage: USAGE })} onOpen={() => undefined} />);
    expect(screen.getByTestId("analysis-usage")).toHaveTextContent("Made-up Small · 12,480 in / 914 out · $0.0215 · took 8.4 s");
    unmount();
    const second = render(<AnalysisResult result={result({ usage: null })} onOpen={() => undefined} />);
    expect(screen.queryByTestId("analysis-usage")).toBeNull();
    expect(screen.queryByText(/tokens|took \d| in \/ /)).toBeNull();
    second.unmount();
    const withoutUsage = { ...result() };
    delete withoutUsage.usage;
    render(<AnalysisResult result={withoutUsage} onOpen={() => undefined} />);
    expect(screen.queryByTestId("analysis-usage")).toBeNull();
  });

  it("says when the model's part is missing, when the commentary was not stored, and when nothing was found", () => {
    const first = render(<AnalysisResult result={result({ model_answered: false })} onOpen={() => undefined} />);
    expect(screen.getByTestId("analysis-model-did-not-answer")).toHaveTextContent(
      "The model's part could not be produced. The findings below are from the checks in code only.",
    );
    expect(screen.queryByTestId("analysis-not-stored")).toBeNull();
    first.unmount();
    const second = render(<AnalysisResult result={result({ status: "failed", error: "record_not_stored" })} onOpen={() => undefined} />);
    expect(screen.getByTestId("analysis-not-stored")).toHaveTextContent(
      "The analysis ran but its commentary could not be stored. Run it again.",
    );
    // The stored code is not shown.
    expect(screen.queryByText(/record_not_stored/)).toBeNull();
    second.unmount();
    const empty = { finding_list: [], findings: 0, findings_code: 0, findings_model: 0, not_shown: {} };
    const third = render(<AnalysisResult result={result(empty)} onOpen={() => undefined} />);
    expect(screen.getByTestId("analysis-nothing-found")).toHaveTextContent(TEXT.nothingFound);
    expect(screen.queryByTestId("analysis-conflicts")).toBeNull();
    expect(screen.queryByTestId("analysis-concerns")).toBeNull();
    third.unmount();
    render(<AnalysisResult result={result({ ...empty, model_answered: false })} onOpen={() => undefined} />);
    expect(screen.getByTestId("analysis-nothing-found")).toHaveTextContent(TEXT.nothingFoundByChecks);
  });

  it("opens a document, and a place at its page", async () => {
    const onOpen = vi.fn();
    render(<AnalysisResult result={result()} onOpen={onOpen} />);
    await userEvent.click(within(screen.getByTestId("analysis-documents")).getByRole("button", { name: /^made-up-note\.pdf/ }));
    expect(onOpen).toHaveBeenLastCalledWith(DOC(1));
    await userEvent.click(screen.getByRole("button", { name: /^made-up-paystub\.pdf \(received .*\), page 3$/ }));
    expect(onOpen).toHaveBeenLastCalledWith(DOC(2), 3);
  });
});

describe("the page", () => {
  it("opens with the fixed sentence and the picker of ready documents, and no way to add a document", async () => {
    const { get } = renderPage();
    expect(screen.getByTestId("analysis-disclaimer")).toHaveTextContent(DISCLAIMER);
    expect(screen.getByRole("heading", { name: "Contract Analysis", level: 1 })).toBeInTheDocument();
    expect(await screen.findByText("made-up-note.pdf")).toBeInTheDocument();
    expect(screen.getByText("made-up-paystub.pdf")).toBeInTheDocument();
    // A document that is not ready is not offered, whatever the list answered.
    expect(screen.queryByText("made-up-waiting.pdf")).toBeNull();
    const asked = get.mock.calls.find(([path]) => path === "/api/documents")?.[1]?.params?.query;
    expect(asked).toMatchObject({ status: ["ready"], sort: "-received", page: 1, page_size: 50 });
    expect(typeof asked?.from).toBe("string");
    expect(typeof asked?.to).toBe("string");
    // No document is added here (owner, 2026-12-27): a file sent through the ordinary upload
    // is kept as one. The one file input there is belongs to the draft package, whose files
    // never are (`draftPackage.test.tsx`).
    expect(screen.getByTestId("analysis-only-history")).toHaveTextContent("This page analyses ready documents from Ingestion history.");
    const inputs = document.querySelectorAll('input[type="file"]');
    expect(inputs).toHaveLength(1);
    expect(screen.getByTestId("analysis-package").contains(inputs[0] ?? null)).toBe(true);
    expect(screen.queryByText(/add files/i)).toBeNull();
    expect(screen.getByText("No document is chosen yet.")).toBeInTheDocument();
    expect(runButton()).toBeDisabled();
    expect(await screen.findByText("No analysis has been run yet.")).toBeInTheDocument();
  });

  it("runs an analysis of the chosen documents with the default model, and shows it", async () => {
    let finish: (reply: Awaited<Reply>) => void = () => undefined;
    const { post, get } = renderPage({ answer: () => new Promise((resolve) => (finish = resolve)) });
    await userEvent.click(await chooser("made-up-paystub.pdf"));
    await userEvent.click(await chooser("made-up-note.pdf"));
    expect(chosenNames()).toEqual(["made-up-paystub.pdf", "made-up-note.pdf"]);
    await waitFor(() => expect(runButton()).toBeEnabled());
    const listed = get.mock.calls.filter(([path]) => path === "/api/analyses").length;
    await userEvent.click(runButton());
    expect(await screen.findByTestId("analysis-running")).toHaveTextContent("Analysing the documents. This can take up to a minute.");
    expect(post).toHaveBeenCalledWith("/api/analyses", { body: { document_ids: [DOC(2), DOC(1)], model_id: HAIKU } });
    finish({ data: result({ usage: USAGE }), response: { ok: true, status: 200 } });
    const shown = await screen.findByTestId("analysis-result");
    expect(within(shown).getByRole("heading", { name: /^Analysis of / })).toBeInTheDocument();
    expect(within(shown).getByTestId("analysis-counts")).toHaveTextContent("3 findings: 1 from checks in code, 2 from the model.");
    expect(within(shown).getByTestId("analysis-usage")).toHaveTextContent("Made-up Small · 12,480 in / 914 out · $0.0215 · took 8.4 s");
    expect(screen.queryByTestId("analysis-running")).toBeNull();
    // The list of earlier analyses is asked for again.
    await waitFor(() => expect(get.mock.calls.filter(([path]) => path === "/api/analyses").length).toBeGreaterThan(listed));
    // The fixed sentence is still there, as the API gave it.
    expect(screen.getByTestId("analysis-disclaimer")).toHaveTextContent(DISCLAIMER);
  });

  it("runs with the model that was chosen", async () => {
    const { post } = renderPage();
    await userEvent.click(await chooser("made-up-note.pdf"));
    await userEvent.click(screen.getByRole("button", { name: /Model/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Made-up Large" }));
    await userEvent.click(runButton());
    await screen.findByTestId("analysis-result");
    expect(post).toHaveBeenCalledWith("/api/analyses", { body: { document_ids: [DOC(1)], model_id: SONNET } });
  });

  it("shows a tenant user no cost and no requester", async () => {
    renderPage({ role: "tenant-user", earlier: [SUMMARY] });
    await userEvent.click(await chooser("made-up-note.pdf"));
    await userEvent.click(runButton());
    const shown = await screen.findByTestId("analysis-result");
    expect(within(shown).getByTestId("analysis-counts")).toBeInTheDocument();
    expect(screen.queryByTestId("analysis-usage")).toBeNull();
    expect(screen.queryByRole("columnheader", { name: "Requested by" })).toBeNull();
    expect(screen.getByRole("columnheader", { name: "Status" })).toBeInTheDocument();
  });

  it("says so when no model is allowed, and cannot run", async () => {
    renderPage({ models: { models: [], default: null } });
    expect(await screen.findByTestId("analysis-no-model")).toHaveTextContent(
      "No model is available for Contract Analysis. A tenant admin can choose the models on Settings.",
    );
    await userEvent.click(await chooser("made-up-note.pdf"));
    expect(runButton()).toBeDisabled();
  });

  it.each([
    [409, "analysis_model_not_available", "That model is not available for Contract Analysis. Choose another."],
    [409, "document_not_ready", "One of the documents is not ready. Only ready documents can be analysed."],
    [404, "document_not_found", "One of the documents was not found."],
    [422, "document_given_twice", "A document was chosen twice."],
    [409, "analysis_too_many_pages", "The documents have more pages together than one analysis reads (120). Choose fewer."],
    [
      409,
      "analysis_too_large",
      "The documents have more text together than this model reads at once. Choose fewer documents, or a model with more room.",
    ],
    [409, "analysis_over_cost_cap", "This analysis could cost more than the limit for one analysis. Choose fewer documents or another model."],
    [502, "document_text_unavailable", "A document's text could not be read. Try again."],
    [503, "analysis_not_available", "Contract Analysis is not available on this system."],
  ])("says the refusal %i %s in words", async (status, code, words) => {
    renderPage({ answer: () => refused(status, code) });
    await userEvent.click(await chooser("made-up-note.pdf"));
    await userEvent.click(runButton());
    expect(await screen.findByTestId("analysis-run-error")).toHaveTextContent(words);
    expect(screen.queryByText(new RegExp(code))).toBeNull();
    expect(screen.queryByTestId("analysis-result")).toBeNull();
    // The choice is kept, and the run can be made again.
    expect(chosenNames()).toEqual(["made-up-note.pdf"]);
    expect(runButton()).toBeEnabled();
  });

  it.each([
    ["no answer at all", () => Promise.reject(new TypeError("Failed to fetch"))],
    ["a gateway's own answer", () => Promise.resolve({ error: "<html>504</html>", response: { ok: false, status: 504 } })],
  ])("says an analysis that took too long may still finish: %s", async (_name, answer) => {
    renderPage({ answer });
    await userEvent.click(await chooser("made-up-note.pdf"));
    await userEvent.click(runButton());
    expect(await screen.findByTestId("analysis-run-error")).toHaveTextContent(
      "The analysis took too long to answer. It may still finish: look under Earlier analyses in a minute.",
    );
  });

  it("opens with the document of the address chosen: from the list when it is there", async () => {
    const { get } = renderPage({ entry: `/analysis?document=${DOC(2)}` });
    await waitFor(() => expect(chosenNames()).toEqual(["made-up-paystub.pdf"]));
    expect(await chooser("made-up-paystub.pdf")).toBeChecked();
    expect(get.mock.calls.filter(([path]) => path === "/api/documents/{document_id}")).toHaveLength(0);
    expect(runButton()).toBeEnabled();
  });

  it("asks for the document by its ID when the list does not have it", async () => {
    const { get } = renderPage({ entry: `/analysis?document=${DOC(40)}` });
    await waitFor(() => expect(chosenNames()).toEqual(["made-up-older.pdf"]));
    expect(get).toHaveBeenCalledWith("/api/documents/{document_id}", { params: { path: { document_id: DOC(40) } } });
    expect(within(screen.getByTestId("analysis-chosen")).getByText(/^Received .*2026/)).toBeInTheDocument();
  });

  it("says so when that document is not found, and sends on nothing that is not an ID", async () => {
    const first = renderPage({ entry: `/analysis?document=${DOC(41)}` });
    expect(await screen.findByText("That document was not found.")).toBeInTheDocument();
    expect(chosenNames()).toEqual([]);
    expect(first.get.mock.calls.filter(([path]) => path === "/api/documents/{document_id}")).toHaveLength(1);
  });

  it("ignores a value in the address that is not an ID", async () => {
    const { get } = renderPage({ entry: "/analysis?document=..%2F..%2Fadmin" });
    await screen.findByText("made-up-note.pdf");
    await screen.findByText("No analysis has been run yet.");
    expect(get.mock.calls.filter(([path]) => path === "/api/documents/{document_id}")).toHaveLength(0);
    expect(chosenNames()).toEqual([]);
  });

  it("takes at most 12 documents, and a chosen one can be taken out again", async () => {
    const rows = Array.from({ length: 13 }, (_, i) => row(i + 1, `made-up-${String(i + 1).padStart(2, "0")}.pdf`));
    renderPage({ rows });
    for (let i = 1; i <= 12; i++) await userEvent.click(await chooser(`made-up-${String(i).padStart(2, "0")}.pdf`));
    expect(chosenNames()).toHaveLength(12);
    expect(screen.getByText("12 documents are chosen: that is the most one analysis takes.")).toBeInTheDocument();
    expect(await chooser("made-up-13.pdf")).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: /^Remove made-up-03\.pdf,/ }));
    expect(chosenNames()).toHaveLength(11);
    expect(chosenNames()).not.toContain("made-up-03.pdf");
    expect(await chooser("made-up-13.pdf")).toBeEnabled();
    await userEvent.click(await chooser("made-up-01.pdf"));
    expect(chosenNames()).not.toContain("made-up-01.pdf");
  });

  it("lists earlier analyses, with who asked for a tenant admin, and opens one", async () => {
    const earlier: AnalysisSummary[] = [
      { ...SUMMARY, requested_by: "ada@example.test" },
      { ...SUMMARY, id: "7c1f0a52-3b9d-4e6a-8f21-0000000000a2", requested_at: "2026-12-23T09:30:00Z", status: "failed", error: "record_not_stored", findings: 0, requested_by: "grace@example.test" },
    ];
    const { get } = renderPage({ earlier, stored: result({ requested_by: "ada@example.test", usage: USAGE }) });
    const table = within(await screen.findByTestId("analysis-earlier"));
    expect(await table.findByText("Complete")).toBeInTheDocument();
    expect(table.getByText("Not stored")).toBeInTheDocument();
    expect(table.queryByText(/record_not_stored|failed|complete$/)).toBeNull();
    expect(table.getByRole("columnheader", { name: "Requested by" })).toBeInTheDocument();
    expect(table.getByText("ada@example.test")).toBeInTheDocument();
    const open = table.getAllByRole("button", { name: /^Open the analysis of / });
    expect(open).toHaveLength(2);
    await userEvent.click(open[0] as HTMLElement);
    const shown = await screen.findByTestId("analysis-result");
    expect(get).toHaveBeenCalledWith("/api/analyses/{analysis_id}", { params: { path: { analysis_id: ANALYSIS } } });
    expect(within(shown).getByTestId("analysis-conflicts")).toBeInTheDocument();
    expect(within(shown).getByTestId("analysis-usage")).toBeInTheDocument();
  });

  it("opens the PDF at the page a finding names", async () => {
    const opened = vi.spyOn(window, "open").mockImplementation(() => null);
    const { get } = renderPage({ earlier: [SUMMARY] });
    await userEvent.click(await screen.findByRole("button", { name: /^Open the analysis of / }));
    const shown = within(await screen.findByTestId("analysis-result"));
    await userEvent.click(shown.getByRole("button", { name: /^made-up-paystub\.pdf \(received .*\), page 3$/ }));
    await waitFor(() =>
      expect(opened).toHaveBeenCalledWith("https://files.example.test/made-up.pdf#page=3", "_blank", "noopener,noreferrer"),
    );
    expect(get).toHaveBeenCalledWith("/api/documents/{document_id}/pdf-url", { params: { path: { document_id: DOC(2) } } });
    await userEvent.click(within(shown.getByTestId("analysis-documents")).getByRole("button", { name: /^made-up-note\.pdf/ }));
    await waitFor(() => expect(opened).toHaveBeenLastCalledWith("https://files.example.test/made-up.pdf", "_blank", "noopener,noreferrer"));
  });
});

describe("the overview code writes (owner, 2026-12-27)", () => {
  const overview: NonNullable<AnalysisOut["overview"]> = {
    holds: [
      { document: 1, forms: ["loan_application", "paystub", "paystub"] },
      { document: 2, forms: [] },
    ],
    compared: [
      { subject: "applicant_name", documents: [1, 2], state: "differ" },
      { subject: "employer", documents: [1, 2], state: "agree" },
      { subject: "birth_date", documents: [1], state: "not_compared" },
      { subject: "income", documents: [], state: "not_compared" },
      { subject: "signer", documents: [], state: "not_compared" },
    ],
  };

  it("stands above the findings: what each document holds, and three words for what was compared", () => {
    const { container } = render(<AnalysisResult result={result({ overview })} onOpen={() => undefined} />);
    const shown = screen.getByTestId("analysis-overview");
    expect(within(shown).getByText("Overview")).toBeInTheDocument();
    // Above the findings, below the list of documents.
    const order = [...container.querySelectorAll("[data-testid]")].map((el) => el.getAttribute("data-testid"));
    expect(order.indexOf("analysis-documents")).toBeLessThan(order.indexOf("analysis-overview"));
    expect(order.indexOf("analysis-overview")).toBeLessThan(order.indexOf("analysis-conflicts"));
    const holds = within(screen.getByTestId("analysis-overview-holds")).getAllByRole("listitem").map((el) => el.textContent);
    expect(holds).toEqual([
      "made-up-note.pdf (received Dec 1, 2026): a loan application, a pay stub",
      "made-up-paystub.pdf (received Dec 2, 2026): no form was found",
    ]);
    const rows = within(screen.getByTestId("analysis-overview-compared")).getAllByRole("row").slice(1);
    expect(rows.map((row) => within(row).getAllByRole("cell").map((cell) => cell.textContent))).toEqual([
      ["The applicant's name", "made-up-note.pdf (received Dec 1, 2026)made-up-paystub.pdf (received Dec 2, 2026)", "differ"],
      ["The employer", "made-up-note.pdf (received Dec 1, 2026)made-up-paystub.pdf (received Dec 2, 2026)", "agree"],
      ["The date of birth", "made-up-note.pdf (received Dec 1, 2026)", "not compared"],
      ["The stated income, against a pay stub's pay", "none", "not compared"],
      ["The audit trail's signer, against the applicant", "none", "not compared"],
    ]);
  });

  it("says a result in one of three words and no other, whatever the answer holds", () => {
    expect(Object.values(STATE_TEXT).sort()).toEqual(["agree", "differ", "not compared"]);
    const odd = { ...overview, compared: [{ subject: "employer", documents: [1], state: "matches perfectly" }] } as unknown as NonNullable<AnalysisOut["overview"]>;
    render(<AnalysisResult result={result({ overview: odd })} onOpen={() => undefined} />);
    const cells = within(screen.getByTestId("analysis-overview-compared")).getAllByRole("cell");
    expect(cells[cells.length - 1]).toHaveTextContent(/^not compared$/);
    expect(screen.queryByText(/matches perfectly/)).toBeNull();
  });

  it("is not shown for an analysis stored before it", () => {
    render(<AnalysisResult result={result()} onOpen={() => undefined} />);
    expect(screen.queryByTestId("analysis-overview")).toBeNull();
    expect(screen.getByTestId("analysis-conflicts")).toBeInTheDocument();
  });

  it("is never called a summary, and neither is anything else of the page's own words", () => {
    expect(TEXT.overview).toBe("Overview");
    for (const sentence of ownWords()) expect(sentence, sentence).not.toMatch(/summar/i);
    expect(heldText(["id_document", "audit_trail", "general_form", "a form of tomorrow"])).toBe(
      "an identity document, an e-signature audit trail, a general form, another form",
    );
  });
});

describe("the model in Earlier analyses (owner, 2026-12-27)", () => {
  it("is a column for a tenant admin, with the catalog's name", async () => {
    renderPage({ earlier: [{ ...SUMMARY, requested_by: "ada@example.test", model: "Made-up Small" }] });
    const table = within(await screen.findByTestId("analysis-earlier"));
    expect(await table.findByRole("columnheader", { name: "Model" })).toBeInTheDocument();
    expect(table.getByText("Made-up Small")).toBeInTheDocument();
  });

  it("is not there for a tenant user, to whom the API sends none", async () => {
    renderPage({ role: "tenant-user", earlier: [SUMMARY] });
    const table = within(await screen.findByTestId("analysis-earlier"));
    expect(await table.findByText("Complete")).toBeInTheDocument();
    expect(table.queryByRole("columnheader", { name: "Model" })).toBeNull();
  });
});
