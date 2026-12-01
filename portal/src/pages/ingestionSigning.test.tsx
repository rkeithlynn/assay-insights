/** A document with no e-signature audit trail page (owner, 2026-12-01): the Signing section
 * says in words that none was found, and that signatures stamped on the pages are not read
 * yet. "0 signers" must never read as "nobody signed". */

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Signing } from "./Ingestion";
import { NO_AUDIT_TRAIL_TEXT, noAuditTrail } from "./ingestionFormat";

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

describe("the words", () => {
  it("say that no audit trail page was found, and that stamped signatures are not read yet", () => {
    expect(NO_AUDIT_TRAIL_TEXT).toBe(
      "No e-signature audit trail page was found in this document, so no signers or signing events were read. " +
        "Signatures stamped on the pages are not read yet.",
    );
  });

  it("say nothing about who signed, and claim no check", () => {
    expect(NO_AUDIT_TRAIL_TEXT).not.toMatch(/valid|trusted|verified|nobody|not signed|unsigned/i);
  });
});

describe("when it is said", () => {
  it("for a document whose forms include no audit trail", () => {
    expect(noAuditTrail({ parts: forms, signature: checked })).toBe(true);
  });

  it("not for a document that has an audit trail page, whatever was read from it", () => {
    expect(noAuditTrail({ parts: withTrail, signature: checked })).toBe(false);
  });

  it("not for a document with no forms yet", () => {
    expect(noAuditTrail({ parts: [], signature: checked })).toBe(false);
    expect(noAuditTrail({ signature: checked })).toBe(false);
  });

  it("not for a document processed before the Signers step existed (no signature state)", () => {
    expect(noAuditTrail({ parts: forms, signature: null })).toBe(false);
    expect(noAuditTrail({ parts: forms })).toBe(false);
  });

  it("in every signature state: the digital signature and the audit trail are separate things", () => {
    for (const state of ["not_checked", "none", "not_modified", "modified", "unchecked"]) {
      const signature = { state, signatures: 0 };
      expect(noAuditTrail({ parts: forms, signature })).toBe(true);
    }
  });
});

describe("the Signing section", () => {
  it("shows the notice beside the signature line, and no signer table", () => {
    render(<Signing detail={{ parts: forms, signers: [], signing_events: [], signature: checked }} />);
    expect(screen.getByText("Signing")).toBeInTheDocument();
    expect(screen.getByTestId("no-audit-trail")).toHaveTextContent(NO_AUDIT_TRAIL_TEXT);
    expect(screen.getByTestId("signature-line")).toHaveTextContent("Digital signatures are not checked yet.");
    expect(screen.queryByText("Signers in the audit trail")).toBeNull();
    expect(screen.queryByText("Signing events")).toBeNull();
  });

  it("shows no notice for a document that has an audit trail page", () => {
    render(
      <Signing
        detail={{
          parts: withTrail,
          signers: [{ name: "Jane Testperson", email: "signer@example.test", signed_at: "2026-11-02T14:05:00Z" }],
          signing_events: [],
          signature: checked,
        }}
      />,
    );
    expect(screen.getByText("Signers in the audit trail")).toBeInTheDocument();
    expect(screen.queryByTestId("no-audit-trail")).toBeNull();
  });

  it("shows no notice for an audit trail that gave no signer: that has its own reason for review", () => {
    render(<Signing detail={{ parts: withTrail, signers: [], signing_events: [], signature: checked }} />);
    expect(screen.queryByTestId("no-audit-trail")).toBeNull();
    expect(screen.getByTestId("signature-line")).toBeInTheDocument();
  });

  it("still shows nothing for a document with none of it", () => {
    const { container } = render(<Signing detail={{ parts: forms, signers: [], signing_events: [], signature: null }} />);
    expect(container).toBeEmptyDOMElement();
  });
});
