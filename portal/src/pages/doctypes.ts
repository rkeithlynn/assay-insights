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

// --- The form's own checks (owner, 2026-12-07) --------------------------------------------
// The same rules the API holds (api/assay_api/routes/envelopes.py, assay_schemas.doctypes; the demo's routes before),
// checked before Save so that each field says what is wrong with it.

export const TEXT_PATTERN = /^[A-Za-z0-9 \-'&.,/()]+$/;
export const LIMITS = { titleMax: 80, hintMin: 2, hintMax: 80, hintsMax: 5, fieldNameMax: 60, fieldsMax: 40 } as const;
export const ALLOWED_CHARACTERS = "Use only letters, digits, spaces and - ' & . , / ( ).";
export const CODE_TAKEN = "Another document type already has this code.";

/** A name's words, case-folded: "Loan amount" and "loan-amount" are the same name. */
export function nameWords(value: string): string {
  return value
    .toLowerCase()
    .replace(/[^0-9a-z]+/g, " ")
    .trim();
}

export interface DraftToCheck {
  id: string | null;
  code: string;
  title: string;
  hints: string;
  fields: { name: string; required: boolean }[];
}

export interface DraftProblems {
  code?: string;
  title?: string;
  hints?: string;
  fieldList?: string;
  fields: Record<number, string>;
}

export function hasProblems(p: DraftProblems): boolean {
  return Boolean(p.code ?? p.title ?? p.hints ?? p.fieldList) || Object.keys(p.fields).length > 0;
}

function textProblem(value: string, max: number, what: string): string | undefined {
  if (!value) return `Enter ${what}.`;
  if (value.length > max) return `Use at most ${max} characters.`;
  if (!TEXT_PATTERN.test(value)) return ALLOWED_CHARACTERS;
  return undefined;
}

function hintsProblem(text: string): string | undefined {
  if (/[;|]/.test(text)) return "Separate hints with commas.";
  const hints = parseHints(text);
  if (hints.length > LIMITS.hintsMax) return `Give at most ${LIMITS.hintsMax} hints.`;
  for (const hint of hints) {
    if (hint.length < LIMITS.hintMin) return `Each hint needs at least ${LIMITS.hintMin} characters.`;
    if (hint.length > LIMITS.hintMax)
      return `Each hint may have at most ${LIMITS.hintMax} characters. Separate hints with commas.`;
    if (!TEXT_PATTERN.test(hint)) return ALLOWED_CHARACTERS;
  }
  return undefined;
}

/** What is wrong with a draft, field by field. `takenCodes`: the tenant's other types' codes. */
export function checkDraft(d: DraftToCheck, takenCodes: string[]): DraftProblems {
  const problems: DraftProblems = { fields: {} };
  if (d.id === null) {
    const code = d.code.trim();
    if (!code) problems.code = "Enter a code.";
    else if (!CODE_PATTERN.test(code)) problems.code = "Use up to 10 capital letters and digits, with no spaces.";
    else if (takenCodes.includes(code)) problems.code = CODE_TAKEN;
  }
  problems.title = textProblem(d.title.trim(), LIMITS.titleMax, "a title");
  problems.hints = hintsProblem(d.hints);
  const seen = new Map<string, number>();
  let named = 0;
  d.fields.forEach((f, i) => {
    const name = f.name.trim();
    if (!name) {
      // An empty row is left out on Save, unless it was marked required.
      if (f.required) problems.fields[i] = "Enter a name, or remove this field.";
      return;
    }
    named += 1;
    const wrong = textProblem(name, LIMITS.fieldNameMax, "a name");
    if (wrong) {
      problems.fields[i] = wrong;
      return;
    }
    const key = nameWords(name);
    const first = seen.get(key);
    if (first !== undefined) problems.fields[i] = `Field ${first + 1} already has this name.`;
    else seen.set(key, i);
  });
  if (named > LIMITS.fieldsMax) problems.fieldList = `Give at most ${LIMITS.fieldsMax} fields.`;
  // Only what is wrong: a key with nothing to say is left out.
  return Object.fromEntries(Object.entries(problems).filter(([, v]) => v !== undefined)) as unknown as DraftProblems;
}

/** What closing the dialog does: a click outside never loses typed work; Cancel, the close
 * button and Escape ask first when there is unsaved work. */
export function dismissDecision(reason: string | undefined, dirty: boolean): "close" | "ask" | "stay" {
  if (!dirty) return "close";
  return reason === "overlay" ? "stay" : "ask";
}
