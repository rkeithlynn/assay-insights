/**
 * Contract Analysis (owner, 2026-12-25): the page's own words and the pure helpers behind it.
 *
 * Every sentence the page and its Settings block show in their own words is a constant of
 * this module (`DISCLAIMER`, `TEXT`, `NOT_SHOWN_REASONS`, `STATUS_TEXT`, `SOURCE_TEXT`,
 * `GROUPS`, `UPLOAD_STEP_TEXT`, `UPLOAD_OUTCOME`), so one test can read them all: none may
 * use a word of `FORBIDDEN` (the page
 * lists findings; it never judges the loan, the applicant or a document's origin). The
 * fixed sentence at the top is the one place that names what the page does not do.
 *
 * A finding's statement and a quote are a document's or a model's words: they are shown as
 * text, by React, never as HTML and never as markdown.
 */

import { ApiError, type AnalysisDocument, type AnalysisFinding, type AnalysisOut } from "../api/client";
import { messageFor } from "../errors";

/** The API's own sentence (`disclaimer`), word for word: shown before any result too. */
export const DISCLAIMER =
  "This commentary lists what the documents state and where they disagree or raise a concern. It makes no decision and no recommendation about the loan, and it does not judge the applicant or any document's origin.";

/** How many documents one analysis takes (the API's own limit). */
export const MAX_DOCUMENTS = 12;

export const TEXT = {
  title: "Contract Analysis",
  description: "What a set of documents states, and where the documents disagree or raise a concern.",
  // The picker.
  newAnalysis: "New analysis",
  documents: "Documents",
  documentsHelp: "Choose 1 to 12 ready documents.",
  chosenNone: "No document is chosen yet.",
  remove: "Remove",
  chosenFull: "12 documents are chosen: that is the most one analysis takes.",
  readyDocuments: "Ready documents",
  columnChoose: "Choose",
  columnFileName: "File name",
  columnReceived: "Received",
  columnPages: "Pages",
  apply: "Apply",
  rangeNeeded: "Choose a time range.",
  loading: "Loading…",
  noneInRange: "No ready document was received in this time range. Choose a longer range to reach older documents.",
  onlyHistory: "This page analyses ready documents from Ingestion history. A tenant admin can add files here.",
  // Adding files (tenant admins; owner, 2026-12-26). They go through the ordinary upload.
  addFiles: "Add files",
  addFilesHelp:
    "PDF files only. A file added here goes through the ordinary upload: it is scanned, processed and kept as a document in Ingestion history, like any other upload. It is chosen for this analysis once it is ready.",
  chooseFiles: "Choose files",
  uploadBatchName: "Contract Analysis upload",
  uploadOnlyPdf: "Only a PDF file can be added here. A companion file is added on the Upload page.",
  uploadNothingSent: "No file was uploaded. Take these out and choose the files again:",
  uploadNoRoom: "12 documents are chosen: remove one before adding a file.",
  uploadBatchOpen: "You have an open batch on the Upload page. Close or discard it there first, then add the files here again.",
  uploadLeftOpen: "The upload did not finish. Its batch is open on the Upload page: finish or discard it there.",
  uploadLostTrack:
    "The files are uploaded and are being processed, but this page could not follow them further. Choose them from the list when they are ready.",
  uploadFiles: "Files added",
  retry: "Retry",
  // The model and the run.
  model: "Model",
  modelPlaceholder: "Choose a model",
  noModel: "No model is available for Contract Analysis. A tenant admin can choose the models on Settings.",
  run: "Run analysis",
  running: "Analysing the documents. This can take up to a minute.",
  tookTooLong: "The analysis took too long to answer. It may still finish: look under Earlier analyses in a minute.",
  documentNotFound: "One of the documents was not found.",
  // A result.
  resultDocuments: "Documents analysed",
  modelDidNotAnswer: "The model's part could not be produced. The findings below are from the checks in code only.",
  notStored: "The analysis ran but its commentary could not be stored. Run it again.",
  // It also says that this is what was found, and not everything that could be (owner,
  // 2026-12-27): no finding is not a statement that the documents are in order.
  nothingFound:
    "No conflict or concern was found among these documents. That is what this analysis found, not everything that could be found.",
  nothingFoundByChecks:
    "The checks in code found no conflict or concern among these documents. That is what these checks found, not everything that could be found.",
  modelNotRecorded: "Model not recorded",
  // Earlier analyses.
  earlier: "Earlier analyses",
  earlierHelp: "The last 50 analyses. Choose one to see it again.",
  earlierNone: "No analysis has been run yet.",
  columnRequested: "Requested",
  columnDocuments: "Documents",
  columnFindings: "Findings",
  columnStatus: "Status",
  columnRequestedBy: "Requested by",
  // The pane's button on Ingestion history.
  paneButton: "Contract analysis",
  // The Settings block.
  settingsTitle: "Contract Analysis",
  settingsDescription: "Whoever runs a Contract Analysis picks one of the allowed models; the default is chosen for them to begin with.",
  settingsAllowed: "Allowed models",
  settingsKeepOne: "Allow at least one model.",
  settingsDefault: "Default model",
  settingsDefaultNeeded: "Choose the default among the allowed models.",
  settingsSave: "Save",
  settingsSaved: "Contract Analysis models saved.",
  settingsNoCatalog: "No model can be allowed for Contract Analysis yet. Contact Assay Insights.",
} as const;

/** What the page says while added files are on their way. */
export const UPLOAD_STEP_TEXT = {
  sending: "Uploading the files.",
  scanning: "The files are uploaded and are being scanned.",
  processing: "The files are being processed. Keep this page open: each is chosen once it is ready.",
} as const;
export type UploadStep = keyof typeof UPLOAD_STEP_TEXT;

/** What became of one added file, by its key: a document's final status, or the page's own. */
export const UPLOAD_OUTCOME: Record<string, string> = {
  sending: "Uploading.",
  scanning: "Uploaded. Waiting for its scan.",
  processing: "Being processed.",
  ready: "Ready, and chosen for this analysis.",
  ready_no_room: "Ready, but 12 documents are already chosen. Remove one, then choose it from the list.",
  needs_review: "Needs review, so it is not chosen. Only ready documents can be analysed.",
  duplicate: "The same file is already kept as a document, so it is not chosen. Choose that document from the list.",
  failed: "Could not be processed, so it is not chosen. See Ingestion history.",
  on_hold: "On hold, so it is not chosen. See Ingestion history.",
  quarantined: "Quarantined, so it is not chosen.",
  discarded: "Discarded, so it is not chosen.",
  slow: "Still being processed. Choose it from the list when it is ready.",
};
export const UPLOAD_OUTCOME_OTHER = "Not chosen. See Ingestion history.";

/** "The analysis has room for 3 more documents. Choose at most 3 files." */
export function tooManyText(room: number): string {
  return room === 1
    ? "The analysis has room for 1 more document. Choose 1 file."
    : `The analysis has room for ${room} more documents. Choose at most ${room} files.`;
}

/** The two groups of findings, in the order the page shows them. */
export const GROUPS = [
  { kind: "conflict", title: "Conflicts" },
  { kind: "concern", title: "Concerns" },
] as const;

/** Who made a finding. */
export const SOURCE_TEXT: Record<string, string> = {
  code: "Found by a check in code",
  model: "Found by the model",
};

/** Why a finding of the model's is not shown, by the API's reason code. */
export const NOT_SHOWN_REASONS: Record<string, string> = {
  not_grounded: "its quoted words were not found on the page it named",
  one_place_only: "a difference that rested on one place only",
  wording: "its statement used a word a finding may not use",
  number_not_in_quotes: "its statement gave a number its quotes do not show",
  duplicate: "the same as a finding that was already made",
  not_valid: "it was not in the form a finding must have",
};
export const NOT_SHOWN_OTHER = "for a reason this page does not know";

/** An analysis's status in words; the stored code is never shown. */
export const STATUS_TEXT: Record<string, string> = {
  complete: "Complete",
  failed: "Not stored",
};
export const STATUS_OTHER = "Not known";

/**
 * Words the page never uses in its own words. Each is the start of a word, so "approv" also
 * catches "approved" and "approval". The fixed sentence may say "recommendation", and only it.
 */
export const FORBIDDEN = [
  "approv",
  "declin",
  "deny",
  "denie",
  "denial",
  "recommend",
  "fraud",
  "forged",
  "forgery",
  "fake",
  "verified",
  "verif",
  "authentic",
  "genuine",
  "valid",
  "invalid",
  "trusted",
  "trustworth",
  "score",
  "scoring",
  "rating",
  "suspicio",
] as const;

const FORBIDDEN_PATTERN = new RegExp(`\\b(?:${FORBIDDEN.join("|")})[a-z]*`, "gi");

/** The forbidden words a text uses, lower case, each as it stands in the text. */
export function forbiddenIn(text: string): string[] {
  return [...text.matchAll(FORBIDDEN_PATTERN)].map((found) => found[0].toLowerCase());
}

/** Every sentence of this module but the fixed one: what the forbidden-words test reads. */
export function ownWords(): string[] {
  return [
    ...Object.values(TEXT),
    ...GROUPS.map((group) => group.title),
    ...Object.values(SOURCE_TEXT),
    ...Object.values(NOT_SHOWN_REASONS),
    NOT_SHOWN_OTHER,
    ...Object.values(STATUS_TEXT),
    STATUS_OTHER,
    ...Object.values(UPLOAD_STEP_TEXT),
    ...Object.values(UPLOAD_OUTCOME),
    UPLOAD_OUTCOME_OTHER,
    tooManyText(1),
    tooManyText(3),
  ];
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Whether a value from the address bar has an ID's form: nothing else is ever sent on. */
export function isDocumentId(value: string | null | undefined): value is string {
  return typeof value === "string" && UUID.test(value);
}

function dateText(received: string | null | undefined, withTime: boolean): string | null {
  if (!received) return null;
  const at = new Date(received);
  if (Number.isNaN(at.getTime())) return null;
  const date = at.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  if (!withTime) return date;
  return `${date}, ${at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}`;
}

/** When a document was received, with its time: what the picker shows beside a file name. */
export function receivedTime(received: string | null | undefined): string {
  return dateText(received, true) ?? "-";
}

function label(document: Pick<AnalysisDocument, "file_name" | "received_at">, withTime: boolean): string {
  const received = dateText(document.received_at, withTime);
  return received === null ? document.file_name : `${document.file_name} (received ${received})`;
}

/**
 * Each analysed document's label by its number (`seq`): its file name and the day it was
 * received. Two documents whose labels would read alike also say the time, so that
 * same-named documents can be told apart (as Ask's citations do).
 */
export function documentLabels(documents: readonly AnalysisDocument[]): Map<number, string> {
  const plain = documents.map((document) => label(document, false));
  return new Map(
    documents.map((document, i) => [
      document.seq,
      plain.filter((other) => other === plain[i]).length > 1 ? label(document, true) : (plain[i] ?? document.file_name),
    ]),
  );
}

/** Where a finding points: the document's label and the page. */
export function placeLabel(labels: ReadonlyMap<number, string>, place: { document: number; page: number }): string {
  return `${labels.get(place.document) ?? `Document ${place.document}`}, page ${place.page}`;
}

/** A quote in quotation marks. The words are the document's own, shown as text. */
export function quoted(quote: string): string {
  return `\u201c${quote}\u201d`;
}

/** The findings of one kind, in the API's order. A kind the page does not know is a concern. */
export function findingsOf(findings: readonly AnalysisFinding[], kind: (typeof GROUPS)[number]["kind"]): AnalysisFinding[] {
  return findings.filter((finding) => (kind === "conflict" ? finding.kind === "conflict" : finding.kind !== "conflict"));
}

const count = (value: number): string => value.toLocaleString("en-US");

/** "3 findings: 1 from checks in code, 2 from the model." */
export function countsText(result: Pick<AnalysisOut, "findings" | "findings_code" | "findings_model">): string {
  const noun = result.findings === 1 ? "finding" : "findings";
  return `${count(result.findings)} ${noun}: ${count(result.findings_code)} from checks in code, ${count(result.findings_model)} from the model.`;
}

/** The model's findings that are not shown: how many in all, and one line a reason. */
export function notShown(reasons: AnalysisOut["not_shown"]): { heading: string; lines: string[] } | null {
  const entries = Object.entries(reasons).filter(([, n]) => n > 0);
  const total = entries.reduce((sum, [, n]) => sum + n, 0);
  if (total === 0) return null;
  const known = Object.keys(NOT_SHOWN_REASONS);
  // The page's own order of reasons, then any the page does not know.
  entries.sort(([a], [b]) => (known.indexOf(a) + 1 || known.length + 1) - (known.indexOf(b) + 1 || known.length + 1));
  return {
    heading: total === 1 ? "1 finding of the model's is not shown:" : `${count(total)} findings of the model's are not shown:`,
    lines: entries.map(([reason, n]) => `${count(n)}: ${NOT_SHOWN_REASONS[reason] ?? NOT_SHOWN_OTHER}`),
  };
}

/** What the analysis's model call cost (tenant admins only): the model, its tokens, the cost
 * to four decimal places and how long it took. */
export function usageText(usage: NonNullable<AnalysisOut["usage"]>): string {
  const cost = Number(usage.cost);
  const parts = [
    usage.model ?? TEXT.modelNotRecorded,
    `${count(usage.tokens_in)} in / ${count(usage.tokens_out)} out`,
    `$${(Number.isFinite(cost) ? cost : 0).toLocaleString("en-US", { minimumFractionDigits: 4, maximumFractionDigits: 4 })}`,
  ];
  if (usage.duration_ms !== null && usage.duration_ms !== undefined) {
    parts.push(`took ${(usage.duration_ms / 1000).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} s`);
  }
  return parts.join(" \u00b7 ");
}

export function statusText(status: string): string {
  return STATUS_TEXT[status] ?? STATUS_OTHER;
}

/** When an analysis was asked for, in the browser's own time zone. */
export function requestedText(requested: string): string {
  const at = new Date(requested);
  return Number.isNaN(at.getTime()) ? "-" : at.toLocaleString();
}

export function resultHeading(requested: string): string {
  return `Analysis of ${requestedText(requested)}`;
}

export function openLabel(requested: string): string {
  return `Open the analysis of ${requestedText(requested)}`;
}

/**
 * Why a run did not answer, in words. A refusal of the API's has its own sentence. No answer
 * at all, or a gateway's own answer (the API never got to say why), is told as an analysis
 * that took too long: it may still finish and be stored.
 */
export function runMessage(caught: unknown): string {
  if (!(caught instanceof ApiError)) return TEXT.tookTooLong;
  if (caught.code === "document_not_found") return TEXT.documentNotFound;
  if (caught.status >= 502 && caught.status <= 504 && caught.code === `http_${caught.status}`) return TEXT.tookTooLong;
  return messageFor(caught);
}

/** The Settings block's Save: something is allowed, and the default is among the allowed. */
export function canSaveModels(allowed: readonly string[], chosenDefault: string | null): boolean {
  return allowed.length > 0 && chosenDefault !== null && allowed.includes(chosenDefault);
}

/** "No choice has been made yet: Claude Haiku alone is allowed until you save one." */
export function notChosenText(defaultName: string | null): string {
  return defaultName === null
    ? "No choice has been made yet."
    : `No choice has been made yet: ${defaultName} alone is allowed until you save one.`;
}
