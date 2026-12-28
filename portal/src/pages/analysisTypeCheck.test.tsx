/** Contract Analysis: a group checked against one of the tenant's envelope types (owner,
 * 2026-12-27), rendered (jsdom): the optional choice, what is sent, and the block a result
 * shows. Made-up names. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AnalysisOut } from "../api/client";
import { type Session, SessionContext } from "../session";
import { AnalysisResult, ContractAnalysis } from "./ContractAnalysis";
import {
  checkedFormName,
  DISCLAIMER,
  EXPECTED_TEXT,
  FIELD_STATE_TEXT,
  forbiddenIn,
  FORM_STATE_TEXT,
  TEXT,
  typeCounts,
  typeHeading,
} from "./analysisText";

const DOC = (n: number) => `3f2d2180-2e99-4991-8cee-0000000000${String(n).padStart(2, "0")}`;
const MODEL = "00000000-0000-4000-8000-00000000c001";
const TYPE = "5b7e1c90-0d3a-4f6b-9a2e-0000000000e1";
const RETIRED = "5b7e1c90-0d3a-4f6b-9a2e-0000000000e2";
const HOSTILE = '<b>Form</b> **x** <img src=x onerror="alert(1)">';

type Checked = NonNullable<AnalysisOut["type_check"]>;

const CHECK: Checked = {
  version: 1,
  envelope_type_id: TYPE,
  envelope_type_version: 2,
  code: "ECLOSE",
  title: "Closing set",
  forms: [
    { position: 1, title: "Promissory note", built_in: null, expected: true, state: "present", documents: [2] },
    { position: 2, title: "", built_in: "loan_application", expected: true, state: "present", documents: [1, 2] },
    { position: 3, title: "", built_in: "paystub", expected: true, state: "not_found", documents: [] },
    { position: 4, title: HOSTILE, built_in: null, expected: false, state: "not_found", documents: [] },
  ],
  fields: [
    { form: 1, name: "Borrower", state: "filled", places: [{ document: 2, page: 1 }] },
    { form: 1, name: "Maturity date", state: "not_filled", places: [] },
    { form: 1, name: HOSTILE, state: "filled", places: [] },
  ],
  forms_missing: 1,
  fields_missing: 1,
};

function result(overrides: Partial<AnalysisOut> = {}): AnalysisOut {
  return {
    id: "7c1f0a52-3b9d-4e6a-8f21-0000000000a1",
    requested_at: "2026-12-27T14:05:00Z",
    requested_by: null,
    status: "complete",
    error: null,
    documents: 2,
    findings: 0,
    document_list: [
      { seq: 1, document_id: DOC(1), file_name: "made-up-application.pdf", received_at: "2026-12-01T12:00:00Z" },
      { seq: 2, document_id: DOC(2), file_name: "made-up-note.pdf", received_at: "2026-12-02T12:00:00Z" },
    ],
    finding_list: [],
    findings_code: 0,
    findings_model: 0,
    not_shown: {},
    checks_run: 13,
    check_version: 2,
    model_answered: true,
    disclaimer: DISCLAIMER,
    usage: null,
    overview: { holds: [{ document: 1, forms: ["loan_application"] }], compared: [] },
    type_check: CHECK,
    ...overrides,
  };
}

interface Options {
  body?: Record<string, unknown>;
}
type Reply = Promise<{ data?: unknown; error?: unknown; response: { ok: boolean; status: number } }>;
const ok = (data: unknown): Reply => Promise.resolve({ data, response: { ok: true, status: 200 } });

function type(id: string, code: string, title: string, status = "active") {
  return { id, code, title, status, version: 1, current_version: 1, forms: [], ignored_reasons: [] };
}

function renderPage(types: unknown[] | null, role = "tenant-user") {
  const get = vi.fn<(path: string) => Reply>((path) => {
    if (path === "/api/documents") {
      const rows = [1, 2].map((n) => ({ id: DOC(n), file_name: `made-up-${n}.pdf`, received_at: "2026-12-01T12:00:00Z", status: "ready", page_count: 2 }));
      return ok({ documents: rows, total: 2, page: 1, page_size: 50, start: "", end: "" });
    }
    if (path === "/api/analysis/models") return ok({ models: [{ id: MODEL, name: "Made-up Small" }], default: MODEL });
    if (path === "/api/analyses") return ok([]);
    if (path === "/api/envelope-types") {
      if (types === null) return Promise.resolve({ error: { detail: "nope" }, response: { ok: false, status: 500 } });
      return ok({ envelope_types: types, built_in_forms: [], ignorable: [], never_ignored: [] });
    }
    if (path === "/api/packages") return ok({ packages: [] });
    throw new Error(`unexpected request: ${path}`);
  });
  const post = vi.fn<(path: string, options?: Options) => Reply>(() => ok(result()));
  const session = { api: { GET: get, POST: post }, me: { role } } as unknown as Session;
  const { unmount } = render(
    <SessionContext.Provider value={session}>
      <MemoryRouter initialEntries={["/analysis"]}>
        <ContractAnalysis />
      </MemoryRouter>
    </SessionContext.Provider>,
  );
  return { get, post, unmount };
}

const chooseFirst = async () => {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("checkbox", { name: /^Choose made-up-1\.pdf,/ }));
  return user;
};

afterEach(() => {
  vi.clearAllMocks();
});

describe("the choice of an envelope type", () => {
  it("is offered to whoever runs the analysis, lists active types only, and is sent when chosen", async () => {
    const { post } = renderPage([type(TYPE, "ECLOSE", "Closing set"), type(RETIRED, "EOLD", "Old set", "retired")]);
    const user = await chooseFirst();
    const field = await screen.findByText(TEXT.typeField);
    expect(field).toBeInTheDocument();
    expect(screen.getByText(TEXT.typeFieldHelp)).toBeInTheDocument();
    const select = screen.getByTestId("analysis-type-select");
    // Nothing is chosen to begin with.
    expect(within(select).getByText(TEXT.typeNone)).toBeInTheDocument();
    await user.click(within(select).getByRole("button"));
    const options = (await screen.findAllByRole("option")).map((o) => o.textContent);
    // The option that is selected is drawn with its label twice; the retired type is not offered.
    expect(options).toHaveLength(2);
    expect(options[0]).toContain(TEXT.typeNone);
    expect(options[1]).toBe("ECLOSE · Closing set");
    expect(options.join(" ")).not.toContain("EOLD");
    await user.click(screen.getByRole("option", { name: "ECLOSE · Closing set" }));
    await user.click(screen.getByRole("button", { name: "Run analysis" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0]?.[1]?.body).toEqual({ document_ids: [DOC(1)], model_id: MODEL, envelope_type_id: TYPE });
    expect(await screen.findByTestId("analysis-type-check")).toBeInTheDocument();
  });

  it("sends no type when none is chosen: the request is what it was", async () => {
    const { post } = renderPage([type(TYPE, "ECLOSE", "Closing set")]);
    const user = await chooseFirst();
    await screen.findByText(TEXT.typeField);
    await user.click(screen.getByRole("button", { name: "Run analysis" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0]?.[1]?.body).toEqual({ document_ids: [DOC(1)], model_id: MODEL });
  });

  it("is not shown when the tenant has no active type, or the list cannot be read; the analysis still runs", async () => {
    for (const types of [[], [type(RETIRED, "EOLD", "Old set", "retired")], null]) {
      const { get, post, unmount } = renderPage(types);
      const user = await chooseFirst();
      await waitFor(() => expect(get.mock.calls.some(([path]) => path === "/api/envelope-types")).toBe(true));
      expect(screen.queryByText(TEXT.typeField)).toBeNull();
      await user.click(screen.getByRole("button", { name: "Run analysis" }));
      await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
      expect(post.mock.calls[0]?.[1]?.body).toEqual({ document_ids: [DOC(1)], model_id: MODEL });
      unmount();
      vi.clearAllMocks();
    }
  });
});

describe("the block a result shows", () => {
  it("stands between the overview and the findings, and names the type and its version", () => {
    const { container } = render(<AnalysisResult result={result()} onOpen={() => undefined} />);
    const order = [...container.querySelectorAll("[data-testid]")].map((el) => el.getAttribute("data-testid"));
    expect(order.indexOf("analysis-overview")).toBeLessThan(order.indexOf("analysis-type-check"));
    expect(order.indexOf("analysis-type-check")).toBeLessThan(order.indexOf("analysis-nothing-found"));
    expect(screen.getByTestId("analysis-type-heading")).toHaveTextContent("ECLOSE · Closing set (version 2)");
    expect(screen.getByTestId("analysis-type-counts")).toHaveTextContent(
      "2 of 3 expected forms are present. 2 of 3 required fields are filled.",
    );
    expect(screen.getByTestId("analysis-type-how")).toHaveTextContent(TEXT.typeHow);
  });

  it("lists each form with one of two words, and each required field with one of two", () => {
    render(<AnalysisResult result={result()} onOpen={() => undefined} />);
    const forms = within(screen.getByTestId("analysis-type-forms")).getAllByRole("row").slice(1);
    expect(forms.map((row) => within(row).getAllByRole("cell").map((cell) => cell.textContent))).toEqual([
      ["Promissory note", "expected", expect.stringMatching(/^made-up-note\.pdf/), "present"],
      ["Loan application", "expected", expect.stringMatching(/^made-up-application\.pdf.*made-up-note\.pdf/), "present"],
      ["Pay stub", "expected", "none", "not found"],
      [HOSTILE, "optional", "none", "not found"],
    ]);
    const fields = within(screen.getByTestId("analysis-type-fields")).getAllByRole("row").slice(1);
    expect(fields.map((row) => within(row).getAllByRole("cell").map((cell) => cell.textContent))).toEqual([
      ["Borrower", "Promissory note", expect.stringMatching(/^made-up-note\.pdf \(received .*\), page 1$/), "filled"],
      ["Maturity date", "Promissory note", "none", "not filled"],
      [HOSTILE, "Promissory note", "none", "filled"],
    ]);
  });

  it("shows a tenant's wording as text: no markup and no markdown is read", () => {
    const { container } = render(<AnalysisResult result={result()} onOpen={() => undefined} />);
    expect(container.querySelector('[data-testid="analysis-type-check"] :is(b, strong, em, img, a[href], script)')).toBeNull();
  });

  it("shows a state it does not know as the cautious word, never as it came", () => {
    const odd = {
      ...CHECK,
      forms: [{ ...CHECK.forms[0], state: "certainly there" }],
      fields: [{ ...CHECK.fields[0], state: "verified" }],
    } as unknown as Checked;
    render(<AnalysisResult result={result({ type_check: odd })} onOpen={() => undefined} />);
    const block = screen.getByTestId("analysis-type-check");
    expect(block).not.toHaveTextContent("certainly there");
    expect(block).not.toHaveTextContent("verified");
    expect(within(screen.getByTestId("analysis-type-forms")).getAllByRole("cell")[3]).toHaveTextContent("not found");
    expect(within(screen.getByTestId("analysis-type-fields")).getAllByRole("cell")[3]).toHaveTextContent("not filled");
  });

  it("is not there for an analysis with no type, and says so when no form has a required field", () => {
    const { unmount } = render(<AnalysisResult result={result({ type_check: null })} onOpen={() => undefined} />);
    expect(screen.queryByTestId("analysis-type-check")).toBeNull();
    unmount();
    render(<AnalysisResult result={result({ type_check: { ...CHECK, fields: [], fields_missing: 0 } })} onOpen={() => undefined} />);
    expect(screen.getByTestId("analysis-type-no-fields")).toHaveTextContent(TEXT.typeNoFields);
    expect(screen.getByTestId("analysis-type-counts")).toHaveTextContent("2 of 3 expected forms are present.");
    expect(screen.getByTestId("analysis-type-counts")).not.toHaveTextContent("required");
  });
});

describe("the check's own words", () => {
  it("are two for a form and two for a field, and none a finding may not use", () => {
    expect(FORM_STATE_TEXT).toEqual({ present: "present", not_found: "not found" });
    expect(FIELD_STATE_TEXT).toEqual({ filled: "filled", not_filled: "not filled" });
    expect(EXPECTED_TEXT).toEqual({ expected: "expected", optional: "optional" });
    for (const sentence of [TEXT.typeField, TEXT.typeFieldHelp, TEXT.typeCheck, TEXT.typeHow, TEXT.typeNoFields]) {
      expect(forbiddenIn(sentence)).toEqual([]);
      // The block is no summary: that word is the Envelope summary's.
      expect(sentence).not.toMatch(/summar/i);
    }
  });

  it("count in the singular and the plural, and never below nothing", () => {
    const one = { forms: [CHECK.forms[0]], fields: [CHECK.fields[0]], forms_missing: 0, fields_missing: 0 } as Checked;
    expect(typeCounts(one)).toBe("1 of 1 expected form is present. 1 of 1 required field is filled.");
    expect(typeCounts({ ...CHECK, forms_missing: 99, fields_missing: 99 })).toBe(
      "0 of 3 expected forms are present. 0 of 3 required fields are filled.",
    );
    expect(typeHeading(CHECK)).toBe("ECLOSE · Closing set (version 2)");
    expect(checkedFormName(CHECK.forms[1] as Checked["forms"][number])).toBe("Loan application");
    expect(checkedFormName({ ...CHECK.forms[1], built_in: "some_new_form" } as unknown as Checked["forms"][number])).toBe("some_new_form");
  });
});
