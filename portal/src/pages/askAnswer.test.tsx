/** An answer on the Ask page (owner, 2026-12-20): words between two asterisks are bold, as
 * elements made from text; a citation says when its document was received and same-named
 * documents keep their own links; every answer says what it drew on. Rendered (jsdom). */

import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Answer } from "../api/client";
import { AnswerText, citationLabel, citationLabels, drewOnText, receivedText, timingText } from "./Ask";
import { inlineRuns } from "./answerText";

describe("two-asterisk bold", () => {
  it("cuts a line into runs, the words between a pair of marks bold", () => {
    expect(inlineRuns("The loan of **Maya Example** is at **31.90%**, above the level.")).toEqual([
      { text: "The loan of ", bold: false },
      { text: "Maya Example", bold: true },
      { text: " is at ", bold: false },
      { text: "31.90%", bold: true },
      { text: ", above the level.", bold: false },
    ]);
    expect(inlineRuns("**All of it**")).toEqual([{ text: "All of it", bold: true }]);
    expect(inlineRuns("No marks at all")).toEqual([{ text: "No marks at all", bold: false }]);
    expect(inlineRuns("")).toEqual([]);
  });

  it("leaves every other asterisk as it was typed", () => {
    for (const text of [
      "5 ** 2 is 25",
      "a ** b ** c",
      "one **open mark",
      "****",
      "** spaced inside **",
      "*single* marks",
      "2 * 3 * 4",
    ]) {
      expect(inlineRuns(text)).toEqual([{ text, bold: false }]);
    }
  });

  it("reads a pair that follows a stray mark", () => {
    expect(inlineRuns("a ** b **bold** c")).toEqual([
      { text: "a ** b ", bold: false },
      { text: "bold", bold: true },
      { text: " c", bold: false },
    ]);
  });

  it("never loses a character but the marks of a pair", () => {
    const text = "x **y** z ** w **v** *u* **";
    expect(
      inlineRuns(text)
        .map((run) => (run.bold ? `**${run.text}**` : run.text))
        .join(""),
    ).toBe(text);
  });

  it("takes time in proportion to a long hostile line", () => {
    const hostile = "**a ".repeat(50_000);
    const started = performance.now();
    expect(inlineRuns(hostile).length).toBeGreaterThan(0);
    expect(performance.now() - started).toBeLessThan(2_000);
  });

  it("shows bold as an element made from text, in paragraphs and in list items", () => {
    const { container } = render(
      <AnswerText answered answer={"Two loans are **above** the level:\n- **Maya Example**, 31.90%\n1. **First**"} />,
    );
    const bold = [...container.querySelectorAll("strong")].map((el) => el.textContent);
    expect(bold).toEqual(["above", "Maya Example", "First"]);
    expect(container.textContent).not.toContain("**");
    expect(container.querySelector("p")?.textContent).toBe("Two loans are above the level:");
  });

  it("never reads an answer as HTML, inside bold or outside it", () => {
    const { container } = render(
      <AnswerText answered answer={'**<img src=x onerror=alert(1)>** and <script>alert(2)</script> [a link](https://example.test)'} />,
    );
    expect(container.querySelector("img, script, a")).toBeNull();
    expect(container.querySelector("strong")?.textContent).toBe("<img src=x onerror=alert(1)>");
    expect(container.textContent).toContain("<script>alert(2)</script> [a link](https://example.test)");
    // Only the elements the page itself makes.
    expect(new Set([...container.querySelectorAll("*")].map((el) => el.tagName))).toEqual(new Set(["DIV", "P", "STRONG"]));
  });
});

type Citation = Answer["citations"][number];
const cite = (document_id: string, file_name: string, page: number, received_at?: string | null): Citation => ({
  document_id,
  file_name,
  page,
  received_at,
});

describe("a citation's received date", () => {
  // Midday UTC: the same calendar day in every time zone a test machine is likely to have.
  const NOON = "2026-12-12T12:00:00Z";

  it("stands beside the file name, before the page", () => {
    const label = citationLabel(cite("d1", "note.pdf", 2, NOON));
    expect(label).toMatch(/^note\.pdf \(received .+\), page 2$/);
    expect(label).toContain("2026");
    expect(label).toContain("12");
    expect(receivedText(NOON)).not.toBeNull();
  });

  it("is left out for an answer stored before it was kept, or a date that is none", () => {
    expect(citationLabel(cite("d1", "note.pdf", 2))).toBe("note.pdf, page 2");
    expect(citationLabel(cite("d1", "note.pdf", 2, null))).toBe("note.pdf, page 2");
    expect(citationLabel(cite("d1", "note.pdf", 2, "not a date"))).toBe("note.pdf, page 2");
    expect(receivedText(undefined)).toBeNull();
  });

  it("keeps a link for each document, also where name and page are the same", () => {
    const other = cite("d3", "other.pdf", 1, "2026-12-12T12:00:00Z");
    const labels = citationLabels([
      cite("d1", "same.pdf", 3, "2026-11-03T12:00:00Z"),
      cite("d2", "same.pdf", 3, "2026-12-12T12:00:00Z"),
      other,
    ]);
    expect(labels).toHaveLength(3);
    expect(new Set(labels).size).toBe(3);
    expect(labels[2]).toBe(citationLabel(other));
  });

  it("adds the time where two documents of one name were received on one day", () => {
    const first = cite("d1", "same.pdf", 3, "2026-12-12T12:05:00Z");
    const second = cite("d2", "same.pdf", 3, "2026-12-12T12:40:00Z");
    const other = cite("d3", "other.pdf", 1, "2026-12-12T12:00:00Z");
    const labels = citationLabels([first, second, other]);
    expect(labels[0]).toBe(citationLabel(first, true));
    expect(labels[1]).toBe(citationLabel(second, true));
    expect(labels[0]).not.toBe(labels[1]);
    expect(labels[0]).toContain("05");
    expect(labels[1]).toContain("40");
    // The third is alone in its label and keeps the date only.
    expect(labels[2]).toBe(citationLabel(other));
  });

  it("never gives fewer labels than citations, even where nothing tells two apart", () => {
    const citations = [cite("d1", "same.pdf", 3), cite("d2", "same.pdf", 3)];
    expect(citationLabels(citations)).toEqual(["same.pdf, page 3", "same.pdf, page 3"]);
    expect(citationLabels([])).toEqual([]);
  });
});

describe("what an answer drew on", () => {
  it("says how many of the ready documents, in words", () => {
    expect(drewOnText({ documents: 8, ready_documents: 112 })).toBe("Drew on 8 of 112 ready documents");
    expect(drewOnText({ documents: 1, ready_documents: 1 })).toBe("Drew on 1 of 1 ready document");
    expect(drewOnText({ documents: 0, ready_documents: 0 })).toBe("Drew on 0 of 0 ready documents");
    expect(drewOnText({ documents: 12, ready_documents: 1234 })).toBe("Drew on 12 of 1,234 ready documents");
  });

  it("says nothing for an answer from before it was kept", () => {
    expect(drewOnText(null)).toBeNull();
    expect(drewOnText(undefined)).toBeNull();
  });
});

describe("the rest of the time, named", () => {
  const cost = { model: "Claude Haiku 5.5", answer_tokens_in: 1, answer_tokens_out: 1, embedding_tokens_in: 1, embedding_tokens_out: 0, cost: "0.01" };

  it("is the total less the three measured parts, and never below nothing", () => {
    expect(timingText({ ...cost, total_ms: 4561, db_wait_ms: 3, search_ms: 556, answer_ms: 2581 })).toBe(
      "took 4.6 s · database 0.0 s · search 0.6 s · answer model 2.6 s · storage and records 1.4 s",
    );
    expect(timingText({ ...cost, total_ms: 1000, db_wait_ms: 500, search_ms: 400, answer_ms: 300 })).toBe(
      "took 1.0 s · database 0.5 s · search 0.4 s · answer model 0.3 s · storage and records 0.0 s",
    );
  });
});
