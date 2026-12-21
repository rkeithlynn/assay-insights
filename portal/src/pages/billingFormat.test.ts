/** Billing's numbers, and what an answer cost on the Ask page (owner, 2026-12-07). */

import { describe, expect, it } from "vitest";

import { costText, secondsText, timingText, usageText } from "./Ask";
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

describe("how long an answer took", () => {
  const cost = { model: "Claude Haiku 5.5", answer_tokens_in: 12480, answer_tokens_out: 214, embedding_tokens_in: 14, embedding_tokens_out: 0, cost: "0.001491" };

  it("says all of it, then the database, the search and the answer model, in seconds", () => {
    expect(timingText({ ...cost, total_ms: 3800, db_wait_ms: 250, search_ms: 500, answer_ms: 3000 })).toBe(
      "took 3.8 s · database 0.3 s · search 0.5 s · answer model 3.0 s · storage and records 0.1 s",
    );
    expect(secondsText(0)).toBe("0.0 s");
    expect(secondsText(15400)).toBe("15.4 s");
    expect(secondsText(1234567)).toBe("1,234.6 s");
  });

  it("says nothing for a question asked before the timings were recorded", () => {
    expect(timingText(cost)).toBeNull();
    expect(timingText({ ...cost, total_ms: null, db_wait_ms: null, search_ms: null, answer_ms: null })).toBeNull();
  });

  it("leaves out a part that was not measured, and never the total", () => {
    expect(timingText({ ...cost, total_ms: 900, db_wait_ms: null, search_ms: 400, answer_ms: null })).toBe(
      "took 0.9 s · search 0.4 s",
    );
    expect(timingText({ ...cost, total_ms: 900 })).toBe("took 0.9 s");
  });

  it("leaves the cost line as it was", () => {
    expect(usageText({ ...cost, total_ms: 3800, db_wait_ms: 250, search_ms: 500, answer_ms: 3000 })).toBe(
      "Claude Haiku 5.5 · answer 12,480 tokens in, 214 out · question embedding 14 tokens in, 0 out · cost $0.001491",
    );
  });
});
