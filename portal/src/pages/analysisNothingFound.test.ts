/** Contract Analysis's sentence for an analysis with no finding says what that does not mean
 * (owner, 2026-12-27). */

import { describe, expect, it } from "vitest";

import { TEXT } from "./analysisText";

describe("the sentence for an analysis with no finding", () => {
  it("says that this is what was found, and not everything that could be", () => {
    expect(TEXT.nothingFound).toBe(
      "No conflict or concern was found among these documents. That is what this analysis found, not everything that could be found.",
    );
    // The same when the model's part could not be produced and only code's checks ran.
    expect(TEXT.nothingFoundByChecks).toBe(
      "The checks in code found no conflict or concern among these documents. That is what these checks found, not everything that could be found.",
    );
    // Neither makes a determination: no word of the kind a finding may not use.
    for (const sentence of [TEXT.nothingFound, TEXT.nothingFoundByChecks]) {
      expect(sentence).not.toMatch(/approve|decline|fraud|forg|genuine|valid|clean|in order|safe|recommend/i);
    }
  });
});
