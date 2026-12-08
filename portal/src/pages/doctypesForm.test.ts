/** The document type form's own checks and its close rule (owner, 2026-12-07). */

import { describe, expect, it } from "vitest";

import { ALLOWED_CHARACTERS, checkDraft, CODE_TAKEN, dismissDecision, hasProblems, type DraftToCheck } from "./doctypes";

const GOOD: DraftToCheck = {
  id: null,
  code: "LOANPKT",
  title: "Loan packet",
  hints: "Promissory note, Loan disclosure statement",
  fields: [
    { name: "Borrower", required: true },
    { name: "Loan number", required: true },
  ],
};

describe("the form's checks", () => {
  it("passes a good draft", () => {
    expect(checkDraft(GOOD, [])).toEqual({ fields: {} });
    expect(hasProblems(checkDraft(GOOD, []))).toBe(false);
  });

  it("says what is wrong with the code", () => {
    expect(checkDraft({ ...GOOD, code: "" }, []).code).toBe("Enter a code.");
    expect(checkDraft({ ...GOOD, code: "LOAN PKT" }, []).code).toBe("Use up to 10 capital letters and digits, with no spaces.");
    expect(checkDraft({ ...GOOD, code: "ABCDEFGHIJK" }, []).code).toBe("Use up to 10 capital letters and digits, with no spaces.");
    expect(checkDraft(GOOD, ["LOANPKT"]).code).toBe(CODE_TAKEN);
    // An existing type's code cannot change, so it is not checked.
    expect(checkDraft({ ...GOOD, id: "t1", code: "" }, ["LOANPKT"]).code).toBeUndefined();
  });

  it("says what is wrong with the title", () => {
    expect(checkDraft({ ...GOOD, title: "  " }, []).title).toBe("Enter a title.");
    expect(checkDraft({ ...GOOD, title: "x".repeat(81) }, []).title).toBe("Use at most 80 characters.");
    expect(checkDraft({ ...GOOD, title: "Loan <packet>" }, []).title).toBe(ALLOWED_CHARACTERS);
  });

  it("says when hints are not separated by commas, or too many, short or long", () => {
    expect(checkDraft({ ...GOOD, hints: "Promissory note; Loan disclosure" }, []).hints).toBe("Separate hints with commas.");
    expect(checkDraft({ ...GOOD, hints: "a, b, c, d, e, f" }, []).hints).toBe("Give at most 5 hints.");
    expect(checkDraft({ ...GOOD, hints: "Note, x" }, []).hints).toBe("Each hint needs at least 2 characters.");
    expect(checkDraft({ ...GOOD, hints: "word ".repeat(20) }, []).hints).toBe(
      "Each hint may have at most 80 characters. Separate hints with commas.",
    );
    expect(checkDraft({ ...GOOD, hints: "Note #1" }, []).hints).toBe(ALLOWED_CHARACTERS);
    expect(checkDraft({ ...GOOD, hints: "" }, []).hints).toBeUndefined();
  });

  it("marks each field that is not valid, by its place", () => {
    const found = checkDraft(
      {
        ...GOOD,
        fields: [
          { name: "Loan amount", required: false },
          { name: "loan-AMOUNT", required: true },
          { name: "", required: false },
          { name: "", required: true },
          { name: "x".repeat(61), required: false },
          { name: "Rate %", required: false },
        ],
      },
      [],
    );
    expect(found.fields).toEqual({
      1: "Field 1 already has this name.",
      3: "Enter a name, or remove this field.",
      4: "Use at most 60 characters.",
      5: ALLOWED_CHARACTERS,
    });
  });

  it("allows at most 40 fields", () => {
    const fields = Array.from({ length: 41 }, (_, i) => ({ name: `Field ${i}`, required: false }));
    expect(checkDraft({ ...GOOD, fields }, []).fieldList).toBe("Give at most 40 fields.");
  });
});

describe("closing the dialog", () => {
  it("never loses typed work to a click outside, and asks before discarding it", () => {
    expect(dismissDecision("overlay", true)).toBe("stay");
    expect(dismissDecision("closeButton", true)).toBe("ask");
    expect(dismissDecision("keyboard", true)).toBe("ask");
    expect(dismissDecision("cancel", true)).toBe("ask");
    for (const reason of ["overlay", "closeButton", "keyboard", "cancel", undefined]) expect(dismissDecision(reason, false)).toBe("close");
  });
});
