/** Contract Analysis (owner, 2026-12-25): the page's own words and its helpers. The page
 * lists findings; none of its own words may judge the loan, the applicant or a document. */

import { describe, expect, it } from "vitest";

import { ApiError, type AnalysisDocument } from "../api/client";
import { messageFor } from "../errors";
import { canSee, navigationWidth, SCREENS, screensFor } from "../navigation";
import panelSource from "./AnalysisModelsPanel.tsx?raw";
import pageSource from "./ContractAnalysis.tsx?raw";
import {
  canSaveModels,
  countsText,
  DISCLAIMER,
  documentLabels,
  findingsOf,
  FORBIDDEN,
  forbiddenIn,
  GROUPS,
  isDocumentId,
  MAX_DOCUMENTS,
  NOT_SHOWN_OTHER,
  NOT_SHOWN_REASONS,
  notChosenText,
  notShown,
  openLabel,
  ownWords,
  placeLabel,
  quoted,
  receivedTime,
  resultHeading,
  runMessage,
  SOURCE_TEXT,
  statusText,
  TEXT,
  usageText,
} from "./analysisText";

// The API's own refusals of a run, each with the words the owner gave for it.
const REFUSALS: Record<string, string> = {
  analysis_model_not_available: "That model is not available for Contract Analysis. Choose another.",
  document_not_ready: "One of the documents is not ready. Only ready documents can be analysed.",
  document_given_twice: "A document was chosen twice.",
  analysis_too_many_pages: "The documents have more pages together than one analysis reads (120). Choose fewer.",
  analysis_too_large:
    "The documents have more text together than this model reads at once. Choose fewer documents, or a model with more room.",
  analysis_over_cost_cap: "This analysis could cost more than the limit for one analysis. Choose fewer documents or another model.",
  document_text_unavailable: "A document's text could not be read. Try again.",
  analysis_not_available: "Contract Analysis is not available on this system.",
};
const TOO_LONG = "The analysis took too long to answer. It may still finish: look under Earlier analyses in a minute.";

const doc = (seq: number, file_name: string, received_at: string | null): AnalysisDocument => ({
  seq,
  document_id: `00000000-0000-4000-8000-0000000000${String(seq).padStart(2, "0")}`,
  file_name,
  received_at,
});

describe("the page's own words", () => {
  it("begins with the fixed sentence, word for word", () => {
    expect(DISCLAIMER).toBe(
      "This commentary lists what the documents state and where they disagree or raise a concern. It makes no decision and no recommendation about the loan, and it does not judge the applicant or any document's origin.",
    );
  });

  it("finds each word the owner named, in any case and with its endings", () => {
    for (const word of [
      "approve",
      "approved",
      "decline",
      "declined",
      "deny",
      "recommend",
      "recommended",
      "recommendation",
      "fraud",
      "fraudulent",
      "forged",
      "fake",
      "verified",
      "authentic",
      "genuine",
      "valid",
      "invalid",
      "trusted",
      "score",
      "rating",
      "suspicious",
    ]) {
      expect(forbiddenIn(`The loan is ${word}.`), word).toEqual([word]);
      expect(forbiddenIn(word.toUpperCase()), word).toEqual([word]);
    }
    expect(forbiddenIn("Approval was denied; the scores and ratings looked suspiciously good.")).toEqual([
      "approval",
      "denied",
      "scores",
      "ratings",
      "suspiciously",
    ]);
    // A word that only holds one of them inside it is not that word.
    expect(forbiddenIn("The operating statement was forgotten at the underscore.")).toEqual([]);
    expect(FORBIDDEN.length).toBeGreaterThan(15);
  });

  it("uses none of those words in any sentence of its own", () => {
    const sentences = ownWords();
    expect(sentences.length).toBeGreaterThan(50);
    for (const sentence of sentences) expect(forbiddenIn(sentence), sentence).toEqual([]);
    // The sentences that are put together from numbers and names.
    const made = [
      countsText({ findings: 3, findings_code: 1, findings_model: 2 }),
      countsText({ findings: 1, findings_code: 1, findings_model: 0 }),
      ...(notShown({ not_grounded: 2, unknown_reason: 1 })?.lines ?? []),
      notShown({ wording: 1 })?.heading ?? "",
      notShown({ wording: 2 })?.heading ?? "",
      usageText({ model: null, tokens_in: 1, tokens_out: 1, cost: "0.1", duration_ms: 100 }),
      resultHeading("2026-12-25T14:05:00Z"),
      openLabel("2026-12-25T14:05:00Z"),
      placeLabel(new Map(), { document: 4, page: 2 }),
      notChosenText("Claude Haiku"),
      notChosenText(null),
      statusText("something else"),
    ];
    for (const sentence of made) expect(forbiddenIn(sentence), sentence).toEqual([]);
  });

  it("names what it does not do in the fixed sentence, and nowhere else", () => {
    expect(forbiddenIn(DISCLAIMER)).toEqual(["recommendation"]);
    expect(ownWords()).not.toContain(DISCLAIMER);
  });

  it("has none of those words in the page's or the Settings block's source either", () => {
    expect(pageSource.length).toBeGreaterThan(1000);
    expect(panelSource.length).toBeGreaterThan(1000);
    expect(forbiddenIn(pageSource)).toEqual([]);
    expect(forbiddenIn(panelSource)).toEqual([]);
    // Neither file writes a sentence of its own into the page: no text between tags but
    // what a constant or a function of the words' module gives.
    for (const source of [pageSource, panelSource]) {
      expect(source).not.toMatch(/>\s*[A-Z][a-z]+ [a-z]+[^<{]*</);
      expect(source).not.toMatch(/innerHTML|dangerouslySetInnerHTML/);
    }
  });

  it("says each refusal of a run in the owner's words, and none uses a word it may not", () => {
    for (const [code, words] of Object.entries(REFUSALS)) {
      expect(runMessage(new ApiError(409, code)), code).toBe(words);
      expect(messageFor(new ApiError(409, code)), code).toBe(words);
      expect(forbiddenIn(words), code).toEqual([]);
    }
    // A document that is not there: the run's own words, where the rest of the portal says
    // "That document was not found." for one document.
    expect(runMessage(new ApiError(404, "document_not_found"))).toBe("One of the documents was not found.");
    expect(messageFor(new ApiError(404, "document_not_found"))).toBe("That document was not found.");
    expect(TEXT.tookTooLong).toBe(TOO_LONG);
    expect(forbiddenIn(TOO_LONG)).toEqual([]);
  });

  it("tells a run that got no answer, or a gateway's own answer, as one that took too long", () => {
    expect(runMessage(new TypeError("Failed to fetch"))).toBe(TOO_LONG);
    expect(runMessage(new ApiError(504, "http_504"))).toBe(TOO_LONG);
    expect(runMessage(new ApiError(502, "http_502"))).toBe(TOO_LONG);
    expect(runMessage(new ApiError(503, "http_503"))).toBe(TOO_LONG);
    // The API's own 502 and 503 say why, and are told as that.
    expect(runMessage(new ApiError(502, "document_text_unavailable"))).toBe(REFUSALS.document_text_unavailable);
    expect(runMessage(new ApiError(503, "analysis_not_available"))).toBe(REFUSALS.analysis_not_available);
    expect(runMessage(new ApiError(503, "storage_unavailable"))).toBe("Storage did not respond. Try again in a minute.");
    // Anything else of the API's is not called a timeout.
    expect(runMessage(new ApiError(500, "http_500"))).toBe("The request failed (http_500).");
    expect(runMessage(new ApiError(403, "mfa_required"))).toBe(messageFor(new ApiError(403, "mfa_required")));
  });
});

describe("a result's lines", () => {
  it("counts the findings and says who made them", () => {
    expect(countsText({ findings: 3, findings_code: 1, findings_model: 2 })).toBe("3 findings: 1 from checks in code, 2 from the model.");
    expect(countsText({ findings: 0, findings_code: 0, findings_model: 0 })).toBe("0 findings: 0 from checks in code, 0 from the model.");
    expect(countsText({ findings: 1, findings_code: 0, findings_model: 1 })).toBe("1 finding: 0 from checks in code, 1 from the model.");
  });

  it("says each reason a finding of the model's is not shown, with its count", () => {
    expect(NOT_SHOWN_REASONS).toEqual({
      not_grounded: "its quoted words were not found on the page it named",
      one_place_only: "a difference that rested on one place only",
      wording: "its statement used a word a finding may not use",
      number_not_in_quotes: "its statement gave a number its quotes do not show",
      duplicate: "the same as a finding that was already made",
      not_valid: "it was not in the form a finding must have",
    });
    const all = notShown({ not_valid: 6, duplicate: 5, number_not_in_quotes: 4, wording: 3, one_place_only: 2, not_grounded: 1 });
    expect(all?.heading).toBe("21 findings of the model's are not shown:");
    expect(all?.lines).toEqual([
      "1: its quoted words were not found on the page it named",
      "2: a difference that rested on one place only",
      "3: its statement used a word a finding may not use",
      "4: its statement gave a number its quotes do not show",
      "5: the same as a finding that was already made",
      "6: it was not in the form a finding must have",
    ]);
    expect(notShown({ wording: 1 })).toEqual({
      heading: "1 finding of the model's is not shown:",
      lines: ["1: its statement used a word a finding may not use"],
    });
    // A reason the page does not know is counted, and its code is not shown.
    expect(notShown({ some_new_reason: 2, not_grounded: 1 })?.lines).toEqual([
      "1: its quoted words were not found on the page it named",
      `2: ${NOT_SHOWN_OTHER}`,
    ]);
    expect(notShown({})).toBeNull();
    expect(notShown({ wording: 0 })).toBeNull();
  });

  it("says what the analysis cost: the model, its tokens, the cost to four places, the time", () => {
    expect(usageText({ model: "Claude Haiku 5.5", tokens_in: 12480, tokens_out: 914, cost: "0.001491", duration_ms: 8420 })).toBe(
      "Claude Haiku 5.5 · 12,480 in / 914 out · $0.0015 · took 8.4 s",
    );
    expect(usageText({ model: "Claude Sonnet 4.6", tokens_in: 90000, tokens_out: 2100, cost: "0.3465", duration_ms: 41000 })).toBe(
      "Claude Sonnet 4.6 · 90,000 in / 2,100 out · $0.3465 · took 41.0 s",
    );
    expect(usageText({ model: null, tokens_in: 0, tokens_out: 0, cost: "0", duration_ms: null })).toBe("Model not recorded · 0 in / 0 out · $0.0000");
  });

  it("labels a document by its name and the day it was received, and same-named ones by the time too", () => {
    const labels = documentLabels([
      doc(1, "note.pdf", "2026-12-01T15:10:00Z"),
      doc(2, "packet.pdf", "2026-12-03T12:00:00Z"),
      doc(3, "packet.pdf", "2026-12-03T13:30:00Z"),
      doc(4, "undated.pdf", null),
    ]);
    expect(labels.get(1)).toMatch(/^note\.pdf \(received .*2026\)$/);
    expect(labels.get(1)).not.toMatch(/\d{2}:\d{2}/);
    expect(labels.get(2)).toMatch(/^packet\.pdf \(received .*2026, .*\d{2}:\d{2}.*\)$/);
    expect(labels.get(3)).toMatch(/^packet\.pdf \(received .*2026, .*\d{2}:\d{2}.*\)$/);
    expect(labels.get(2)).not.toBe(labels.get(3));
    expect(labels.get(4)).toBe("undated.pdf");
    expect(placeLabel(labels, { document: 4, page: 7 })).toBe("undated.pdf, page 7");
    // A place that names no document of the list still says where, by its number.
    expect(placeLabel(labels, { document: 9, page: 2 })).toBe("Document 9, page 2");
    expect(receivedTime("2026-12-03T16:30:00Z")).toMatch(/2026, .*\d{2}:\d{2}/);
    expect(receivedTime(null)).toBe("-");
  });

  it("puts a quote in quotation marks and changes nothing in it", () => {
    expect(quoted("Account •••• 9917")).toBe("\u201cAccount •••• 9917\u201d");
    expect(quoted("<b>bold</b> **x**")).toBe("\u201c<b>bold</b> **x**\u201d");
  });

  it("groups findings as conflicts and concerns, and says who made each", () => {
    expect(GROUPS.map((g) => g.title)).toEqual(["Conflicts", "Concerns"]);
    const finding = (seq: number, kind: string) => ({ seq, kind, code: "c", subject: "s", source: "model", statement: "x", places: [] });
    const findings = [finding(1, "concern"), finding(2, "conflict"), finding(3, "another_kind"), finding(4, "conflict")];
    expect(findingsOf(findings, "conflict").map((f) => f.seq)).toEqual([2, 4]);
    expect(findingsOf(findings, "concern").map((f) => f.seq)).toEqual([1, 3]);
    expect(SOURCE_TEXT).toEqual({ code: "Found by a check in code", model: "Found by the model" });
  });

  it("says an analysis's status in words, never as its code", () => {
    expect(statusText("complete")).toBe("Complete");
    expect(statusText("failed")).toBe("Not stored");
    expect(statusText("record_not_stored")).toBe("Not known");
  });
});

describe("the picker and the Settings block", () => {
  it("takes 1 to 12 documents, and only an ID from the address bar", () => {
    expect(MAX_DOCUMENTS).toBe(12);
    expect(isDocumentId("3f2d2180-2e99-4991-8cee-0000000000c1")).toBe(true);
    for (const value of [null, undefined, "", "abc", "3f2d2180-2e99-4991-8cee-0000000000c1/../x", "' OR 1=1", "3f2d2180"]) {
      expect(isDocumentId(value)).toBe(false);
    }
  });

  it("lets a choice of models be saved only with something allowed and the default among it", () => {
    expect(canSaveModels(["a", "b"], "a")).toBe(true);
    expect(canSaveModels(["a"], "a")).toBe(true);
    expect(canSaveModels([], "a")).toBe(false);
    expect(canSaveModels([], null)).toBe(false);
    expect(canSaveModels(["a", "b"], null)).toBe(false);
    expect(canSaveModels(["a", "b"], "c")).toBe(false);
  });

  it("says which model alone is allowed until an admin has chosen", () => {
    expect(notChosenText("Claude Haiku 5.5")).toBe("No choice has been made yet: Claude Haiku 5.5 alone is allowed until you save one.");
    expect(TEXT.settingsDescription).toBe(
      "Whoever runs a Contract Analysis picks one of the allowed models; the default is chosen for them to begin with.",
    );
  });
});

describe("the navigation", () => {
  it("has Contract Analysis after Ask, for tenant admins and tenant users and nobody else", () => {
    expect(SCREENS.analysis).toEqual({ id: "analysis", title: "Contract Analysis", path: "/analysis" });
    for (const role of ["tenant-admin", "tenant-user"]) {
      const ids = screensFor(role).map((s) => s.id);
      expect(ids.indexOf("analysis"), role).toBe(ids.indexOf("ask") + 1);
      expect(canSee(role, "/analysis"), role).toBe(true);
    }
    for (const role of ["master-admin", "master-user", "someone-else"]) expect(canSee(role, "/analysis"), role).toBe(false);
  });

  it("is no wider for it: the title is as long as the longest there was", () => {
    expect("Contract Analysis".length).toBe("Ingestion history".length);
    expect(navigationWidth(screensFor("tenant-admin"))).toBe(218);
    expect(navigationWidth(screensFor("tenant-user"))).toBe(218);
  });

  it("says the fixed line under the picker and the words for no model", () => {
    expect(TEXT.onlyHistory).toBe("This page analyses ready documents from Ingestion history. A tenant admin can add files here.");
    expect(TEXT.noModel).toBe("No model is available for Contract Analysis. A tenant admin can choose the models on Settings.");
    expect(TEXT.running).toBe("Analysing the documents. This can take up to a minute.");
    expect(TEXT.modelDidNotAnswer).toBe("The model's part could not be produced. The findings below are from the checks in code only.");
    expect(TEXT.notStored).toBe("The analysis ran but its commentary could not be stored. Run it again.");
    expect(TEXT.nothingFound).toBe(
      "No conflict or concern was found among these documents. That is what this analysis found, not everything that could be found.",
    );
    expect(TEXT.run).toBe("Run analysis");
    expect(TEXT.paneButton).toBe("Contract analysis");
  });
});
