/** A value the looser grounding check found on its page (owner, 2026-12-01): the field
 * carries a note saying so in "To check / Notes". It is a note, never something to check. */

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FormsFound, Steps } from "./Ingestion";
import { fieldChecks, fieldFlags, fieldNotes, GROUNDED_LOOSELY, noteLines, reviewText } from "./ingestionFormat";

const field = { masked: false, confidence: 0.95, grounded: true, text_layer_match: null, as_written: false };

describe("a field's note", () => {
  it("says the value was found by a looser check", () => {
    expect(GROUNDED_LOOSELY).toBe("Found by a looser check");
    expect(fieldNotes({ ...field, grounded_loosely: true }, 0.7)).toEqual([GROUNDED_LOOSELY]);
  });

  it("is a note and never something to check", () => {
    expect(fieldChecks({ ...field, grounded_loosely: true })).toEqual([]);
    expect(fieldFlags({ ...field, grounded_loosely: true }, 0.7)).toEqual([GROUNDED_LOOSELY]);
  });

  it("is not shown without the mark: an older answer, or a field found by its quote", () => {
    expect(fieldNotes(field, 0.7)).toEqual([]);
    expect(fieldNotes({ ...field, grounded_loosely: false }, 0.7)).toEqual([]);
    expect(fieldNotes({ ...field, grounded_loosely: null }, 0.7)).toEqual([]);
  });

  it("is never shown beside 'Not found on the page'", () => {
    const flags = fieldFlags({ ...field, grounded: false, grounded_loosely: true }, 0.7);
    expect(flags).toEqual(["Not found on the page"]);
  });

  it("stands with a field's other notes", () => {
    const notes = fieldNotes({ ...field, confidence: 0.2, text_layer_match: "absent", grounded_loosely: true }, 0.7);
    expect(notes).toEqual(["Low confidence", "Not in the page's text layer", GROUNDED_LOOSELY]);
  });
});

describe("the step's note", () => {
  it("has plain words, and no stored code", () => {
    const words = reviewText("grounded_loosely");
    expect(words).toBe(
      "Some values were found on the page by a looser check: the page shows them, though not in the exact words quoted for them",
    );
    expect(noteLines(["grounded_loosely"])).toEqual([words]);
  });

  it("is printed as a note under Field extraction, not as something to check", () => {
    const events = [
      {
        step: "extract",
        status: "continue",
        at: "2026-12-01T15:00:00Z",
        error_code: null,
        summary: { fields: 5, fields_flagged: 0, review: [], notes: ["grounded_loosely"] },
      },
    ];
    const { container } = render(<Steps documentStatus="ready" events={events} />);
    expect(screen.getByTestId("step-note").textContent).toBe(`Note: ${reviewText("grounded_loosely")}.`);
    expect(container.textContent).not.toContain("To check:");
    expect(container.textContent).not.toContain("grounded_loosely");
  });
});

describe("the fields table", () => {
  const detail = {
    parts: [{ start_page: 1, end_page: 1, form_type: "loan_application", method: "rule", confidence: null }],
    low_confidence_below: 0.7,
    fields: [
      { part: 0, field: "applicant_name", value: "Jane Testperson", masked: false, page: 1, confidence: 0.98, grounded: true, text_layer_match: null, as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
      { part: 0, field: "applicant_address", value: "200 Sample Avenue Suite 9, Sampletown, EX 00001", masked: false, page: 1, confidence: 0.9, grounded: true, text_layer_match: null, as_written: false, grounded_loosely: true, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
      { part: 0, field: "employer_name", value: "Acme Corp", masked: false, page: 1, confidence: 0.9, grounded: false, text_layer_match: null, as_written: false, grounded_loosely: false, parts_disagreed: false, quote_by_words: false, grounded_by_position: false },
    ],
  };

  it("puts the note on the row of its value, among the notes", () => {
    render(<FormsFound detail={detail} />);
    // Exactly one mark (getByText fails on none and on two).
    const mark = screen.getByText("Found by a looser check");
    expect(mark.closest("tr")?.textContent).toContain("200 Sample Avenue");
    expect(mark.closest('[data-testid="field-notes"]')).not.toBeNull();
    expect(mark.closest('[data-testid="field-checks"]')).toBeNull();
    // The one thing to check is the value that was not found.
    expect(screen.getAllByTestId("field-checks")).toHaveLength(1);
    expect(screen.getByText("Not found on the page").closest("tr")?.textContent).toContain("Acme Corp");
  });
});
