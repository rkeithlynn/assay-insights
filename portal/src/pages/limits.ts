/**
 * The tenant page limit: what a person typed into a page-count field, as a whole number of
 * pages from 1 to `ceiling`, or the reason it is not one. The API checks again; this only
 * says so before the request is made.
 */

export interface PagesInput {
  /** The number, when what was typed is one the field may hold. */
  value: number | null;
  /** Why it is not, in plain words; null while the field is empty or the value is good. */
  problem: string | null;
}

const WHOLE_NUMBER = /^[0-9]{1,9}$/;

export function parsePages(text: string, ceiling: number): PagesInput {
  const typed = text.trim();
  if (typed === "") return { value: null, problem: null };
  if (!WHOLE_NUMBER.test(typed)) return { value: null, problem: "Enter a whole number of pages." };
  const value = Number(typed);
  if (value < 1) return { value: null, problem: "Enter at least 1 page." };
  if (value > ceiling) return { value: null, problem: `Enter at most ${ceiling} pages.` };
  return { value, problem: null };
}
