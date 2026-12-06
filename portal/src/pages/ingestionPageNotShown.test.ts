import { describe, expect, it } from "vitest";

import { reviewLines, reviewText } from "./ingestionFormat";

// A field that named a page its call was not shown is left out by itself, and that is a
// reason for review (owner, 2026-12-01). Before, the whole answer was refused for it.
describe("a value that named a page it could not have come from", () => {
  it("is said in plain words, never as the stored code", () => {
    const words = reviewText("page_not_shown");
    expect(words).toBe("A value named a page it could not have come from, and was left out");
    expect(words).not.toContain("_");
  });

  it("is a reason to check, beside the others", () => {
    expect(reviewLines(["page_not_shown", "ungrounded_value"])).toEqual([
      "A value named a page it could not have come from, and was left out",
      "Some values were not found on the page they were read from",
    ]);
  });
});
