/** The Signing section's list of sources and the signature stamps on the pages (owner,
 * 2026-12-01 and 2026-12-02). A signed PDF may or may not include its audit trail and may or
 * may not carry stamps: every case says which sources were found and which were not. A stamp
 * is what the page shows, never a signer. */

import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Signing } from "./Ingestion";
import {
  pageRuns,
  pagesText,
  platformText,
  reviewText,
  signerStampMarks,
  signingSourceLines,
  type SigningSources,
  stampChecks,
  stampNotes,
  stepCountsText,
} from "./ingestionFormat";

const sources = (over: Partial<SigningSources> = {}): SigningSources => ({
  audit_trail: "not_found",
  audit_trail_pages: [],
  stamps: "none",
  stamp_count: 0,
  stamp_pages: [],
  pages_unread: 0,
  compared: false,
  envelope: null,
  envelope_pages: [],
  ...over,
});
const TRAIL: Partial<SigningSources> = { audit_trail: "found", audit_trail_pages: [3] };
const STAMPS: Partial<SigningSources> = { stamps: "found", stamp_count: 2, stamp_pages: [1, 2] };
// With an audit trail, the envelope ID's line is always said (owner's D2, 2026-12-02).
const NO_ENVELOPE = "Envelope ID stamped on the pages: none found.";
const FORBIDDEN = /valid|trusted|verified|nobody|not signed|unsigned/i;

describe("page numbers in words", () => {
  it("one page, two pages, a run, and a mix", () => {
    expect(pageRuns([3])).toBe("3");
    expect(pageRuns([2, 1])).toBe("1 and 2");
    expect(pageRuns([1, 2, 3])).toBe("1-3");
    expect(pageRuns([1, 5])).toBe("1 and 5");
    expect(pageRuns([1, 3, 5])).toBe("1, 3 and 5");
    expect(pageRuns([1, 2, 3, 7])).toBe("1-3 and 7");
    expect(pageRuns([4, 4, 4])).toBe("4");
    expect(pageRuns([])).toBe("");
    expect(pagesText([3])).toBe("page 3");
    expect(pagesText([1, 2])).toBe("pages 1 and 2");
    expect(pagesText([1, 2, 3])).toBe("pages 1-3");
  });
});

describe("the four cases, exactly", () => {
  it("an audit trail and stamps that agree", () => {
    expect(
      signingSourceLines(sources({ ...TRAIL, ...STAMPS, compared: true }), [
        { comparison: "agrees" },
        { comparison: "agrees" },
      ]),
    ).toEqual([
      "E-signature audit trail: found (page 3).",
      "Signature stamps on the pages: 2 found (pages 1 and 2).",
      "The signature stamps on the pages and the audit trail agree on who signed and when.",
      NO_ENVELOPE,
    ]);
  });

  it("an audit trail and stamps that do not agree on who signed", () => {
    expect(
      signingSourceLines(sources({ ...TRAIL, ...STAMPS, compared: true }), [{ comparison: "agrees" }, { comparison: "who" }]),
    ).toEqual([
      "E-signature audit trail: found (page 3).",
      "Signature stamps on the pages: 2 found (pages 1 and 2).",
      "The signature stamps on the pages and the audit trail do not agree on who signed.",
      NO_ENVELOPE,
    ]);
  });

  it("an audit trail and stamps that do not agree on when a signer signed", () => {
    expect(signingSourceLines(sources({ ...TRAIL, ...STAMPS, compared: true }), [{ comparison: "when" }])[2]).toBe(
      "The signature stamps on the pages and the audit trail do not agree on when a signer signed.",
    );
  });

  it("both kinds of disagreement are each said", () => {
    expect(
      signingSourceLines(sources({ ...TRAIL, ...STAMPS, compared: true }), [{ comparison: "who" }, { comparison: "when" }]).slice(2),
    ).toEqual([
      "The signature stamps on the pages and the audit trail do not agree on who signed.",
      "The signature stamps on the pages and the audit trail do not agree on when a signer signed.",
      NO_ENVELOPE,
    ]);
  });

  it("an audit trail only", () => {
    expect(signingSourceLines(sources({ ...TRAIL }))).toEqual([
      "E-signature audit trail: found (page 3).",
      "Signature stamps on the pages: none of a kind that is read was found.",
      NO_ENVELOPE,
    ]);
  });

  it("stamps only", () => {
    expect(signingSourceLines(sources({ stamps: "found", stamp_count: 2, stamp_pages: [1, 5] }), [{ comparison: null }])).toEqual([
      "E-signature audit trail: not found.",
      "Signature stamps on the pages: 2 found (pages 1 and 5). They could not be compared with an audit trail.",
    ]);
  });

  it("neither: and an unsigned form is told nothing about an envelope ID", () => {
    expect(signingSourceLines(sources())).toEqual([
      "E-signature audit trail: not found.",
      "Signature stamps on the pages: none of a kind that is read was found.",
    ]);
  });
});

describe("the third state, and what else is said", () => {
  it('a document processed before stamps were read says "not read", never "none found"', () => {
    const lines = signingSourceLines(sources({ ...TRAIL, stamps: "not_read" }));
    expect(lines).toEqual([
      "E-signature audit trail: found (page 3).",
      "Signature stamps on the pages: not read when this document was processed.",
    ]);
    expect(lines.join(" ")).not.toMatch(/none/);
  });

  it("a page that could not be read is said beside the count: stamps on it are not known", () => {
    expect(signingSourceLines(sources({ pages_unread: 1 }))[1]).toBe(
      "Signature stamps on the pages: none of a kind that is read was found. " +
        "1 page could not be read, so stamps on it are not known.",
    );
    expect(signingSourceLines(sources({ ...STAMPS, pages_unread: 2 }), [{ comparison: null }])[1]).toBe(
      "Signature stamps on the pages: 2 found (pages 1 and 2). They could not be compared with an audit trail. " +
        "2 pages could not be read, so stamps on them are not known.",
    );
  });

  it("a time that could not be compared is not a disagreement, and is not called agreement on when", () => {
    expect(
      signingSourceLines(sources({ ...TRAIL, ...STAMPS, compared: true }), [{ comparison: "agrees" }, { comparison: "not_comparable" }])[2],
    ).toBe("The signature stamps on the pages and the audit trail agree on who signed. A time could not be compared.");
  });

  it("stamps beside an audit trail that could not be read are not said to agree", () => {
    expect(signingSourceLines(sources({ ...TRAIL, ...STAMPS, compared: false }), [{ comparison: null }])[2]).toBe(
      "The signature stamps on the pages could not be compared with the audit trail.",
    );
  });

  it("the envelope ID stamped on the pages: each state", () => {
    const line = (over: Partial<SigningSources>) => signingSourceLines(sources(over)).pop();
    expect(line({ ...TRAIL, envelope: "matches", envelope_pages: [1, 2, 3] })).toBe(
      "Envelope ID stamped on the pages: found on 3 pages (pages 1-3). It matches the audit trail's.",
    );
    expect(line({ ...TRAIL, envelope: "differs", envelope_pages: [1] })).toBe(
      "Envelope ID stamped on the pages: found on 1 page (page 1). It does not match the audit trail's envelope ID.",
    );
    expect(line({ envelope: "several", envelope_pages: [1, 2] })).toBe(
      "Envelope ID stamped on the pages: found on 2 pages (pages 1 and 2). The pages carry more than one envelope ID.",
    );
    // No audit trail to hold it to: found, and nothing more is claimed.
    expect(line({ envelope: "found", envelope_pages: [1, 2] })).toBe(
      "Envelope ID stamped on the pages: found on 2 pages (pages 1 and 2).",
    );
  });

  it("nothing at all without the API's sources (an older answer)", () => {
    expect(signingSourceLines(null)).toEqual([]);
    expect(signingSourceLines(undefined)).toEqual([]);
  });

  it('no line says "valid", "trusted" or "verified", or that nobody signed', () => {
    const every = [
      ...signingSourceLines(sources()),
      ...signingSourceLines(sources({ ...TRAIL, stamps: "not_read" })),
      ...signingSourceLines(sources({ ...TRAIL, ...STAMPS, compared: true, envelope: "differs", envelope_pages: [1] }), [
        { comparison: "who" },
        { comparison: "when" },
      ]),
      ...signingSourceLines(sources({ ...TRAIL, ...STAMPS, compared: true, envelope: "matches", envelope_pages: [1] }), [
        { comparison: "agrees" },
      ]),
      ...signingSourceLines(sources({ ...STAMPS, envelope: "several", envelope_pages: [1, 2], pages_unread: 1 })),
    ];
    for (const said of every) expect(said).not.toMatch(FORBIDDEN);
  });
});

describe("a stamp's row", () => {
  it("what to check: a name the audit trail does not have, a time that is not the trail's", () => {
    expect(stampChecks({ comparison: "who" })).toEqual(["Not among the audit trail's signers"]);
    expect(stampChecks({ comparison: "when" })).toEqual(["Time differs from the audit trail's"]);
    expect(stampChecks({ comparison: "agrees" })).toEqual([]);
    expect(stampChecks({ comparison: "not_comparable" })).toEqual([]);
    expect(stampChecks({ comparison: null })).toEqual([]);
  });

  it("its notes: a time that could not be compared, a zone that is not read, a missing text layer", () => {
    expect(stampNotes({ comparison: "not_comparable", time: "2026-11-02T14:05:00Z" })).toEqual(["Time could not be compared"]);
    expect(stampNotes({ comparison: null, time: null })).toEqual(["Time zone not read: kept as the page writes it"]);
    expect(stampNotes({ comparison: "agrees", time: "2026-11-02T14:05:00Z", text_layer_match: "absent" })).toEqual([
      "Not in the page's text layer",
    ]);
    expect(stampNotes({ comparison: "agrees", time: "2026-11-02T14:05:00Z", text_layer_match: "same" })).toEqual([]);
  });

  it("a stamp that could not be held to the audit trail the document has says so, as a note", () => {
    // Owner, 2026-12-02: a trail that could not be read, or that names no signer. Never a
    // disagreement on who signed.
    const at = { comparison: null, time: "2026-11-02T14:05:00Z" };
    const uncompared = sources({ ...TRAIL, ...STAMPS, compared: false });
    expect(stampNotes(at, uncompared)).toEqual(["Name and time could not be compared with the audit trail"]);
    expect(stampChecks(at)).toEqual([]);
    // Not for stamps with no audit trail: the list of sources says that once, for all of them.
    expect(stampNotes(at, sources({ ...STAMPS }))).toEqual([]);
    // Not for a stamp that was compared, and not without the sources.
    expect(stampNotes({ ...at, comparison: "agrees" }, sources({ ...TRAIL, ...STAMPS, compared: true }))).toEqual([]);
    expect(stampNotes(at)).toEqual([]);
    expect(stampNotes(at, null)).toEqual([]);
  });

  it("a signer of the audit trail: no stamp found is a note, a stamp's other time is to check", () => {
    expect(signerStampMarks({ stamp: "not_found", stamp_time_differs: false })).toEqual({
      checks: [],
      notes: ["No stamp found on the pages"],
    });
    expect(signerStampMarks({ stamp: "found", stamp_time_differs: true })).toEqual({
      checks: ["A stamp on the pages gives another time"],
      notes: [],
    });
    expect(signerStampMarks({ stamp: null, stamp_time_differs: false })).toEqual({ checks: [], notes: [] });
  });

  it("names the platform in words, and never shows a stored name as it is", () => {
    expect(platformText("acrobat_sign")).toBe("Adobe Acrobat Sign");
    expect(platformText("some_other_platform")).toBe("Some other platform");
  });
});

describe("the step line and the reasons for review", () => {
  it("counts the signature stamps of an attempt that read them", () => {
    expect(stepCountsText("signers", { signers: 1, signing_events: 1, stamps: 2 })).toBe(
      "1 signer, 1 signing event, 2 signature stamps",
    );
    expect(stepCountsText("signers", { signers: 0, signing_events: 0, stamps: 1 })).toBe(
      "0 signers, 0 signing events, 1 signature stamp",
    );
    // An attempt from before stamps were read has no count of them, and none is made up.
    expect(stepCountsText("signers", { signers: 1, signing_events: 1 })).toBe("1 signer, 1 signing event");
    expect(stepCountsText("signers", { signers: 1, signing_events: 1, stamps: null })).toBe("1 signer, 1 signing event");
  });

  it("puts the three new reasons in words", () => {
    expect(reviewText("signers_disagree")).toBe(
      "The signature stamps on the pages and the audit trail do not agree on who signed",
    );
    expect(reviewText("signing_times_disagree")).toBe(
      "The signature stamps on the pages and the audit trail do not agree on when a signer signed",
    );
    expect(reviewText("envelope_ids_disagree")).toBe(
      "The envelope ID stamped on the pages does not match the audit trail's, or the pages carry more than one",
    );
    for (const code of ["signers_disagree", "signing_times_disagree", "envelope_ids_disagree"]) {
      expect(reviewText(code)).not.toMatch(FORBIDDEN);
    }
  });
});

const part = (form_type: string, page: number) => ({
  start_page: page,
  end_page: page,
  form_type,
  method: "rule",
  confidence: null,
});
const checked = { state: "not_checked" as const, signatures: 0 };
const stamp = (over: object = {}) => ({
  name: "Jane Testperson",
  time_written: "Nov 2, 2026 09:05 EST",
  time: "2026-11-02T14:05:00Z",
  pages: [1, 2],
  platform: "acrobat_sign",
  comparison: null,
  text_layer_match: null,
  ...over,
});

describe("the Signing section", () => {
  it("stamps only: the sources, the stamps' table under words that say what a stamp is, no signer table", () => {
    render(
      <Signing
        detail={{
          parts: [part("loan_application", 1), part("general_form", 2)],
          signers: [],
          signing_events: [],
          signature: checked,
          stamps: [stamp()],
          signing_sources: sources({ stamps: "found", stamp_count: 2, stamp_pages: [1, 2] }),
        }}
      />,
    );
    const said = screen.getByTestId("signing-sources");
    expect(said).toHaveTextContent("E-signature audit trail: not found.");
    expect(said).toHaveTextContent(
      "Signature stamps on the pages: 2 found (pages 1 and 2). They could not be compared with an audit trail.",
    );
    expect(screen.getByText("Signature stamps on the pages")).toBeInTheDocument();
    expect(screen.getByText("What the pages show. A stamp is text on a page: it does not show who signed.")).toBeInTheDocument();
    expect(screen.getByText("Jane Testperson")).toBeInTheDocument();
    // The time is shown as the page writes it.
    expect(screen.getByText("Nov 2, 2026 09:05 EST")).toBeInTheDocument();
    expect(screen.getByText("1 and 2")).toBeInTheDocument();
    expect(screen.getByText("Adobe Acrobat Sign")).toBeInTheDocument();
    expect(screen.queryByText("Signers in the audit trail")).toBeNull();
    expect(screen.getByTestId("signature-line")).toHaveTextContent("Digital signatures were not checked when this document was processed.");
    expect(document.body.textContent).not.toMatch(/valid|trusted|verified/i);
  });

  it("neither source: both are said as not found, and nothing reads as nobody signed", () => {
    render(
      <Signing
        detail={{
          parts: [part("general_form", 1)],
          signers: [],
          signing_events: [],
          signature: checked,
          stamps: [],
          signing_sources: sources(),
        }}
      />,
    );
    const said = screen.getByTestId("signing-sources");
    expect(said).toHaveTextContent("E-signature audit trail: not found.");
    expect(said).toHaveTextContent("Signature stamps on the pages: none of a kind that is read was found.");
    expect(screen.queryByText("Signature stamps on the pages")).toBeNull();
    expect(document.body.textContent).not.toMatch(FORBIDDEN);
  });

  it("both, disagreeing: each row that disagrees is marked, on the stamp and on the signer", () => {
    render(
      <Signing
        detail={{
          parts: [part("loan_application", 1), part("audit_trail", 3)],
          signers: [
            { name: "Jane Testperson", email: "jane@example.test", signed_at: "2026-11-02T14:05:00Z", stamp: "found", stamp_time_differs: true },
            { name: "Sam Testperson", email: "sam@example.test", signed_at: "2026-11-02T15:00:00Z", stamp: "not_found", stamp_time_differs: false },
          ],
          signing_events: [],
          signature: checked,
          stamps: [
            stamp({ comparison: "when", time_written: "Nov 2, 2026 10:05 EST", pages: [1] }),
            stamp({ name: "Other Person", comparison: "who", pages: [2] }),
            stamp({ name: "Lee Testperson", comparison: "not_comparable", time: null, time_written: "Nov 2, 2026 15:05 CET", pages: [2] }),
          ],
          signing_sources: sources({ ...TRAIL, stamps: "found", stamp_count: 3, stamp_pages: [1, 2], compared: true }),
        }}
      />,
    );
    const said = screen.getByTestId("signing-sources");
    expect(said).toHaveTextContent("The signature stamps on the pages and the audit trail do not agree on who signed.");
    expect(said).toHaveTextContent(
      "The signature stamps on the pages and the audit trail do not agree on when a signer signed.",
    );
    const row = (name: string) => within(screen.getByText(name).closest("tr") as HTMLElement);
    expect(row("Other Person").getByText("Not among the audit trail's signers")).toBeInTheDocument();
    expect(row("Lee Testperson").getByText("Time could not be compared")).toBeInTheDocument();
    expect(row("Lee Testperson").getByText("Time zone not read: kept as the page writes it")).toBeInTheDocument();
    expect(row("Lee Testperson").getByText("Nov 2, 2026 15:05 CET")).toBeInTheDocument();
    expect(row("Sam Testperson").getByText("No stamp found on the pages")).toBeInTheDocument();
    expect(row("jane@example.test").getByText("A stamp on the pages gives another time")).toBeInTheDocument();
    expect(screen.getByText("Time differs from the audit trail's")).toBeInTheDocument();
  });

  it("an audit trail only: the signers' table has no column about stamps", () => {
    render(
      <Signing
        detail={{
          parts: [part("loan_application", 1), part("audit_trail", 3)],
          signers: [{ name: "Jane Testperson", email: "jane@example.test", signed_at: "2026-11-02T14:05:00Z", stamp: null, stamp_time_differs: false }],
          signing_events: [],
          signature: checked,
          stamps: [],
          signing_sources: sources({ ...TRAIL }),
        }}
      />,
    );
    expect(screen.getByTestId("signing-sources")).toHaveTextContent(
      "Signature stamps on the pages: none of a kind that is read was found.",
    );
    expect(screen.getByText("Signers in the audit trail")).toBeInTheDocument();
    expect(screen.queryByText("To check / Notes")).toBeNull();
    expect(screen.queryByText("No stamp found on the pages")).toBeNull();
  });

  it("a stamp's name is shown as text, whatever it says", () => {
    const name = '<img src=x onerror="alert(1)"> =HYPERLINK("x")';
    render(
      <Signing
        detail={{
          parts: [part("general_form", 1)],
          signers: [],
          signing_events: [],
          signature: checked,
          stamps: [stamp({ name })],
          signing_sources: sources({ stamps: "found", stamp_count: 1, stamp_pages: [1] }),
        }}
      />,
    );
    expect(screen.getByText(name)).toBeInTheDocument();
    expect(document.querySelector("img")).toBeNull();
  });
});
