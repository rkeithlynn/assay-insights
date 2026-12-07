/** A long form is read in several parts (owner, 2026-12-01). When the parts give different
 * values for a field, that field's own row says so, as a note. The
 * low-confidence note is for a field under the threshold and nothing else, so the step's
 * notes and the rows agree. */

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FormsFound, Steps } from "./Ingestion";
import { fieldChecks, fieldNotes, noteLines, PARTS_DISAGREED, reviewText } from "./ingestionFormat";

const field = { masked: false, confidence: 0.95, grounded: true, text_layer_match: null, as_written: false };

describe("a field's note", () => {
  it("says another part of the form read it differently", () => {
    expect(PARTS_DISAGREED).toBe("Read differently elsewhere");
    expect(fieldNotes({ ...field, parts_disagreed: true }, 0.7)).toEqual([PARTS_DISAGREED]);
  });

  it("is a note and never something to check", () => {
    expect(fieldChecks({ ...field, parts_disagreed: true })).toEqual([]);
  });

  it("is not shown without the mark", () => {
    expect(fieldNotes(field, 0.7)).toEqual([]);
    expect(fieldNotes({ ...field, parts_disagreed: false }, 0.7)).toEqual([]);
    expect(fieldNotes({ ...field, parts_disagreed: null }, 0.7)).toEqual([]);
  });

  it("is not a low confidence: a field the parts disagreed on at 95% is not called low", () => {
    expect(fieldNotes({ ...field, parts_disagreed: true }, 0.7)).not.toContain("Low confidence");
    // And a field under the threshold is, with or without a disagreement.
    expect(fieldNotes({ ...field, confidence: 0.3 }, 0.7)).toEqual(["Low confidence"]);
    expect(fieldNotes({ ...field, confidence: 0.3, parts_disagreed: true }, 0.7)).toEqual(["Low confidence", PARTS_DISAGREED]);
  });
});

describe("the step's note", () => {
  const words = "A long form was read in several parts, and the parts gave different values for a field";

  it("has words of its own", () => {
    expect(reviewText("parts_disagreed")).toBe(words);
    expect(noteLines(["parts_disagreed"])).toEqual([words]);
  });

  it("is printed as a note under Field extraction, and says nothing of a low confidence", () => {
    const events = [
      {
        step: "extract",
        status: "continue",
        at: "2026-12-01T16:37:16Z",
        error_code: null,
        summary: { fields: 5, fields_flagged: 0, review: [], notes: ["parts_disagreed"] },
      },
    ];
    const { container } = render(<Steps documentStatus="ready" events={events} />);
    expect(screen.getByTestId("step-note").textContent).toBe(`Note: ${words}.`);
    expect(container.textContent).not.toMatch(/low confidence/i);
    expect(container.textContent).not.toContain("To check:");
    expect(container.textContent).not.toContain("parts_disagreed");
  });
});

describe("the fields table", () => {
  it("puts the note on the row of the field the parts disagreed on, and on no other", () => {
    const detail = {
      parts: [{ start_page: 1, end_page: 100, form_type: "general_form", method: "model", confidence: 0.9 }],
      low_confidence_below: 0.7,
      fields: [
        { part: 0, field: "title: Form Title", value: "Master Services Agreement - Package 900", masked: false, page: 1, confidence: 0.95, grounded: true, text_layer_match: null, as_written: false, grounded_loosely: false, parts_disagreed: true, quote_by_words: false, grounded_by_position: false },
        { part: 0, field: "party: Provider", value: "Example Services, LLC", masked: false, page: 1, confidence: 0.95, grounded: true, text_layer_match: null, as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
      ],
    };
    render(<FormsFound detail={detail} />);
    const mark = screen.getByText("Read differently elsewhere");
    expect(mark.closest("tr")?.textContent).toContain("Master Services Agreement - Package 900");
    expect(mark.closest('[data-testid="field-notes"]')).not.toBeNull();
    expect(screen.queryAllByTestId("field-checks")).toHaveLength(0);
    expect(screen.queryByText("Low confidence")).toBeNull();
  });
});
