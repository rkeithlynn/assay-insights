/** The tenant's ingestion history and its document panel, rendered (jsdom): the row behind
 * the panel catches up, and what was read from the PDF shows in plain words. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DocumentDetail, DocumentRow } from "../api/client";
import { type Session, SessionContext } from "../session";
import { FormsFound, Ingestion, resultLine, Signing, Steps } from "./Ingestion";
import { applyRange } from "./testRange";

const ID = "3f2d2180-2e99-4991-8cee-000000000400";
const BATCH = "cfd08356-aac4-4dfe-a3f5-0000000003b1";

function row(over: Partial<DocumentRow> = {}): DocumentRow {
  return {
    id: ID,
    received_at: "2026-11-29T16:20:00Z",
    batch_id: BATCH,
    batch_name: "Weekly upload",
    file_name: "01-normal.pdf",
    page_count: null,
    size_bytes: 2048,
    has_companion: false,
    status: "failed",
    error_code: "inspect_failed",
    forms_found: 0,
    completed_at: "2026-11-29T16:21:00Z",
    duration_seconds: 60,
    uploaded_by: "Ada Lovelace",
    attempt: 1,
    review: [],
    ...over,
  };
}

function detail(over: Partial<DocumentDetail> = {}): DocumentDetail {
  return {
    ...row(),
    duplicate_of: null,
    models: [],
    pdf_available: true,
    attempt: 1,
    events: [],
    parts: [],
    companion: null,
    companion_files: [],
    fields: [],
    signers: [],
    signing_events: [],
    signature: null,
    stamps: [],
    signing_sources: null,
    low_confidence_below: null,
    ...over,
  };
}

const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });

/** A stand-in API: the history answers from `pages` in turn (the last one again after
 * that), and the panel's detail is `shown`. */
function renderHistory(pages: DocumentRow[][], shown: DocumentDetail) {
  let asked = 0;
  const get = vi.fn((path: string) => {
    if (path === "/api/batches") return ok({ batches: [] });
    if (path === "/api/documents") {
      const documents = pages[Math.min(asked, pages.length - 1)] ?? [];
      asked += 1;
      return ok({ documents, total: documents.length, page: 1, page_size: 50, start: "", end: "" });
    }
    if (path === "/api/documents/{document_id}") return ok(shown);
    throw new Error(`unexpected request: ${path}`);
  });
  const session = { api: { GET: get }, me: { role: "tenant-user" } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <MemoryRouter initialEntries={["/ingestion"]}>
        <Ingestion />
      </MemoryRouter>
    </SessionContext.Provider>,
  );
  applyRange();
  const historyCalls = () => get.mock.calls.filter(([path]) => path === "/api/documents").length;
  return { historyCalls };
}

/** The document's panel, once its detail has arrived. (The page has other dialogs, closed:
 * the confirmation and the table's preferences.) */
async function openPanel(): Promise<HTMLElement> {
  const steps = await screen.findByText("Pipeline steps");
  const dialog = steps.closest<HTMLElement>('[data-testid="document-pane"]');
  if (!dialog) throw new Error("the steps are not in the document pane");
  return dialog;
}

afterEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe("the row behind an open panel (owner, 2026-11-29)", () => {
  it("is read again when the panel learns a newer status and page count", async () => {
    // The table was loaded while nothing was in progress, so nothing refreshes it by itself.
    const before = row({ status: "failed", page_count: null, error_code: "inspect_failed" });
    const after = row({ status: "ready", page_count: 3, error_code: null, forms_found: 2 });
    const { historyCalls } = renderHistory([[before], [after]], detail({ ...after }));

    const table = await screen.findByRole("table");
    expect(await within(table).findByText("Failed")).toBeInTheDocument();
    expect(historyCalls()).toBe(1);

    await userEvent.click(within(table).getByRole("link", { name: "01-normal.pdf" }));
    const panel = await openPanel();

    // The panel's detail says Ready with 3 pages: the row behind it must say so too.
    await waitFor(() => expect(historyCalls()).toBe(2));
    await waitFor(() => expect(within(table).getByText("Ready")).toBeInTheDocument());
    expect(within(table).queryByText("Failed")).not.toBeInTheDocument();
    // Beside the pane the table shows its key columns only: its Pages column is back once the
    // document is closed (which reads the table once more, as it always did).
    await userEvent.click(within(panel).getByRole("button", { name: "Close document" }));
    await waitFor(() => expect(historyCalls()).toBe(3));
    await within(table).findByRole("columnheader", { name: "Pages" });
    const cells = within(within(table).getByRole("link", { name: "01-normal.pdf" }).closest("tr") as HTMLElement);
    expect(cells.getByText("3")).toBeInTheDocument();
  });

  it("is not read again when the panel learns nothing new", async () => {
    const same = row({ status: "ready", page_count: 3, error_code: null });
    const { historyCalls } = renderHistory([[same]], detail({ ...same }));
    const table = await screen.findByRole("table");
    await userEvent.click(await within(table).findByRole("link", { name: "01-normal.pdf" }));
    await openPanel();
    expect(historyCalls()).toBe(1);
  });

  it("is read again when the panel closes", async () => {
    const same = row({ status: "ready", page_count: 3, error_code: null });
    const later = row({ status: "needs_review", page_count: 3, error_code: null });
    const { historyCalls } = renderHistory([[same], [later]], detail({ ...same }));
    const table = await screen.findByRole("table");
    await userEvent.click(await within(table).findByRole("link", { name: "01-normal.pdf" }));
    const dialog = await openPanel();
    expect(historyCalls()).toBe(1);

    // The panel's own close button (Cloudscape's dismiss control; it has no name of its own).
    await userEvent.click(within(dialog).getByRole("button", { name: "Close document" }));
    await waitFor(() => expect(historyCalls()).toBe(2));
    await waitFor(() => expect(within(table).getByText("Needs review")).toBeInTheDocument());
  });
});

describe("what was read from the PDF (stage 3b)", () => {
  const content = detail({
    parts: [
      { start_page: 1, end_page: 2, form_type: "loan_application", method: "rule", confidence: null },
      { start_page: 3, end_page: 3, form_type: "general_form", method: "model", confidence: 0.61 },
      { start_page: 4, end_page: 4, form_type: "audit_trail", method: "rule", confidence: null },
    ],
    low_confidence_below: 0.7,
    fields: [
      { part: 0, field: "applicant_name", value: "Jane Testperson", masked: false, page: 1, confidence: 0.98, grounded: true, text_layer_match: null, as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
      { part: 0, field: "applicant_ssn", value: "6789", masked: true, page: 1, confidence: 0.91, grounded: true, text_layer_match: null, as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
      { part: 0, field: "loan_amount", value: "250000.00", masked: false, page: 2, confidence: 0.55, grounded: false, text_layer_match: "absent", as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
      { part: 1, field: "reference_number: Policy number", value: "4411", masked: true, page: 3, confidence: 0.9, grounded: true, text_layer_match: "same", as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
      { part: 2, field: "envelope_id", value: "3f2d2180-0000-4000-8000-000000000001", masked: false, page: 4, confidence: null, grounded: true, text_layer_match: null, as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
    ],
  });

  it("shows each form with its pages, how it was found, and its fields", () => {
    render(<FormsFound detail={content} />);
    expect(screen.getByText("Loan application")).toBeInTheDocument();
    expect(screen.getByText("Pages 1-2 · By rule")).toBeInTheDocument();
    expect(screen.getByText("General form")).toBeInTheDocument();
    expect(screen.getByText("Page 3 · By the model (61%)")).toBeInTheDocument();
    expect(screen.getByText("E-signature audit trail")).toBeInTheDocument();
    expect(screen.getByText("Applicant name")).toBeInTheDocument();
    expect(screen.getByText("Jane Testperson")).toBeInTheDocument();
    expect(screen.getByText("98%")).toBeInTheDocument();
    // A general form's field: the form's own label, with its kind under it.
    expect(screen.getByText("Policy number")).toBeInTheDocument();
    expect(screen.getByText("Reference number")).toBeInTheDocument();
  });

  it("shows a masked value as bullets and its last four characters, with where the rest is", () => {
    render(<FormsFound detail={content} />);
    expect(screen.getByText("•••• 6789")).toBeInTheDocument();
    expect(screen.getByText("•••• 4411")).toBeInTheDocument();
    expect(screen.getAllByText(/The full value is in the PDF/).length).toBe(2);
  });

  it("flags what to check in plain words, and shows no stored name or code", () => {
    const { container } = render(<FormsFound detail={content} />);
    expect(screen.getByText("Not found on the page")).toBeInTheDocument();
    expect(screen.getByText("Low confidence")).toBeInTheDocument();
    expect(screen.getByText("Not in the page's text layer")).toBeInTheDocument();
    const shown = container.textContent;
    for (const stored of ["loan_application", "general_form", "audit_trail", "applicant_name", "applicant_ssn", "reference_number", "envelope_id"]) {
      expect(shown).not.toContain(stored);
    }
  });

  it("marks the field whose value is kept as the page writes it, and no other (owner, 2026-11-30)", () => {
    const fields = [
      ...content.fields,
      { part: 0, field: "loan_term_months", value: "360 months", masked: false, page: 2, confidence: 0.92, grounded: true, text_layer_match: null, as_written: true, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
    ];
    render(<FormsFound detail={{ ...content, fields }} />);
    // Exactly one mark (getByText fails on none and on two), in the row of its value.
    const row = screen.getByText("Kept as the page writes it").closest("tr");
    expect(row?.textContent).toContain("360 months");
    expect(row?.textContent).not.toContain("Not found on the page");
  });

  it("shows no as-written mark when no field is kept as written", () => {
    render(<FormsFound detail={content} />);
    expect(screen.queryByText("Kept as the page writes it")).toBeNull();
  });

  it("says so when a document has no forms yet, and when a form has no values", () => {
    const { unmount } = render(<FormsFound detail={detail()} />);
    expect(screen.getByText("No forms found yet.")).toBeInTheDocument();
    unmount();
    render(<FormsFound detail={detail({ parts: [{ start_page: 1, end_page: 1, form_type: "general_form", method: "model", confidence: 0.9 }] })} />);
    expect(screen.getByText("No values were read from this form.")).toBeInTheDocument();
  });

  it("shows the audit trail's signers and signing events, and the signature line", () => {
    render(
      <Signing
        detail={detail({
          signers: [{ name: "Jane Testperson", email: "signer@example.test", signed_at: "2026-11-02T14:05:00Z", stamp: null, stamp_time_differs: false }],
          signing_events: [
            { signer: 0, event: "Signed", occurred_at: "2026-11-02T14:05:00Z", ip_address: "198.51.100.7", auth_method: "email" },
            { signer: null, event: "Envelope sent", occurred_at: null, ip_address: null, auth_method: null },
          ],
          signature: { state: "not_checked", signatures: 0 },
        })}
      />,
    );
    expect(screen.getByText("Signers in the audit trail")).toBeInTheDocument();
    expect(screen.getByText("signer@example.test")).toBeInTheDocument();
    expect(screen.getByText("Signing events")).toBeInTheDocument();
    expect(screen.getByText("198.51.100.7")).toBeInTheDocument();
    expect(screen.getByText("Envelope sent")).toBeInTheDocument();
    expect(screen.getByTestId("signature-line")).toHaveTextContent("Digital signatures were not checked when this document was processed.");
  });

  it("claims no signature check that was not made, in any state", () => {
    for (const [state, line] of [
      ["none", "No digital signature in this PDF."],
      ["not_modified", "Digital signature: not modified since signing."],
      ["modified", "Digital signature: modified after signing."],
      ["unchecked", "Digital signature: could not be checked."],
      ["not_checked", "Digital signatures were not checked when this document was processed."],
    ] as const) {
      const { unmount } = render(<Signing detail={detail({ signature: { state, signatures: 0 } })} />);
      const shown = screen.getByTestId("signature-line");
      expect(shown).toHaveTextContent(line);
      expect(shown.textContent).not.toMatch(/valid|trusted|verified/i);
      unmount();
    }
  });

  it("shows nothing about signing for a document with none of it", () => {
    const { container } = render(<Signing detail={detail()} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("the steps panel's lines for steps 6 to 8", () => {
  const at = "2026-11-29T16:22:00Z";
  const event = (step: string, summary: object) => ({ step, status: "continue", at, error_code: null, attempt: 1, summary });

  it("puts each step's counts on its line", () => {
    expect(resultLine(event("split", { parts: 3 }))).toBe("Passed · 3 forms found");
    expect(resultLine(event("signers", { signers: 1, signing_events: 2 }))).toBe("Passed · 1 signer, 2 signing events");
    expect(resultLine(event("extract", { fields: 27, fields_flagged: 2 }))).toBe("Passed · 27 fields, 2 to check");
    expect(
      resultLine({ ...event("text", { text_reused: true }), text_pages: { total: 3, native: 3, ocr: 0, unread: 0 } }),
    ).toBe("Passed · 3 pages: 3 from the text layer, 0 read by OCR, 0 could not be read · Text reused from an earlier attempt");
  });

  it("shows the tenant a step's reasons for review in words, never as codes", () => {
    const { container } = render(
      <Steps
        documentStatus="processing"
        events={[event("extract", { fields: 27, fields_flagged: 2, review_reasons: 2, review: ["ungrounded_value", "low_confidence"] })]}
      />,
    );
    expect(screen.getByText(/Some values were not found on the page they were read from/)).toBeInTheDocument();
    expect(screen.getByText(/Some values were read with low confidence/)).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/ungrounded_value|low_confidence/);
    expect(screen.getByText("Field extraction")).toBeInTheDocument();
  });

  it("shows a master role counts only: how many reasons, never which", () => {
    const { container } = render(
      <Steps
        showCodes
        documentStatus="processing"
        events={[
          {
            step: "extract",
            status: "continue",
            at,
            error_code: null,
            error_type: null,
            counts: { fields: 27, fields_flagged: 2, review_reasons: 2, model_calls: 3, model_retries: 1 },
          },
        ]}
      />,
    );
    expect(screen.getByText("Passed · 27 fields, 2 to check, 2 reasons for review, 3 model calls, 1 retried")).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/To check:/);
  });
});

describe("what people did is not a pipeline step (owner, 2026-11-29)", () => {
  const at = "2026-11-29T16:22:00Z";
  const step = (name: string, status: string, attempt = 1) => ({ step: name, status, at, error_code: null, attempt });
  const opened = { step: "viewed", status: "pdf_url", at, error_code: null, attempt: 1, viewer: "admin@example.test" };
  const reviewed = { step: "review", status: "reviewed", at, error_code: null, attempt: 1 };

  it("lists an opened PDF and a review under Activity, and not among the steps", () => {
    render(<Steps documentStatus="ready" events={[step("fingerprint", "continue"), opened, reviewed]} />);
    const steps = screen.getByTestId("pipeline-steps");
    const activity = screen.getByTestId("activity");
    expect(within(activity).getByText("Activity")).toBeInTheDocument();
    expect(within(activity).getByText("PDF opened by admin@example.test")).toBeInTheDocument();
    // G: approved by the owner on 2026-12-01. The row says which attempt was marked.
    expect(within(activity).getByText("Marked as reviewed (attempt 1)")).toBeInTheDocument();
    // Two things were done: two rows under the header's row.
    expect(within(activity).getAllByRole("row")).toHaveLength(3);
    expect(within(activity).queryByText("Attempt")).not.toBeInTheDocument();
    expect(within(activity).queryByText("Error")).not.toBeInTheDocument();
    // The steps table has the pipeline's own step and nothing a person did.
    expect(within(steps).getByText("Fingerprint")).toBeInTheDocument();
    expect(within(steps).getAllByRole("row")).toHaveLength(2);
    expect(steps.textContent).not.toMatch(/PDF opened|Opened|Review|reviewed/);
  });

  it("says who opened the PDF only when the event carries it", () => {
    render(<Steps documentStatus="ready" events={[step("fingerprint", "continue"), { ...opened, viewer: null }]} />);
    const activity = screen.getByTestId("activity");
    expect(within(activity).getByText("PDF opened")).toBeInTheDocument();
    expect(activity.textContent).not.toMatch(/ by /);
  });

  it("has no Activity table when nobody did anything", () => {
    render(<Steps documentStatus="processing" events={[step("fingerprint", "continue")]} />);
    expect(screen.queryByTestId("activity")).not.toBeInTheDocument();
    expect(screen.queryByText("Activity")).not.toBeInTheDocument();
  });

  it("shows no steps, and still the activity, for a document with only an opened PDF", () => {
    render(<Steps documentStatus="processing" events={[opened]} />);
    expect(within(screen.getByTestId("pipeline-steps")).getByText("No steps yet.")).toBeInTheDocument();
    expect(within(screen.getByTestId("activity")).getByText("PDF opened by admin@example.test")).toBeInTheDocument();
  });

  it("does not count an opened PDF's attempt: no Attempt column for a first attempt", () => {
    // The PDF was opened after "Process again" was asked for, so its event carries attempt 2;
    // every step the pipeline has run so far is the first attempt's.
    render(<Steps documentStatus="processing" events={[step("fingerprint", "continue"), { ...opened, attempt: 2 }]} />);
    expect(within(screen.getByTestId("pipeline-steps")).queryByText("Attempt")).not.toBeInTheDocument();
  });

  it("works out the later-steps note from the pipeline's steps alone", () => {
    const passed = [step("fingerprint", "continue"), step("inspect", "continue"), step("text", "continue"), step("extract", "continue")];
    // An opened PDF stamped with a later attempt does not hide the note of the steps' attempt.
    const { unmount } = render(<Steps documentStatus="processing" events={[...passed, { ...opened, attempt: 2 }]} />);
    expect(screen.getByText(/was last processed before the search index was added/)).toBeInTheDocument();
    unmount();
    // And while a second attempt's steps run, what was done during the first does not bring
    // the first attempt's note back.
    render(
      <Steps
        documentStatus="processing"
        events={[...passed, step("split", "running", 2), { ...reviewed, attempt: 1 }, { ...opened, attempt: 1 }]}
      />,
    );
    expect(screen.queryByText(/was last processed before the search index was added/)).not.toBeInTheDocument();
  });

  it("puts a master view's review under Activity too, with no name", () => {
    render(<Steps showCodes documentStatus="ready" events={[{ step: "review", status: "reviewed", at, error_code: null, error_type: null }]} />);
    expect(within(screen.getByTestId("activity")).getByText("Marked as reviewed")).toBeInTheDocument();
  });
});

describe("notes are shown as notes, not as things to check (owner, 2026-11-30)", () => {
  const at = "2026-11-30T16:22:00Z";
  const event = (step: string, summary: object) => ({ step, status: "continue", at, error_code: null, attempt: 1, summary });
  const LOW = "Some values were read with low confidence";
  const AS_WRITTEN_WORDS =
    "A date, an amount or a number could not be put in its standard form, so it is kept as the page writes it";

  it("prints a step's notes as Note: and its reasons for review as To check:", () => {
    const { container } = render(
      <Steps
        documentStatus="processing"
        events={[
          event("extract", {
            fields: 9,
            fields_flagged: 1,
            review_reasons: 1,
            review: ["ungrounded_value"],
            notes: ["low_confidence", "value_as_written"],
          }),
        ]}
      />,
    );
    expect(container.textContent).toContain("To check: Some values were not found on the page they were read from.");
    expect(screen.getAllByTestId("step-note").map((note) => note.textContent)).toEqual([
      `Note: ${LOW}.`,
      `Note: ${AS_WRITTEN_WORDS}.`,
    ]);
    // A note is never printed as something to check, and no stored code shows.
    expect(container.textContent).not.toContain(`To check: ${LOW}`);
    expect(container.textContent).not.toMatch(/low_confidence|value_as_written|ungrounded_value/);
  });

  it("shows a step with notes and no reason for review: nothing to check", () => {
    const { container } = render(
      <Steps documentStatus="processing" events={[event("extract", { fields: 0, fields_flagged: 0, review: [], notes: ["empty_form"] })]} />,
    );
    expect(screen.getByTestId("step-note").textContent).toBe("Note: Nothing could be read from one of the forms.");
    expect(container.textContent).not.toMatch(/To check:/);
  });

  it("an event written before notes had their own list still says To check", () => {
    const { container } = render(
      <Steps
        documentStatus="processing"
        events={[event("extract", { fields: 9, fields_flagged: 2, review_reasons: 2, review: ["low_confidence", "empty_form"] })]}
      />,
    );
    expect(container.textContent).toContain(`To check: ${LOW}.`);
    expect(container.textContent).toContain("To check: Nothing could be read from one of the forms.");
    expect(screen.queryByTestId("step-note")).toBeNull();
    expect(container.textContent).not.toMatch(/Note:/);
  });

  it("puts a note with no wording into words, never the stored code", () => {
    const { container } = render(
      <Steps documentStatus="processing" events={[event("extract", { fields: 1, notes: ["brand_new_note"] })]} />,
    );
    expect(screen.getByTestId("step-note").textContent).toMatch(/^Note: .+\.$/);
    expect(container.textContent).not.toMatch(/brand_new_note/);
  });

  it("shows a master role no note at all: numbers only", () => {
    const { container } = render(
      <Steps
        showCodes
        documentStatus="processing"
        events={[
          {
            step: "extract",
            status: "continue",
            at,
            error_code: null,
            error_type: null,
            counts: { fields: 9, fields_flagged: 1, review_reasons: 1, model_calls: 2, model_retries: 0 },
            // Even if a summary with notes were sent, the master view prints none of it.
            summary: { fields: 9, review: ["ungrounded_value"], notes: ["low_confidence"] },
          },
        ]}
      />,
    );
    expect(screen.queryByTestId("step-note")).toBeNull();
    expect(container.textContent).not.toMatch(/Note:|To check:|low confidence/i);
  });

  it("keeps a field's notes apart from what is to check about it", () => {
    const fields = [
      { part: 0, field: "loan_amount", value: "250000.00", masked: false, page: 2, confidence: 0.55, grounded: false, text_layer_match: "absent", as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
      { part: 0, field: "loan_term_months", value: "360 months", masked: false, page: 2, confidence: 0.92, grounded: true, text_layer_match: null, as_written: true, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
      { part: 0, field: "applicant_name", value: "Jane Testperson", masked: false, page: 1, confidence: 0.98, grounded: true, text_layer_match: null, as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
    ];
    render(
      <FormsFound
        detail={detail({
          parts: [{ start_page: 1, end_page: 2, form_type: "loan_application", method: "rule", confidence: null }],
          low_confidence_below: 0.7,
          fields,
        })}
      />,
    );
    const headers = screen.getAllByRole("columnheader").map((header) => header.textContent.trim());
    expect(headers).toContain("To check / Notes");
    // The one thing to check is in a group of its own; the notes are in another.
    const check = screen.getByText("Not found on the page").closest('[data-testid="field-checks"]');
    const notes = screen.getByText("Low confidence").closest('[data-testid="field-notes"]');
    expect(check).not.toBeNull();
    expect(notes).not.toBeNull();
    expect(check).not.toBe(notes);
    expect(check?.textContent).not.toMatch(/Low confidence|text layer|Kept as/);
    expect(notes?.textContent).toContain("Not in the page's text layer");
    expect(notes?.textContent).not.toContain("Not found on the page");
    // What is to check comes first, and it is the only warning.
    expect(check?.compareDocumentPosition(notes as Node)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(screen.getAllByTestId("field-checks")).toHaveLength(1);
    // A value kept as written has a note and nothing to check.
    const written = screen.getByText("Kept as the page writes it").closest("tr");
    expect(written?.textContent).toContain("360 months");
    expect(written?.textContent).not.toContain("Not found on the page");
    expect(screen.getByText("Kept as the page writes it").closest('[data-testid="field-notes"]')).not.toBeNull();
    // A field with neither has no group at all.
    const plain = screen.getByText("Jane Testperson").closest("tr");
    expect(plain?.textContent).not.toMatch(/Not found|Low confidence|Kept as|text layer/);
  });
});
