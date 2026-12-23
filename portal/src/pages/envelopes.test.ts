/** Envelope types, slice 1 (owner, 2026-12-22): what the screens word and check before Save. */

import { describe, expect, it } from "vitest";

import {
  BUILT_IN_PREFIX,
  CODE_RESERVED,
  CODE_TAKEN,
  codeProblem,
  FIELD_KINDS,
  fieldChoices,
  fieldNameText,
  fieldsSummary,
  fieldUseOf,
  firstRepeat,
  formsSummary,
  formUseOf,
  formUseText,
  hintsProblem,
  kindText,
  NAME_IS_THE_PLATFORMS,
  NAME_TAKEN,
  nameProblem,
  originText,
  pagesOf,
  pagesProblem,
  pagesText,
  PLATFORM_PREFIX,
  reachText,
  textProblem,
} from "./envelopes";

describe("a field's kind", () => {
  it("is one of six, and a whole number is `integer` (the demo's `number` is gone)", () => {
    expect(FIELD_KINDS.map((k) => k.value)).toEqual(["text", "date", "amount", "integer", "code", "percent"]);
    expect(kindText("integer")).toBe("Whole number");
    expect(kindText("percent")).toBe("Percent");
    // A kind this build does not know shows as it is stored, never as nothing.
    expect(kindText("something_new")).toBe("something_new");
  });
});

describe("a code", () => {
  it("is up to 10 capitals and digits, never a look-alike of a built-in form, and taken once", () => {
    expect(codeProblem("", [])).toBe("Enter a code.");
    expect(codeProblem("loan", [])).toBe("Use up to 10 capital letters and digits, with no spaces.");
    expect(codeProblem("ELEVENCHARS", [])).toBe("Use up to 10 capital letters and digits, with no spaces.");
    for (const reserved of ["PAYSTUB", "IDDOCUMENT", "AUDITTRAIL"]) expect(codeProblem(reserved, [])).toBe(CODE_RESERVED);
    // A form and an envelope type share one set of codes.
    expect(codeProblem("NOTE", ["NOTE", "ELOAN"])).toBe(CODE_TAKEN);
    expect(codeProblem("ELOAN", ["NOTE", "ELOAN"])).toBe(CODE_TAKEN);
    expect(codeProblem(" NOTE2 ", ["NOTE", "ELOAN"])).toBeUndefined();
  });
});

describe("a field's name", () => {
  const platform = ["applicant_name", "loan_amount"];

  it("is not one of the platform's, compared without case, spacing or punctuation", () => {
    expect(nameProblem("Applicant name", [], platform)).toBe(NAME_IS_THE_PLATFORMS);
    expect(nameProblem("loan-amount", [], platform)).toBe(NAME_IS_THE_PLATFORMS);
    expect(nameProblem("Loan amount financed", [], platform)).toBeUndefined();
  });

  it("is not another of the tenant's active fields", () => {
    expect(nameProblem("maturity  DATE", ["Maturity date"], platform)).toBe(NAME_TAKEN);
    expect(nameProblem("Maturity", ["Maturity date"], platform)).toBeUndefined();
  });

  it("has the allowed characters and length", () => {
    expect(nameProblem("", [], platform)).toBe("Enter a name.");
    expect(nameProblem("loan_number", [], platform)).toBe("Use only letters, digits, spaces and - ' & . , / ( ).");
    expect(nameProblem("x".repeat(61), [], platform)).toBe("Use at most 60 characters.");
    expect(textProblem("  ", 80, "a title")).toBe("Enter a title.");
  });

  it("is shown as typed when it is the tenant's, and in words when it is the platform's", () => {
    expect(fieldNameText("Loan amount (USD)", false)).toBe("Loan amount (USD)");
    expect(fieldNameText("applicant_ssn", true)).toBe("Applicant SSN");
    expect(fieldNameText("loan_term_months", true)).toBe("Loan term months");
  });
});

describe("title hints and pages", () => {
  it("keeps the demo's rules for hints", () => {
    expect(hintsProblem("promissory note; disclosure")).toBe("Separate hints with commas.");
    expect(hintsProblem("a, bb")).toBe("Each hint needs at least 2 characters.");
    expect(hintsProblem("one, two, three, four, five, six")).toBe("Give at most 5 hints.");
    expect(hintsProblem("promissory note, loan disclosure statement")).toBeUndefined();
  });

  it("reads a number of pages: empty is not said, 1 to 1000 is a number, anything else is not", () => {
    expect(pagesOf("")).toBeNull();
    expect(pagesOf(" 12 ")).toBe(12);
    expect(pagesOf("1000")).toBe(1000);
    for (const wrong of ["0", "1001", "-1", "2.5", "two", "12345"]) expect(pagesOf(wrong)).toBeUndefined();
    expect(pagesProblem("", "")).toBeUndefined();
    expect(pagesProblem("2", "9")).toBeUndefined();
    expect(pagesProblem("9", "2")).toBe("The fewest pages cannot be more than the most.");
    expect(pagesProblem("x", "2")).toBe("Enter a whole number from 1 to 1000, or leave it empty.");
  });

  it("says a range of pages in words", () => {
    expect(pagesText(2, 9)).toBe("2 to 9 pages");
    expect(pagesText(3, 3)).toBe("3 pages");
    expect(pagesText(1, 1)).toBe("1 page");
    expect(pagesText(2, null)).toBe("at least 2 pages");
    expect(pagesText(null, 1)).toBe("at most 1 page");
    expect(pagesText(null, undefined)).toBe("any number");
  });
});

describe("forms and fields in a table", () => {
  it("names a tenant's form by its code and a built-in one in words", () => {
    const forms = [{ code: "NOTE", title: "Promissory note" }, { built_in_form: "audit_trail" }, { built_in_form: "paystub" }];
    expect(formsSummary(forms)).toBe("NOTE, E-signature audit trail, Paystub");
    expect(formsSummary([])).toBe("None");
    expect(formUseText(forms[0] ?? {})).toBe("NOTE · Promissory note");
    expect(formUseText(forms[1] ?? {})).toBe("E-signature audit trail (built in)");
    expect(fieldsSummary([{ required: true }, { required: false }])).toBe("2 (1 required)");
    expect(fieldsSummary([])).toBe("None");
  });

  it("says which envelope types a changed form reaches, before it is saved", () => {
    expect(reachText([])).toBe("");
    expect(reachText(["ELOAN"])).toBe("Saving makes a new version of this form and of 1 envelope type that uses it: ELOAN.");
    expect(reachText(["ELOAN", "ECARD"])).toBe("Saving makes a new version of this form and of 2 envelope types that use it: ELOAN, ECARD.");
  });
});

describe("a form's field choices", () => {
  const definitions = [
    { id: "a", name: "Loan amount", kind: "amount", status: "active", sensitive: false },
    { id: "b", name: "Account number", kind: "code", status: "active", sensitive: true },
    { id: "c", name: "Old reference", kind: "code", status: "retired", sensitive: false },
  ];
  const platform = [{ name: "applicant_ssn", kind: "code", sensitive: true }];

  it("offers the tenant's active fields and the platform's, each with its kind", () => {
    const [own, platforms] = fieldChoices(definitions, platform, []);
    expect(own?.options).toEqual([
      { value: "a", label: "Loan amount", description: "Amount" },
      { value: "b", label: "Account number", description: "Code or reference, sensitive" },
    ]);
    expect(platforms?.options).toEqual([{ value: `${PLATFORM_PREFIX}applicant_ssn`, label: "Applicant SSN", description: "Code or reference, sensitive" }]);
  });

  it("keeps a retired field only for a form that already uses it", () => {
    const [own] = fieldChoices(definitions, platform, ["c"]);
    expect(own?.options.map((o) => o.label)).toEqual(["Loan amount", "Account number", "Old reference (retired)"]);
  });

  it("sends a choice as the API takes it", () => {
    expect(fieldUseOf("a")).toEqual({ definition_id: "a", platform_field: null });
    expect(fieldUseOf(`${PLATFORM_PREFIX}applicant_ssn`)).toEqual({ definition_id: null, platform_field: "applicant_ssn" });
    expect(formUseOf("f")).toEqual({ form_type_id: "f", built_in_form: null });
    expect(formUseOf(`${BUILT_IN_PREFIX}paystub`)).toEqual({ form_type_id: null, built_in_form: "paystub" });
  });

  it("finds the first value that stands twice, and an empty row is no value", () => {
    expect(firstRepeat(["a", "", "b", "", "a"])).toBe(4);
    expect(firstRepeat(["a", "", ""])).toBe(-1);
  });
});

describe("how a document came to have its type", () => {
  it("says assigned, chosen at upload or cleared, with who only when that was sent", () => {
    const day = new Date("2026-12-20T15:04:00Z").toLocaleDateString();
    expect(originText("assigned", "ada@example.test", "2026-12-20T15:04:00Z")).toBe(`Assigned by ada@example.test on ${day}.`);
    expect(originText("upload", null, "2026-12-20T15:04:00Z")).toBe(`Chosen for its batch at upload on ${day}.`);
    expect(originText("cleared", null, null)).toBe("Cleared.");
    expect(originText(null, null, null)).toBe("");
  });
});
