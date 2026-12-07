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
  // The cost cap per attempt (stage 3b). The limit is the platform's: "Process again" would
  // stop at the same place, so the words say who can change it.
  attempt_cost_cap:
    "Processing this document reached the cost limit for one attempt, so it was stopped. Processing it again will stop at the same limit: ask your platform administrator about it.",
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

// The last step there is, and the ones between the text step and it (stage 3b).
const LAST_STEP = "extract";
const STEPS_BEFORE_LAST: readonly string[] = ["split", "signers"];

// A document that passed fingerprint before the inspection step existed has no task to
// wait for. One uploaded since is waiting for its task, for a few minutes at most.
const NO_TASK_COMING_MS = 10 * 60 * 1000;

/**
 * A document that rests at Processing because it was last processed before the pipeline's
 * last step existed: it passed every step there was then, and nothing set a final status.
 * That is one that passed field extraction, or (processed earlier still) the text step, the
 * inspection, or fingerprint a while ago with nothing since.
 *
 * Since stage 4b the last step, `embed` (the search index), sets the final status inside the
 * processing task, so an attempt that has reached that step is never one of these: it is
 * running, finished or failed. Such a document reaches a final status by "Process again"
 * (owner, 2026-11-30), and the panel says so.
 *
 * (The name is from before stage 4b, when the note said that later steps were not available
 * yet. That note is gone.)
 */
export function laterStepsPending(
  status: string,
  events: { step: string; status: string; at?: string }[],
  now: number = Date.now(),
): boolean {
  if (status !== "processing") return false;
  // An attempt that got as far as the search index step is not resting: the step is running,
  // or it failed, and the document's status says which.
  if (events.some((e) => e.step === EMBED_STEP)) return false;
  // The extract step is the last one there is (stage 3b). Once any of the steps after the
  // text step has started, only extract's own result says the document has passed
  // everything: while one of them runs, or after one stopped, the note would be wrong.
  const last = events.filter((e) => e.step === LAST_STEP);
  if (last.length > 0) return last.some((e) => e.status === "continue");
  if (events.some((e) => STEPS_BEFORE_LAST.includes(e.step))) return false;
  // A document processed before steps 6 to 8 existed stops after its text step.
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
  // Steps 6 to 8 (stage 3b): the document's forms, its audit trail's signers, each form's fields.
  split: "Form split",
  signers: "Signers",
  extract: "Field extraction",
  // Step 10 (stage 4b): each page's text in passages, written to the tenant's search index.
  // It is the last step, and sets the document's final status.
  embed: "Search index",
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
 * document again runs the AI steps again, which costs money, and takes it out of search until
 * processing finishes (owner, 2026-11-30): the dialog says how many, and says both. */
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

/**
 * Document events that are things people did, not steps of the pipeline (owner, 2026-11-29):
 * someone opened the PDF, or marked the document as reviewed. The panel lists them in their
 * own "Activity" table under the steps, and nothing about the pipeline (the attempt column,
 * the latest attempt, the "later steps" note) is worked out from them.
 */
export const ACTIVITY_STEPS: readonly string[] = ["viewed", "review"];

export function isActivity(step: string): boolean {
  return ACTIVITY_STEPS.includes(step);
}

const ACTIVITY_TEXT: Record<string, string> = {
  viewed: "PDF opened",
  review: "Marked as reviewed",
};

/**
 * What someone did, in plain words. Who opened a PDF, and who marked the document as
 * reviewed (owner, 2026-12-01), is sent to tenant admins only. A mark as reviewed also says
 * which attempt it marked: it is for that attempt and does not carry over to the next.
 * Opening the PDF is about no attempt.
 */
export function activityText(event: { step: string; viewer?: string | null; attempt?: number | null }): string {
  const words = ACTIVITY_TEXT[event.step] ?? stepText(event.step);
  const who = isActivity(event.step) && event.viewer ? `${words} by ${event.viewer}` : words;
  return event.step === "review" && typeof event.attempt === "number" ? `${who} (attempt ${event.attempt})` : who;
}

// --- Steps 6 to 8 (stage 3b): forms, signers, fields -----------------------------------------

function plural(count: number, one: string, many = `${one}s`): string {
  return `${count} ${count === 1 ? one : many}`;
}

// Words that are initials: written in capitals wherever a stored name has them.
const INITIALS = /\b(ssn|id|ytd|ip)\b/g;

/** A stored name in words: `applicant_name` is "Applicant name", `applicant_ssn` is
 * "Applicant SSN". Never shown raw. */
export function humanise(name: string): string {
  const words = name.replaceAll("_", " ").trim().replace(INITIALS, (word) => word.toUpperCase());
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** What a step of steps 6 to 8 did, as the API reports it: numbers, and (tenant view) the
 * reasons for review as codes and whether the text was reused. */
export interface StepSummary {
  parts?: number | null;
  signers?: number | null;
  signing_events?: number | null;
  fields?: number | null;
  fields_flagged?: number | null;
  model_calls?: number | null;
  model_retries?: number | null;
  review_reasons?: number | null;
  /** Passages of page text written to the search index (the Search index step). */
  chunks?: number | null;
  /** Signature stamps read on the pages (the Signers step). */
  stamps?: number | null;
  review?: string[];
  /** Notes (owner, 2026-11-30): codes that describe the document and are never a reason for
   * review. An event written before notes had a list of their own has none: its codes are
   * all in `review`, and show as they always did. */
  notes?: string[];
  text_reused?: boolean;
}

export const TEXT_REUSED = "Text reused from an earlier attempt";

/**
 * A step's counts in plain words: "3 forms found", "1 signer, 2 signing events",
 * "27 fields, 2 to check". Nothing for a step that has none. `forMaster` adds what only the
 * master view shows as numbers: how many reasons for review, and the model calls.
 */
export function stepCountsText(
  step: string,
  summary: StepSummary | null | undefined,
  { forMaster = false } = {},
): string {
  if (!summary) return "";
  const said: string[] = [];
  if (step === "text" && summary.text_reused) said.push(TEXT_REUSED);
  if (step === "split" && typeof summary.parts === "number") said.push(`${plural(summary.parts, "form")} found`);
  if (step === "signers" && typeof summary.signers === "number") {
    said.push(plural(summary.signers, "signer"));
    if (typeof summary.signing_events === "number") said.push(plural(summary.signing_events, "signing event"));
    // Stamps on the pages: a count, for an attempt that read them.
    if (typeof summary.stamps === "number") said.push(plural(summary.stamps, "signature stamp"));
  }
  if (step === "extract" && typeof summary.fields === "number") {
    said.push(plural(summary.fields, "field"));
    if (summary.fields_flagged) said.push(`${summary.fields_flagged} to check`);
  }
  if (step === EMBED_STEP && typeof summary.chunks === "number") {
    said.push(`${plural(summary.chunks, "passage")} indexed`);
  }
  if (forMaster) {
    if (summary.review_reasons) said.push(plural(summary.review_reasons, "reason for review", "reasons for review"));
    if (typeof summary.model_calls === "number") {
      said.push(plural(summary.model_calls, "model call"));
      if (summary.model_retries) said.push(`${summary.model_retries} retried`);
    }
  }
  return said.join(", ");
}

// Why a document is to be looked at, in plain words. The stored codes are never shown.
const REVIEW_TEXT: Record<string, string> = {
  validation_failed: "A form could not be read reliably, so some of its values are missing",
  low_confidence: "Some values were read with low confidence",
  ungrounded_value: "Some values were not found on the page they were read from",
  low_split_confidence: "Some pages may be assigned to the wrong form",
  empty_form: "Nothing could be read from one of the forms",
  signature_modified: "The PDF was changed after it was digitally signed",
  signature_unchecked: "The digital signature could not be checked",
  page_text_truncated: "A page had more text than can be read at once, so its end was left out",
  extraction_incomplete: "Not every form was read",
  pages_unread: "Some pages could not be read",
  // Ready must mean search can find the document (owner, 2026-12-01): one with no text at all
  // has nothing in the search index.
  no_text: "No text was found in this document, so search cannot find it",
  // An audit trail that gave no signer or no signing event, and a value left out because it
  // was not what its place holds (owner, 2026-11-29): none of them goes by without a word.
  no_signer_read: "An e-signature audit trail was found, but no signer could be read from it",
  no_signing_event_read: "An e-signature audit trail was found, but no signing event could be read from it",
  value_dropped: "A value was not in a form that could be stored, and was left out",
  // A field that named a page its call was not shown (owner, 2026-12-01): left out by
  // itself, and said.
  page_not_shown: "A value named a page it could not have come from, and was left out",
  // The stored form of a value (owner, 2026-11-30): a date whose day and month read either
  // way is never guessed, and a value that is not its kind is never forced into its form.
  date_order_unclear: "A date could be day first or month first, so it is kept as the page writes it",
  value_as_written:
    "A date, an amount or a number could not be put in its standard form, so it is kept as the page writes it",
  // The signature stamps on the pages against the audit trail (owner, 2026-12-01).
  signers_disagree: "The signature stamps on the pages and the audit trail do not agree on who signed",
  signing_times_disagree:
    "The signature stamps on the pages and the audit trail do not agree on when a signer signed",
  envelope_ids_disagree:
    "The envelope ID stamped on the pages does not match the audit trail's, or the pages carry more than one",
  // A note (owner, 2026-12-01): the value's quote did not match the page exactly, and the
  // page itself shows the value.
  grounded_loosely:
    "Some values were found on the page by a looser check: the page shows them, though not in the exact words quoted for them",
  // A note (owner, 2026-12-01): a long form is read in several parts, and the parts gave
  // different values for a field. The row says which field.
  parts_disagreed:
    "A long form was read in several parts, and the parts gave different values for a field",
  // A note (owner, 2026-12-04): a value was cited to the wrong page of its form. The row
  // says which field and which page.
  page_corrected:
    "Some values were cited to a page of their form that does not print them. Each is shown on the first page of the form that does",
  // A note (owner, 2026-12-06): a value found under its label in a header table.
  grounded_by_position:
    "Some values were found under their label in a table, by where they are printed on the page",
  // A reason for review (owner, 2026-12-06): a value printed by another label of its form.
  value_under_another_label:
    "A value is printed beside or under another label of its form than the one it is stored under",
  // A reason for review (owner, 2026-12-06): a party bound to another role by a defined term.
  // A note (owner, 2026-12-06): a form that listed more values than one form keeps.
  too_many_values: "A form listed more values than can be kept, so none were kept from it",
  // A reason for review (owner, 2026-12-06): a value read beside an empty blank.
  value_beside_a_blank:
    "A value was read beside an empty blank; it may be the blank's printed words, not a filled value",
  role_term_differs:
    "A party is named in the document as another role than the label it is stored under",
  // A reason for review (owner, 2026-12-07): a field the document's type requires was not found.
  required_field_missing: "A field this document's type requires was not found",
};

/** The pipeline's last step (stage 4b): it writes the search index and sets the final status. */
export const EMBED_STEP = "embed";

/**
 * Why a document needs review, as codes: every reason for review its latest attempt recorded.
 * The Search index step's result lists them all (it makes the status from them). A document
 * with no such result falls back to the reasons its latest attempt's other steps recorded.
 */
export function needsReviewCodes(
  events: { step: string; attempt?: number; summary?: { review?: string[] } | null }[],
): string[] {
  const latest = Math.max(1, ...events.map((e) => e.attempt ?? 1));
  const current = events.filter((e) => (e.attempt ?? 1) === latest);
  const decided = current.filter((e) => e.step === EMBED_STEP && e.summary?.review?.length);
  const from = decided.length > 0 ? decided.slice(-1) : current;
  return [...new Set(from.flatMap((e) => e.summary?.review ?? []))];
}

/** A reason for review in plain words. One with no wording has its underscores replaced, as
 * a companion file's problems do: the stored code is never shown as it is. */
export function reviewText(code: string): string {
  return REVIEW_TEXT[code] ?? humanise(code);
}

export function reviewLines(codes: string[] | null | undefined): string[] {
  return (codes ?? []).map(reviewText);
}

/** The status of a document that waits for a person to look at it. */
export const NEEDS_REVIEW = "needs_review";
/** A document whose PDF was changed after it was digitally signed is never marked reviewed
 * among several (owner, 2026-12-03): it is marked in its own panel, one at a time. The API
 * refuses it too. */
export const NEVER_AMONG_SEVERAL = "signature_modified";

/** The reasons a document can need review for, as the pipeline records them: what the
 * "Reason for review" filter offers. Notes are not among them: a note never makes a document
 * need review. Each has its words in `REVIEW_TEXT`. */
export const REVIEW_REASONS: readonly string[] = [
  "ungrounded_value",
  "validation_failed",
  "value_dropped",
  "page_not_shown",
  "extraction_incomplete",
  "page_text_truncated",
  "low_split_confidence",
  "pages_unread",
  "no_text",
  "no_signer_read",
  "no_signing_event_read",
  "signers_disagree",
  "signing_times_disagree",
  "envelope_ids_disagree",
  "signature_modified",
  "signature_unchecked",
];

export const ANY_REASON = { value: "", label: "Any reason" };
export const REASON_OPTIONS = [ANY_REASON, ...REVIEW_REASONS.map((code) => ({ value: code, label: reviewText(code) }))];

/** What the history's row says of a document, for marking several as reviewed. */
export interface ReviewRow {
  id: string;
  file_name: string;
  status: string;
  attempt: number;
  review?: string[];
}

/** What "Mark reviewed" would do with the selected documents, before anything is sent. */
export interface ReviewPlan {
  /** Need review, and may be marked here: each goes with the attempt its row shows. */
  mark: { id: string; attempt: number }[];
  /** Selected, and do not need review: skipped. */
  skipped: number;
  /** Need review because the PDF was changed after signing: never marked here. Named. */
  refused: string[];
  /** Each reason for review among the documents to be marked, with how many have it. */
  reasons: { code: string; text: string; count: number }[];
}

export function reviewPlan(rows: ReviewRow[]): ReviewPlan {
  const plan: ReviewPlan = { mark: [], skipped: 0, refused: [], reasons: [] };
  const counts = new Map<string, number>();
  for (const row of rows) {
    if (row.status !== NEEDS_REVIEW) {
      plan.skipped += 1;
    } else if ((row.review ?? []).includes(NEVER_AMONG_SEVERAL)) {
      plan.refused.push(row.file_name);
    } else {
      plan.mark.push({ id: row.id, attempt: row.attempt });
      for (const code of new Set(row.review ?? [])) counts.set(code, (counts.get(code) ?? 0) + 1);
    }
  }
  plan.reasons = [...counts].map(([code, count]) => ({ code, text: reviewText(code), count }));
  // The most common reason first; reasons with the same count in the order they were met.
  plan.reasons.sort((a, b) => b.count - a.count);
  return plan;
}

function documents(count: number): string {
  return count === 1 ? "1 document" : `${count} documents`;
}

/** The confirmation's title. */
export function reviewTitle(plan: ReviewPlan): string {
  if (plan.mark.length === 0) return "No selected document can be marked here";
  return plan.mark.length === 1 ? "Mark this document as reviewed?" : `Mark ${plan.mark.length} documents as reviewed?`;
}

/** The confirmation's lines: how many will be marked, and how many are skipped. */
export function reviewPlanLines(plan: ReviewPlan): string[] {
  const lines: string[] = [];
  if (plan.mark.length > 0) {
    lines.push(`${documents(plan.mark.length)} will be marked as reviewed and ${plan.mark.length === 1 ? "becomes" : "become"} Ready.`);
  }
  if (plan.skipped > 0) {
    lines.push(
      `${plan.skipped === 1 ? "1 selected document does" : `${plan.skipped} selected documents do`} not need review and will be skipped.`,
    );
  }
  return lines;
}

/** One reason of the confirmation: its words, and how many documents have it. */
export function reviewReasonLine(reason: { text: string; count: number }): string {
  return `${reason.text}: ${documents(reason.count)}`;
}

export const REVIEW_REFUSED_TEXT =
  "Not marked here: the PDF was changed after it was digitally signed. Open each of these documents and mark it in its own panel.";
export const REVIEW_CHECK_TEXT = "Check each document against its PDF before you mark it.";

/** What the API answered, by cause, with what the screen itself left out. */
export interface ReviewCounts {
  marked: number;
  not_needs_review: number;
  attempt_changed: number;
  signature_modified: number;
  not_found: number;
}

export const NO_REVIEW_COUNTS: ReviewCounts = { marked: 0, not_needs_review: 0, attempt_changed: 0, signature_modified: 0, not_found: 0 };

/** The API's counts and the screen's own (what it skipped and what it did not send). */
export function reviewOutcome(answer: ReviewCounts, plan: ReviewPlan): ReviewCounts {
  return {
    ...answer,
    not_needs_review: answer.not_needs_review + plan.skipped,
    signature_modified: answer.signature_modified + plan.refused.length,
  };
}

/** The result's lines: what was marked, and what was skipped, by cause. */
export function reviewOutcomeLines(counts: ReviewCounts): string[] {
  const lines = [
    counts.marked === 0
      ? "No document was marked as reviewed."
      : `${counts.marked === 1 ? "1 document was" : `${counts.marked} documents were`} marked as reviewed.`,
  ];
  if (counts.not_needs_review > 0) lines.push(`Skipped: ${documents(counts.not_needs_review)} did not need review.`);
  if (counts.attempt_changed > 0) {
    lines.push(
      `Skipped: ${counts.attempt_changed === 1 ? "1 document was" : `${counts.attempt_changed} documents were`} processed again after this list was loaded. Look at ${counts.attempt_changed === 1 ? "it" : "them"} again before marking.`,
    );
  }
  if (counts.signature_modified > 0) {
    lines.push(
      `Not marked: ${counts.signature_modified === 1 ? "1 document has a PDF" : `${counts.signature_modified} documents have a PDF`} that was changed after it was digitally signed. Mark ${counts.signature_modified === 1 ? "it" : "each"} in its own panel.`,
    );
  }
  if (counts.not_found > 0) lines.push(`Not found: ${documents(counts.not_found)}.`);
  return lines;
}

/** Whether anything of the result is other than a mark: the result is then a warning. */
export function reviewOutcomeIsMixed(counts: ReviewCounts): boolean {
  return counts.marked === 0 || counts.attempt_changed + counts.signature_modified + counts.not_found > 0;
}

/** A step's notes in plain words (owner, 2026-11-30). A note describes the document; it is
 * not something to check. The words are the code's own, as a reason for review's are, and a
 * code with no wording has its underscores replaced. The panel writes "Note: <words>.". */
export function noteLines(codes: string[] | null | undefined): string[] {
  return (codes ?? []).map(reviewText);
}

// The kinds of form a document is split into (the API's fixed set).
const FORM_TEXT: Record<string, string> = {
  loan_application: "Loan application",
  paystub: "Paystub",
  id_document: "Identity document",
  audit_trail: "E-signature audit trail",
  general_form: "General form",
};

export function formText(formType: string): string {
  return FORM_TEXT[formType] ?? humanise(formType);
}

export function formPagesText(part: { start_page: number; end_page: number }): string {
  return part.start_page === part.end_page ? `Page ${part.start_page}` : `Pages ${part.start_page}-${part.end_page}`;
}

/** A confidence as a percentage: 0.934 is "93%". */
export function confidenceText(confidence: number | null | undefined): string {
  if (confidence === null || confidence === undefined) return "-";
  return `${Math.round(confidence * 100)}%`;
}

/** How a form was found: by a rule, or by the model with its confidence. */
export function foundByText(part: { method: string; confidence?: number | null }): string {
  if (part.method === "rule") return "By rule";
  return part.confidence === null || part.confidence === undefined
    ? "By the model"
    : `By the model (${confidenceText(part.confidence)})`;
}

/**
 * A field's name for a person. Most are a name (`applicant_name`: "Applicant name"). A
 * general form's is the form's own label with its kind (`reference_number: Policy number`:
 * "Policy number", a "Reference number").
 */
export function fieldLabel(field: string): { label: string; kind: string | null } {
  const at = field.indexOf(": ");
  if (at < 0) return { label: humanise(field), kind: null };
  const label = field.slice(at + 2).trim();
  const kind = humanise(field.slice(0, at));
  // A label that only repeats the kind ("Title", a title) is said once.
  if (!label || label.toLowerCase() === kind.toLowerCase()) return { label: label || kind, kind: null };
  return { label, kind };
}

export const MASK = "\u2022\u2022\u2022\u2022";
export const MASKED_NOTE = "Only the last four characters are kept here. The full value is in the PDF.";

/** A masked value: four bullets and the last four characters, which are all there is. */
export function maskedText(value: string | null | undefined): string {
  return value ? `${MASK} ${value}` : MASK;
}

export interface ExtractedField {
  value?: string | null;
  masked: boolean;
  confidence?: number | null;
  grounded?: boolean | null;
  text_layer_match?: string | null;
  /** A date, an amount or a whole number stored as the page writes it, not in its kind's
   * standard form (owner, 2026-11-30). The API works it out; absent on older answers. */
  as_written?: boolean | null;
  /** The value's quote did not match the page exactly, and the page itself shows the value
   * (owner, 2026-12-01). A note; absent on older answers. */
  grounded_loosely?: boolean | null;
  /** A long form was read in several parts and they gave different values for this field
   * (owner, 2026-12-01). A note; absent on older answers. */
  parts_disagreed?: boolean | null;
  /** The page the value was cited to, where its quote was not on it and is on this row's
   * page, another page of the same form (owner, 2026-12-04). A note; absent on older
   * answers. */
  page_cited?: number | null;
  /** Found under its label in a header table, by where it is printed (owner,
   * 2026-12-06). A note; absent on older answers. */
  grounded_by_position?: boolean | null;
  /** Whether the label it is stored under is the one by the value, as a code (owner,
   * 2026-12-06). `another_label` is a thing to check; absent on older answers. */
  label_check?: string | null;
}

export const NOT_GROUNDED = "Not found on the page";
export const LOW_CONFIDENCE = "Low confidence";
export const NOT_IN_TEXT_LAYER = "Not in the page's text layer";
export const AS_WRITTEN = "Kept as the page writes it";
export const GROUNDED_LOOSELY = "Found by a looser check";
export const PARTS_DISAGREED = "Read differently elsewhere";
export const GROUNDED_BY_POSITION = "Found under its label in a table";
export const UNDER_ANOTHER_LABEL = "Printed by another label";
export const ROLE_TERM_DIFFERS = "Named as another role in the document";
/** The row's note for a value whose page the code set (owner, 2026-12-04). */
export function pageCitedNote(cited: number): string {
  return `Cited to page ${String(cited)}; found on this page`;
}

/** What to check about a field (owner, 2026-11-30): only that its value was not found on
 * the page. Every other mark is a note (`fieldNotes`). */
export function fieldChecks(field: ExtractedField): string[] {
  if (field.grounded === false) return [NOT_GROUNDED];
  // On the page, and printed by another label of its form (owner, 2026-12-06).
  if (field.label_check === "another_label") return [UNDER_ANOTHER_LABEL];
  // Bound by a defined term to another role than its label names (owner, 2026-12-06).
  return field.label_check === "role_term_differs" ? [ROLE_TERM_DIFFERS] : [];
}

/** A field's notes, in plain words: they describe the value and are never a reason for
 * review. `threshold` is the confidence the fields were held to when they were extracted;
 * without it nothing is called low. */
export function fieldNotes(field: ExtractedField, threshold: number | null | undefined): string[] {
  const notes: string[] = [];
  if (
    threshold !== null &&
    threshold !== undefined &&
    field.confidence !== null &&
    field.confidence !== undefined &&
    field.confidence < threshold
  ) {
    notes.push(LOW_CONFIDENCE);
  }
  if (field.text_layer_match === "absent") notes.push(NOT_IN_TEXT_LAYER);
  // The value itself is on the page: only its form is the page's own ("360 months").
  if (field.as_written === true) notes.push(AS_WRITTEN);
  // Found on the page, though not by its exact quote: a note, and never something to check.
  if (field.grounded !== false && field.grounded_loosely === true) notes.push(GROUNDED_LOOSELY);
  // Found under its label in a header table, by where it is printed (owner, 2026-12-06).
  if (field.grounded !== false && field.grounded_by_position === true) notes.push(GROUNDED_BY_POSITION);
  // Another part of a long form gave another value for this field.
  if (field.parts_disagreed === true) notes.push(PARTS_DISAGREED);
  // Its quote is on this page and was cited to another page of the same form.
  if (typeof field.page_cited === "number" && field.page_cited >= 1) notes.push(pageCitedNote(field.page_cited));
  return notes;
}

/** Every mark of a field, what to check first and then its notes. */
export function fieldFlags(field: ExtractedField, threshold: number | null | undefined): string[] {
  return [...fieldChecks(field), ...fieldNotes(field, threshold)];
}

/**
 * The signature line, exactly (owner, 2026-11-29). It says whether the PDF changed after it
 * was signed, never who signed it: none of these may say "valid", "trusted" or "verified".
 * `not_checked`: no check was made (the document was processed before the check existed;
 * owner, 2026-12-03), and the line must not read as if one was. "Process again" makes one.
 *
 * A signature made by an older method has two lines of its own (owner, 2026-12-03), never
 * the words of a signature checked the stronger way: `older_method` is not checked, and
 * `unchanged_sha1` says what a SHA-1 digest can show and what it cannot.
 */
export const SIGNATURE_TEXT: Record<string, string> = {
  none: "No digital signature in this PDF.",
  not_modified: "Digital signature: not modified since signing.",
  modified: "Digital signature: modified after signing.",
  unchecked: "Digital signature: could not be checked.",
  older_method: "Digital signature: made by an older method that is not checked.",
  unchanged_sha1:
    "Digital signature: unchanged since signing, checked by an older method (SHA-1) that gives weaker assurance.",
  not_checked: "Digital signatures were not checked when this document was processed.",
};

/**
 * Why a signature could not be checked, or is of a method that is not checked, in words
 * (owner, 2026-12-03): one sentence for each reason code the check can give for those two
 * answers. Like the line itself, none may say "valid", "trusted" or "verified".
 */
export const SIGNATURE_WHY_TEXT: Record<string, Record<string, string>> = {
  // One reason of a changed file has a sentence of its own (owner, 2026-12-04): the
  // digest matches, and it is the signature over it that fails.
  modified: {
    sha1_signature_does_not_hold:
      "The file's digest is the one its signature states, but the signature does not hold with the certificate it carries.",
  },
  unchecked: {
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
    range_leaves_bytes_unsigned:
      "The signature leaves part of the PDF unsigned, besides the signature itself.",
    byte_range_not_read: "The part of the PDF the signature covers could not be read.",
    // Owner, 2026-12-04: malformed, or its test raised an error. Could not be checked.
    structure_not_read: "The signature's contents could not be read.",
    signature_check_failed: "The signature could not be tested with the certificate it carries.",
  },
  older_method: {
    method_not_checked: "This signing method is not one that is checked.",
    not_the_only_signature: "The PDF has more than one signature.",
    signed_attributes: "The signature is in a form of the older method that is not checked.",
    // No longer answered by the check: a code's meaning never changes once rows are stored
    // under it (owner, 2026-12-04). Documents processed before keep this code and sentence.
    signature_not_confirmed: "The signature could not be confirmed with the certificate it carries.",
    // A signer's digest of a kind that is not judged (owner, 2026-12-04).
    digest_kind_not_checked: "The signature uses a digest of a kind that is not checked.",
  },
};

/**
 * The longer explanation under a line that needs one (owner, 2026-12-03): what a match by
 * the older method shows, and the exact limit of it.
 */
export const SIGNATURE_EXPLANATION: Record<string, string> = {
  unchanged_sha1:
    "The file's bytes are the ones that were signed. SHA-1 cannot rule out one case: a file that whoever built it prepared in advance, so that two versions share one digest.",
};

/** What is said when a check could not be finished and gave no reason code. */
export const SIGNATURE_NOT_FINISHED = "The check did not finish for this file.";

/**
 * The reason under the signature line, or nothing: only for a signature that could not be
 * checked or is of an older method, and for the one reason of a changed file that has a
 * sentence; and only a reason this portal has words for. A code is never shown as it is
 * stored.
 */
export function signatureWhyText(
  signature: { state: string; why?: string | null } | null | undefined,
): string | null {
  if (!signature) return null;
  // The longer explanation of a line that has one, whatever reason was sent.
  const explained = Object.hasOwn(SIGNATURE_EXPLANATION, signature.state)
    ? SIGNATURE_EXPLANATION[signature.state]
    : undefined;
  if (explained) return explained;
  // Own keys only: a state or a code is never looked up among an object's built-in names.
  const words = Object.hasOwn(SIGNATURE_WHY_TEXT, signature.state) ? SIGNATURE_WHY_TEXT[signature.state] : undefined;
  if (!words) return null;
  const known = signature.why && Object.hasOwn(words, signature.why) ? words[signature.why] : undefined;
  if (known) return known;
  return signature.state === "unchecked" && !signature.why ? SIGNATURE_NOT_FINISHED : null;
}

/** The line for a signature state, or nothing for no state and for one this portal does not
 * know (it never makes up a line). */
export function signatureText(signature: { state: string } | null | undefined): string | null {
  if (!signature) return null;
  return SIGNATURE_TEXT[signature.state] ?? null;
}


// --- Which sources of signing information were found (owner, 2026-12-01) -------------------
//
// A signed PDF may or may not include its audit trail, and may or may not carry signature
// stamps on its pages. The Signing section says which were found and which were not, always,
// above its tables. A stamp is what the page shows: none of these lines calls it a signer, and
// none says "valid", "trusted" or "verified".

/** What the API says of the sources (its `signing_sources`). */
export interface SigningSources {
  audit_trail: "found" | "not_found";
  audit_trail_pages: number[];
  // Three states, never two: `not_read` is a document processed before stamps were read.
  stamps: "found" | "none" | "not_read";
  stamp_count: number;
  stamp_pages: number[];
  pages_unread: number;
  compared: boolean;
  envelope: "found" | "matches" | "differs" | "several" | null;
  envelope_pages: number[];
}

/** Page numbers in words: "3", "1 and 2", "1-3", "1-3 and 7", "1, 3 and 5". */
export function pageRuns(pages: readonly number[]): string {
  const sorted = [...new Set(pages)].sort((a, b) => a - b);
  // Pages that follow each other, as [first, last].
  const rows: [number, number][] = [];
  for (const page of sorted) {
    const last = rows[rows.length - 1];
    if (last && page === last[1] + 1) last[1] = page;
    else rows.push([page, page]);
  }
  const runs: string[] = [];
  for (const [first, last] of rows) {
    // Three pages or more in a row are a range; two are two pages.
    if (last - first >= 2) runs.push(`${first}-${last}`);
    else if (last > first) runs.push(String(first), String(last));
    else runs.push(String(first));
  }
  if (runs.length <= 1) return runs.join("");
  return `${runs.slice(0, -1).join(", ")} and ${runs[runs.length - 1]}`;
}

/** "page 3", "pages 1 and 2", "pages 1-3". */
export function pagesText(pages: readonly number[]): string {
  const distinct = new Set(pages).size;
  return `${distinct === 1 ? "page" : "pages"} ${pageRuns(pages)}`;
}

export const STAMPS_WHO = "The signature stamps on the pages and the audit trail do not agree on who signed.";
export const STAMPS_WHEN =
  "The signature stamps on the pages and the audit trail do not agree on when a signer signed.";
export const STAMPS_AGREE = "The signature stamps on the pages and the audit trail agree on who signed and when.";
export const STAMPS_AGREE_ON_WHO =
  "The signature stamps on the pages and the audit trail agree on who signed. A time could not be compared.";
export const STAMPS_NOT_COMPARED = "The signature stamps on the pages could not be compared with the audit trail.";

/**
 * The lines of the sources list, in order: the audit trail, the stamps, what their comparison
 * found (one line for each kind of disagreement), and the envelope ID stamped on the pages.
 * `stamps` are the stamps the panel lists, for what their comparison found.
 */
export function signingSourceLines(
  sources: SigningSources | null | undefined,
  stamps: readonly { comparison?: string | null }[] = [],
): string[] {
  if (!sources) return [];
  const lines: string[] = [];
  const trail = sources.audit_trail === "found";
  lines.push(
    trail
      ? `E-signature audit trail: found (${pagesText(sources.audit_trail_pages)}).`
      : "E-signature audit trail: not found.",
  );

  let stamped: string;
  if (sources.stamps === "not_read") {
    stamped = "Signature stamps on the pages: not read when this document was processed.";
  } else if (sources.stamps === "found") {
    stamped = `Signature stamps on the pages: ${sources.stamp_count} found (${pagesText(sources.stamp_pages)}).`;
    if (!trail) stamped += " They could not be compared with an audit trail.";
  } else {
    // Never "none": a stamp no pattern knows is on the page and not read.
    stamped = "Signature stamps on the pages: none of a kind that is read was found.";
  }
  if (sources.stamps !== "not_read" && sources.pages_unread > 0) {
    const them = sources.pages_unread === 1 ? "it" : "them";
    stamped += ` ${plural(sources.pages_unread, "page")} could not be read, so stamps on ${them} are not known.`;
  }
  lines.push(stamped);

  if (trail && sources.stamps === "found") {
    const found = new Set(stamps.map((stamp) => stamp.comparison));
    if (!sources.compared) lines.push(STAMPS_NOT_COMPARED);
    else {
      if (found.has("who")) lines.push(STAMPS_WHO);
      if (found.has("when")) lines.push(STAMPS_WHEN);
      if (!found.has("who") && !found.has("when")) {
        lines.push(found.has("not_comparable") ? STAMPS_AGREE_ON_WHO : STAMPS_AGREE);
      }
    }
  }

  // The envelope ID's line shows only when a stamp was found or the document has an audit
  // trail (owner, 2026-12-02): an unsigned form is not told "none found".
  if (sources.stamps !== "not_read") {
    const envelope = sources.envelope;
    if (envelope) {
      const where = `found on ${plural(new Set(sources.envelope_pages).size, "page")} (${pagesText(sources.envelope_pages)}).`;
      const said: Record<string, string> = {
        matches: " It matches the audit trail's.",
        differs: " It does not match the audit trail's envelope ID.",
        several: " The pages carry more than one envelope ID.",
      };
      lines.push(`Envelope ID stamped on the pages: ${where}${said[envelope] ?? ""}`);
    } else if (trail) {
      lines.push("Envelope ID stamped on the pages: none found.");
    }
  }
  return lines;
}

/** A platform's name for a person. One is read today. */
const PLATFORM_TEXT: Record<string, string> = { acrobat_sign: "Adobe Acrobat Sign" };

export function platformText(platform: string): string {
  return PLATFORM_TEXT[platform] ?? humanise(platform);
}

export const STAMP_NOT_IN_TRAIL = "Not among the audit trail's signers";
export const STAMP_TIME_DIFFERS = "Time differs from the audit trail's";
export const STAMP_TIME_NOT_COMPARED = "Time could not be compared";
export const STAMP_NOT_COMPARED = "Name and time could not be compared with the audit trail";
export const STAMP_TIME_AS_WRITTEN = "Time zone not read: kept as the page writes it";
export const SIGNER_WITHOUT_STAMP = "No stamp found on the pages";
export const SIGNER_STAMP_TIME_DIFFERS = "A stamp on the pages gives another time";

/** What to check about a stamp: it names someone the audit trail does not have as signed, or
 * its time is not the trail's. */
export function stampChecks(stamp: { comparison?: string | null }): string[] {
  if (stamp.comparison === "who") return [STAMP_NOT_IN_TRAIL];
  if (stamp.comparison === "when") return [STAMP_TIME_DIFFERS];
  return [];
}

/**
 * Whether the document has an audit trail and stamps that could not be held to it: the trail
 * could not be read, or names no signer (owner, 2026-12-02). The reason raised for the trail
 * stands on its own; no stamp is then a disagreement.
 */
export function stampsNotCompared(sources: SigningSources | null | undefined): boolean {
  return Boolean(sources) && sources?.audit_trail === "found" && sources.stamps === "found" && !sources.compared;
}

/**
 * A stamp's notes: they describe it and are never a reason for review. `sources`: the
 * document's sources, for a stamp that could not be held to the audit trail the document has.
 */
export function stampNotes(
  stamp: {
    comparison?: string | null;
    time?: string | null;
    text_layer_match?: string | null;
  },
  sources?: SigningSources | null,
): string[] {
  const notes: string[] = [];
  if (!stamp.comparison && stampsNotCompared(sources)) notes.push(STAMP_NOT_COMPARED);
  if (stamp.comparison === "not_comparable") notes.push(STAMP_TIME_NOT_COMPARED);
  if (!stamp.time) notes.push(STAMP_TIME_AS_WRITTEN);
  if (stamp.text_layer_match === "absent") notes.push(NOT_IN_TEXT_LAYER);
  return notes;
}

/** A signer of the audit trail, held to the stamps: a time that differs is to check; no stamp
 * found is a note. */
export function signerStampMarks(signer: { stamp?: string | null; stamp_time_differs?: boolean | null }): {
  checks: string[];
  notes: string[];
} {
  return {
    checks: signer.stamp_time_differs ? [SIGNER_STAMP_TIME_DIFFERS] : [],
    notes: signer.stamp === "not_found" ? [SIGNER_WITHOUT_STAMP] : [],
  };
}

/** What the history's table shows of a document, and the panel knows too. */
export interface RowFacts {
  status: string;
  page_count?: number | null;
  error_code?: string | null;
  forms_found?: number;
  completed_at?: string | null;
}

/**
 * Whether the history's row is behind what the panel has just learned about the same
 * document (owner, 2026-11-29: a row behind an open panel kept its old status and showed no
 * page count). The table is then read again.
 */
export function rowIsStale(row: RowFacts | null | undefined, detail: RowFacts | null | undefined): boolean {
  if (!row || !detail) return false;
  return (
    row.status !== detail.status ||
    (row.page_count ?? null) !== (detail.page_count ?? null) ||
    (row.error_code ?? null) !== (detail.error_code ?? null) ||
    (row.forms_found ?? 0) !== (detail.forms_found ?? 0) ||
    (row.completed_at ?? null) !== (detail.completed_at ?? null)
  );
}
