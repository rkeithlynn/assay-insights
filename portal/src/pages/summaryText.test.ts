/** The Envelope summary's own sentences (owner, 2026-12-27), and the separation between the
 * Envelope summary (external: what a signer is shown) and Contract Analysis (internal). */

import { describe, expect, it } from "vitest";

import analysisPanelSource from "./AnalysisModelsPanel.tsx?raw";
import analysisTextSource from "./analysisText.ts?raw";
import { TEXT as ANALYSIS_TEXT } from "./analysisText";
import analysisPageSource from "./ContractAnalysis.tsx?raw";
import summaryPageSource from "./EnvelopeSummary.tsx?raw";
import retentionSource from "./RetentionPanel.tsx?raw";
import summaryTextSource from "./summaryText.ts?raw";
import {
  correctedText,
  countsText,
  failedText,
  notShownLines,
  retentionEffect,
  retentionLimits,
  retentionProblem,
  runMessage,
  statusText,
  TEXT,
  usageText,
} from "./summaryText";

const imports = (source: string): string[] => [...source.matchAll(/from\s+"([^"]+)"/g)].map((m) => m[1] ?? "");
const words = (text: string): string[] => text.toLowerCase().match(/[a-z]+/g) ?? [];

describe("the two outputs never share text", () => {
  it("the Envelope summary's page and words import nothing of Contract Analysis", () => {
    for (const source of [summaryPageSource, summaryTextSource, retentionSource]) {
      for (const path of imports(source)) {
        expect(path).not.toMatch(/analysis/i);
        expect(path).not.toMatch(/ContractAnalysis/);
      }
    }
  });

  it("Contract Analysis's page and words import nothing of the Envelope summary", () => {
    for (const source of [analysisPageSource, analysisTextSource, analysisPanelSource]) {
      for (const path of imports(source)) {
        expect(path).not.toMatch(/summaryText|EnvelopeSummary|RetentionPanel/);
      }
    }
  });

  it("no sentence of one page is a sentence of the other", () => {
    // A label of one or two words (Retry, File name) is no sentence; anything longer may not be shared.
    const long = (values: readonly string[]) => new Set(values.filter((v) => words(v).length >= 4));
    const analysis = long(Object.values(ANALYSIS_TEXT));
    for (const sentence of long(Object.values(TEXT))) expect(analysis.has(sentence)).toBe(false);
  });

  it("no sentence of the Envelope summary's page speaks of a finding, a conflict or a concern", () => {
    for (const sentence of Object.values(TEXT)) {
      expect(words(sentence)).not.toEqual(expect.arrayContaining(["finding"]));
      expect(sentence).not.toMatch(/\b(findings?|conflicts?|concerns?|analysis|analys[ei]d)\b/i);
    }
  });

  it("Contract Analysis never calls anything of its own a summary", () => {
    for (const sentence of Object.values(ANALYSIS_TEXT)) expect(sentence).not.toMatch(/summar/i);
  });

  it("the page has no way to send, share, export or download a summary", () => {
    expect(summaryPageSource).not.toMatch(/navigator\.clipboard|mailto:|download=|createObjectURL|api\.(PUT|PATCH|DELETE)\(/);
    for (const label of Object.values(TEXT)) expect(label).not.toMatch(/^(Send|Share|Export|Download|Email|Copy)\b/);
    // The one request that changes anything is the one that makes a summary.
    expect([...summaryPageSource.matchAll(/api\.POST\("([^"]+)"/g)].map((m) => m[1])).toEqual(["/api/summaries"]);
  });

  it("says in so many words that nothing is sent to a signer", () => {
    expect(TEXT.notDelivered).toBe(
      "Nothing is sent to a signer. This page shows a tenant admin exactly what a signer would be given, so that it can be checked.",
    );
    expect(TEXT.boxTitle).toBe("What a signer would be given");
    expect(TEXT.boxNote).toBe("Everything inside this box, and nothing else.");
  });
});

describe("the words outside the signer's box", () => {
  it("counts what the model gave and what is shown", () => {
    expect(countsText(24, 24)).toBe("The model gave 24 statements. Every one is shown.");
    expect(countsText(24, 22)).toBe("The model gave 24 statements. 22 are shown.");
    expect(countsText(2, 1)).toBe("The model gave 2 statements. 1 is shown.");
    expect(countsText(1, 1)).toBe("The model gave 1 statement. Every one is shown.");
  });

  it("says each reason a statement is not shown, in words, and never the stored code", () => {
    expect(notShownLines({ wording: 1, not_grounded: 2, duplicate: 0 })).toEqual([
      "2: its quoted words are not on the page it names",
      "1: it used a word a summary may not use",
    ]);
    expect(notShownLines({ something_new: 3 })).toEqual(["3: another reason"]);
    for (const code of ["not_valid", "not_grounded", "wording", "number_not_in_quotes", "name_not_on_page", "duplicate"]) {
      const [line] = notShownLines({ [code]: 1 });
      expect(line).not.toContain(code);
      expect(line).not.toBe("1: another reason");
    }
  });

  it("says a corrected page only when there is one", () => {
    expect(correctedText(0)).toBeNull();
    expect(correctedText(1)).toBe("1 statement named a page that does not hold its quoted words; the page that does is shown.");
    expect(correctedText(3)).toContain("3 statements named");
  });

  it("says why there is no summary, and the status of a record", () => {
    expect(failedText("model_not_answered")).toContain("no usable answer");
    expect(failedText("no_statement_shown")).toContain("Nothing is shown in its place.");
    expect(failedText("something_else")).toBe("No summary could be made.");
    expect(statusText("complete")).toBe("Complete");
    expect(statusText("failed")).toBe("Not made");
    expect(statusText("other")).toBe("Not known");
  });

  it("says what a summary cost", () => {
    expect(usageText({ model: "Made-up Small", tokens_in: 3120, tokens_out: 4318, cost: "0.002718", duration_ms: 14400 })).toBe(
      "Made-up Small · 3,120 tokens in · 4,318 tokens out · $0.0027 · 14.4 s",
    );
  });

  it("has its own words for a document that is not ready", () => {
    expect(runMessage("document_not_ready")).toBe("This document is not ready. A summary is made of a ready document.");
    expect(runMessage("summary_model_not_selected")).toBe(TEXT.noModel);
    expect(runMessage("unknown_code")).toBeNull();
  });
});

describe("retention's words", () => {
  it("says the limits", () => {
    expect(retentionLimits(1, 396)).toBe("From 1 day to 396 days (13 months). A summary older than this is removed.");
  });

  it("refuses a number outside the limits, and anything that is no whole number", () => {
    expect(retentionProblem("30", 1, 396)).toBeNull();
    expect(retentionProblem("1", 1, 396)).toBeNull();
    expect(retentionProblem("396", 1, 396)).toBeNull();
    expect(retentionProblem("0", 1, 396)).toBe("Enter a number from 1 to 396.");
    expect(retentionProblem("397", 1, 396)).toBe("Enter a number from 1 to 396.");
    expect(retentionProblem("", 1, 396)).toBe("Enter a whole number of days.");
    expect(retentionProblem("1.5", 1, 396)).toBe("Enter a whole number of days.");
    expect(retentionProblem("-3", 1, 396)).toBe("Enter a whole number of days.");
  });

  it("says what a shorter period will remove", () => {
    expect(retentionEffect(30, 0)).toBe("No kept summary is older than 30 days today, so the shorter period removes nothing now.");
    expect(retentionEffect(30, 1)).toBe("1 summary is older than 30 days. Under the shorter period it is to be removed.");
    expect(retentionEffect(1, 12)).toBe("12 summaries are older than 1 day. Under the shorter period they are to be removed.");
  });
});
