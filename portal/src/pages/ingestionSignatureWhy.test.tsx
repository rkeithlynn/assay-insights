/** A signature made by an older method, and why a signature could not be checked, in words
 * (owner, 2026-12-03).
 *
 * - Two lines of their own for a signature of an older method: never the words of a
 *   signature checked the stronger way.
 * - Under the line, one sentence for the check's reason, for a signature that could not be
 *   checked or is of an older method. A reason's code is never shown to a tenant.
 * - A master role sees the reason as its code, on the Signers step.
 * - No line and no sentence says "valid", "trusted" or "verified". */

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Signing, Steps } from "./Ingestion";
import {
  SIGNATURE_EXPLANATION,
  SIGNATURE_NOT_FINISHED,
  SIGNATURE_TEXT,
  SIGNATURE_WHY_TEXT,
  signatureText,
  signatureWhyText,
} from "./ingestionFormat";

const OLDER = "Digital signature: made by an older method that is not checked.";
const EXPLAINED =
  "The file's bytes are the ones that were signed. SHA-1 cannot rule out one case: a file that whoever built it prepared in advance, so that two versions share one digest.";
const UNCHANGED =
  "Digital signature: unchanged since signing, checked by an older method (SHA-1) that gives weaker assurance.";

describe("the two lines for a signature made by an older method", () => {
  it("are exactly these", () => {
    expect(signatureText({ state: "older_method" })).toBe(OLDER);
    expect(signatureText({ state: "unchanged_sha1" })).toBe(UNCHANGED);
    expect(SIGNATURE_TEXT.older_method).toBe(OLDER);
    expect(SIGNATURE_TEXT.unchanged_sha1).toBe(UNCHANGED);
  });

  it("never use the words of a signature checked the stronger way", () => {
    for (const line of [OLDER, UNCHANGED]) {
      expect(line).not.toContain("not modified");
      expect(line).not.toContain("could not be checked");
      expect(line).not.toMatch(/valid|trusted|verified/i);
    }
    // The line names the method and says its assurance is weaker (owner, 2026-12-03).
    expect(UNCHANGED).toContain("SHA-1");
    expect(UNCHANGED).toContain("weaker assurance");
    // The exact limit is the longer explanation under the line.
    expect(SIGNATURE_EXPLANATION).toEqual({ unchanged_sha1: EXPLAINED });
    expect(EXPLAINED).not.toMatch(/valid|trusted|verified/i);
    expect(SIGNATURE_TEXT.not_modified).toBe("Digital signature: not modified since signing.");
  });
});

describe("why, in words", () => {
  it("has a sentence for each reason of the three answers that give one, and for no other answer", () => {
    expect(Object.keys(SIGNATURE_WHY_TEXT).sort()).toEqual(["modified", "older_method", "unchecked"]);
    // Owner, 2026-12-04: one reason of a changed file has a sentence of its own.
    expect(SIGNATURE_WHY_TEXT.modified).toEqual({
      sha1_signature_does_not_hold:
        "The file's digest is the one its signature states, but the signature does not hold with the certificate it carries.",
    });
    expect(SIGNATURE_WHY_TEXT.unchecked).toEqual({
      not_opened: "The PDF could not be opened to look for its signatures.",
      too_many_signatures: "The PDF has more signatures than are checked.",
      readers_disagree: "Two readers of the PDF counted its signatures differently.",
      weak_digest: "The signature uses a digest (SHA-1, MD5 or MD2) that is too weak to rely on.",
      unknown_kind: "The signature is of a kind this check does not know.",
      pdf_refused: "The PDF's structure is not well enough formed to judge its signature.",
      signature_refused: "The signature's own structure could not be read.",
      error: "The check ran into an error on this file.",
      content_after_signed_range:
        "The PDF has content after the part its signature covers: it was added after signing, or was never signed.",
      range_leaves_bytes_unsigned: "The signature leaves part of the PDF unsigned, besides the signature itself.",
      // Owner, 2026-12-04: could not be checked, where each was "an older method".
      byte_range_not_read: "The part of the PDF the signature covers could not be read.",
      structure_not_read: "The signature's contents could not be read.",
      signature_check_failed: "The signature could not be tested with the certificate it carries.",
    });
    expect(SIGNATURE_WHY_TEXT.older_method).toEqual({
      method_not_checked: "This signing method is not one that is checked.",
      not_the_only_signature: "The PDF has more than one signature.",
      signed_attributes: "The signature is in a form of the older method that is not checked.",
      // As deployed on 2026-12-04, for the documents that have it: its meaning does not change.
      signature_not_confirmed: "The signature could not be confirmed with the certificate it carries.",
      // A signer's digest of a kind that is not judged (owner, 2026-12-04).
      digest_kind_not_checked: "The signature uses a digest of a kind that is not checked.",
    });
    expect(SIGNATURE_NOT_FINISHED).toBe("The check did not finish for this file.");
  });

  it('never says "valid", "trusted" or "verified", and is a sentence, not a code', () => {
    const sentences = [...Object.values(SIGNATURE_WHY_TEXT).flatMap((words) => Object.values(words)), SIGNATURE_NOT_FINISHED];
    expect(sentences).toHaveLength(20);
    for (const sentence of sentences) {
      expect(sentence).not.toMatch(/valid|trusted|verified/i);
      expect(sentence).not.toContain("_");
      expect(sentence).toMatch(/^[A-Z].*\.$/);
    }
  });

  it("gives the sentence for a reason that goes with the answer", () => {
    expect(signatureWhyText({ state: "unchecked", why: "readers_disagree" })).toBe(
      "Two readers of the PDF counted its signatures differently.",
    );
    expect(signatureWhyText({ state: "older_method", why: "signed_attributes" })).toBe(
      "The signature is in a form of the older method that is not checked.",
    );
  });

  it("gives the longer explanation for a match by the older method, whatever reason is sent", () => {
    expect(signatureWhyText({ state: "unchanged_sha1", why: null })).toBe(EXPLAINED);
    expect(signatureWhyText({ state: "unchanged_sha1" })).toBe(EXPLAINED);
    expect(signatureWhyText({ state: "unchanged_sha1", why: "readers_disagree" })).toBe(EXPLAINED);
  });

  it("says the check did not finish when it could not be checked and gave no reason", () => {
    expect(signatureWhyText({ state: "unchecked", why: null })).toBe(SIGNATURE_NOT_FINISHED);
    expect(signatureWhyText({ state: "unchecked" })).toBe(SIGNATURE_NOT_FINISHED);
  });

  it("says nothing for any other answer, for a reason of another answer, and for a code it has no words for", () => {
    for (const state of ["none", "not_modified", "modified", "not_checked", "something_new"]) {
      expect(signatureWhyText({ state, why: "readers_disagree" })).toBeNull();
      expect(signatureWhyText({ state, why: null })).toBeNull();
    }
    expect(signatureWhyText({ state: "older_method", why: "readers_disagree" })).toBeNull();
    expect(signatureWhyText({ state: "older_method", why: null })).toBeNull();
    expect(signatureWhyText({ state: "unchecked", why: "signed_attributes" })).toBeNull();
    expect(signatureWhyText({ state: "unchecked", why: "a_new_code" })).toBeNull();
    // Never a property of every object.
    expect(signatureWhyText({ state: "unchecked", why: "constructor" })).toBeNull();
    expect(signatureWhyText({ state: "constructor", why: "name" })).toBeNull();
    expect(signatureWhyText(null)).toBeNull();
    expect(signatureWhyText(undefined)).toBeNull();
  });
});

describe("the Signing section", () => {
  const shown = (signature: { state: "unchecked" | "older_method" | "unchanged_sha1" | "not_modified" | "modified"; signatures: number; why?: string | null }) =>
    render(<Signing detail={{ parts: [], signers: [], signing_events: [], signature }} />);

  it("shows the reason under the line, in words, and never its code", () => {
    const { container } = shown({ state: "unchecked", signatures: 1, why: "readers_disagree" });
    expect(screen.getByTestId("signature-line")).toHaveTextContent("Digital signature: could not be checked.");
    expect(screen.getByTestId("signature-why")).toHaveTextContent("Two readers of the PDF counted its signatures differently.");
    expect(container.textContent).not.toContain("readers_disagree");
  });

  it("shows an older method's line with its reason", () => {
    const { container } = shown({ state: "older_method", signatures: 2, why: "not_the_only_signature" });
    expect(screen.getByTestId("signature-line")).toHaveTextContent(OLDER);
    expect(screen.getByTestId("signature-why")).toHaveTextContent("The PDF has more than one signature.");
    expect(container.textContent).not.toContain("not_the_only_signature");
  });

  it("shows the older method's match with its explanation under the line", () => {
    shown({ state: "unchanged_sha1", signatures: 1, why: null });
    expect(screen.getByTestId("signature-line")).toHaveTextContent(UNCHANGED);
    expect(screen.getByTestId("signature-why")).toHaveTextContent(EXPLAINED);
  });

  it("shows content added after an older method's signature as a signature that could not be checked", () => {
    const { container } = shown({ state: "unchecked", signatures: 1, why: "content_after_signed_range" });
    expect(screen.getByTestId("signature-line")).toHaveTextContent("Digital signature: could not be checked.");
    expect(screen.getByTestId("signature-why")).toHaveTextContent(
      "The PDF has content after the part its signature covers: it was added after signing, or was never signed.",
    );
    expect(container.textContent).not.toContain("content_after_signed_range");
  });

  it("shows the line alone where there is no reason to give", () => {
    for (const signature of [
      { state: "not_modified" as const, signatures: 1, why: "tolerated_free_entry" },
      { state: "modified" as const, signatures: 1, why: "sha1_digest_differs" },
      { state: "unchecked" as const, signatures: 1, why: "a_new_code" },
    ]) {
      const { container, unmount } = shown(signature);
      expect(screen.getByTestId("signature-line")).toHaveTextContent(SIGNATURE_TEXT[signature.state] as string);
      expect(screen.queryByTestId("signature-why")).toBeNull();
      expect(container.textContent).not.toContain(signature.why);
      unmount();
    }
  });

  it("says nothing of a reason from an answer that has no such value (an older API)", () => {
    shown({ state: "not_modified", signatures: 1 });
    expect(screen.queryByTestId("signature-why")).toBeNull();
  });
});

describe("the master step view", () => {
  const at = "2026-12-03T16:22:00Z";
  const signers = (signature_why: string | null) => ({
    step: "signers",
    status: "continue",
    at,
    error_code: null,
    error_type: null,
    signature_why,
    counts: { signers: 1, signing_events: 1, stamps: 0, model_calls: 1, model_retries: 0 },
  });

  it("shows a master role the reason as its code, on the Signers step", () => {
    const { container } = render(<Steps showCodes documentStatus="ready" events={[signers("readers_disagree")]} />);
    expect(container.textContent).toContain("signature check · readers_disagree");
    // The code, not the tenant's sentence.
    expect(container.textContent).not.toContain("Two readers of the PDF");
  });

  it("shows nothing for a step with no reason", () => {
    const { container } = render(<Steps showCodes documentStatus="ready" events={[signers(null)]} />);
    expect(container.textContent).not.toContain("signature check");
  });

  it("never shows a tenant the code, whatever an event carries", () => {
    const { container } = render(<Steps documentStatus="ready" events={[signers("readers_disagree")]} />);
    expect(container.textContent).not.toContain("readers_disagree");
    expect(container.textContent).not.toContain("signature check");
  });
});
