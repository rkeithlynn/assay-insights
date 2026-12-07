import { describe, expect, it } from "vitest";

import {
  GROUNDED_BY_POSITION,
  UNDER_ANOTHER_LABEL,
  fieldChecks,
  fieldNotes,
  reviewText,
  type ExtractedField,
} from "./ingestionFormat";

// The two checks by where a value is printed (owner, 2026-12-06).
const base: ExtractedField = { value: "48500.00", masked: false, grounded: true };

describe("a value found under its label in a table", () => {
  it("is a note, never a thing to check", () => {
    const field = { ...base, grounded_by_position: true };
    expect(fieldChecks(field)).toEqual([]);
    expect(fieldNotes(field, null)).toEqual([GROUNDED_BY_POSITION]);
    expect(GROUNDED_BY_POSITION).toBe("Found under its label in a table");
  });

  it("says nothing on a value that is not grounded", () => {
    expect(fieldNotes({ ...base, grounded: false, grounded_by_position: true }, null)).toEqual([]);
  });
});

describe("a value printed by another label", () => {
  it("is a thing to check, on a value that is on the page", () => {
    expect(fieldChecks({ ...base, label_check: "another_label" })).toEqual([UNDER_ANOTHER_LABEL]);
    expect(UNDER_ANOTHER_LABEL).toBe("Printed by another label");
  });

  it("is nothing for every other code, or a field written before it", () => {
    for (const code of ["label_matches", "no_label_near", "in_running_text", "positions_not_known", null]) {
      expect(fieldChecks({ ...base, label_check: code })).toEqual([]);
    }
    expect(fieldChecks(base)).toEqual([]);
  });

  it("has words for the step's reason and its note", () => {
    expect(reviewText("value_under_another_label")).toContain("another label");
    expect(reviewText("grounded_by_position")).toContain("under their label in a table");
  });
});
