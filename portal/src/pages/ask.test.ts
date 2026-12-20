import { describe, expect, it } from "vitest";

import { citationLabel, conversationLabel } from "./Ask";

describe("Ask", () => {
  it("names a conversation by its time and how many questions it has, never by its words", () => {
    const label = conversationLabel({
      id: "c1",
      created_at: "2026-12-07T14:05:00Z",
      last_asked_at: null,
      questions: 1,
    });
    expect(label).toMatch(/1 question$/);
    expect(conversationLabel({ id: "c2", created_at: "2026-12-07T14:05:00Z", last_asked_at: "2026-12-07T15:00:00Z", questions: 3 })).toMatch(
      /3 questions$/,
    );
  });

  it("shows a citation as the file name and the page", () => {
    expect(citationLabel({ document_id: "d1", file_name: "note.pdf", page: 2 })).toBe("note.pdf, page 2");
  });
});
