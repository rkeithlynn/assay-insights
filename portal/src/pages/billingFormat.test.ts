/** Billing's numbers, and what an answer cost on the Ask page (owner, 2026-12-07). */

import { describe, expect, it } from "vitest";

import { costText, usageText } from "./Ask";
import { countText, dollars } from "./Billing";

describe("billing's numbers", () => {
  it("shows counts with separators and dollars with the places a small amount needs", () => {
    expect(countText(6724873)).toBe("6,724,873");
    expect(dollars("1.305926")).toBe("$1.31");
    expect(dollars("0.000500")).toBe("$0.0005");
    expect(dollars("0")).toBe("$0.00");
    expect(dollars("1234.5")).toBe("$1,234.50");
  });
});

describe("what an answer cost", () => {
  it("names the model, both calls' tokens and the cost", () => {
    expect(
      usageText({ model: "Claude Haiku 5.5", answer_tokens_in: 12480, answer_tokens_out: 214, embedding_tokens_in: 14, embedding_tokens_out: 0, cost: "0.001491" }),
    ).toBe("Claude Haiku 5.5 · answer 12,480 tokens in, 214 out · question embedding 14 tokens in, 0 out · cost $0.001491");
    expect(costText("0.25")).toBe("$0.25");
    expect(usageText({ model: null, answer_tokens_in: 0, answer_tokens_out: 0, embedding_tokens_in: 0, embedding_tokens_out: 0, cost: "0" })).toMatch(
      /^Answer model not recorded · /,
    );
  });
});
