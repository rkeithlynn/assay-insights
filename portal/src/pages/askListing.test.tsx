/** A list answer's own line on the Ask page (owner, 2026-12-22): which fields were treated
 * as the asked thing, the code's counts, and how many ready documents the list does not
 * cover. Words and numbers only. */

import { describe, expect, it } from "vitest";

import { drewOnText, listingText } from "./Ask";

const LIST = {
  fields: ["Loan application: loan amount"],
  ready_documents: 136,
  matched: 12,
  no_field: 96,
  not_compared: 2,
  not_covered: 20,
  shown: 12,
};

describe("a list answer's own line", () => {
  it("names the field, gives the counts and says what is not covered", () => {
    expect(listingText(LIST)).toBe(
      "Searched all 136 ready documents by this field: Loan application: loan amount. " +
        "12 matched; 96 had no such field; 2 had a value that could not be compared. " +
        "General forms are not covered: 20 of the 136 have no built-in form.",
    );
  });

  it("names every field that was treated as the asked thing", () => {
    const two = { ...LIST, fields: ["Loan application: employer name", "Pay stub: employer name"], not_compared: 0 };
    expect(listingText(two)).toBe(
      "Searched all 136 ready documents by these fields: Loan application: employer name; Pay stub: employer name. " +
        "12 matched; 96 had no such field. " +
        "General forms are not covered: 20 of the 136 have no built-in form.",
    );
  });

  it("writes one document as one, and large numbers with separators", () => {
    expect(listingText({ ...LIST, ready_documents: 1, matched: 1, no_field: 0, not_compared: 0, not_covered: 1 })).toBe(
      "Searched all 1 ready document by this field: Loan application: loan amount. " +
        "1 matched; 0 had no such field. " +
        "General forms are not covered: 1 of the 1 has no built-in form.",
    );
    expect(listingText({ ...LIST, ready_documents: 12345, no_field: 1200 })).toContain("Searched all 12,345 ready documents");
    expect(listingText({ ...LIST, ready_documents: 12345, no_field: 1200 })).toContain("1,200 had no such field");
  });

  it("says nothing for an answer that is no list, which keeps its own line", () => {
    expect(listingText(null)).toBeNull();
    expect(listingText(undefined)).toBeNull();
    expect(drewOnText({ documents: 8, ready_documents: 112 })).toBe("Drew on 8 of 112 ready documents");
  });
});

describe("a list by the signed date (owner, 2026-12-22)", () => {
  const SIGNED = "Signed date (from the e-signature audit trail)";

  it("says how many documents have no audit trail, in those words, and not no such field", () => {
    const signed = { ...LIST, fields: [SIGNED], matched: 31, no_field: 54, no_audit_trail: 54, not_compared: 0 };
    expect(listingText(signed)).toBe(
      `Searched all 136 ready documents by this field: ${SIGNED}. ` +
        "31 matched; 54 had no audit trail. " +
        "General forms are not covered: 20 of the 136 have no built-in form.",
    );
    expect(listingText(signed)).not.toContain("no such field");
  });

  it("with another field, tells the two apart: the count with no audit trail is part of the other", () => {
    const both = { ...LIST, fields: ["Loan application: loan amount", SIGNED], matched: 4, no_field: 100, no_audit_trail: 7 };
    expect(listingText(both)).toBe(
      `Searched all 136 ready documents by these fields: Loan application: loan amount; ${SIGNED}. ` +
        "4 matched; 93 had no such field; 7 had no audit trail; 2 had a value that could not be compared. " +
        "General forms are not covered: 20 of the 136 have no built-in form.",
    );
  });

  it("says none when every document has an audit trail", () => {
    expect(listingText({ ...LIST, fields: [SIGNED], no_field: 0, no_audit_trail: 0, not_compared: 0 })).toContain(
      "12 matched; 0 had no audit trail. ",
    );
  });

  it("leaves a list that does not name the signed date as it was", () => {
    expect(listingText({ ...LIST, no_audit_trail: null })).toBe(listingText(LIST));
    expect(listingText(LIST)).not.toContain("audit trail");
  });
});
