/** A document's envelope type in its pane (owner, 2026-12-22; slice 1). Rendered (jsdom).
 *
 * Replaces what the demo's Document type section did, and holds what is new: who gave the
 * type is shown only when the API sent it (tenant admins); a platform field's name is shown
 * in words; "Save as a new envelope type" saves a proposal one step after another. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Api, DocumentEnvelopeView, EnvelopeProposal } from "../api/client";
import { type Session, SessionContext } from "../session";
import { CODE_TAKEN, NOT_YET_APPLIED } from "./envelopes";
import { EnvelopeTypeSection, proposalDraft, proposalProblems, saveProposal } from "./EnvelopeTypeSection";

const DOCUMENT = "3f2d2180-2e99-4991-8cee-0000000000a1";
const ELOAN = {
  id: "e1",
  code: "ELOAN",
  title: "Loan packet",
  status: "active",
  version: 3,
  current_version: 3,
  pages_min: null,
  pages_max: null,
  forms: [],
  ignored_reasons: [],
};

function view(change: Partial<DocumentEnvelopeView> = {}): DocumentEnvelopeView {
  return {
    document_id: DOCUMENT,
    envelope_type: ELOAN,
    origin: "assigned",
    assigned_at: "2026-12-20T15:04:00Z",
    assigned_by: "ada@example.test",
    suggestions: [],
    expected: [
      { name: "Loan amount", kind: "amount", required: true, present: false, platform: false },
      { name: "applicant_ssn", kind: "code", required: false, present: true, platform: true },
    ],
    review: ["low_split_confidence", "no_text"],
    ignored: [],
    applied: false,
    applied_version: null,
    ignorable: ["low_split_confidence"],
    never_ignored: ["no_text"],
    ...change,
  };
}

interface Options {
  params?: { path?: Record<string, string> };
  body?: unknown;
}
type Answer = (path: string, options?: Options) => Promise<unknown>;
const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });

function renderSection(data: DocumentEnvelopeView, { canAct = true, status = "needs_review" } = {}) {
  const get = vi.fn<Answer>((path) => {
    if (path === "/api/documents/{document_id}/envelope") return ok(data);
    if (path === "/api/envelope-types") return ok({ envelope_types: [ELOAN], ignorable: data.ignorable, never_ignored: data.never_ignored, built_in_forms: [] });
    throw new Error(`unexpected request: ${path}`);
  });
  const put = vi.fn<Answer>(() => ok({}));
  const post = vi.fn<Answer>(() => ok({ status: "ready", remaining: [], ignored: ["low_split_confidence"] }));
  const session = { api: { GET: get, PUT: put, POST: post }, me: { role: canAct ? "tenant-admin" : "tenant-user" } } as unknown as Session;
  const onProcessAgain = vi.fn();
  const onDocumentChanged = vi.fn();
  render(
    <SessionContext.Provider value={session}>
      <EnvelopeTypeSection documentId={DOCUMENT} status={status} canAct={canAct} onProcessAgain={onProcessAgain} onDocumentChanged={onDocumentChanged} />
    </SessionContext.Provider>,
  );
  return { get, put, post, onProcessAgain, onDocumentChanged };
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("a document's envelope type", () => {
  it("is shown to a tenant admin with who gave it, its expected fields and what is not applied yet", async () => {
    const { onProcessAgain } = renderSection(view());
    expect(await screen.findByRole("button", { name: /Envelope type/ })).toHaveTextContent("ELOAN · Loan packet");
    const day = new Date("2026-12-20T15:04:00Z").toLocaleDateString();
    expect(screen.getByTestId("envelope-origin")).toHaveTextContent(`Assigned by ada@example.test on ${day}.`);
    expect(screen.getByText(NOT_YET_APPLIED)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Process again" }));
    expect(onProcessAgain).toHaveBeenCalledTimes(1);
    // A platform field's name is in words; the tenant's own is as it was typed.
    const table = within(screen.getByRole("table"));
    expect(table.getByText("Applicant SSN")).toBeInTheDocument();
    expect(table.getByText("Loan amount")).toBeInTheDocument();
    expect(screen.queryByText("applicant_ssn")).toBeNull();
  });

  it("is shown to a tenant user in words, with nothing to change and nobody named", async () => {
    renderSection(view({ assigned_by: null }), { canAct: false });
    expect(await screen.findByText("ELOAN · Loan packet")).toBeInTheDocument();
    const day = new Date("2026-12-20T15:04:00Z").toLocaleDateString();
    expect(screen.getByTestId("envelope-origin")).toHaveTextContent(`Assigned on ${day}.`);
    expect(screen.queryByRole("button", { name: /Envelope type/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Save as a new envelope type" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Ignore review reasons for this type" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Process again" })).toBeNull();
  });

  it("offers a suggestion and a new type only while the document has none", async () => {
    const { put } = renderSection(
      view({ envelope_type: null, origin: null, assigned_at: null, assigned_by: null, expected: [], suggestions: [{ envelope_type_id: "e1", code: "ELOAN", title: "Loan packet", score: 2 }] }),
    );
    expect(await screen.findByRole("button", { name: "Save as a new envelope type" })).toBeInTheDocument();
    expect(screen.queryByTestId("envelope-origin")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Use suggestion: ELOAN" }));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0]?.[0]).toBe("/api/documents/{document_id}/envelope");
    expect(put.mock.calls[0]?.[1]?.body).toEqual({ envelope_type_id: "e1" });
  });

  it("says which version it was processed with when the type has moved on", async () => {
    renderSection(view({ applied: true, applied_version: 2 }));
    expect(await screen.findByText("This document was last processed with version 2 of the type; the type is now at version 3.")).toBeInTheDocument();
    expect(screen.queryByText(NOT_YET_APPLIED)).toBeNull();
  });

  it("lets an admin ignore a reason for the type, never one that cannot be ignored, and applies it at once", async () => {
    const { put, post, onDocumentChanged } = renderSection(view());
    await userEvent.click(await screen.findByRole("button", { name: "Ignore review reasons for this type" }));
    const dialog = within(await screen.findByRole("dialog"));
    const never = dialog.getByRole("checkbox", { name: /No text was found/ });
    expect(never).toBeDisabled();
    expect(dialog.getByText("Cannot be ignored")).toBeInTheDocument();
    await userEvent.click(dialog.getByRole("checkbox", { name: /Some pages may be assigned to the wrong form/ }));
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0]?.[0]).toBe("/api/envelope-types/{envelope_id}/ignored-reasons");
    expect(put.mock.calls[0]?.[1]?.body).toEqual({ reasons: ["low_split_confidence"] });
    expect(post.mock.calls[0]?.[0]).toBe("/api/documents/{document_id}/envelope/apply");
    expect(await screen.findByText("The reasons are ignored for this type. The document is Ready, and questions now include it.")).toBeInTheDocument();
    expect(onDocumentChanged).toHaveBeenCalled();
  });
});

describe("Save as a new envelope type", () => {
  const proposal: EnvelopeProposal = {
    document_id: DOCUMENT,
    title: "Promissory note",
    pages_min: 5,
    pages_max: 5,
    forms: [
      {
        built_in_form: null,
        title: "Promissory note",
        pages_min: 4,
        pages_max: 4,
        fields: [
          { definition_id: "d1", name: "Loan amount", kind: "amount", sensitive: false },
          { definition_id: null, name: "Reference number", kind: "code", sensitive: true },
          { definition_id: null, name: "Left out", kind: "text", sensitive: false },
        ],
      },
      { built_in_form: "audit_trail", title: null, pages_min: 1, pages_max: 1, fields: [] },
    ],
  };

  it("proposes the document's forms in order, every field included and none required", () => {
    const draft = proposalDraft(proposal);
    expect(draft.code).toBe("");
    expect(draft.title).toBe("Promissory note");
    expect(draft.forms.map((f) => f.builtIn)).toEqual([null, "audit_trail"]);
    expect(draft.forms[0]?.fields.map((f) => [f.name, f.include, f.required])).toEqual([
      ["Loan amount", true, false],
      ["Reference number", true, false],
      ["Left out", true, false],
    ]);
  });

  it("needs a code for the type and for each new form, each used once, and none taken", () => {
    const draft = proposalDraft(proposal);
    expect(proposalProblems(draft, [])).toEqual({ code: "Enter a code.", forms: { 0: { code: "Enter a code." } } });
    draft.code = "ELOAN";
    const form = draft.forms[0];
    if (!form) throw new Error("no form");
    form.code = "ELOAN";
    expect(proposalProblems(draft, [])).toEqual({ forms: { 0: { code: "Each code is used once." } } });
    form.code = "NOTE";
    expect(proposalProblems(draft, ["NOTE"])).toEqual({ forms: { 0: { code: CODE_TAKEN } } });
    // A built-in form needs nothing.
    expect(proposalProblems(draft, [])).toEqual({ forms: {} });
  });

  it("saves the new fields, then the form, then the type, then gives the type to the document", async () => {
    const draft = proposalDraft(proposal);
    draft.code = "ELOAN";
    const form = draft.forms[0];
    if (!form) throw new Error("no form");
    form.code = "NOTE";
    const required = form.fields[0];
    const left = form.fields[2];
    if (!required || !left) throw new Error("no field");
    required.required = true;
    left.include = false;
    const calls: [string, string, unknown][] = [];
    const answer = (method: string, made: unknown) => (path: string, options?: Options) => {
      calls.push([method, path, options?.body]);
      return ok(made);
    };
    const api = {
      POST: vi.fn((path: string, options?: Options) => {
        if (path === "/api/field-definitions") return answer("POST", { id: "new-definition" })(path, options);
        if (path === "/api/forms") return answer("POST", { id: "new-form", code: "NOTE" })(path, options);
        return answer("POST", { id: "new-type", code: "ELOAN" })(path, options);
      }),
      PUT: vi.fn(answer("PUT", {})),
    } as unknown as Api;

    expect(await saveProposal(api, DOCUMENT, draft)).toBe("ELOAN");
    expect(calls).toEqual([
      // A field the tenant already has is used as it is; one left out is not made.
      ["POST", "/api/field-definitions", { name: "Reference number", kind: "code", sensitive: true }],
      [
        "POST",
        "/api/forms",
        {
          code: "NOTE",
          title: "Promissory note",
          title_hints: [],
          status: "active",
          fields: [
            { definition_id: "d1", platform_field: null, required: true },
            { definition_id: "new-definition", platform_field: null, required: false },
          ],
        },
      ],
      [
        "POST",
        "/api/envelope-types",
        {
          code: "ELOAN",
          title: "Promissory note",
          pages_min: 5,
          pages_max: 5,
          status: "active",
          forms: [
            { form_type_id: "new-form", built_in_form: null, expected: true, pages_min: 4, pages_max: 4 },
            { built_in_form: "audit_trail", form_type_id: null, expected: true, pages_min: 1, pages_max: 1 },
          ],
        },
      ],
      ["PUT", "/api/documents/{document_id}/envelope", { envelope_type_id: "new-type" }],
    ]);
  });
});
