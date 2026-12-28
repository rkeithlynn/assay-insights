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
  // Files are not added on this page (owner, 2026-12-27): a file added through the ordinary
  // upload is kept as a document. Temporary packages will replace the table.
  onlyHistory: "This page analyses ready documents from Ingestion history.",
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
  // A draft package in place of documents (owner, 2026-12-27; tenant admins).
  runPackage: "Analyse the package",
  runningPackage: "Analysing the package. This can take up to a minute.",
  resultFiles: "Files analysed",
  ofPackage: "This is of a draft package. Its files are not documents, so none can be opened here.",
  fromBarcode: "(read from the barcode)",
  // Settings: how long the commentary on a draft package is kept.
  keptTitle: "Contract Analysis of draft packages",
  keptDescription: "How long your organization keeps the commentary made from a draft package.",
  keptLabel: "Commentary on drafts, in days",
  keptSave: "Save",
  keptSaved: "Commentary period saved.",
  keptConfirmTitle: "Keep commentary on drafts for a shorter time?",
  keptConfirm: "Save and remove older commentary",
  keptCancel: "Cancel",
  keptNote: "Commentary on stored documents is not removed by this period.",
  // Earlier analyses.
  earlier: "Earlier analyses",
  earlierHelp: "The last 50 analyses. Choose one to see it again.",
  earlierNone: "No analysis has been run yet.",
  columnRequested: "Requested",
  columnDocuments: "Documents",
  columnFindings: "Findings",
  columnStatus: "Status",
  columnRequestedBy: "Requested by",
  columnModel: "Model",
  // The overview, written by code (owner, 2026-12-27). Never called a summary: that word is
  // the Envelope summary's and nothing else's.
  overview: "Overview",
  overviewHolds: "What these documents hold",
  overviewCompared: "What was compared across the documents",
  columnCompared: "Compared",
  columnGave: "Documents that gave a value",
  columnResult: "Result",
  // The check against one of the tenant's envelope types (owner, 2026-12-27): by code alone.
  typeField: "Check against an envelope type (optional)",
  typeFieldHelp:
    "Code then also says which of the type's forms are among the chosen documents and which required fields are filled. No model is asked for this.",
  typeNone: "No envelope type",
  typeCheck: "Checked against an envelope type",
  typeForms: "The type's forms",
  typeFields: "Required fields",
  typeNoFields: "None of the type's forms has a required field.",
  typeHow:
    "A built-in form counts as present when a chosen document holds one. One of your own forms counts as present when a form title read from a chosen document holds the form's title or one of its title hints. A required field counts as filled when a value was stored under its name. This check is made by code, and it does not say that a value is right.",
  columnForm: "Form",
  columnExpected: "Expected",
  columnFoundIn: "Found in",
  columnField: "Field",
  columnOfForm: "Of form",
  columnStoredAt: "Stored at",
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

/** Which model the package is analysed with: the one chosen below. */
export function packageModelText(model: string | null): string {
  return model === null ? TEXT.noModel : `Model: ${model}. It can be changed below, under New analysis.`;
}

/** In place of a commentary whose period is over. */
export function removedText(at: string): string {
  return `This commentary was removed on ${dateText(at, false) ?? "an unknown day"}, when its period was over. Its counts are kept.`;
}

/** The limits of the commentary's period, in words under the field. */
export function keptLimits(least: number, most: number): string {
  return `From ${least} day to ${most} days (13 months). Older commentary is removed for good.`;
}

export function keptProblem(text: string, least: number, most: number): string | null {
  if (!/^\d{1,4}$/.test(text.trim())) return "Enter a whole number of days.";
  const days = Number(text.trim());
  if (days < least || days > most) return `Enter a number from ${least} to ${most}.`;
  return null;
}

/** What a shorter period will remove, said before it is saved. */
export function keptEffect(days: number, records: number): string {
  const period = days === 1 ? "1 day" : `${days} days`;
  if (records === 0) return `No commentary on a draft is older than ${period} today, so the shorter period removes nothing now.`;
  const them = records === 1 ? "The commentary of 1 analysis is" : `The commentary of ${records} analyses is`;
  return `${them} older than ${period}. It is removed for good within a few minutes of saving.`;
}

/** The overview's words for a kind of form, by its fixed type. */
export const FORM_HELD: Record<string, string> = {
  loan_application: "a loan application",
  paystub: "a pay stub",
  id_document: "an identity document",
  audit_trail: "an e-signature audit trail",
  general_form: "a general form",
};
export const FORM_HELD_OTHER = "another form";
export const HOLDS_NOTHING = "no form was found";

/** What code compares across the documents, by its fixed code. */
export const COMPARED_TEXT: Record<string, string> = {
  applicant_name: "The applicant's name",
  employer: "The employer",
  birth_date: "The date of birth",
  income: "The stated income, against a pay stub's pay",
  signer: "The audit trail's signer, against the applicant",
};

/** The overview's three words for a result, and no others (owner, 2026-12-27). */
export const STATE_TEXT: Record<string, string> = {
  agree: "agree",
  differ: "differ",
  not_compared: "not compared",
};
export const GAVE_NONE = "none";

/** A built-in form as an envelope type lists it, by its fixed type. */
export const FORM_NAME: Record<string, string> = {
  loan_application: "Loan application",
  paystub: "Pay stub",
  id_document: "Identity document",
  audit_trail: "E-signature audit trail",
  general_form: "General form",
};

/** The check's two words for a form and two for a field, and no others (owner, 2026-12-27). */
export const FORM_STATE_TEXT: Record<string, string> = { present: "present", not_found: "not found" };
export const FIELD_STATE_TEXT: Record<string, string> = { filled: "filled", not_filled: "not filled" };
export const EXPECTED_TEXT = { expected: "expected", optional: "optional" } as const;
export const FOUND_NOWHERE = "none";

type Checked = NonNullable<AnalysisOut["type_check"]>;

/** A form of the type by the name the tenant or the platform gave it. */
export function checkedFormName(form: Checked["forms"][number]): string {
  return form.built_in ? (FORM_NAME[form.built_in] ?? form.built_in) : form.title;
}

/** "EQORV · Closing set (version 2)": which type, and which version of it, the check used. */
export function typeHeading(check: Pick<Checked, "code" | "title" | "envelope_type_version">): string {
  return `${check.code} · ${check.title} (version ${check.envelope_type_version})`;
}

/** "2 of 3 expected forms are present. 1 of 2 required fields is filled." */
export function typeCounts(check: Pick<Checked, "forms" | "fields" | "forms_missing" | "fields_missing">): string {
  const expected = check.forms.filter((form) => form.expected).length;
  const present = Math.max(0, expected - check.forms_missing);
  const required = check.fields.length;
  const filled = Math.max(0, required - check.fields_missing);
  const forms = `${present} of ${expected} expected ${expected === 1 ? "form is" : "forms are"} present.`;
  if (required === 0) return forms;
  return `${forms} ${filled} of ${required} required ${required === 1 ? "field is" : "fields are"} filled.`;
}

/** "a loan application, a pay stub": the forms found in one document, each kind once. */
export function heldText(forms: readonly string[]): string {
  const kinds = [...new Set(forms.map((form) => FORM_HELD[form] ?? FORM_HELD_OTHER))];
  return kinds.length === 0 ? HOLDS_NOTHING : kinds.join(", ");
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
    ...Object.values(FORM_HELD),
    FORM_HELD_OTHER,
    HOLDS_NOTHING,
    ...Object.values(COMPARED_TEXT),
    ...Object.values(STATE_TEXT),
    GAVE_NONE,
    ...Object.values(FORM_NAME),
    ...Object.values(FORM_STATE_TEXT),
    ...Object.values(FIELD_STATE_TEXT),
    ...Object.values(EXPECTED_TEXT),
    FOUND_NOWHERE,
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
