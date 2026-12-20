import { describe, expect, it } from "vitest";

import { answerBlocks, answerWords, NOT_ANSWERED } from "./answerText";
import { homeButtonsFor } from "./Home";
import { i18n, RELATIVE_OPTIONS, receivedRangeOf, THIS_MONTH, YEAR_TO_DATE } from "./Ingestion";

describe("an answer's text (owner, 2026-12-07)", () => {
  it("makes paragraphs of the model's line breaks and lists of its bullets", () => {
    expect(answerBlocks("Two loans are above 30%:\n- Maya Ortiz, 31.90%\n- Priya Raman, 34.50%\n\nOne is just below.")).toEqual([
      { kind: "p", text: "Two loans are above 30%:" },
      { kind: "ul", items: ["Maya Ortiz, 31.90%", "Priya Raman, 34.50%"] },
      { kind: "p", text: "One is just below." },
    ]);
    expect(answerBlocks("1. First\n2. Second")).toEqual([{ kind: "ol", items: ["First", "Second"] }]);
  });

  it("keeps markup as text: nothing becomes HTML, a link or an image", () => {
    const blocks = answerBlocks('<img src="x"> [a link](https://example.com)');
    expect(blocks).toEqual([{ kind: "p", text: '<img src="x"> [a link](https://example.com)' }]);
  });

  it("says once that the documents do not answer the question", () => {
    expect(answerWords(false, "The documents do not answer this question.")).toBe("The documents do not answer this question.");
    expect(answerWords(false, "")).toBe(NOT_ANSWERED);
    expect(answerWords(false, "No credit score is given.")).toBe(`No credit score is given.\n\n${NOT_ANSWERED}`);
    expect(answerWords(true, "31.90%")).toBe("31.90%");
  });
});

describe("the Received filter (owner, 2026-12-07)", () => {
  it("offers six ranges, in order, by name", () => {
    expect(RELATIVE_OPTIONS.map((o) => i18n.formatRelativeRange?.(o))).toEqual([
      "Last 30 minutes",
      "Last hour",
      "Last 24 hours",
      "Last 7 days",
      "This month",
      "Year to date",
    ]);
  });

  it("starts This month and Year to date at the viewer's own midnight on the first", () => {
    const now = new Date(2026, 11, 7, 15, 30);
    const month = receivedRangeOf({ type: "relative", key: THIS_MONTH, amount: 1, unit: "month" }, now);
    expect(month).toEqual({ from: new Date(2026, 11, 1).toISOString(), to: now.toISOString() });
    const year = receivedRangeOf({ type: "relative", key: YEAR_TO_DATE, amount: 1, unit: "year" }, now);
    expect(year.from).toBe(new Date(2026, 0, 1).toISOString());
    const hour = receivedRangeOf({ type: "relative", key: "last-hour", amount: 1, unit: "hour" }, now);
    expect(hour.from).toBe(new Date(now.getTime() - 3_600_000).toISOString());
  });
});

describe("the Home page's buttons (owner, 2026-12-07)", () => {
  it("shows each role only the screens of its navigation", () => {
    expect(homeButtonsFor("tenant-admin").map((b) => b.id)).toEqual(["ask", "upload", "ingestion", "users"]);
    expect(homeButtonsFor("tenant-user").map((b) => b.id)).toEqual(["ask", "ingestion"]);
  });
});
