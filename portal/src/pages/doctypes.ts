/**
 * Document types, the demo slice (owner, 2026-12-07): what the screens need beyond the API's
 * answers. The API and the database hold the rules (the codes that may be ignored, the
 * limits); this file only words them.
 */

import { reviewText } from "./ingestionFormat";

/** The kinds a field may be, in plain words. */
export const FIELD_KINDS: { value: string; label: string }[] = [
  { value: "text", label: "Text" },
  { value: "date", label: "Date" },
  { value: "amount", label: "Amount" },
  { value: "number", label: "Number" },
  { value: "code", label: "Code or reference" },
  { value: "percent", label: "Percent" },
];

export const CODE_RULE =
  "Up to 10 capital letters and digits. It cannot be changed later.";
export const CODE_PATTERN = /^[A-Z0-9]{1,10}$/;
export const NOT_YET_APPLIED =
  "Applies the next time this document is processed. Choose Process again to apply it now.";
export const CANNOT_BE_IGNORED = "Cannot be ignored";

/** Title hints as typed: one per line or separated by commas, blanks dropped. */
export function parseHints(text: string): string[] {
  return text
    .split(/[\n,]/)
    .map((h) => h.trim())
    .filter((h) => h.length > 0);
}

/** What each of a document's reasons for review allows: ignoring for its type, or never. */
export interface ReasonChoice {
  code: string;
  text: string;
  ignorable: boolean;
}

export function reasonChoices(
  review: string[],
  ignorable: string[],
): ReasonChoice[] {
  return review.map((code) => ({
    code,
    text: reviewText(code),
    ignorable: ignorable.includes(code),
  }));
}

/** The type's ignored reasons after the admin's choice: what it ignored, and what was
 * ticked, never a reason that cannot be ignored. */
export function nextIgnored(
  current: string[],
  ticked: string[],
  ignorable: string[],
): string[] {
  return [
    ...new Set([...current, ...ticked.filter((c) => ignorable.includes(c))]),
  ].sort();
}

/** A one-line summary of a type's expected fields. */
export function fieldsSummary(fields: { required: boolean }[]): string {
  if (fields.length === 0) return "None";
  const required = fields.filter((f) => f.required).length;
  return `${fields.length} (${required} required)`;
}
