/** Fields, forms and envelope types on Settings (owner, 2026-12-22; slice 1). Rendered (jsdom).
 *
 * What the demo's panel held and this one still holds: a form marks each field that is not
 * valid and asks nothing of the API while one is (the demo's `doctypesForm.test.ts` holds the
 * shared rules; these tests hold the new panels). New here: a field's name may not be the
 * platform's; sensitive stays once set; a changed form says which envelope types it reaches
 * before it is saved. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/client";
import { type Session, SessionContext } from "../session";
import { EnvelopeSettings } from "./EnvelopeSettings";
import { CODE_TAKEN, FIX_FIELDS, NAME_IS_THE_PLATFORMS, SENSITIVE_STAYS } from "./envelopes";

const DEFINITIONS = [
  { id: "d1", name: "Loan amount", kind: "amount", sensitive: false, status: "active", used_by: 1 },
  { id: "d2", name: "Deposit account number", kind: "code", sensitive: true, status: "active", used_by: 0 },
];
const PLATFORM = [
  { name: "applicant_name", kind: "text", sensitive: false },
  { name: "applicant_ssn", kind: "code", sensitive: true },
];
const NOTE = {
  id: "f1",
  code: "NOTE",
  title: "Promissory note",
  title_hints: ["promissory note"],
  status: "active",
  version: 2,
  current_version: 2,
  fields: [{ definition_id: "d1", platform_field: null, name: "Loan amount", kind: "amount", sensitive: false, required: true, hint: null }],
};
const ELOAN = {
  id: "e1",
  code: "ELOAN",
  title: "Loan packet",
  status: "active",
  version: 3,
  current_version: 3,
  pages_min: 2,
  pages_max: 9,
  forms: [
    { form_type_id: "f1", built_in_form: null, code: "NOTE", title: "Promissory note", form_version: 2, expected: true, pages_min: 1, pages_max: 4 },
    { form_type_id: null, built_in_form: "audit_trail", code: null, title: null, form_version: null, expected: true, pages_min: null, pages_max: null },
  ],
  ignored_reasons: ["low_split_confidence"],
};

interface Options {
  params?: { path?: Record<string, string> };
  body?: unknown;
}
type Answer = (path: string, options?: Options) => Promise<unknown>;

const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });

function renderPanels({ usedBy = [{ id: "e1", code: "ELOAN", title: "Loan packet", status: "active" }], post, put }: { usedBy?: unknown[]; post?: Answer; put?: Answer } = {}) {
  const get = vi.fn<Answer>((path) => {
    if (path === "/api/field-definitions") return ok({ definitions: DEFINITIONS, platform: PLATFORM, kinds: [] });
    if (path === "/api/forms") return ok({ forms: [NOTE] });
    if (path === "/api/envelope-types") return ok({ envelope_types: [ELOAN], ignorable: ["low_split_confidence"], never_ignored: ["no_text"], built_in_forms: ["paystub", "audit_trail"] });
    if (path === "/api/forms/{form_id}/used-by") return ok({ envelope_types: usedBy });
    throw new Error(`unexpected request: ${path}`);
  });
  const posted = vi.fn<Answer>(post ?? (() => ok({ id: "new", code: "NEW", version: 1 })));
  const putted = vi.fn<Answer>(put ?? (() => ok({ id: "f1", code: "NOTE", version: 3 })));
  const session = { api: { GET: get, POST: posted, PUT: putted }, me: { role: "tenant-admin" } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <EnvelopeSettings />
    </SessionContext.Provider>,
  );
  return { get, post: posted, put: putted };
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("the three panels", () => {
  it("show the tenant's envelope types, forms and fields, with no stored name", async () => {
    renderPanels();
    const types = within(await screen.findByTestId("envelope-types"));
    expect(await types.findByText("ELOAN")).toBeInTheDocument();
    // The forms in order: the tenant's by its code, a built-in one in words.
    expect(types.getByText("NOTE, E-signature audit trail")).toBeInTheDocument();
    expect(types.getByText("2 to 9 pages")).toBeInTheDocument();
    expect(types.getByText("Some pages may be assigned to the wrong form")).toBeInTheDocument();
    const forms = within(screen.getByTestId("forms"));
    expect(forms.getByText("Promissory note")).toBeInTheDocument();
    expect(forms.getByText("1 (1 required)")).toBeInTheDocument();
    const fields = within(screen.getByTestId("field-definitions"));
    expect(fields.getByText("Deposit account number")).toBeInTheDocument();
    expect(screen.queryByText(/audit_trail|low_split_confidence|applicant_name/)).toBeNull();
  });
});

describe("a new field", () => {
  it("may not have the name of one of the platform's own fields, and nothing is sent", async () => {
    const { post } = renderPanels();
    await userEvent.click(await screen.findByRole("button", { name: "New field" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText("Field name"), "Applicant Name");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(dialog.getByText(NAME_IS_THE_PLATFORMS)).toBeInTheDocument();
    expect(dialog.getByText(FIX_FIELDS)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it("is sent with its name, kind and sensitive mark", async () => {
    const { post } = renderPanels();
    await userEvent.click(await screen.findByRole("button", { name: "New field" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText("Field name"), " Maturity date ");
    await userEvent.click(dialog.getByRole("checkbox", { name: /^Sensitive/ }));
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0]?.[0]).toBe("/api/field-definitions");
    expect(post.mock.calls[0]?.[1]?.body).toEqual({ name: "Maturity date", kind: "text", sensitive: true });
    expect(await screen.findByText("Field Maturity date saved.")).toBeInTheDocument();
  });

  it("shows the API's refusal of a name beside the name", async () => {
    renderPanels({ post: () => Promise.reject(new ApiError(409, "field_name_is_the_platforms")) });
    await userEvent.click(await screen.findByRole("button", { name: "New field" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText("Field name"), "Borrower");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(await dialog.findByText(NAME_IS_THE_PLATFORMS)).toBeInTheDocument();
  });
});

describe("a field that is sensitive", () => {
  it("stays sensitive: its mark cannot be taken back", async () => {
    renderPanels();
    await userEvent.click(await screen.findByRole("button", { name: "Edit field Deposit account number" }));
    const dialog = within(await screen.findByRole("dialog"));
    const mark = dialog.getByRole("checkbox", { name: /^Sensitive/ });
    expect(mark).toBeChecked();
    expect(mark).toBeDisabled();
    expect(dialog.getByText(SENSITIVE_STAYS)).toBeInTheDocument();
    // Its kind cannot be changed either.
    expect(dialog.getByText("A field's kind cannot be changed. Retire it and make a new field instead.")).toBeInTheDocument();
  });
});

describe("a form", () => {
  it("that envelope types hold says which ones a change reaches, and is saved only then", async () => {
    const { put, get } = renderPanels();
    await userEvent.click(await screen.findByRole("button", { name: "Edit form NOTE" }));
    const dialog = within(await screen.findByRole("dialog"));
    const title = dialog.getByLabelText("Form title");
    await userEvent.clear(title);
    await userEvent.type(title, "Promissory note and security agreement");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    const question = await dialog.findByTestId("reach-question");
    expect(question).toHaveTextContent("Saving makes a new version of this form and of 1 envelope type that uses it: ELOAN.");
    expect(get.mock.calls.some(([path]) => path === "/api/forms/{form_id}/used-by")).toBe(true);
    expect(put).not.toHaveBeenCalled();

    // Keep editing sends nothing, and the work is as it was.
    await userEvent.click(dialog.getByRole("button", { name: "Keep editing" }));
    expect(put).not.toHaveBeenCalled();
    expect(dialog.getByLabelText("Form title")).toHaveValue("Promissory note and security agreement");

    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await dialog.findByTestId("reach-question");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0]?.[0]).toBe("/api/forms/{form_id}");
    expect(put.mock.calls[0]?.[1]?.body).toEqual({
      title: "Promissory note and security agreement",
      title_hints: ["promissory note"],
      status: "active",
      fields: [{ definition_id: "d1", platform_field: null, required: true }],
    });
    expect(await screen.findByText("Form NOTE saved (version 3).")).toBeInTheDocument();
  });

  it("that no envelope type holds is saved without a question", async () => {
    const { put } = renderPanels({ usedBy: [] });
    await userEvent.click(await screen.findByRole("button", { name: "Edit form NOTE" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText("Form title"), " 2");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("reach-question")).toBeNull();
  });

  it("marks each field that is not valid and asks nothing of the API", async () => {
    const { post, get } = renderPanels();
    await userEvent.click(await screen.findByRole("button", { name: "New form" }));
    const dialog = within(await screen.findByRole("dialog"));
    // A code another form or envelope type has: the two share one set of codes.
    await userEvent.type(dialog.getByLabelText("Form code"), "eloan");
    await userEvent.type(dialog.getByLabelText("Title hints"), "promissory note; disclosure");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(dialog.getByText(FIX_FIELDS)).toBeInTheDocument();
    expect(dialog.getByText(CODE_TAKEN)).toBeInTheDocument();
    expect(dialog.getByText("Enter a title.")).toBeInTheDocument();
    expect(dialog.getByText("Separate hints with commas.")).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
    expect(get.mock.calls.some(([path]) => path === "/api/forms/{form_id}/used-by")).toBe(false);
  });

  it("shows a code the API refused as taken beside the code", async () => {
    renderPanels({ post: () => Promise.reject(new ApiError(409, "code_taken")) });
    await userEvent.click(await screen.findByRole("button", { name: "New form" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText("Form code"), "DISC");
    await userEvent.type(dialog.getByLabelText("Form title"), "Disclosure");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(await dialog.findByText(CODE_TAKEN)).toBeInTheDocument();
  });
});

describe("an envelope type", () => {
  it("opens with its forms in order, and its code cannot be changed", async () => {
    renderPanels();
    await userEvent.click(await screen.findByRole("button", { name: "Edit envelope type ELOAN" }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByLabelText("Envelope type code")).toBeDisabled();
    expect(dialog.getByLabelText("Envelope type title")).toHaveValue("Loan packet");
    expect(dialog.getByLabelText("Fewest pages")).toHaveValue("2");
    expect(dialog.getByLabelText("Most pages")).toHaveValue("9");
    expect(dialog.getByLabelText("Form 1 most pages")).toHaveValue("4");
    expect(dialog.getByRole("button", { name: /Form 1/ })).toHaveTextContent("NOTE · Promissory note");
    expect(dialog.getByRole("button", { name: /Form 2/ })).toHaveTextContent("E-signature audit trail");
  });

  it("marks pages that are not a range, and asks nothing of the API", async () => {
    const { put } = renderPanels();
    await userEvent.click(await screen.findByRole("button", { name: "Edit envelope type ELOAN" }));
    const dialog = within(await screen.findByRole("dialog"));
    const fewest = dialog.getByLabelText("Fewest pages");
    await userEvent.clear(fewest);
    await userEvent.type(fewest, "12");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(dialog.getByText("The fewest pages cannot be more than the most.")).toBeInTheDocument();
    expect(put).not.toHaveBeenCalled();
  });
});
