/** Steps 6 to 8 in the portal (stage 3b): the wording, the counts, the flags, the signature
 * line, and the row that catches up with its panel. */

import { describe, expect, it } from "vitest";

import {
  ACTIVITY_STEPS,
  activityText,
  AS_WRITTEN,
  confidenceText,
  errorText,
  fieldChecks,
  fieldFlags,
  fieldLabel,
  fieldNotes,
  formPagesText,
  formText,
  foundByText,
  isActivity,
  laterStepsPending,
  LOW_CONFIDENCE,
  MASKED_NOTE,
  maskedText,
  NOT_GROUNDED,
  NOT_IN_TEXT_LAYER,
  noteLines,
  reviewLines,
  reviewText,
  rowIsStale,
  SIGNATURE_TEXT,
  signatureText,
  stepCountsText,
  stepText,
  TEXT_REUSED,
} from "./ingestionFormat";

const REVIEW_CODES = [
  "validation_failed",
  "low_confidence",
  "ungrounded_value",
  "low_split_confidence",
  "empty_form",
  "signature_modified",
  "signature_unchecked",
  "page_text_truncated",
  "extraction_incomplete",
];

describe("the signature line (owner, 2026-11-29)", () => {
  // Seven since a signature made by an older method has two lines of its own (owner,
  // 2026-12-03; ingestionSignatureWhy.test.tsx).
  it("is exactly these seven lines", () => {
    expect(SIGNATURE_TEXT).toEqual({
      none: "No digital signature in this PDF.",
      not_modified: "Digital signature: not modified since signing.",
      modified: "Digital signature: modified after signing.",
      unchecked: "Digital signature: could not be checked.",
      older_method: "Digital signature: made by an older method that is not checked.",
      unchanged_sha1:
        "Digital signature: unchanged since signing, checked by an older method (SHA-1) that gives weaker assurance.",
      not_checked: "Digital signatures were not checked when this document was processed.",
    });
  });

  it('never says "valid", "trusted" or "verified"', () => {
    for (const line of Object.values(SIGNATURE_TEXT)) {
      expect(line).not.toMatch(/valid|trusted|verified/i);
    }
  });

  it("does not claim a check was made when none was", () => {
    const line = signatureText({ state: "not_checked" });
    expect(line).toBe("Digital signatures were not checked when this document was processed.");
    for (const claim of ["not modified", "modified after", "could not be checked"]) {
      expect(line?.toLowerCase()).not.toContain(claim);
    }
  });

  it("shows no line for a document with no such content, and never makes one up", () => {
    expect(signatureText(null)).toBeNull();
    expect(signatureText(undefined)).toBeNull();
    expect(signatureText({ state: "valid" })).toBeNull();
    expect(signatureText({ state: "something_new" })).toBeNull();
  });
});

describe("the steps' names and lines", () => {
  it("each new step has a plain name, and its failure plain words", () => {
    expect(stepText("split")).toBe("Form split");
    expect(stepText("signers")).toBe("Signers");
    expect(stepText("extract")).toBe("Field extraction");
    expect(errorText("split_failed")).toBe("The form split step failed.");
    expect(errorText("signers_failed")).toBe("The signers step failed.");
    expect(errorText("extract_failed")).toBe("The field extraction step failed.");
  });

  it("says what each step did in numbers", () => {
    expect(stepCountsText("split", { parts: 3 })).toBe("3 forms found");
    expect(stepCountsText("split", { parts: 1 })).toBe("1 form found");
    expect(stepCountsText("signers", { signers: 1, signing_events: 2 })).toBe("1 signer, 2 signing events");
    expect(stepCountsText("signers", { signers: 0, signing_events: 0 })).toBe("0 signers, 0 signing events");
    expect(stepCountsText("extract", { fields: 27, fields_flagged: 2 })).toBe("27 fields, 2 to check");
    expect(stepCountsText("extract", { fields: 1, fields_flagged: 0 })).toBe("1 field");
  });

  it("says when the text was reused, on the Text line only", () => {
    expect(stepCountsText("text", { text_reused: true })).toBe(TEXT_REUSED);
    expect(TEXT_REUSED).toBe("Text reused from an earlier attempt");
    expect(stepCountsText("text", { text_reused: false })).toBe("");
    expect(stepCountsText("split", { parts: 2, text_reused: true })).toBe("2 forms found");
  });

  it("says nothing for a step with no counts, or another step's", () => {
    expect(stepCountsText("split", null)).toBe("");
    expect(stepCountsText("split", {})).toBe("");
    expect(stepCountsText("inspect", { parts: 3, fields: 9 })).toBe("");
    expect(stepCountsText("extract", { parts: 3 })).toBe("");
  });

  it("gives the master view numbers only: how many reasons, how many model calls", () => {
    const summary = { fields: 27, fields_flagged: 2, review_reasons: 2, model_calls: 3, model_retries: 1 };
    expect(stepCountsText("extract", summary, { forMaster: true })).toBe(
      "27 fields, 2 to check, 2 reasons for review, 3 model calls, 1 retried",
    );
    expect(stepCountsText("split", { parts: 1, review_reasons: 1, model_calls: 1 }, { forMaster: true })).toBe(
      "1 form found, 1 reason for review, 1 model call",
    );
    // The tenant's line has neither: its reasons show in words under it.
    expect(stepCountsText("extract", summary)).toBe("27 fields, 2 to check");
  });
});

describe("reasons for review", () => {
  it("every code the worker writes has plain words, and none is shown as stored", () => {
    for (const code of REVIEW_CODES) {
      const words = reviewText(code);
      expect(words).not.toContain("_");
      expect(words).not.toBe(code);
      expect(words.length).toBeGreaterThan(15);
    }
  });

  it("a code with no wording has its underscores replaced", () => {
    expect(reviewText("something_quite_new")).toBe("Something quite new");
    expect(reviewLines(["low_confidence", "brand_new"])).toEqual([
      "Some values were read with low confidence",
      "Brand new",
    ]);
    expect(reviewLines(null)).toEqual([]);
    expect(reviewLines(undefined)).toEqual([]);
  });
});

describe("the cost cap per attempt", () => {
  it("says what stopped the document and who can change it", () => {
    const words = errorText("attempt_cost_cap");
    expect(words).toContain("cost limit for one attempt");
    expect(words).toContain("platform administrator");
    expect(words).not.toContain("_");
  });
});

describe("forms and fields", () => {
  it("names each kind of form, and never shows a stored name", () => {
    expect(formText("loan_application")).toBe("Loan application");
    expect(formText("paystub")).toBe("Paystub");
    expect(formText("id_document")).toBe("Identity document");
    expect(formText("audit_trail")).toBe("E-signature audit trail");
    expect(formText("general_form")).toBe("General form");
    expect(formText("something_else")).toBe("Something else");
  });

  it("says a form's pages and how it was found", () => {
    expect(formPagesText({ start_page: 3, end_page: 3 })).toBe("Page 3");
    expect(formPagesText({ start_page: 1, end_page: 4 })).toBe("Pages 1-4");
    expect(foundByText({ method: "rule", confidence: null })).toBe("By rule");
    expect(foundByText({ method: "model", confidence: 0.82 })).toBe("By the model (82%)");
    expect(foundByText({ method: "model", confidence: null })).toBe("By the model");
    expect(confidenceText(0.934)).toBe("93%");
    expect(confidenceText(1)).toBe("100%");
    expect(confidenceText(null)).toBe("-");
  });

  it("puts a field's name into words", () => {
    expect(fieldLabel("applicant_name")).toEqual({ label: "Applicant name", kind: null });
    // Initials are written as initials.
    expect(fieldLabel("ytd_gross_pay")).toEqual({ label: "YTD gross pay", kind: null });
    expect(fieldLabel("envelope_id")).toEqual({ label: "Envelope ID", kind: null });
    expect(fieldLabel("applicant_ssn")).toEqual({ label: "Applicant SSN", kind: null });
    expect(fieldLabel("id_valid_from")).toEqual({ label: "ID valid from", kind: null });
  });

  it("shows a general form's own label, with its kind", () => {
    expect(fieldLabel("reference_number: Policy number")).toEqual({ label: "Policy number", kind: "Reference number" });
    expect(fieldLabel("party: Seller")).toEqual({ label: "Seller", kind: "Party" });
    // A label that itself has a colon keeps it.
    expect(fieldLabel("date: Signed on: page 2")).toEqual({ label: "Signed on: page 2", kind: "Date" });
    expect(fieldLabel("amount: ")).toEqual({ label: "Amount", kind: null });
    // A label that only repeats its kind is said once.
    expect(fieldLabel("title: Title")).toEqual({ label: "Title", kind: null });
    expect(fieldLabel("date: DATE")).toEqual({ label: "DATE", kind: null });
  });

  it("shows a masked value as four bullets and its last four characters", () => {
    expect(maskedText("6789")).toBe("•••• 6789");
    // A value too short to hide anything has nothing kept of it.
    expect(maskedText("")).toBe("••••");
    expect(maskedText(null)).toBe("••••");
    expect(MASKED_NOTE).toContain("PDF");
  });

  it("flags a value not found on its page, one below the threshold, and one not in the text layer", () => {
    const field = { masked: false, confidence: 0.95, grounded: true, text_layer_match: null };
    expect(fieldFlags(field, 0.7)).toEqual([]);
    expect(fieldFlags({ ...field, grounded: false }, 0.7)).toEqual([NOT_GROUNDED]);
    expect(fieldFlags({ ...field, confidence: 0.69 }, 0.7)).toEqual([LOW_CONFIDENCE]);
    expect(fieldFlags({ ...field, confidence: 0.7 }, 0.7)).toEqual([]);
    expect(fieldFlags({ ...field, text_layer_match: "absent" }, 0.7)).toEqual([NOT_IN_TEXT_LAYER]);
    expect(fieldFlags({ ...field, text_layer_match: "same" }, 0.7)).toEqual([]);
    expect(fieldFlags({ ...field, grounded: false, confidence: 0.2, text_layer_match: "absent" }, 0.7)).toEqual([
      NOT_GROUNDED,
      LOW_CONFIDENCE,
      NOT_IN_TEXT_LAYER,
    ]);
    expect(NOT_GROUNDED).toBe("Not found on the page");
    expect(LOW_CONFIDENCE).toBe("Low confidence");
    expect(NOT_IN_TEXT_LAYER).toBe("Not in the page's text layer");
  });

  it("calls nothing low without the threshold the fields were held to", () => {
    const field = { masked: false, confidence: 0.1, grounded: true, text_layer_match: null };
    expect(fieldFlags(field, null)).toEqual([]);
    expect(fieldFlags(field, undefined)).toEqual([]);
    // A value that was not checked against its page is not called "not found".
    expect(fieldFlags({ ...field, confidence: 0.9, grounded: null }, 0.7)).toEqual([]);
  });

  it("marks a field whose value is kept as the page writes it (owner, 2026-11-30)", () => {
    const field = { masked: false, confidence: 0.95, grounded: true, text_layer_match: null };
    expect(AS_WRITTEN).toBe("Kept as the page writes it");
    expect(fieldFlags({ ...field, as_written: true }, 0.7)).toEqual([AS_WRITTEN]);
    // Not there when the API says no, says nothing (an older answer), or says null.
    expect(fieldFlags({ ...field, as_written: false }, 0.7)).toEqual([]);
    expect(fieldFlags(field, 0.7)).toEqual([]);
    expect(fieldFlags({ ...field, as_written: null }, 0.7)).toEqual([]);
    // It needs no threshold: it is about the value's form, not the model's confidence.
    expect(fieldFlags({ ...field, as_written: true }, null)).toEqual([AS_WRITTEN]);
  });

  it("shows the as-written mark beside a field's other marks, after them", () => {
    const field = { masked: false, confidence: 0.2, grounded: false, text_layer_match: "absent", as_written: true };
    expect(fieldFlags(field, 0.7)).toEqual([NOT_GROUNDED, LOW_CONFIDENCE, NOT_IN_TEXT_LAYER, AS_WRITTEN]);
    expect(fieldFlags({ ...field, grounded: true, confidence: 0.9 }, 0.7)).toEqual([NOT_IN_TEXT_LAYER, AS_WRITTEN]);
    // Stored as written is not "not found on the page": the two marks are apart.
    expect(fieldFlags({ ...field, grounded: true, confidence: 0.9, text_layer_match: null }, 0.7)).toEqual([
      AS_WRITTEN,
    ]);
  });
});

describe("laterStepsPending is keyed on the extract step (stage 3b)", () => {
  const now = new Date("2026-11-29T12:00:00Z").getTime();
  const passed = [
    { step: "fingerprint", status: "continue", at: "2026-11-29T11:58:00Z" },
    { step: "inspect", status: "continue", at: "2026-11-29T11:59:00Z" },
    { step: "text", status: "continue", at: "2026-11-29T11:59:30Z" },
  ];
  const split = { step: "split", status: "continue" };
  const signers = { step: "signers", status: "continue" };

  it("waits for extract's own result once a step after the text step has started", () => {
    expect(laterStepsPending("processing", [...passed, { step: "split", status: "running" }], now)).toBe(false);
    expect(laterStepsPending("processing", [...passed, split, { step: "signers", status: "running" }], now)).toBe(false);
    expect(laterStepsPending("processing", [...passed, split, signers, { step: "extract", status: "running" }], now)).toBe(
      false,
    );
    expect(laterStepsPending("processing", [...passed, split, signers, { step: "extract", status: "error" }], now)).toBe(
      false,
    );
    // A split that stopped: the failure handler is about to say so.
    expect(laterStepsPending("processing", [...passed, { step: "split", status: "error" }], now)).toBe(false);
  });

  it("is shown once extract has passed, and only for a document still processing", () => {
    const done = [...passed, split, signers, { step: "extract", status: "continue" }];
    expect(laterStepsPending("processing", done, now)).toBe(true);
    // The companion step follows the task; the note stays.
    expect(laterStepsPending("processing", [...done, { step: "companion", status: "none" }], now)).toBe(true);
    expect(laterStepsPending("ready", done, now)).toBe(false);
    expect(laterStepsPending("failed", [...passed, split, { step: "failed", status: "failed" }], now)).toBe(false);
  });
});

describe("the history's row catches up with its panel (owner, 2026-11-29)", () => {
  const row = { status: "processing", page_count: null, error_code: null, forms_found: 0, completed_at: null };

  it("is stale when the panel knows a newer status, page count, problem, forms or end", () => {
    expect(rowIsStale(row, { ...row })).toBe(false);
    expect(rowIsStale(row, { ...row, status: "failed" })).toBe(true);
    expect(rowIsStale(row, { ...row, page_count: 3 })).toBe(true);
    expect(rowIsStale(row, { ...row, error_code: "over_page_limit" })).toBe(true);
    expect(rowIsStale(row, { ...row, forms_found: 2 })).toBe(true);
    expect(rowIsStale(row, { ...row, completed_at: "2026-11-29T16:22:36Z" })).toBe(true);
  });

  it("is not stale for a document that is not on this page of the table, or with no detail", () => {
    expect(rowIsStale(undefined, { ...row, status: "failed" })).toBe(false);
    expect(rowIsStale(row, null)).toBe(false);
    // Nothing and null are the same nothing.
    expect(rowIsStale({ status: "ready" }, { status: "ready", page_count: null, error_code: null, forms_found: 0 })).toBe(
      false,
    );
  });
});

describe("the audit trail's and dropped values' reasons for review (owner, 2026-11-29)", () => {
  it("each has its own plain words", () => {
    expect(reviewText("no_signer_read")).toBe("An e-signature audit trail was found, but no signer could be read from it");
    expect(reviewText("no_signing_event_read")).toBe(
      "An e-signature audit trail was found, but no signing event could be read from it",
    );
    expect(reviewText("value_dropped")).toBe("A value was not in a form that could be stored, and was left out");
  });

  it("none is shown as it is stored, and the three read differently", () => {
    const lines = reviewLines(["no_signer_read", "no_signing_event_read", "value_dropped"]);
    expect(new Set(lines).size).toBe(3);
    for (const line of lines) {
      expect(line).not.toContain("_");
      expect(line.length).toBeGreaterThan(15);
      // The panel writes "To check: <words>.": the words bring no full stop of their own.
      expect(line.endsWith(".")).toBe(false);
    }
  });
});

describe("the stored form's reasons for review (owner, 2026-11-30)", () => {
  it("each has its own plain words", () => {
    expect(reviewText("date_order_unclear")).toBe(
      "A date could be day first or month first, so it is kept as the page writes it",
    );
    expect(reviewText("value_as_written")).toBe(
      "A date, an amount or a number could not be put in its standard form, so it is kept as the page writes it",
    );
  });

  it("neither is shown as it is stored, and the two read differently", () => {
    const lines = reviewLines(["date_order_unclear", "value_as_written"]);
    expect(new Set(lines).size).toBe(2);
    for (const line of lines) {
      expect(line).not.toContain("_");
      expect(line.length).toBeGreaterThan(15);
      // The panel writes "To check: <words>.": the words bring no full stop of their own.
      expect(line.endsWith(".")).toBe(false);
    }
  });
});

describe("what people did with a document (owner, 2026-11-29)", () => {
  it("is an opened PDF or a review, and no step of the pipeline", () => {
    expect(ACTIVITY_STEPS).toEqual(["viewed", "review"]);
    expect(isActivity("viewed")).toBe(true);
    expect(isActivity("review")).toBe(true);
    for (const step of ["scan", "queued", "start", "fingerprint", "claim", "worker", "inspect", "text", "split", "signers", "extract", "companion", "failed"]) {
      expect(isActivity(step)).toBe(false);
    }
  });

  it("reads in plain words, with who opened the PDF only when that was sent", () => {
    expect(activityText({ step: "viewed", viewer: "admin@example.test" })).toBe("PDF opened by admin@example.test");
    expect(activityText({ step: "viewed", viewer: null })).toBe("PDF opened");
    expect(activityText({ step: "viewed" })).toBe("PDF opened");
    expect(activityText({ step: "review" })).toBe("Marked as reviewed");
    // H: approved by the owner on 2026-12-01. A review names who marked it, when that was
    // sent: to tenant admins only, as who opened a PDF is. This replaces the earlier rule
    // that a review never names anyone.
    expect(activityText({ step: "review", viewer: "admin@example.test" })).toBe(
      "Marked as reviewed by admin@example.test",
    );
  });
});

describe("notes have a place of their own (owner, 2026-11-30)", () => {
  const field = { value: "x", masked: false, confidence: 0.9, grounded: true, text_layer_match: null };

  it("a step's notes read in the code's own words, and none is shown as it is stored", () => {
    expect(noteLines(["low_confidence", "empty_form"])).toEqual([
      "Some values were read with low confidence",
      "Nothing could be read from one of the forms",
    ]);
    expect(noteLines(["date_order_unclear", "value_as_written"])).toEqual([
      reviewText("date_order_unclear"),
      reviewText("value_as_written"),
    ]);
    // A code with no wording has its underscores replaced, as a reason for review's has.
    expect(noteLines(["brand_new_note"])).toEqual([reviewText("brand_new_note")]);
    expect(noteLines(["brand_new_note"])[0]).not.toMatch(/_/);
    expect(noteLines(undefined)).toEqual([]);
    expect(noteLines(null)).toEqual([]);
    // The panel writes "Note: <words>.": the words bring no full stop of their own.
    for (const line of noteLines(["low_confidence", "empty_form", "date_order_unclear", "value_as_written"])) {
      expect(line).not.toMatch(/_/);
      expect(line.endsWith(".")).toBe(false);
    }
  });

  it("only a value not found on its page is to check: every other mark is a note", () => {
    const all = { ...field, grounded: false, confidence: 0.2, text_layer_match: "absent", as_written: true };
    expect(fieldChecks(all)).toEqual([NOT_GROUNDED]);
    expect(fieldNotes(all, 0.7)).toEqual([LOW_CONFIDENCE, NOT_IN_TEXT_LAYER, AS_WRITTEN]);
    expect(fieldChecks(field)).toEqual([]);
    expect(fieldNotes(field, 0.7)).toEqual([]);
    expect(fieldChecks({ ...field, grounded: null })).toEqual([]);
    // A low confidence, a missing text layer and a value kept as written are never to check.
    expect(fieldChecks({ ...field, confidence: 0.2, text_layer_match: "absent", as_written: true })).toEqual([]);
    // Without the threshold the fields were held to, nothing is called low.
    expect(fieldNotes({ ...field, confidence: 0.2 }, null)).toEqual([]);
    expect(fieldNotes({ ...field, confidence: 0.2 }, undefined)).toEqual([]);
    // Together they are every mark of the field, what to check first.
    expect(fieldFlags(all, 0.7)).toEqual([...fieldChecks(all), ...fieldNotes(all, 0.7)]);
  });
});
