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
  // What every answer has since the numbers add up (owner, 2026-12-22): 136 in all.
  not_matched: 26,
  first_only: false,
};

describe("a list answer's own line", () => {
  it("names the field, gives the counts and says what is not covered", () => {
    expect(listingText(LIST)).toBe(
      "Searched all 136 ready documents by this field: Loan application: loan amount. " +
        "12 matched; 26 did not match; 96 had no such field; 2 had a value that could not be compared. " +
        "General forms are not covered: 20 of the 136 have no built-in form.",
    );
  });

  it("names every field that was treated as the asked thing", () => {
    const two = { ...LIST, fields: ["Loan application: employer name", "Pay stub: employer name"], not_compared: 0, not_matched: 28 };
    expect(listingText(two)).toBe(
      "Searched all 136 ready documents by these fields: Loan application: employer name; Pay stub: employer name. " +
        "12 matched; 28 did not match; 96 had no such field. " +
        "General forms are not covered: 20 of the 136 have no built-in form.",
    );
  });

  it("writes one document as one, and large numbers with separators", () => {
    expect(listingText({ ...LIST, ready_documents: 1, matched: 1, not_matched: 0, no_field: 0, not_compared: 0, not_covered: 1 })).toBe(
      "Searched all 1 ready document by this field: Loan application: loan amount. " +
        "1 matched; 0 did not match; 0 had no such field. " +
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
    const signed = { ...LIST, fields: [SIGNED], matched: 31, not_matched: 51, no_field: 54, no_audit_trail: 54, not_compared: 0 };
    expect(listingText(signed)).toBe(
      `Searched all 136 ready documents by this field: ${SIGNED}. ` +
        "31 matched; 51 did not match; 54 had no audit trail. " +
        "The signed date is read from any document's audit trail, a general form's included.",
    );
    expect(listingText(signed)).not.toContain("no such field");
  });

  it("with another field, tells the two apart: the count with no audit trail is part of the other", () => {
    const both = { ...LIST, fields: ["Loan application: loan amount", SIGNED], matched: 4, not_matched: 30, no_field: 100, no_audit_trail: 7 };
    expect(listingText(both)).toBe(
      `Searched all 136 ready documents by these fields: Loan application: loan amount; ${SIGNED}. ` +
        "4 matched; 30 did not match; 93 had no such field; 7 had no audit trail; 2 had a value that could not be compared. " +
        "General forms are not covered: 20 of the 136 have no built-in form.",
    );
  });

  it("says none when every document has an audit trail", () => {
    expect(listingText({ ...LIST, fields: [SIGNED], not_matched: 124, no_field: 0, no_audit_trail: 0, not_compared: 0 })).toContain(
      "12 matched; 124 did not match; 0 had no audit trail. ",
    );
  });

  it("leaves a list that does not name the signed date as it was", () => {
    expect(listingText({ ...LIST, no_audit_trail: null })).toBe(listingText(LIST));
    expect(listingText(LIST)).not.toContain("audit trail");
  });
});

describe("what ran, in the code's own words (owner, 2026-12-22)", () => {
  const SIGNED = "Signed date (from the e-signature audit trail)";
  const RAN = { ...LIST, not_matched: 26, first_only: false };

  it("states the one condition with its field, its comparison and its value", () => {
    const one = { ...RAN, conditions: ["Loan application: loan amount is above 300000"] };
    expect(listingText(one)).toContain(
      "by this field: Loan application: loan amount. Condition: Loan application: loan amount is above 300000. 12 matched; ",
    );
  });

  it("states every condition, the order and that only its first is listed", () => {
    const several = {
      ...RAN,
      fields: ["Loan application: loan amount", SIGNED],
      no_audit_trail: 7,
      conditions: ["Loan application: loan amount is above 200000", `${SIGNED} is from 2026-11-01 to 2026-11-30, both days included`],
      sorted_by: `${SIGNED}, latest first`,
      first_only: true,
    };
    expect(listingText(several)).toContain(
      "Conditions, every one of which a document had to meet: Loan application: loan amount is above 200000; " +
        `${SIGNED} is from 2026-11-01 to 2026-11-30, both days included. ` +
        `Sorted by ${SIGNED}, latest first. ` +
        "Only the first of that order is listed, with the documents that share it, 50 at most. 12 matched; ",
    );
  });

  it("says a sort alone has no condition", () => {
    const alone = { ...RAN, conditions: [], sorted_by: "Loan application: loan term months, largest first" };
    expect(listingText(alone)).toContain(". No condition. Sorted by Loan application: loan term months, largest first. 12 matched; ");
  });

  it("says nothing of conditions for an answer whose plan could not be read", () => {
    expect(listingText({ ...RAN, conditions: null })).not.toContain("ondition");
  });

  it("gives numbers that add up to the ready documents", () => {
    const text = listingText({ ...RAN, conditions: [] }) ?? "";
    expect(text).toContain("12 matched; 26 did not match; 96 had no such field; 2 had a value that could not be compared.");
    expect(12 + 26 + 96 + 2).toBe(RAN.ready_documents);
  });
});

describe("the conditions stand above the rows (owner, 2026-12-22)", () => {
  const SIGNED = "Signed date (from the e-signature audit trail)";
  const condition = `${SIGNED} is from 2026-11-01 to 2026-11-30, both days included`;
  const list = {
    ...LIST,
    fields: [SIGNED],
    no_field: 54,
    no_audit_trail: 54,
    not_compared: 0,
    not_matched: 70,
    conditions: [condition],
    sorted_by: `${SIGNED}, latest first`,
  };
  const answer = `Condition: ${condition}. Sorted by ${SIGNED}, latest first. 12 of 136 ready documents match.\n\n- a.pdf: signed 2026-11-03 (UTC)`;

  it("does not repeat in the line what the answer's own text states", () => {
    const line = listingText(list, answer) ?? "";
    expect(line).toBe(
      `Searched all 136 ready documents by this field: ${SIGNED}. ` +
        "12 matched; 70 did not match; 54 had no audit trail. " +
        "The signed date is read from any document's audit trail, a general form's included.",
    );
    expect(line).not.toContain("Condition");
    expect(line).not.toContain("Sorted by");
  });

  it("states them in the line for an answer whose text does not have them, as one stored before", () => {
    const old = "Documents signed in November (any year). 12 of 136 ready documents match.\n\n- a.pdf: signed 2026-11-03 (UTC)";
    expect(listingText(list, old)).toContain(`Condition: ${condition}. Sorted by ${SIGNED}, latest first. 12 matched; `);
  });

  it("treats a sort alone the same way", () => {
    const alone = { ...LIST, conditions: [], sorted_by: "Loan application: loan term months, largest first", first_only: true };
    const text = "No condition. Sorted by Loan application: loan term months, largest first. Only the first of that order is listed, with the documents that share it, 50 at most. Of 26 ready documents that have a value, 2 share the first place.";
    expect(listingText(alone, text)).not.toContain("Sorted by");
    expect(listingText(alone, "An older answer.")).toContain("No condition. Sorted by Loan application: loan term months, largest first. Only the first of that order is listed");
  });
});
