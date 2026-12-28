/**
 * The words for a draft package's uploaded files (temporary packages; owner, 2026-12-27).
 * Kept in one place so that a test can hold each sentence.
 *
 * A package's files are never documents: they are kept for the organization's own period
 * and then removed for good.
 */

import { ApiError } from "../api/client";
import { messageFor } from "../errors";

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

/** The limits, in words under the field. What each choice does is in `fileRules`. */
export function fileLimits(_least: number, most: number): string {
  return `At most ${most} days.`;
}

/** What happens and when, a line each: when the files go, and when the text read from them
 * goes (owner, 2026-12-28). The sweep that removes them runs every five minutes. */
export function fileRules(least: number): string[] {
  return [
    `${least === 0 ? "1 day or more" : "When the period is over"}: a package's files and the text read from them are removed together${least === 0 ? ", when the period is over" : ""}.`,
    ...(least === 0
      ? [
          "0: the files are removed within about five minutes of being read. The text read from them stays until the package is a day old, so that the package can still be used. Files that were never read are removed then too.",
        ]
      : []),
    "Removing a package yourself removes its files and that text within about five minutes, whatever the period.",
  ];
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
  if (days === 0) {
    if (files === 0) return "No uploaded file has been read yet and none is more than a day old, so the shorter period removes nothing now.";
    const which = files === 1 ? "1 uploaded file has been read or is" : `${files} uploaded files have been read or are`;
    return `${which} more than a day old. ${files === 1 ? "It is" : "They are"} removed for good within a few minutes of saving. A package less than a day old can still be used: the text read from its files stays until it is a day old.`;
  }
  const period = days <= 1 ? "1 day" : `${days} days`;
  if (files === 0) return `No uploaded file is older than ${period} today, so the shorter period removes nothing now.`;
  const them = files === 1 ? "1 uploaded file is" : `${files} uploaded files are`;
  const gone = files === 1 ? "It is" : "They are";
  const theirs = files === 1 ? "the package it belongs to" : "the packages they belong to";
  return `${them} older than ${period}. ${gone} removed for good within a few minutes of saving, and ${theirs} can no longer be used.`;
}

// --- Uploading a draft package and choosing one (owner, 2026-12-27) --------------------------
//
// Shown on the two pages that take a package. These words name neither page and nothing
// either of them makes, so that the two keep apart.

export const UPLOAD_TEXT = {
  heading: "Draft package",
  headingNote: "The files of a loan package before it is signed.",
  neverKept:
    "Files added here are never kept as documents: they are not in Ingestion history and not in Ask. They are removed for good when your organization's period for uploaded files is over (Settings, Draft package files).",
  // For a person with no Settings screen: the same, without the way there.
  neverKeptUser:
    "Files added here are never kept as documents: they are not in Ingestion history and not in Ask. They are removed for good when your organization's period for uploaded files is over.",
  add: "Add the package's files",
  addHelp: "PDF, JPEG or PNG, up to 12 files, one of them at most the envelope to be signed. File names are not sent.",
  choose: "Choose files",
  kindPlaceholder: "What is this file?",
  leaveOut: "Leave out",
  most: "12 files are the most one package takes.",
  upload: "Upload the package",
  sending: "Files sent:",
  notWhole: "A file did not arrive, so the package was taken back. Upload it again.",
  use: "Package to use",
  useHelp: "A package can be used once its files have been scanned and read.",
  usePlaceholder: "Choose a package",
  useNone: "No package can be used yet.",
  removeNow: "Remove its files now",
  removeTitle: "Remove this package's files?",
  removeBody: "The files are removed for good within a few minutes, and the package can no longer be used. What was already made from it stays for its own period.",
  loading: "Loading",
  retry: "Retry",
} as const;

export const MAX_PACKAGE_FILES = 12;
export const PACKAGE_PDF_BYTES = 100 * 1024 * 1024;
export const PACKAGE_IMAGE_BYTES = 10 * 1024 * 1024;

export type PackageFileKind = "envelope" | "application" | "paystub" | "id_front" | "id_back" | "other";

/** What a file can be said to be: the short list, in the order the picker shows it. */
export const KINDS: { value: PackageFileKind; label: string }[] = [
  { value: "envelope", label: "The envelope to be signed" },
  { value: "application", label: "Loan application" },
  { value: "paystub", label: "Pay stub" },
  { value: "id_front", label: "Photo ID, front" },
  { value: "id_back", label: "Photo ID, back" },
  { value: "other", label: "Another file" },
];

const MEDIA: Record<string, "application/pdf" | "image/jpeg" | "image/png"> = {
  pdf: "application/pdf",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  png: "image/png",
};

export function mediaTypeOf(file: { name: string }): "application/pdf" | "image/jpeg" | "image/png" | null {
  const dot = file.name.lastIndexOf(".");
  return dot <= 0 ? null : (MEDIA[file.name.slice(dot + 1).toLowerCase()] ?? null);
}

export function fileLabel(name: string): string {
  return `What ${name} is`;
}

/** Why one file cannot be sent as it is, or nothing. */
export function fileProblemText(file: { name: string; size: number }, kind: PackageFileKind | null): string | null {
  const type = mediaTypeOf(file);
  if (type === null) return "Only PDF, JPEG and PNG files can be added.";
  if (file.size === 0) return "The file is empty.";
  if (type === "application/pdf" && file.size > PACKAGE_PDF_BYTES) return "A PDF may be at most 100 MB.";
  if (type !== "application/pdf" && file.size > PACKAGE_IMAGE_BYTES) return "A picture may be at most 10 MB.";
  if (kind === "envelope" && type !== "application/pdf") return "The envelope to be signed must be a PDF.";
  return null;
}

/** Why the files as a whole cannot be sent yet, or nothing. */
export function setProblem(rows: readonly { file: { name: string; size: number }; kind: PackageFileKind | null }[]): string | null {
  if (rows.length === 0) return "No file is added yet.";
  if (rows.length > MAX_PACKAGE_FILES) return "A package takes at most 12 files.";
  if (rows.some((row) => fileProblemText(row.file, row.kind) !== null)) return "One of the files cannot be sent as it is.";
  if (rows.some((row) => row.kind === null)) return "Say what each file is.";
  if (rows.filter((row) => row.kind === "envelope").length > 1) return "A package has one envelope to be signed at most.";
  return null;
}

interface PackageState {
  id: string;
  status: string;
  reason?: string | null;
  read?: string | null;
  created_at: string;
  files: number;
  made_by?: string | null;
  files_removed?: boolean | null;
}

/** Its files were scanned and read, and it has not ended. */
export function usable(p: Pick<PackageState, "status" | "read">): boolean {
  return p.status === "ready" && p.read === "read";
}

/** Still being scanned, or scanned and not read yet. */
export function inProgress(p: Pick<PackageState, "status" | "read">): boolean {
  return p.status === "uploading" || (p.status === "ready" && !p.read);
}

const MADE = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });

/** "Package of Dec 28, 2026, 9:05 AM (4 files)": a package has no name of its own.
 * A tenant admin is told who made another person's. */
export function packageLabel(p: Pick<PackageState, "created_at" | "files" | "made_by">): string {
  const at = new Date(p.created_at);
  const when = Number.isNaN(at.getTime()) ? "an unknown time" : MADE.format(at);
  const by = p.made_by ? `, by ${p.made_by}` : "";
  return `Package of ${when} (${p.files === 1 ? "1 file" : `${p.files} files`})${by}`;
}

/** Beside a package that can still be used and whose uploaded files are gone. */
export const FILES_REMOVED_ONCE_READ =
  "Its files were removed once they had been read. The text read from them stays until the package is a day old, or until you remove it.";

const ENDED: Record<string, string> = {
  threat_found: "refused, because a file did not pass the malware scan. Its files are removed.",
  not_scanned: "refused, because a file could not be scanned. A file with a password cannot be. Its files are removed.",
  no_verdict: "ended, because a file did not arrive or was not scanned in time. Its files are removed.",
  withdrawn: "taken back. Its files are removed.",
  period_over: "ended, because its period is over. Its files are removed.",
};

/** Where a package stands, in words. The stored codes are never shown. */
export function packageStateText(p: Pick<PackageState, "status" | "reason" | "read">): string {
  if (p.status === "uploading") return "its files are being scanned.";
  if (p.status === "ready") {
    if (p.read === "read") return "ready to use.";
    if (p.read) return "its files could not be read. Upload the package again.";
    return "its files are being read. This can take several minutes.";
  }
  return (p.reason && ENDED[p.reason]) || "ended. Its files are removed.";
}

const REFUSED: Record<string, string> = {
  package_has_no_file: "Add at least one file.",
  package_too_many_files: "A package takes at most 12 files.",
  package_one_envelope: "A package has one envelope to be signed at most.",
  package_file_kind: "Say what each file is.",
  package_file_type: "Only PDF, JPEG and PNG files can be added.",
  package_file_type_for_kind: "The envelope to be signed must be a PDF.",
  package_file_size: "A file is empty or too large.",
  package_file_twice: "The same file was added twice. Leave one of them out.",
  package_not_found: "That package was not found.",
  package_ended: "That package has already ended.",
  storage_unavailable: "The files could not be taken in just now. Try again in a minute.",
};

/** Why the API refused, in words. */
export function packageMessage(caught: unknown): string {
  return (caught instanceof ApiError ? REFUSED[caught.code] : undefined) ?? messageFor(caught);
}

/** Why the API could not use a package, for the two pages: by its code, or nothing. */
export function packageRefusal(code: string): string | null {
  const known: Record<string, string> = {
    package_not_found: "That package was not found.",
    package_not_ready: "That package can no longer be used. Upload it again.",
    package_not_read: "That package's files have not been read yet. Try again in a few minutes.",
    package_text_unavailable: "What was read from the package could not be opened. Try again.",
    package_has_no_envelope: "That package has no envelope to be signed among its files.",
    package_forms_not_told_apart:
      "The forms inside that package's envelope could not be told apart, so it cannot be checked against an envelope type. Run the analysis without one.",
  };
  return known[code] ?? null;
}
