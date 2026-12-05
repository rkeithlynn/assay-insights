/** The Activity row for "Marked as reviewed" names the user, as the row for an opened PDF
 * does, and the attempt it marked (owner, 2026-12-01). A mark is for one attempt: it does
 * not carry over to the next. */

import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Steps } from "./Ingestion";
import { activityText } from "./ingestionFormat";

const at = "2026-12-01T16:30:00Z";
const ADMIN = "admin@example.test";

describe("the row's words", () => {
  it("name who marked the document and which attempt", () => {
    expect(activityText({ step: "review", viewer: ADMIN, attempt: 2 })).toBe(`Marked as reviewed by ${ADMIN} (attempt 2)`);
  });

  it("have the attempt and no name when no name was sent (a tenant user, a master role)", () => {
    expect(activityText({ step: "review", viewer: null, attempt: 1 })).toBe("Marked as reviewed (attempt 1)");
    expect(activityText({ step: "review", attempt: 3 })).toBe("Marked as reviewed (attempt 3)");
  });

  it("have a name and no attempt when no attempt was sent", () => {
    expect(activityText({ step: "review", viewer: ADMIN })).toBe(`Marked as reviewed by ${ADMIN}`);
    expect(activityText({ step: "review", viewer: ADMIN, attempt: null })).toBe(`Marked as reviewed by ${ADMIN}`);
  });

  it("say nothing of an attempt for an opened PDF, which is about none", () => {
    expect(activityText({ step: "viewed", viewer: ADMIN, attempt: 2 })).toBe(`PDF opened by ${ADMIN}`);
    expect(activityText({ step: "viewed", attempt: 2 })).toBe("PDF opened");
  });

  it("name nobody on a step of the pipeline, whatever the event carries", () => {
    expect(activityText({ step: "extract", viewer: ADMIN, attempt: 2 })).toBe("Field extraction");
  });
});

describe("the Activity table", () => {
  const step = (name: string, attempt: number) => ({ step: name, status: "continue", at, error_code: null, attempt });
  const events = [
    step("fingerprint", 1),
    { step: "review", status: "reviewed", at, error_code: null, attempt: 1, viewer: ADMIN },
    step("fingerprint", 2),
    { step: "review", status: "reviewed", at, error_code: null, attempt: 2, viewer: ADMIN },
    { step: "viewed", status: "pdf_url", at, error_code: null, attempt: 2, viewer: ADMIN },
  ];

  it("has a row for each mark, each with its own attempt: a mark does not carry over", () => {
    render(<Steps documentStatus="ready" events={events} />);
    const activity = within(screen.getByTestId("activity"));
    expect(activity.getByText(`Marked as reviewed by ${ADMIN} (attempt 1)`)).toBeInTheDocument();
    expect(activity.getByText(`Marked as reviewed by ${ADMIN} (attempt 2)`)).toBeInTheDocument();
    expect(activity.getByText(`PDF opened by ${ADMIN}`)).toBeInTheDocument();
    // Three things were done: three rows under the header's row, and still two columns.
    expect(activity.getAllByRole("row")).toHaveLength(4);
    expect(activity.getAllByRole("columnheader")).toHaveLength(2);
  });

  it("keeps a mark out of the pipeline's steps", () => {
    render(<Steps documentStatus="ready" events={events} />);
    expect(within(screen.getByTestId("pipeline-steps")).queryByText(/Marked as reviewed/)).toBeNull();
  });
});
