/**
 * The words for a draft package's uploaded files (temporary packages; owner, 2026-12-27).
 * Kept in one place so that a test can hold each sentence.
 *
 * A package's files are never documents: they are kept for the organization's own period
 * and then removed for good.
 */

export const TEXT = {
  title: "Draft package files",
  description:
    "How long the files uploaded for a draft package are kept. They are never kept as documents, and they are removed for good when the period is over.",
  label: "Uploaded files, in days",
  save: "Save",
  saved: "File period saved.",
  confirmTitle: "Keep uploaded files for a shorter time?",
  confirm: "Save the shorter period",
  cancel: "Cancel",
  longerNote: "A longer period applies to packages uploaded from now on. It never extends a package uploaded under a shorter one.",
  loading: "Loading",
  retry: "Retry",
} as const;

/** The limits, in words under the field. 0 means "once read", and a day at the latest. */
export function fileLimits(least: number, most: number): string {
  const zero = least === 0 ? "0 removes a package's files once they have been read, and within a day at the latest. " : "";
  return `${zero}At most ${most} days.`;
}

/** What the field says of a number that cannot be saved, or nothing. */
export function fileProblem(text: string, least: number, most: number): string | null {
  if (!/^\d{1,3}$/.test(text.trim())) return "Enter a whole number of days.";
  const days = Number(text.trim());
  if (days < least || days > most) return `Enter a number from ${least} to ${most}.`;
  return null;
}

/** What a shorter period will remove, said before it is saved. */
export function fileEffect(days: number, files: number): string {
  const period = days <= 1 ? "1 day" : `${days} days`;
  if (files === 0) return `No uploaded file is older than ${period} today, so the shorter period removes nothing now.`;
  const them = files === 1 ? "1 uploaded file is" : `${files} uploaded files are`;
  const gone = files === 1 ? "It is" : "They are";
  const theirs = files === 1 ? "the package it belongs to" : "the packages they belong to";
  return `${them} older than ${period}. ${gone} removed for good within a few minutes of saving, and ${theirs} can no longer be used.`;
}
