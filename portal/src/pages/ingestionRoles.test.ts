import { describe, expect, it } from "vitest";

import { ROLE_TERM_DIFFERS, UNDER_ANOTHER_LABEL, fieldChecks, reviewText, type ExtractedField } from "./ingestionFormat";

// A party bound by a defined term to another role than its label names (owner, 2026-12-06).
const base: ExtractedField = { value: "Example Lending Company", masked: false, grounded: true };

describe("a party named as another role in the document", () => {
  it("is a thing to check, with words of its own", () => {
    expect(fieldChecks({ ...base, label_check: "role_term_differs" })).toEqual([ROLE_TERM_DIFFERS]);
    expect(ROLE_TERM_DIFFERS).toBe("Named as another role in the document");
    expect(fieldChecks({ ...base, label_check: "another_label" })).toEqual([UNDER_ANOTHER_LABEL]);
  });

  it("has words for the step's reason", () => {
    expect(reviewText("role_term_differs")).toContain("another role");
  });
});
