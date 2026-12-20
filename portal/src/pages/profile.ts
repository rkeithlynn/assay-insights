/**
 * A tenant's profile (owner, 2026-12-13): what the form holds, what it sends, and what is
 * wrong with a value before the request is made. The API checks everything again and is the
 * authority; this only says so sooner, in the field's own words.
 */

import type { ProfileIn, TenantProfile } from "../api/client";

export const PROFILE_FIELDS = [
  "display_name",
  "ein",
  "address_line1",
  "address_line2",
  "city",
  "state",
  "zip",
  "phone",
  "primary_email",
  "billing_email",
  "alerts_email",
] as const;
export type ProfileField = (typeof PROFILE_FIELDS)[number];
export type ProfileDraft = Record<ProfileField, string>;

/** The one sentence both portals show beside the three addresses. */
export const NOTHING_IS_SENT = "Nothing is sent to these addresses yet. They are kept for later use.";

const EIN = /^[0-9]{2}-[0-9]{7}$/;
const SSN_SHAPE = /^[0-9]{3}-[0-9]{2}-[0-9]{4}$/;
const ZIP = /^[0-9]{5}(-[0-9]{4})?$/;
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const PHONE_CHARACTERS = /^[0-9+(). -]+$/;

/** United States Postal Service abbreviations, as the API accepts them. */
export const STATES: readonly { value: string; label: string }[] = [
  ["AL", "Alabama"],
  ["AK", "Alaska"],
  ["AZ", "Arizona"],
  ["AR", "Arkansas"],
  ["CA", "California"],
  ["CO", "Colorado"],
  ["CT", "Connecticut"],
  ["DE", "Delaware"],
  ["DC", "District of Columbia"],
  ["FL", "Florida"],
  ["GA", "Georgia"],
  ["HI", "Hawaii"],
  ["ID", "Idaho"],
  ["IL", "Illinois"],
  ["IN", "Indiana"],
  ["IA", "Iowa"],
  ["KS", "Kansas"],
  ["KY", "Kentucky"],
  ["LA", "Louisiana"],
  ["ME", "Maine"],
  ["MD", "Maryland"],
  ["MA", "Massachusetts"],
  ["MI", "Michigan"],
  ["MN", "Minnesota"],
  ["MS", "Mississippi"],
  ["MO", "Missouri"],
  ["MT", "Montana"],
  ["NE", "Nebraska"],
  ["NV", "Nevada"],
  ["NH", "New Hampshire"],
  ["NJ", "New Jersey"],
  ["NM", "New Mexico"],
  ["NY", "New York"],
  ["NC", "North Carolina"],
  ["ND", "North Dakota"],
  ["OH", "Ohio"],
  ["OK", "Oklahoma"],
  ["OR", "Oregon"],
  ["PA", "Pennsylvania"],
  ["RI", "Rhode Island"],
  ["SC", "South Carolina"],
  ["SD", "South Dakota"],
  ["TN", "Tennessee"],
  ["TX", "Texas"],
  ["UT", "Utah"],
  ["VT", "Vermont"],
  ["VA", "Virginia"],
  ["WA", "Washington"],
  ["WV", "West Virginia"],
  ["WI", "Wisconsin"],
  ["WY", "Wyoming"],
  ["AS", "American Samoa"],
  ["GU", "Guam"],
  ["MP", "Northern Mariana Islands"],
  ["PR", "Puerto Rico"],
  ["VI", "U.S. Virgin Islands"],
  ["AA", "Armed Forces Americas"],
  ["AE", "Armed Forces Europe"],
  ["AP", "Armed Forces Pacific"],
].map(([value, name]) => ({ value: value as string, label: `${value as string} - ${name as string}` }));

/** The form's values for a profile as the API gave it: an empty string where nothing is set. */
export function draftOf(profile: TenantProfile): ProfileDraft {
  const draft = {} as ProfileDraft;
  for (const field of PROFILE_FIELDS) draft[field] = profile[field] ?? "";
  return draft;
}

function plain(value: string): string {
  return value.trim().split(/\s+/).join(" ");
}

/** What the form sends: every field, spacing collapsed, and nothing for an empty one. */
export function bodyOf(draft: ProfileDraft): ProfileIn {
  const body: Record<string, string | null> = {};
  for (const field of PROFILE_FIELDS) {
    const value = plain(draft[field]);
    body[field] = value === "" ? null : value;
  }
  return { ...body, display_name: plain(draft.display_name) };
}

/** A United States phone number's ten digits, however it was typed; null if it is not one. */
export function phoneDigits(typed: string): string | null {
  const value = typed.trim();
  if (!PHONE_CHARACTERS.test(value) || value.lastIndexOf("+") > 0) return null;
  let digits = value.replace(/[^0-9]/g, "");
  if (digits.length === 11 && digits.startsWith("1")) digits = digits.slice(1);
  if (digits.length !== 10 || digits[0] === "0" || digits[0] === "1") return null;
  return digits;
}

/** A stored phone number (`+1` and ten digits) as people write one. Anything else as it is. */
export function phoneShown(stored: string | null): string {
  if (!stored) return "";
  const match = /^\+1([0-9]{3})([0-9]{3})([0-9]{4})$/.exec(stored);
  return match ? `(${match[1] ?? ""}) ${match[2] ?? ""}-${match[3] ?? ""}` : stored;
}

/** What is wrong with each field, in plain words. A field that is fine or empty has none. */
export function problems(draft: ProfileDraft): Partial<Record<ProfileField, string>> {
  const found: Partial<Record<ProfileField, string>> = {};
  const value = (field: ProfileField) => plain(draft[field]);

  if (value("display_name") === "") found.display_name = "Enter a display name.";
  else if (value("display_name").length > 200) found.display_name = "Enter at most 200 characters.";

  const ein = value("ein");
  if (ein !== "" && !EIN.test(ein)) {
    found.ein = SSN_SHAPE.test(ein)
      ? "That has the form of a Social Security number. Enter the organization's EIN, as 12-3456789."
      : "Enter the EIN as two digits, a hyphen and seven digits: 12-3456789.";
  }

  for (const field of ["address_line1", "address_line2"] as const) {
    if (value(field).length > 100) found[field] = "Enter at most 100 characters.";
  }
  if (value("address_line2") !== "" && value("address_line1") === "") {
    found.address_line1 = "Enter the first address line.";
  }
  if (value("city").length > 60) found.city = "Enter at most 60 characters.";

  const state = value("state");
  if (state !== "" && !STATES.some((s) => s.value === state.toUpperCase())) {
    found.state = "Choose a state from the list.";
  }
  const zip = value("zip");
  if (zip !== "" && !ZIP.test(zip)) found.zip = "Enter a ZIP code as 12345 or 12345-6789.";

  if (value("phone") !== "" && phoneDigits(draft.phone) === null) {
    found.phone = "Enter a United States phone number with its area code: (404) 555-0100.";
  }
  for (const field of ["primary_email", "billing_email", "alerts_email"] as const) {
    const address = value(field);
    if (address !== "" && (address.length > 254 || !EMAIL.test(address))) {
      found[field] = "Enter an email address, such as name@example.com.";
    }
  }
  return found;
}

/** True when the form holds something other than the profile as it was loaded. */
export function differs(draft: ProfileDraft, profile: TenantProfile): boolean {
  const before = draftOf(profile);
  return PROFILE_FIELDS.some((field) => {
    if (field === "phone") {
      const typed = phoneDigits(draft.phone);
      const stored = phoneDigits(before.phone);
      return typed === null || stored === null ? plain(draft.phone) !== plain(before.phone) : typed !== stored;
    }
    return plain(draft[field]) !== plain(before[field]);
  });
}

/** An EIN as roles that may not read it see it: its last four digits. */
export function einMasked(last4: string | null): string {
  return last4 ? `••-•••${last4}` : "Not set";
}

/** An address on up to three lines; an empty list when none of it is set. */
export function addressLines(profile: {
  address_line1: string | null;
  address_line2: string | null;
  city: string | null;
  state: string | null;
  zip: string | null;
}): string[] {
  const place = [profile.city, [profile.state, profile.zip].filter(Boolean).join(" ")].filter(Boolean).join(", ");
  return [profile.address_line1, profile.address_line2, place].filter((line): line is string => Boolean(line));
}
