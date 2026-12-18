/** Billing's numbers, and what an answer cost on the Ask page (owner, 2026-12-07). */

import { describe, expect, it } from "vitest";

import { costText, usageText } from "./Ask";
import { countText, rowCost, totalCost } from "./Billing";

describe("billing's numbers", () => {
  it("shows counts with separators, a row's cost to four decimal places and the total's to two", () => {
    expect(countText(6724873)).toBe("6,724,873");
    expect(totalCost("1.305926")).toBe("$1.31");
    expect(rowCost("0.000500")).toBe("$0.0005");
    expect(totalCost("0")).toBe("$0.00");
    expect(totalCost("1234.5")).toBe("$1,234.50");
  });

  it("gives every row four decimal places and every total two, whatever the amount (owner, 2026-12-13)", () => {
    expect(rowCost("0.711348")).toBe("$0.7113");
    expect(rowCost("0.477000")).toBe("$0.4770");
    expect(rowCost("0.056209")).toBe("$0.0562");
    expect(rowCost("0.000061")).toBe("$0.0001");
    expect(rowCost("0")).toBe("$0.0000");
    expect(rowCost("1234.5")).toBe("$1,234.5000");
    expect(rowCost(2)).toBe("$2.0000");
    expect(totalCost("0.000500")).toBe("$0.00");
    expect(totalCost("0.711348")).toBe("$0.71");
    expect(totalCost(2)).toBe("$2.00");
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
