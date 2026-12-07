import { describe, expect, it } from "vitest";

import { errorText, pageLimitFacts, pageLimitText } from "./ingestionFormat";
import { parsePages } from "./limits";
import { rejectedAtLimit } from "./Ingestion";
import { messageFor } from "../errors";
import { ApiError } from "../api/client";

describe("the page-count field", () => {
  it("takes a whole number from 1 to the ceiling", () => {
    expect(parsePages("100", 250)).toEqual({ value: 100, problem: null });
    expect(parsePages(" 1 ", 250)).toEqual({ value: 1, problem: null });
    expect(parsePages("250", 250)).toEqual({ value: 250, problem: null });
  });

  it("says nothing while the field is empty, and saves nothing", () => {
    expect(parsePages("", 250)).toEqual({ value: null, problem: null });
    expect(parsePages("   ", 250)).toEqual({ value: null, problem: null });
  });

  it("refuses what is not a whole number of at least one page, and says why", () => {
    for (const typed of ["1.5", "-3", "ten", "1e3", "0x10", "12 pages", "9999999999"]) {
      expect(parsePages(typed, 250)).toEqual({ value: null, problem: "Enter a whole number of pages." });
    }
    expect(parsePages("0", 250)).toEqual({ value: null, problem: "Enter at least 1 page." });
  });

  it("refuses a number over the ceiling, and names the ceiling", () => {
    expect(parsePages("251", 250)).toEqual({ value: null, problem: "Enter at most 250 pages." });
    expect(parsePages("1001", 1000)).toEqual({ value: null, problem: "Enter at most 1000 pages." });
  });
});

describe("a document over its tenant's page limit", () => {
  it("tells the tenant how many pages it has, the limit, and what to do", () => {
    expect(pageLimitText(240, 100)).toBe(
      "This document has 240 pages. Your limit is 100. Raise the limit in Settings, then choose Process again.",
    );
    expect(pageLimitText(1, 0)).toBe(errorText("over_page_limit"));
  });

  it("gives a master role the two numbers and no advice", () => {
    expect(pageLimitFacts(240, 100)).toBe("This document has 240 pages. The tenant's limit was 100.");
    expect(pageLimitFacts(240, 100)).not.toMatch(/Settings|Process again|Your/);
  });

  it("has plain words when a number is missing", () => {
    expect(errorText("over_page_limit")).toBe("This document has more pages than the organization's page limit.");
    for (const text of [pageLimitText(null, 100), pageLimitText(240, null), pageLimitFacts(undefined, undefined)]) {
      expect(text).toBe(errorText("over_page_limit"));
    }
  });

  it("uses the limit of the latest rejection", () => {
    const event = { step: "inspect", status: "failed", at: "2026-11-28T12:00:00Z", error_code: "over_page_limit" };
    expect(rejectedAtLimit([])).toBeNull();
    expect(rejectedAtLimit([{ ...event, page_limit: 100 }])).toBe(100);
    expect(
      rejectedAtLimit([
        { ...event, page_limit: 50, attempt: 1 },
        { ...event, step: "text", error_code: "too_many_pages", page_limit: null, attempt: 2 },
        { ...event, page_limit: 100, attempt: 3 },
      ]),
    ).toBe(100);
    // A rejection with no limit recorded is not one to quote.
    expect(rejectedAtLimit([{ ...event, page_limit: null }])).toBeNull();
  });
});

describe("the limits routes' refusals", () => {
  it("has plain words for each", () => {
    expect(messageFor(new ApiError(409, "page_limit_over_ceiling"))).toBe(
      "That is more pages than your organization may allow. Choose a number up to the ceiling shown.",
    );
    expect(messageFor(new ApiError(409, "page_ceiling_over_platform"))).toBe(
      "That is more pages than the platform allows. Choose a number up to the one shown.",
    );
  });
});
