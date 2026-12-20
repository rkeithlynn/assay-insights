import { describe, expect, it } from "vitest";

import {
  CODE_PATTERN,
  fieldsSummary,
  nextIgnored,
  parseHints,
  reasonChoices,
} from "./doctypes";
import { reviewText } from "./ingestionFormat";

const IGNORABLE = ["low_split_confidence", "ungrounded_value"];

describe("document types (owner, 2026-12-07)", () => {
  it("reads title hints by line or comma and drops blanks", () => {
    expect(parseHints("loan packet, promissory note\n\n receipt ,")).toEqual([
      "loan packet",
      "promissory note",
      "receipt",
    ]);
  });

  it("offers only ignorable reasons, and never a reason that cannot be ignored", () => {
    const choices = reasonChoices(
      ["low_split_confidence", "no_text"],
      IGNORABLE,
    );
    expect(choices.map((c) => [c.code, c.ignorable])).toEqual([
      ["low_split_confidence", true],
      ["no_text", false],
    ]);
    expect(
      nextIgnored(
        ["ungrounded_value"],
        ["low_split_confidence", "no_text"],
        IGNORABLE,
      ),
    ).toEqual(["low_split_confidence", "ungrounded_value"]);
  });

  it("words a missing required field, and never shows its code", () => {
    expect(reviewText("required_field_missing")).toBe(
      "A field this document's type requires was not found",
    );
  });

  it("checks a code as the API does", () => {
    expect(CODE_PATTERN.test("LOAN1")).toBe(true);
    expect(CODE_PATTERN.test("loan")).toBe(false);
    expect(CODE_PATTERN.test("ABCDEFGHIJK")).toBe(false);
  });

  it("sums up expected fields", () => {
    expect(fieldsSummary([])).toBe("None");
    expect(fieldsSummary([{ required: true }, { required: false }])).toBe(
      "2 (1 required)",
    );
  });
});
