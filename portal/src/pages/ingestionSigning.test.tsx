/** The Signing section, for a document with and without an e-signature audit trail page
 * (owner, 2026-12-01 and 2026-12-02): it says which sources were found and which were not.
 * "0 signers" must never read as "nobody signed". The notice this file first tested ("No
 * e-signature audit trail page was found ...") was replaced by the list of sources; the
 * list's own words are tested in `ingestionStamps.test.tsx`. */

import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Signing } from "./Ingestion";
import type { SigningSources } from "./ingestionFormat";

const part = (form_type: string, page: number) => ({
  start_page: page,
  end_page: page,
  form_type,
  method: "model",
  confidence: 0.9,
});
const checked = { state: "not_checked" as const, signatures: 0 };
const forms = [part("loan_application", 1), part("general_form", 2)];
const withTrail = [...forms, part("audit_trail", 3)];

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

const lines = () => Array.from(screen.getByTestId("signing-sources").children).map((line) => line.textContent);

describe("the Signing section", () => {
  it("says which sources were found beside the signature line, and shows no signer table", () => {
    render(
      <Signing
        detail={{
          parts: forms,
          signers: [],
          signing_events: [],
          signature: checked,
          stamps: [],
          signing_sources: sources(),
        }}
      />,
    );
    expect(screen.getByText("Signing")).toBeInTheDocument();
    const said = screen.getByTestId("signing-sources");
    expect(said).toHaveTextContent("E-signature audit trail: not found.");
    expect(said).toHaveTextContent("Signature stamps on the pages: none of a kind that is read was found.");
    expect(screen.getByTestId("signature-line")).toHaveTextContent("Digital signatures were not checked when this document was processed.");
    expect(screen.queryByText("Signers in the audit trail")).toBeNull();
    expect(screen.queryByText("Signing events")).toBeNull();
  });

  it("says the audit trail was found, with its page, for a document that has one", () => {
    render(
      <Signing
        detail={{
          parts: withTrail,
          signers: [{ name: "Jane Testperson", email: "signer@example.test", signed_at: "2026-11-02T14:05:00Z", stamp: null, stamp_time_differs: false }],
          signing_events: [],
          signature: checked,
          stamps: [],
          signing_sources: sources({ audit_trail: "found", audit_trail_pages: [3] }),
        }}
      />,
    );
    expect(screen.getByText("Signers in the audit trail")).toBeInTheDocument();
    expect(lines()).toEqual([
      "E-signature audit trail: found (page 3).",
      "Signature stamps on the pages: none of a kind that is read was found.",
      "Envelope ID stamped on the pages: none found.",
    ]);
  });

  it("an audit trail that gave no signer: its stamps are not compared, and no line or row says they disagree", () => {
    // Owner, 2026-12-02: the reason raised for the trail stands on its own. The stamps are
    // not held to a trail that names nobody.
    const stamp = {
      name: "Jane Testperson",
      time_written: "Nov 2, 2026 09:05 EST",
      time: "2026-11-02T14:05:00Z",
      pages: [1, 2],
      platform: "acrobat_sign",
      comparison: null,
      text_layer_match: null,
    };
    render(
      <Signing
        detail={{
          parts: withTrail,
          signers: [],
          signing_events: [],
          signature: checked,
          stamps: [stamp],
          signing_sources: sources({
            audit_trail: "found",
            audit_trail_pages: [3],
            stamps: "found",
            stamp_count: 2,
            stamp_pages: [1, 2],
            compared: false,
          }),
        }}
      />,
    );
    expect(lines()).toEqual([
      "E-signature audit trail: found (page 3).",
      "Signature stamps on the pages: 2 found (pages 1 and 2).",
      "The signature stamps on the pages could not be compared with the audit trail.",
      "Envelope ID stamped on the pages: none found.",
    ]);
    const row = screen.getByText("Jane Testperson").closest("tr") as HTMLElement;
    expect(within(row).getByText("Name and time could not be compared with the audit trail")).toBeInTheDocument();
    expect(screen.queryByText(/do not agree/)).toBeNull();
    expect(screen.queryByText("Not among the audit trail's signers")).toBeNull();
    expect(screen.queryByText("Signers in the audit trail")).toBeNull();
    expect(screen.getByTestId("signature-line")).toBeInTheDocument();
  });

  it("still shows nothing for a document with none of it", () => {
    const { container } = render(<Signing detail={{ parts: forms, signers: [], signing_events: [], signature: null }} />);
    expect(container).toBeEmptyDOMElement();
  });
});
