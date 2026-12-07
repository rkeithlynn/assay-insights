/** A value cited to the wrong page of its form (owner, 2026-12-04). Its quote is on another
 * page of the same form, so the code shows it on that page, and the row says so as a note:
 * never something to check, never a reason for review. And the two signature answers of
 * the same day: a signature that does not hold has a sentence under "modified after
 * signing", and a byte range that cannot be read is under "could not be checked". */

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FormsFound, Signing, Steps } from "./Ingestion";
import {
  fieldChecks,
  fieldNotes,
  noteLines,
  pageCitedNote,
  reviewText,
  SIGNATURE_TEXT,
  SIGNATURE_WHY_TEXT,
  signatureWhyText,
} from "./ingestionFormat";

const field = { masked: false, confidence: 0.95, grounded: true, text_layer_match: null, as_written: false };

describe("a field's note for a page the code set", () => {
  it("says which page the value was cited to", () => {
    expect(pageCitedNote(1)).toBe("Cited to page 1; found on this page");
    expect(fieldNotes({ ...field, page_cited: 1 }, 0.7)).toEqual(["Cited to page 1; found on this page"]);
    expect(fieldNotes({ ...field, page_cited: 12 }, 0.7)).toEqual(["Cited to page 12; found on this page"]);
  });

  it("is a note and never something to check", () => {
    expect(fieldChecks({ ...field, page_cited: 1 })).toEqual([]);
  });

  it("is not shown without a cited page", () => {
    expect(fieldNotes(field, 0.7)).toEqual([]);
    expect(fieldNotes({ ...field, page_cited: null }, 0.7)).toEqual([]);
    expect(fieldNotes({ ...field, page_cited: undefined }, 0.7)).toEqual([]);
    expect(fieldNotes({ ...field, page_cited: 0 }, 0.7)).toEqual([]);
  });

  it("stands beside a value that is still not grounded on the page it was put on", () => {
    const moved = { ...field, grounded: false, page_cited: 1 };
    expect(fieldChecks(moved)).toEqual(["Not found on the page"]);
    expect(fieldNotes(moved, 0.7)).toEqual(["Cited to page 1; found on this page"]);
  });
});

describe("the step's note", () => {
  const words =
    "Some values were cited to a page of their form that does not print them. Each is shown on the first page of the form that does";

  it("has words of its own", () => {
    expect(reviewText("page_corrected")).toBe(words);
    expect(noteLines(["page_corrected"])).toEqual([words]);
  });

  it("is printed as a note under Field extraction, and never as something to check", () => {
    const events = [
      {
        step: "extract",
        status: "continue",
        at: "2026-12-04T16:37:16Z",
        error_code: null,
        summary: { fields: 9, fields_flagged: 0, review: [], notes: ["page_corrected"] },
      },
    ];
    const { container } = render(<Steps documentStatus="ready" events={events} />);
    expect(screen.getByTestId("step-note").textContent).toBe(`Note: ${words}.`);
    expect(container.textContent).not.toContain("To check:");
    expect(container.textContent).not.toContain("page_corrected");
  });
});

describe("the fields table", () => {
  it("puts the note on the row of the field whose page was set, and on no other", () => {
    const detail = {
      parts: [{ start_page: 1, end_page: 2, form_type: "loan_application", method: "rule", confidence: null }],
      low_confidence_below: 0.7,
      fields: [
        { part: 0, field: "applicant_name", value: "Hal Testperson", masked: false, page: 1, confidence: 0.95, grounded: true, text_layer_match: null, as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false, page_cited: null },
        { part: 0, field: "employer_name", value: "Example Employer, Inc.", masked: false, page: 2, confidence: 0.95, grounded: true, text_layer_match: null, as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: true, grounded_by_position: false, page_cited: 1 },
      ],
    };
    const { container } = render(<FormsFound detail={detail} />);
    const mark = screen.getByText("Cited to page 1; found on this page");
    expect(mark.closest("tr")?.textContent).toContain("Example Employer, Inc.");
    expect(mark.closest('[data-testid="field-notes"]')).not.toBeNull();
    expect(screen.queryAllByTestId("field-checks")).toHaveLength(0);
    expect(screen.getAllByTestId("field-notes")).toHaveLength(1);
    // Whether a quote was found by its words is in the diagnostic file; the table has no
    // words for it.
    expect(container.textContent).not.toMatch(/by its words|by words|quote_by_words/i);
  });
});

describe("the two signature answers", () => {
  const holds =
    "The file's digest is the one its signature states, but the signature does not hold with the certificate it carries.";
  const range = "The part of the PDF the signature covers could not be read.";

  it("gives a signature that does not hold a sentence under the modified line", () => {
    expect(SIGNATURE_WHY_TEXT.modified).toEqual({ sha1_signature_does_not_hold: holds });
    expect(signatureWhyText({ state: "modified", why: "sha1_signature_does_not_hold" })).toBe(holds);
    expect(holds).not.toMatch(/valid|trusted|verified/i);
    // No other reason of a changed file has a sentence: the line says it.
    for (const why of ["covered_bytes_changed", "signature_does_not_hold", "less_than_a_revision", "later_changes", "sha1_digest_differs", null]) {
      expect(signatureWhyText({ state: "modified", why })).toBeNull();
    }
  });

  it("puts a byte range that cannot be read under could not be checked", () => {
    expect(SIGNATURE_WHY_TEXT.unchecked?.byte_range_not_read).toBe(range);
    expect(signatureWhyText({ state: "unchecked", why: "byte_range_not_read" })).toBe(range);
    // A document processed while the code went with the older method shows its line alone.
    expect(Object.keys(SIGNATURE_WHY_TEXT.older_method ?? {})).not.toContain("byte_range_not_read");
    expect(signatureWhyText({ state: "older_method", why: "byte_range_not_read" })).toBeNull();
  });

  it("shows each under its line in the panel, and never the code", () => {
    const shown = (signature: { state: "modified" | "unchecked"; signatures: number; why: string | null }) =>
      render(<Signing detail={{ parts: [], signers: [], signing_events: [], signature }} />);
    const first = shown({ state: "modified", signatures: 1, why: "sha1_signature_does_not_hold" });
    expect(screen.getByTestId("signature-line")).toHaveTextContent("Digital signature: modified after signing.");
    expect(SIGNATURE_TEXT.modified).toBe("Digital signature: modified after signing.");
    expect(screen.getByTestId("signature-why")).toHaveTextContent(holds);
    expect(first.container.textContent).not.toContain("sha1_signature_does_not_hold");
    first.unmount();
    const second = shown({ state: "unchecked", signatures: 1, why: "byte_range_not_read" });
    expect(screen.getByTestId("signature-line")).toHaveTextContent("Digital signature: could not be checked.");
    expect(screen.getByTestId("signature-why")).toHaveTextContent(range);
    expect(second.container.textContent).not.toContain("byte_range_not_read");
  });
});

describe("a signature of the older method that is malformed, or could not be tested", () => {
  const structure = "The signature's contents could not be read.";
  const failed = "The signature could not be tested with the certificate it carries.";
  const digest = "The signature uses a digest of a kind that is not checked.";

  it("has its sentence under could not be checked, and no longer under the older method", () => {
    expect(SIGNATURE_WHY_TEXT.unchecked?.structure_not_read).toBe(structure);
    expect(SIGNATURE_WHY_TEXT.unchecked?.signature_check_failed).toBe(failed);
    expect(signatureWhyText({ state: "unchecked", why: "structure_not_read" })).toBe(structure);
    expect(signatureWhyText({ state: "unchecked", why: "signature_check_failed" })).toBe(failed);
    // A document processed while the code went with the older method shows its line alone.
    expect(signatureWhyText({ state: "older_method", why: "structure_not_read" })).toBeNull();
    expect(signatureWhyText({ state: "older_method", why: "signature_check_failed" })).toBeNull();
    for (const sentence of [structure, failed, digest]) expect(sentence).not.toMatch(/valid|trusted|verified/i);
  });

  it("leaves the older method five reasons, each for a well-formed signature", () => {
    expect(Object.keys(SIGNATURE_WHY_TEXT.older_method ?? {}).sort()).toEqual([
      "digest_kind_not_checked",
      "method_not_checked",
      "not_the_only_signature",
      "signature_not_confirmed",
      "signed_attributes",
    ]);
    // A signer's digest of a kind that is not judged has a code of its own.
    expect(signatureWhyText({ state: "older_method", why: "digest_kind_not_checked" })).toBe(digest);
    // A code's meaning never changes once rows are stored under it (owner, 2026-12-04): a
    // document processed before still reads as it read.
    expect(signatureWhyText({ state: "older_method", why: "signature_not_confirmed" })).toBe(
      "The signature could not be confirmed with the certificate it carries.",
    );
  });
});
