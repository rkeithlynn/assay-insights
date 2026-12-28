/**
 * Every sentence of the portal's own on the Envelope summary page and in its Settings
 * blocks (owner, 2026-12-27), in one place, so that a test can read them.
 *
 * The Envelope summary is external: what a signer is shown before signing, in plain words.
 * Contract Analysis is internal. The two never share text: nothing here is imported by the
 * Contract Analysis page, and nothing of `analysisText.ts` is imported here. A test holds
 * both.
 *
 * What stands inside the signer's box is the API's `summary` object and nothing else: its
 * sections, each under the heading the API gave, and its disclaimer. None of that is in
 * this file. Everything in this file stands outside the box.
 */

export const TEXT = {
  title: "Envelope summary",
  description: "What a signer would be given before signing: what the documents say, in plain words.",
  notDelivered:
    "Nothing is sent to a signer. This page shows a tenant admin exactly what a signer would be given, so that it can be checked.",
  noModel: "No summary model is selected for your organization. Choose one under Settings, Models.",
  boxTitle: "What a signer would be given",
  boxNote: "Everything inside this box, and nothing else.",
  makeOfPackage: "Summarize the package",
  makingOfPackage: "Reading the package's envelope. This can take up to a minute.",
  documentsTitle: "Stored document",
  documentsNote: "Or make a summary of one of your organization's ready documents from Ingestion history.",
  nameContains: "File name contains",
  anyName: "Any file name",
  fileName: "File name",
  received: "Received",
  pages: "Pages",
  action: "Action",
  applyFirst: "Enter a part of a file name, choose when it was received, or both, then select Apply.",
  noDocument: "No ready document has that name and was received in that time.",
  makeOfDocument: "Make the summary",
  makingOfDocument: "Reading the document. This can take up to a minute.",
  notKept: "The words of a stored document's summary are not kept: only its counts are. To see it again, make it again.",
  envelopeOnly: "Only the envelope to be signed is read for a summary. The package's other files are not.",
  kept: "This summary is kept for your organization's period (Settings, Retention) and can be opened again below.",
  keptGone: "The words of this summary could not be opened. Try again.",
  ofPackage: "Draft package",
  openEarlier: "Open the summary of",
  sourcesTitle: "Where each statement comes from",
  sourcesNote: "For checking. A signer is not given this part.",
  droppedNote:
    "Something the documents say may be missing from the summary because of this. Check the pages named here. A signer is not given this part.",
  recordTitle: "About this summary",
  recordNote: "A signer is not given this part.",
  earlierTitle: "Earlier summaries",
  earlierNote:
    "A draft package's summary can be opened again until its period is over. Of a stored document's only the counts are kept.",
  earlierEmpty: "No summary has been made yet.",
  when: "Made",
  document: "Document",
  statements: "Statements",
  model: "Model",
  status: "Status",
  by: "By",
  retry: "Retry",
  loading: "Loading…",
  // Settings, Models: the third designation.
  settingsLabel: "Summary model",
  settingsDescription: "Writes the Envelope summary: what a signer would be given before signing.",
  settingsNone: "No summary model is available to your organization. Contact Assay Insights.",
  // Settings, Retention.
  retentionTitle: "Retention",
  retentionDescription: "How long your organization keeps what is made from draft documents.",
  retentionLabel: "Envelope summaries, in days",
  retentionSave: "Save",
  retentionSaved: "Retention saved.",
  retentionConfirmTitle: "Keep Envelope summaries for a shorter time?",
  retentionConfirm: "Save the shorter period",
  retentionCancel: "Cancel",
  retentionNote:
    "This is for summaries of draft packages, which are kept and then removed for good. The words of a stored document's summary are never kept.",
  // The admin portal's Models panel.
  adminLabel: "Envelope summary",
} as const;

/** The fewest and the most days, in words under the retention field. */
export function retentionLimits(least: number, most: number): string {
  return `From ${least} day to ${most} days (13 months). A summary older than this is removed.`;
}

/** What the field says of a number that cannot be saved, or nothing. */
export function retentionProblem(text: string, least: number, most: number): string | null {
  if (!/^\d{1,4}$/.test(text.trim())) return "Enter a whole number of days.";
  const days = Number(text.trim());
  if (days < least || days > most) return `Enter a number from ${least} to ${most}.`;
  return null;
}

/** What a shorter period will remove, said before it is saved. */
export function retentionEffect(days: number, summaries: number): string {
  const period = days === 1 ? "1 day" : `${days} days`;
  if (summaries === 0) return `No kept summary is older than ${period} today, so the shorter period removes nothing now.`;
  const records = summaries === 1 ? "1 summary is" : `${summaries} summaries are`;
  const them = summaries === 1 ? "it is" : "they are";
  return `${records} older than ${period}. Under the shorter period ${them} to be removed.`;
}

const STATUS: Record<string, string> = { complete: "Complete", failed: "Not made" };

export function statusText(status: string): string {
  return STATUS[status] ?? "Not known";
}

/** Why no summary could be shown, by the record's fixed code. */
const FAILED: Record<string, string> = {
  record_not_stored: "The summary was made but could not be stored, so it is not shown. Try again.",
  model_not_answered: "The model gave no usable answer, so there is no summary. Nothing was shown. Try again.",
  no_statement_shown:
    "There is no summary: no statement the model gave could be found in the document on the page it named. Nothing is shown in its place.",
};

export function failedText(code: string | null | undefined): string {
  return (code && FAILED[code]) || "No summary could be made.";
}

/** Why a statement a model gave is not shown, by the record's fixed code. */
const NOT_SHOWN: Record<string, string> = {
  not_valid: "not in a form that could be read",
  not_grounded: "its quoted words are not on the page it names",
  wording: "it used a word a summary may not use",
  number_not_in_quotes: "it gave a number that its quoted words do not show",
  name_not_on_page: "it gave a name that is not on the page it names",
  condition_left_out: "it left out a condition or a right that its quoted words hold",
  duplicate: "the same as a statement already shown",
};

export function notShownLines(counts: Record<string, number>): string[] {
  return Object.entries(counts)
    .filter(([, count]) => count > 0)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([code, count]) => `${count}: ${NOT_SHOWN[code] ?? "another reason"}`);
}

/** The heading of the notice that names the statements left out. */
export function droppedTitle(count: number): string {
  return count === 1 ? "1 statement was left out" : `${count} statements were left out`;
}

/** One statement left out: the pages it was about, and why. Never what it said. */
export function droppedLine(one: { reason: string; pages: { page: number; envelope_file?: number | null }[] }): string {
  const where = one.pages.length === 0 ? "Page not known" : one.pages.map((p) => sourceLabel(p.page, p.envelope_file)).join("; ");
  return `${where}: ${NOT_SHOWN[one.reason] ?? "another reason"}.`;
}

export function countsText(given: number, shown: number): string {
  const all = given === 1 ? "1 statement" : `${given} statements`;
  if (shown === given) return `The model gave ${all}. Every one is shown.`;
  return `The model gave ${all}. ${shown} ${shown === 1 ? "is" : "are"} shown.`;
}

export function correctedText(count: number): string | null {
  if (count <= 0) return null;
  return count === 1
    ? "1 statement named a page that does not hold its quoted words; the page that does is shown."
    : `${count} statements named a page that does not hold their quoted words; the page that does is shown.`;
}

function dollars(cost: string | number): string {
  const value = Number(cost);
  return Number.isFinite(value) ? `$${value.toFixed(4)}` : "$0.0000";
}

/** The model and what the summary cost: sent to tenant admins, who are this page's only readers. */
export function usageText(usage: { model?: string | null; tokens_in: number; tokens_out: number; cost: string | number; duration_ms?: number | null }): string {
  const parts = [
    usage.model ?? "Model not known",
    `${usage.tokens_in.toLocaleString("en-US")} tokens in`,
    `${usage.tokens_out.toLocaleString("en-US")} tokens out`,
    dollars(usage.cost),
  ];
  if (usage.duration_ms !== null && usage.duration_ms !== undefined) parts.push(`${(usage.duration_ms / 1000).toFixed(1)} s`);
  return parts.join(" · ");
}

export function sourceLabel(page: number, envelopeFile?: number | null): string {
  return envelopeFile ? `Envelope file ${envelopeFile}, page ${page}` : `Page ${page}`;
}

/** In place of a summary whose period is over. */
export function removedText(at: string): string {
  return `This summary was removed on ${timeText(at) || "an unknown day"}, when its period was over. Its counts are kept.`;
}

/** A quote as the page writes it, in quotation marks. Put in as text, never as HTML. */
export function quoted(quote: string): string {
  return `“${quote}”`;
}

const TIME = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });

export function timeText(iso: string | null | undefined): string {
  if (!iso) return "";
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? "" : TIME.format(at);
}

export function runMessage(code: string): string | null {
  const known: Record<string, string> = {
    summary_model_not_selected: TEXT.noModel,
    summary_model_not_available: "The selected summary model cannot be used on this system. Choose another under Settings, Models.",
    summary_too_many_pages: "This document has more pages than one summary reads (120).",
    summary_too_large: "This document has more text than the summary model reads at once.",
    summary_over_cost_cap: "This summary could cost more than the limit for one summary.",
    summary_not_available: "The Envelope summary is not available on this system.",
    summary_not_found: "That summary was not found.",
    document_not_ready: "This document is not ready. A summary is made of a ready document.",
    document_text_unavailable: "The document's text could not be read. Try again.",
  };
  return known[code] ?? null;
}
