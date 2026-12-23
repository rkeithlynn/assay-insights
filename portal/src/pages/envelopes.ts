/**
 * Envelope types, slice 1 (owner, 2026-12-22): what the screens need beyond the API's
 * answers. The API and the database hold the rules (the limits, the codes that may be
 * ignored, what a version is); this file only words them and checks a form before Save, so
 * that each field says what is wrong with it.
 */

import { ALLOWED_CHARACTERS, CODE_PATTERN, LIMITS, nameWords, parseHints, TEXT_PATTERN } from "./doctypes";
import { formText, humanise } from "./ingestionFormat";

/** The kinds a field may be, in plain words. `number` of the demo is `integer`. */
export const FIELD_KINDS: { value: string; label: string }[] = [
  { value: "text", label: "Text" },
  { value: "date", label: "Date" },
  { value: "amount", label: "Amount" },
  { value: "integer", label: "Whole number" },
  { value: "code", label: "Code or reference" },
  { value: "percent", label: "Percent" },
];

export function kindText(kind: string): string {
  return FIELD_KINDS.find((k) => k.value === kind)?.label ?? kind;
}

/** A field's name as a screen shows it: a tenant's own as it was typed, one of the
 * platform's own in words (`applicant_name` is "Applicant name"). */
export function fieldNameText(name: string, platform: boolean): string {
  return platform ? humanise(name) : name;
}

export const LOOK_ALIKE_CODES = ["PAYSTUB", "IDDOCUMENT", "AUDITTRAIL"];
export const CODE_TAKEN = "A form or an envelope type already has this code.";
export const CODE_RESERVED = "This code is reserved. Choose another.";
export const NAME_TAKEN = "Another field already has this name.";
export const NAME_IS_THE_PLATFORMS = "This is the name of one of the platform's own fields. Use that field in a form, or choose another name.";
export const SENSITIVE_STAYS = "Once a field is marked sensitive it stays so.";
export const REQUIRED_EVERYWHERE = "This applies in every envelope type that uses this form.";
export const FIX_FIELDS = "Correct the fields marked below.";
export const NOT_YET_APPLIED =
  "Applies the next time this document is processed. Choose Process again to apply it now.";
export const PAGES_MAX = 1000;
export const ENVELOPE_FORMS_MAX = 20;

/** What is wrong with a code, or nothing. `taken`: every code the tenant has, of either kind. */
export function codeProblem(code: string, taken: string[]): string | undefined {
  const value = code.trim();
  if (!value) return "Enter a code.";
  if (!CODE_PATTERN.test(value)) return "Use up to 10 capital letters and digits, with no spaces.";
  if (LOOK_ALIKE_CODES.includes(value)) return CODE_RESERVED;
  if (taken.includes(value)) return CODE_TAKEN;
  return undefined;
}

/** What is wrong with a title or a name of at most `max` characters, or nothing. */
export function textProblem(value: string, max: number, what: string): string | undefined {
  const text = value.trim();
  if (!text) return `Enter ${what}.`;
  if (text.length > max) return `Use at most ${max} characters.`;
  if (!TEXT_PATTERN.test(text)) return ALLOWED_CHARACTERS;
  return undefined;
}

/** What is wrong with a field's name. `taken`: the tenant's other active fields' names;
 * `platform`: the platform's own fields' names. Compared without case or spacing. */
export function nameProblem(name: string, taken: string[], platform: string[]): string | undefined {
  const wrong = textProblem(name, LIMITS.fieldNameMax, "a name");
  if (wrong) return wrong;
  const key = nameWords(name);
  if (!key) return ALLOWED_CHARACTERS;
  if (platform.some((p) => nameWords(p) === key)) return NAME_IS_THE_PLATFORMS;
  if (taken.some((t) => nameWords(t) === key)) return NAME_TAKEN;
  return undefined;
}

/** What is wrong with title hints as typed, or nothing (the demo's rules, unchanged). */
export function hintsProblem(text: string): string | undefined {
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

/** A number of pages as typed: empty is "not said"; anything but 1 to 1000 is not a number
 * of pages. */
export function pagesOf(text: string): number | null | undefined {
  const value = text.trim();
  if (!value) return null;
  if (!/^[0-9]{1,4}$/.test(value)) return undefined;
  const pages = Number(value);
  return pages >= 1 && pages <= PAGES_MAX ? pages : undefined;
}

export function pagesProblem(low: string, high: string): string | undefined {
  const min = pagesOf(low);
  const max = pagesOf(high);
  if (min === undefined || max === undefined) return `Enter a whole number from 1 to ${PAGES_MAX}, or leave it empty.`;
  if (min !== null && max !== null && min > max) return "The fewest pages cannot be more than the most.";
  return undefined;
}

/** A range of pages in words: "2 to 9 pages", "3 pages", "at least 2 pages", "any number". */
export function pagesText(low: number | null | undefined, high: number | null | undefined): string {
  const plural = (n: number) => (n === 1 ? "1 page" : `${n} pages`);
  if (low != null && high != null) return low === high ? plural(low) : `${low} to ${high} pages`;
  if (low != null) return `at least ${plural(low)}`;
  if (high != null) return `at most ${plural(high)}`;
  return "any number";
}

/** A form in an envelope type, as the tables show it: a tenant's by its code, a built-in
 * one by its name. */
export function formUseText(form: { code?: string | null; built_in_form?: string | null; title?: string | null }): string {
  if (form.built_in_form) return `${formText(form.built_in_form)} (built in)`;
  return form.title ? `${form.code ?? ""} · ${form.title}` : (form.code ?? "");
}

/** An envelope type's forms, in order, on one line. */
export function formsSummary(forms: { code?: string | null; built_in_form?: string | null }[]): string {
  if (forms.length === 0) return "None";
  return forms.map((f) => (f.built_in_form ? formText(f.built_in_form) : (f.code ?? ""))).join(", ");
}

/** A one-line summary of a form's fields. */
export function fieldsSummary(fields: { required: boolean }[]): string {
  if (fields.length === 0) return "None";
  const required = fields.filter((f) => f.required).length;
  return `${fields.length} (${required} required)`;
}

/** What saving a form that envelope types hold will do: said before it is saved. */
export function reachText(codes: string[]): string {
  if (codes.length === 0) return "";
  const types = codes.length === 1 ? "1 envelope type that uses it" : `${codes.length} envelope types that use it`;
  return `Saving makes a new version of this form and of ${types}: ${codes.join(", ")}.`;
}

/** How a document came to have its envelope type. `by`: who gave it (tenant admins only). */
export function originText(origin: string | null | undefined, by: string | null | undefined, at: string | null | undefined): string {
  const when = at ? ` on ${new Date(at).toLocaleDateString()}` : "";
  const who = by ? ` by ${by}` : "";
  if (origin === "assigned") return `Assigned${who}${when}.`;
  if (origin === "upload") return `Chosen for its batch at upload${who}${when}.`;
  if (origin === "cleared") return `Cleared${who}${when}.`;
  return "";
}

/** A field as a form's row offers it: one of the tenant's, or one of the platform's own. */
export interface FieldChoice {
  value: string;
  label: string;
  description?: string;
}

export const PLATFORM_PREFIX = "platform:";

/** The choices a form's field row offers: the tenant's active fields, then the platform's. */
export function fieldChoices(
  definitions: { id: string; name: string; kind: string; status: string; sensitive: boolean }[],
  platform: { name: string; kind: string; sensitive: boolean }[],
  held: string[],
): { label: string; options: FieldChoice[] }[] {
  const describe = (kind: string, sensitive: boolean) => (sensitive ? `${kindText(kind)}, sensitive` : kindText(kind));
  return [
    {
      label: "Your fields",
      options: definitions
        // A retired field stays offered only to a form that already uses it.
        .filter((d) => d.status === "active" || held.includes(d.id))
        .map((d) => ({
          value: d.id,
          label: d.status === "active" ? d.name : `${d.name} (retired)`,
          description: describe(d.kind, d.sensitive),
        })),
    },
    {
      label: "The platform's fields",
      options: platform.map((p) => ({
        value: PLATFORM_PREFIX + p.name,
        label: humanise(p.name),
        description: describe(p.kind, p.sensitive),
      })),
    },
  ];
}

/** A row's chosen field as the API takes it. */
export function fieldUseOf(choice: string): { definition_id: string | null; platform_field: string | null } {
  return choice.startsWith(PLATFORM_PREFIX)
    ? { definition_id: null, platform_field: choice.slice(PLATFORM_PREFIX.length) }
    : { definition_id: choice, platform_field: null };
}

export const BUILT_IN_PREFIX = "built_in:";

export function formUseOf(choice: string): { form_type_id: string | null; built_in_form: string | null } {
  return choice.startsWith(BUILT_IN_PREFIX)
    ? { form_type_id: null, built_in_form: choice.slice(BUILT_IN_PREFIX.length) }
    : { form_type_id: choice, built_in_form: null };
}

/** The first place a value stands twice in a list, or -1. An empty value is no value. */
export function firstRepeat(values: string[]): number {
  const seen = new Set<string>();
  for (const [index, value] of values.entries()) {
    if (!value) continue;
    if (seen.has(value)) return index;
    seen.add(value);
  }
  return -1;
}
