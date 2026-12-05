/** Step 10 in the portal (stage 4b): the Search index step's line, the final statuses, the
 * "Needs review" notice with its reasons, what "Process again" says about search, and the
 * notice for a document that rests at Processing from before the step existed. */

import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { NeedsReview, reprocessBody, resultLine, Steps } from "./Ingestion";
import {
  EMBED_STEP,
  laterStepsPending,
  needsReviewCodes,
  resultText,
  reviewText,
  stepCountsText,
  stepText,
} from "./ingestionFormat";

const at = "2026-12-01T15:00:00Z";
const step = (name: string, status: string, over: object = {}) => ({ step: name, status, at, error_code: null, ...over });

describe("the Search index step's line", () => {
  it("has a name and a result in plain words", () => {
    expect(EMBED_STEP).toBe("embed");
    expect(stepText("embed")).toBe("Search index");
    expect(resultText("continue")).toBe("Passed");
  });

  it("says how many passages were indexed", () => {
    expect(stepCountsText("embed", { chunks: 12 })).toBe("12 passages indexed");
    expect(stepCountsText("embed", { chunks: 1 })).toBe("1 passage indexed");
    expect(stepCountsText("embed", { chunks: 0 })).toBe("0 passages indexed");
    expect(resultLine(step("embed", "continue", { summary: { chunks: 7 } }))).toBe("Passed · 7 passages indexed");
  });

  it("says nothing about passages for any other step, or with no count", () => {
    expect(stepCountsText("extract", { chunks: 12 })).toBe("");
    expect(stepCountsText("embed", {})).toBe("");
    expect(stepCountsText("embed", null)).toBe("");
  });

  it("shows a master role the counts only: passages and model calls", () => {
    const line = resultLine(step("embed", "continue", { counts: { chunks: 7, model_calls: 7 } }), true);
    expect(line).toBe("Passed · 7 passages indexed, 7 model calls");
  });

  it("does not repeat the attempt's reasons under the Search index step", () => {
    const events = [
      step("extract", "continue", { summary: { fields: 3, review: ["ungrounded_value"] } }),
      step("embed", "continue", { summary: { chunks: 2, review: ["ungrounded_value"] } }),
    ];
    const { container } = render(<Steps documentStatus="needs_review" events={events} />);
    const steps = within(screen.getByTestId("pipeline-steps"));
    // Said once, under the step that found it.
    expect(steps.getAllByText("To check: Some values were not found on the page they were read from.")).toHaveLength(1);
    expect(container.textContent).not.toContain("ungrounded_value");
  });
});

describe("why a document needs review", () => {
  const reviewed = [
    step("split", "continue", { attempt: 2, summary: { parts: 2, review: [] } }),
    step("signers", "continue", { attempt: 2, summary: { signers: 0, review: ["no_signer_read", "no_signing_event_read"] } }),
    step("extract", "continue", { attempt: 2, summary: { fields: 4, review: ["ungrounded_value"], notes: ["low_confidence"] } }),
  ];
  const decided = step("embed", "continue", {
    attempt: 2,
    summary: { chunks: 5, review: ["no_signer_read", "no_signing_event_read", "pages_unread", "ungrounded_value"] },
  });

  it("is every reason the Search index step made the status from", () => {
    expect(needsReviewCodes([...reviewed, decided])).toEqual([
      "no_signer_read",
      "no_signing_event_read",
      "pages_unread",
      "ungrounded_value",
    ]);
  });

  it("is the latest attempt's alone", () => {
    const earlier = step("embed", "continue", { attempt: 1, summary: { chunks: 5, review: ["page_text_truncated"] } });
    expect(needsReviewCodes([earlier, ...reviewed, decided])).not.toContain("page_text_truncated");
    expect(needsReviewCodes([earlier])).toEqual(["page_text_truncated"]);
  });

  it("falls back to the steps' own reasons, each once, and never to a note", () => {
    const twice = step("split", "continue", { attempt: 2, summary: { review: ["ungrounded_value"] } });
    expect(needsReviewCodes([...reviewed, twice])).toEqual(["no_signer_read", "no_signing_event_read", "ungrounded_value"]);
    expect(needsReviewCodes([])).toEqual([]);
  });

  it("is shown in plain words, never as codes, with what an admin does next", () => {
    const { container } = render(<NeedsReview events={[...reviewed, decided]} canAct />);
    const notice = within(screen.getByTestId("needs-review"));
    expect(notice.getByText("This document needs review")).toBeTruthy();
    expect(notice.getByText("An e-signature audit trail was found, but no signer could be read from it.")).toBeTruthy();
    expect(notice.getByText("Some pages could not be read.")).toBeTruthy();
    expect(notice.getByText("Some values were not found on the page they were read from.")).toBeTruthy();
    expect(container.textContent).toContain("It is left out of search until it is marked as reviewed.");
    expect(container.textContent).toContain("Check it against the PDF, then choose Mark as reviewed.");
    for (const code of ["no_signer_read", "pages_unread", "ungrounded_value", "low_confidence"]) {
      expect(container.textContent).not.toContain(code);
    }
    // A note is never a reason for review.
    expect(container.textContent).not.toContain("low confidence");
  });

  it("tells a tenant user who can mark it as reviewed", () => {
    const { container } = render(<NeedsReview events={[decided]} canAct={false} />);
    expect(container.textContent).toContain("A tenant admin can mark it as reviewed once it has been checked.");
    expect(container.textContent).not.toContain("then choose Mark as reviewed");
  });

  it("says in words that a document with no text cannot be found by search (owner, 2026-12-01)", () => {
    const blank = step("embed", "continue", { summary: { chunks: 0, review: ["no_text"] } });
    const { container } = render(<NeedsReview events={[blank]} canAct />);
    expect(reviewText("no_text")).toBe("No text was found in this document, so search cannot find it");
    expect(container.textContent).toContain("No text was found in this document, so search cannot find it.");
    expect(container.textContent).not.toContain("no_text");
  });

  it("still says something when no reason was recorded", () => {
    const { container } = render(<NeedsReview events={[]} canAct />);
    expect(container.textContent).toContain("Something in this document should be checked.");
  });
});

describe("what Process again says before it is confirmed (owner, 2026-11-30)", () => {
  const OUT = "will be out of search until processing finishes.";

  it("says a Ready document will be out of search until processing finishes", () => {
    const { container } = render(<>{reprocessBody(["ready"])}</>);
    expect(screen.getByTestId("reprocess-out-of-search").textContent).toBe(`It ${OUT}`);
    expect(container.textContent).toContain("which costs money.");
  });

  it("says it of each Ready document among several", () => {
    render(<>{reprocessBody(["ready", "failed", "ready"])}</>);
    expect(screen.getByTestId("reprocess-out-of-search").textContent).toBe(`Each ${OUT}`);
  });

  it("does not say it when no document is Ready", () => {
    const { container } = render(<>{reprocessBody(["failed", "needs_review", "processing"])}</>);
    expect(screen.queryByTestId("reprocess-out-of-search")).toBeNull();
    expect(container.textContent).not.toContain("out of search");
  });
});

describe("a document that rests at Processing from before the Search index step", () => {
  const now = new Date(at).getTime() + 60 * 60 * 1000;
  const passed = [
    step("fingerprint", "continue"),
    step("inspect", "continue"),
    step("text", "continue"),
    step("split", "continue"),
    step("signers", "continue"),
    step("extract", "continue"),
  ];

  it("is one that passed field extraction and never reached the step", () => {
    expect(laterStepsPending("processing", passed, now)).toBe(true);
  });

  it("is never one whose attempt reached the step, whatever the step's state", () => {
    for (const status of ["running", "error", "continue", "failed"]) {
      expect(laterStepsPending("processing", [...passed, step("embed", status)], now)).toBe(false);
    }
  });

  it("is never one with a final status", () => {
    for (const status of ["ready", "needs_review", "failed"]) {
      expect(laterStepsPending(status, passed, now)).toBe(false);
    }
  });

  it("says what happened and what to do, and no longer that later steps are not available", () => {
    const { container, unmount } = render(<Steps documentStatus="processing" events={passed} />);
    const notice = screen.getByTestId("resting-at-processing");
    expect(notice.textContent).toContain("was last processed before the search index was added");
    expect(notice.textContent).toContain("choose Process again to finish it");
    expect(container.textContent).not.toContain("not available yet");
    unmount();
    render(<Steps documentStatus="ready" events={[...passed, step("embed", "continue", { summary: { chunks: 3 } })]} />);
    expect(screen.queryByTestId("resting-at-processing")).toBeNull();
  });
});
