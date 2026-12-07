import { describe, expect, it } from "vitest";

import { reviewText } from "./ingestionFormat";

// A form too long twice, and a value read beside an empty blank (owner, 2026-12-06).
describe("words for the extract step's two new codes", () => {
  it("has words for the note and for the reason", () => {
    expect(reviewText("too_many_values")).toContain("more values than can be kept");
    expect(reviewText("value_beside_a_blank")).toContain("beside an empty blank");
  });
});
