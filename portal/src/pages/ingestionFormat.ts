/** Labels and formats shared by the Upload screen and both ingestion histories. */

import type { StatusIndicatorProps } from "@cloudscape-design/components/status-indicator";

import type { DocumentStatus } from "../api/client";

type Indicator = StatusIndicatorProps.Type;

export const DOCUMENT_STATUS: Record<DocumentStatus, { type: Indicator; label: string }> = {
  uploaded: { type: "pending", label: "Uploaded" },
  scanning: { type: "in-progress", label: "Scanning" },
  processing: { type: "in-progress", label: "Processing" },
  ready: { type: "success", label: "Ready" },
  needs_review: { type: "warning", label: "Needs review" },
  quarantined: { type: "error", label: "Quarantined" },
  on_hold: { type: "warning", label: "On hold" },
  failed: { type: "error", label: "Failed" },
  duplicate: { type: "info", label: "Duplicate" },
  discarded: { type: "stopped", label: "Discarded" },
};

/** Statuses that still change by themselves: the history refreshes while any row has one. */
export const IN_PROGRESS: ReadonlySet<DocumentStatus> = new Set(["uploaded", "scanning", "processing"]);

export function anyInProgress(rows: { status: DocumentStatus }[]): boolean {
  return rows.some((row) => IN_PROGRESS.has(row.status));
}

export const STATUS_OPTIONS = (Object.keys(DOCUMENT_STATUS) as DocumentStatus[]).map((status) => ({
  value: status,
  label: DOCUMENT_STATUS[status].label,
}));

/**
 * A compact time for a table cell: no year when it is this year's (the row's panel shows the
 * full time). `seconds` for Audit history, where they matter.
 */
export function formatShortTime(value: string, { seconds = false, now = new Date() } = {}): string {
  const date = new Date(value);
  return date.toLocaleString(undefined, {
    ...(date.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    ...(seconds ? { second: "2-digit" } : {}),
  });
}

/** The first 8 characters of an ID: enough to tell rows apart; the panel shows it all. */
export function shortId(id: string): string {
  return id.slice(0, 8);
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "-";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Minutes and seconds (`2:05`), or hours too (`1:02:00`). */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "-";
  const s = String(seconds % 60).padStart(2, "0");
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}:${s}`;
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}:${s}`;
}

/** Plain words for the error codes a document or a pipeline step carries. */
export const ERROR_TEXT: Record<string, string> = {
  threats_found: "Malware was found; the file is quarantined.",
  // On hold: why, and what to do (owner, 2026-11-24). The malware scan reports only that it
  // could not scan the file (UNSUPPORTED); for a PDF here that is almost always a password,
  // but the scan does not say so, hence "most likely".
  scan_unsupported:
    "This PDF can't be scanned, most likely because it is password-protected. Remove the password and upload it again.",
  scan_failed: "The malware scan failed. Upload the file again in a new batch.",
  scan_access_denied: "The malware scan could not read the stored file. Upload it again in a new batch.",
  scan_timeout: "The malware scan did not finish within 30 minutes. Upload the file again in a new batch.",
  size_mismatch: "The stored file's size differs from what was registered.",
  checksum_mismatch: "The stored file differs from what was registered.",
  version_missing: "The scanned version of the file was not found.",
  companion_invalid: "Its companion file is not valid.",
  companion_mismatch: "Its companion file differs from what was registered.",
  companion_infected: "Malware was found in its companion file.",
  companion_not_scanned:
    "Its companion file couldn't be scanned, so the PDF is on hold. Upload the PDF and a new companion file in a new batch.",
  companion_unmatched: "No PDF in the batch has this name.",
  not_a_pdf: "The file is not a PDF.",
  pdf_unreadable: "The PDF could not be opened. Check the file and upload it again.",
  pdf_encrypted: "This PDF is password-protected and can't be processed. Remove the password and upload it again.",
  // The tenant page limit (owner, 2026-11-28). Where the two numbers are known, the tenant's
  // panel says them and what to do (`pageLimitText`); these are the words without them.
  over_page_limit: "This document has more pages than the organization's page limit.",
  // The text step (build step 6, second half, stage 2).
  too_many_pages: "This PDF has more pages than can be processed. Split it into smaller files and upload them.",
  page_unreadable: "A page of this PDF could not be read. Check the file and upload it again.",
  text_too_large: "This PDF has more text than can be processed. Split it into smaller files and upload them.",
  not_uploaded: "The file was never uploaded.",
  removed: "Removed from the batch.",
  timeout: "Processing took too long.",
  throttled: "The service was busy; processing stopped.",
  pipeline_error: "Processing failed.",
};

const STEP_FAILED = /^([a-z0-9]+)_failed$/;

/** Plain words for a code. A pipeline step's failure (`fingerprint_failed`) names the step. */
export function errorText(code: string | null | undefined): string {
  if (!code) return "";
  const known = ERROR_TEXT[code];
  if (known) return known;
  const step = STEP_FAILED.exec(code)?.[1];
  const name = step === undefined ? undefined : STEP_TEXT[step];
  if (name) return `The ${name.toLowerCase()} step failed.`;
  return code.replaceAll("_", " ");
}

export const OVER_PAGE_LIMIT = "over_page_limit";

function pagesWord(count: number): string {
  return count === 1 ? "1 page" : `${count} pages`;
}

/** For the tenant: how many pages the rejected document has, what the limit is, and what to
 * do about it. Without both numbers, the plain words for the code. */
export function pageLimitText(pages: number | null | undefined, limit: number | null | undefined): string {
  if (!pages || !limit) return errorText(OVER_PAGE_LIMIT);
  return `This document has ${pagesWord(pages)}. Your limit is ${limit}. Raise the limit in Settings, then choose Process again.`;
}

/** For master roles: the same two numbers, and no advice (the limit is the tenant's to raise). */
export function pageLimitFacts(pages: number | null | undefined, limit: number | null | undefined): string {
  if (!pages || !limit) return errorText(OVER_PAGE_LIMIT);
  return `This document has ${pagesWord(pages)}. The tenant's limit was ${limit}.`;
}

/** A file's problem on the Upload screen. A companion file that can't be scanned is not a
 * PDF, so it gets its own words. */
export function fileProblemText(code: string | null | undefined, kind: string): string {
  if (kind === "companion" && code === "scan_unsupported") {
    return "This companion file can't be scanned. Remove it from the batch and add it again.";
  }
  return errorText(code);
}

// Rows written before step-level codes (build step 6, 2026-11-24) carry only this one.
const GENERIC_FAILURE = "pipeline_error";

/** For master admins: always the stored code, and a failed step's error type (an error's
 * name). A generic failure with no error type says the step was not recorded. */
export function errorCodeText(code: string | null | undefined, errorType?: string | null): string {
  if (code === GENERIC_FAILURE && !errorType) return `${code} · the failed step was not recorded`;
  return [code, errorType].filter(Boolean).join(" · ");
}

/** Plain words for a pipeline step's result (`document_events.status`). */
export const RESULT_TEXT: Record<string, string> = {
  // Malware scan
  clean: "Clean",
  infected: "Malware found",
  unsupported: "Could not be scanned",
  mismatch: "File differs",
  invalid: "Not valid",
  scan_timeout: "Timed out",
  // Queue and execution
  queued: "Queued",
  started: "Started",
  // The processing task's progress: under way, or stopped by an error.
  running: "Running",
  error: "Failed",
  // Fingerprint, inspection
  continue: "Passed",
  duplicate: "Duplicate",
  on_hold: "On hold",
  // Companion file, failure
  quarantined: "Quarantined",
  failed: "Failed",
  removed: "Removed",
  // PDF opened
  pdf_url: "Opened",
  // The companion file's values (step 9), and a review.
  stored: "Stored",
  none: "No companion file",
  reviewed: "Marked as reviewed",
};

export function resultText(status: string): string {
  const known = RESULT_TEXT[status];
  if (known) return known;
  const words = status.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

// A document that passed fingerprint before the inspection step existed has no task to
// wait for. One uploaded since is waiting for its task, for a few minutes at most.
const NO_TASK_COMING_MS = 10 * 60 * 1000;

/**
 * Until steps 5 to 10 exist: a document that passed every step there is stays Processing.
 * That is one that passed inspection, or (uploaded before inspection existed) one that
 * passed fingerprint a while ago with nothing since.
 * TODO(build step 6, second half, stage 4): remove this and its note.
 */
export function laterStepsPending(
  status: string,
  events: { step: string; status: string; at?: string }[],
  now: number = Date.now(),
): boolean {
  if (status !== "processing") return false;
  // The text step is the last one there is (stage 2). Once it has started, only its own
  // result says the document has passed everything: while it runs, or after it stopped, the
  // note would be wrong.
  const text = events.filter((e) => e.step === "text");
  if (text.length > 0) return text.some((e) => e.status === "continue");
  // A document processed before the text step existed stops after its inspection.
  if (events.some((e) => e.step === "inspect" && e.status === "continue")) return true;
  const fingerprint = events.find((e) => e.step === "fingerprint" && e.status === "continue");
  if (!fingerprint || events.some((e) => e.step === "worker" || e.step === "inspect")) return false;
  return fingerprint.at === undefined || now - new Date(fingerprint.at).getTime() > NO_TASK_COMING_MS;
}

/** What the Text step did with a document's pages, as the API reports it. */
export interface TextPages {
  total: number;
  native: number;
  ocr: number;
  unread: number;
}

/**
 * The Text step's line: how many pages, how many were read from their own text layer, how
 * many were read from their picture (OCR), and how many could not be read at all. The last
 * count is always there, also when it is none (owner, 2026-11-27).
 */
export function textPagesText(pages: TextPages): string {
  const total = `${pages.total} ${pages.total === 1 ? "page" : "pages"}`;
  return `${total}: ${pages.native} from the text layer, ${pages.ocr} read by OCR, ${pages.unread} could not be read`;
}

/** A pipeline step's name, for the step list. */
export const STEP_TEXT: Record<string, string> = {
  scan: "Malware scan",
  queued: "Queued",
  start: "Started",
  fingerprint: "Fingerprint",
  // The processing task (build step 6, second half): waiting for it, the task itself, and
  // its first step, which opens the PDF.
  claim: "Scheduling",
  worker: "Processing task",
  inspect: "Inspection",
  // Step 5: each page's text, from its text layer or read from its picture.
  text: "Text",
  companion: "Companion file",
  review: "Review",
  failed: "Failed",
  viewed: "PDF opened",
};

/** "Process again" (tenant admins): the statuses the API accepts. A `processing` document is
 * accepted only once its attempt has ended; the API says so if it has not. */
export const REPROCESSABLE: readonly string[] = ["failed", "ready", "needs_review", "processing"];
/** A companion file may be attached or replaced once the document has been processed. */
export const COMPANION_REPLACEABLE: readonly string[] = ["ready", "needs_review", "processing"];

export function canReprocess(status: string): boolean {
  return REPROCESSABLE.includes(status);
}

/** What the confirmation says before documents are processed again. Processing a Ready
 * document again runs the AI steps again, which costs money: the dialog says how many. */
export function reprocessSummary(statuses: string[]): { count: number; ready: number } {
  return { count: statuses.length, ready: statuses.filter((s) => s === "ready").length };
}

/** One problem with a companion file: a code, and the key at fault (none for the whole file). */
export interface CompanionProblem {
  code: string;
  key?: string | null;
}

// What is wrong with a companion file, by key (never its values: the API sends none).
const COMPANION_ERRORS: Record<string, string> = {
  tenant_mismatch: "is not this organization's ID",
  must_be_a_uuid: "must be an ID",
  must_be_text: "must be text",
  too_long: "is longer than 500 characters",
  must_be_a_date: "must be a date (YYYY-MM-DD)",
  must_be_a_whole_number: "must be a whole number",
  must_be_a_number: "must be a number",
  out_of_range: "is out of range",
  unknown_signer: "names a signer beyond Signer3",
  invalid_key: "is not a valid key (letters, digits and _ only, starting with a letter)",
  must_not_be_null: "must have a value",
  nested_value: "must be text, a number or true/false",
  duplicate_key: "appears twice",
  too_many_custom_keys: "The file has more than 50 custom keys",
  too_large: "The file is larger than 64 KB",
  not_json: "The file is not valid JSON",
  not_utf8: "The file is not UTF-8 text",
  not_an_object: "The file must be one JSON object",
};

/**
 * Every problem with a companion file in plain words, one line each (owner decision A2,
 * 2026-11-24). Used wherever a companion file's problems show: the Upload screen and a
 * document's "Companion file uploads" (owner, 2026-11-25). The stored codes are never shown.
 */
export function companionErrorLines(errors: CompanionProblem[]): string[] {
  return errors.map((e) => {
    const text = COMPANION_ERRORS[e.code] ?? e.code.replaceAll("_", " ");
    return e.key ? `${e.key} ${text}` : text;
  });
}

export function companionErrorText(errors: CompanionProblem[]): string {
  return companionErrorLines(errors).join("; ");
}

/** How a companion upload of a document stands, in plain words. */
export function companionFileText(file: { status: string; current: boolean; replacement: boolean }): string {
  if (file.current) return "In use";
  switch (file.status) {
    case "registered":
      return "Waiting for its scan";
    case "clean":
      return file.replacement ? "Checked" : "Replaced";
    case "invalid":
      return "Rejected: not valid";
    case "infected":
      return "Quarantined: malware found";
    case "mismatch":
      return "Rejected: the file changed during upload";
    case "not_uploaded":
      return "Not uploaded";
    default:
      return "Could not be scanned";
  }
}

export function stepText(step: string): string {
  return STEP_TEXT[step] ?? step;
}
