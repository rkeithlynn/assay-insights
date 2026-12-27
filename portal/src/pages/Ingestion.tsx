/**
 * Ingestion history (BUILD_SPEC.md section 11). One row per PDF, newest first, 50 per page,
 * server-side sort and filter, CSV export, refreshed every 10 seconds while any row is in
 * progress. Filters: date range (today, 7 days, 30 days, custom), status, batch; the master
 * view adds tenant. A row opens a panel with each pipeline step, its time and any error;
 * tenants also see the forms found and can open the PDF. What people did with the document
 * (opened its PDF, marked it as reviewed) is in an "Activity" table under the steps, never
 * among them (owner, 2026-11-29).
 *
 * The tenant's panel also shows what was read from the PDF (stage 3b), to tenant admins and
 * tenant users alike: each form's fields with page, confidence and what to check; the audit
 * trail's signers and signing events; and the signature line. A sensitive value shows as its
 * last four characters, which is all the API has of it. The master view shows counts only.
 *
 * The table's row is read again when the panel learns something newer about its document,
 * and when the panel closes (owner, 2026-11-29: a row behind an open panel kept its old
 * status and showed no page count).
 *
 * Tenant admins can also (build step 6, second half; owner decisions 3 and 7): select
 * documents and process them again, after a confirmation that says how many are Ready (their
 * AI steps run again, which costs money); mark a document that needs review as reviewed; and
 * attach or replace a document's companion file. Every tenant member sees the companion
 * file's values in the panel. The master view shows none of this.
 *
 * Tenant columns: received, batch, file name, pages, size, companion file, status, forms
 * found, duration, uploaded by. Master columns (`AdminIngestion`): received, tenant, batch
 * ID, document ID, pages, size, companion file, status, forms found, duration; never a file
 * name. Discarded documents are left out unless the status filter asks for them.
 *
 * The tenant's document opens in a pane that slides out from the right (envelope types,
 * slice 1; owner, 2026-12-06), beside the table, not over it: Cloudscape's split panel on
 * the side (`components/SidePane.tsx`). It shows what the dialog showed, in the same order,
 * with the same buttons. Its close button closes the document. While it is open the table
 * beside it shows its key columns only (`BESIDE_THE_PANE`), so that it still fits without
 * scrolling sideways; the viewer's own choice of columns is back when the pane closes.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ContentLayout from "@cloudscape-design/components/content-layout";
import DateRangePicker, { type DateRangePickerProps } from "@cloudscape-design/components/date-range-picker";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import Link from "@cloudscape-design/components/link";
import Multiselect, { type MultiselectProps } from "@cloudscape-design/components/multiselect";
import Pagination from "@cloudscape-design/components/pagination";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SplitPanel from "@cloudscape-design/components/split-panel";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table, { type TableProps } from "@cloudscape-design/components/table";
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import { type Api, call, type DocumentDetail, type DocumentRow, type DocumentStatus, errorFrom } from "../api/client";
import type { paths } from "../api/schema";
import { Confirm, type ConfirmRequest } from "../components/Confirm";
import { SIDE_PANE_PANEL, SidePane, SidePaneContent } from "../components/SidePane";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { putFile, sha256Hex } from "../upload";
import { useLoad } from "../useLoad";
import { rangeOf } from "./Audit";
import { type ColumnChoice, useColumnDisplay } from "./columns";
import { TEXT as ANALYSIS_TEXT } from "./analysisText";
import {
  activityText,
  anyInProgress,
  canReprocess,
  COMPANION_REPLACEABLE,
  companionErrorLines,
  companionFileText,
  type CompanionProblem,
  confidenceText,
  DOCUMENT_STATUS,
  reprocessSummary,
  errorCodeText,
  errorText,
  fieldChecks,
  fieldNotes,
  fieldLabel,
  formPagesText,
  formText,
  foundByText,
  isActivity,
  laterStepsPending,
  EMBED_STEP,
  needsReviewCodes,
  MASKED_NOTE,
  maskedText,
  pageRuns,
  platformText,
  signerStampMarks,
  signingSourceLines,
  stampChecks,
  stampNotes,
  resultText,
  noteLines,
  reviewLines,
  rowIsStale,
  signatureText,
  signatureWhyText,
  stepCountsText,
  type StepSummary,
  formatBytes,
  formatDuration,
  formatShortTime,
  OVER_PAGE_LIMIT,
  pageLimitFacts,
  pageLimitText,
  STATUS_OPTIONS,
  stepText,
  ANY_REASON,
  NEEDS_REVIEW,
  NO_REVIEW_COUNTS,
  REASON_OPTIONS,
  REVIEW_CHECK_TEXT,
  REVIEW_REFUSED_TEXT,
  type ReviewCounts,
  reviewOutcome,
  reviewOutcomeIsMixed,
  reviewOutcomeLines,
  type ReviewPlan,
  reviewPlan,
  reviewPlanLines,
  reviewReasonLine,
  reviewTitle,
  textPagesText,
  type TextPages,
} from "./ingestionFormat";
import { EnvelopeTypeSection } from "./EnvelopeTypeSection";

export const PAGE_SIZE = 50;
export const REFRESH_MS = 10_000;
// While a companion file is waiting for its scan, the panel looks again this often.
export const COMPANION_POLL_MS = 5_000;
const ONE_LINE = { whiteSpace: "nowrap" } as const;
// A file name (often one long hyphenated token) may break anywhere, so it never widens its
// column; other names break between words, and inside one only if it cannot fit.
const WRAP_NAME = { overflowWrap: "anywhere" } as const;
const WRAP_WORDS = { overflowWrap: "break-word" } as const;
// A row's mark is a short sentence: it wraps between its words and never inside one (owner,
// 2026-12-02). A status indicator's own text may break anywhere, so the mark's words are set
// apart from it.
const WRAP_BETWEEN_WORDS = { overflowWrap: "normal", wordBreak: "normal" } as const;
// The history's File name column (owner, 2026-11-25): at least this wide, one line, and a
// long name cut with an ellipsis. The full name is the cell's tooltip and the panel's title.
// The width grows a little with the window. It cannot grow far: the page's content stops at
// about 1280 px however wide the window is, and a wide window also shows Size and Duration.
export const FILE_NAME_MIN_WIDTH = 200;
// A form's fields: the "To check / Notes" column holds its longest mark ("Not in the page's
// text layer") on one line.
export const CHECK_MIN_WIDTH = 230;
// The same for the marks of a stamp and of a signer held to the stamps: their longest check
// ("Not among the audit trail's signers") on one line. A longer note breaks between words.
export const STAMP_MARK_MIN_WIDTH = 300;
const FILE_NAME = {
  display: "inline-block",
  verticalAlign: "bottom",
  maxWidth: `clamp(${FILE_NAME_MIN_WIDTH - 40}px, 14vw, 240px)`,
  overflow: "hidden",
  textOverflow: "ellipsis",
  whiteSpace: "nowrap",
} as const;

export const DEFAULT_RANGE: DateRangePickerProps.RelativeOption = {
  type: "relative",
  amount: 7,
  unit: "day",
  key: "previous-7-days",
};
// The Received filter (owner, 2026-12-07). "This month" and "Year to date" start at the
// first of the month and the first of January in the viewer's own time zone
// (`receivedRangeOf`); the others count back from now.
export const THIS_MONTH = "this-month";
export const YEAR_TO_DATE = "year-to-date";
// What the Received filter, and Billing's Time range, open with (owner, 2026-12-08).
export const LAST_24_HOURS: DateRangePickerProps.RelativeOption = {
  key: "last-24-hours",
  amount: 24,
  unit: "hour",
  type: "relative",
};
// What Contract Analysis's document picker opens with (owner, 2026-12-27): a year back from
// now, by the calendar (`receivedRangeOf`). No history offers it: each passes its own options.
export const LAST_12_MONTHS: DateRangePickerProps.RelativeOption = {
  key: "previous-12-months",
  amount: 12,
  unit: "month",
  type: "relative",
};
export const RELATIVE_OPTIONS: DateRangePickerProps.RelativeOption[] = [
  { key: "last-30-minutes", amount: 30, unit: "minute", type: "relative" },
  { key: "last-hour", amount: 1, unit: "hour", type: "relative" },
  LAST_24_HOURS,
  DEFAULT_RANGE,
  { key: THIS_MONTH, amount: 1, unit: "month", type: "relative" },
  { key: YEAR_TO_DATE, amount: 1, unit: "year", type: "relative" },
];

const RANGE_LABELS: Record<string, string> = {
  "last-30-minutes": "Last 30 minutes",
  "last-hour": "Last hour",
  "last-24-hours": "Last 24 hours",
  "previous-7-days": "Last 7 days",
  [THIS_MONTH]: "This month",
  [YEAR_TO_DATE]: "Year to date",
  "previous-12-months": "Last 12 months",
};

// The Received filter opens with "Last 24 hours" chosen, and nothing is asked for until
// Apply (owner, 2026-12-07 and 2026-12-08): the viewer confirms or changes how far back to look.
export const CHOOSE_RANGE = "Confirm or change the time range for Received, then select Apply.";
export const RANGE_NEEDED = "Choose a time range.";

export const i18n: DateRangePickerProps.I18nStrings = {
  formatRelativeRange: (range) => RANGE_LABELS[range.key ?? ""] ?? `Last ${range.amount} ${range.unit}s`,
};

/** The API's `from` and `to` for the Received filter. "This month" and "Year to date" begin
 * at local midnight on the first of the month and of January; everything else as Audit
 * history reads a range. */
export function receivedRangeOf(value: DateRangePickerProps.Value | null, now = new Date()): { from?: string; to?: string } {
  if (value?.type === "relative" && (value.key === THIS_MONTH || value.key === YEAR_TO_DATE)) {
    const start = value.key === THIS_MONTH ? new Date(now.getFullYear(), now.getMonth(), 1) : new Date(now.getFullYear(), 0, 1);
    return { from: start.toISOString(), to: now.toISOString() };
  }
  if (value?.type === "relative" && value.key === LAST_12_MONTHS.key) {
    // The same day and time a year earlier: 365 or 366 days, inside what the API allows.
    const start = new Date(now);
    start.setFullYear(now.getFullYear() - 1);
    return { from: start.toISOString(), to: now.toISOString() };
  }
  return rangeOf(value, now);
}

/** A companion upload's problems, one line each, in the words the Upload screen uses. */
export function CompanionProblems({ errors }: { errors: CompanionProblem[] }) {
  if (errors.length === 0) return <>-</>;
  return (
    <>
      {companionErrorLines(errors).map((line, i) => (
        <div key={i} style={WRAP_WORDS}>
          {line}
        </div>
      ))}
    </>
  );
}

export function StatusCell({ status, error }: { status: DocumentStatus; error?: string | null }) {
  const s = DOCUMENT_STATUS[status];
  return (
    <span style={ONE_LINE} title={errorText(error) || undefined}>
      <StatusIndicator type={s.type}>{s.label}</StatusIndicator>
    </span>
  );
}

/** Refresh every 10 seconds while anything shown is still in progress. */
export function useRefreshWhile(active: boolean, reload: () => Promise<void>) {
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => void reload(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [active, reload]);
}

/** Download a CSV answer of `fetch` (the API sets the file name). */
export async function downloadCsv(fetch: () => Promise<{ data?: unknown; response: Response }>, fallback: string) {
  await downloadText(fetch, fallback, "text/csv");
}

/** Download a text answer of `fetch` as a file of this type (the API sets the file name). */
export async function downloadText(
  fetch: () => Promise<{ data?: unknown; response: Response }>,
  fallback: string,
  type: string,
) {
  const { data: text, response } = await fetch();
  if (!response.ok || typeof text !== "string") throw errorFrom(response.status, null);
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "")?.[1] ?? fallback;
  link.click();
  URL.revokeObjectURL(url);
}

interface StepEvent {
  step: string;
  status: string;
  at: string;
  error_code: string | null;
  // The master view only: a failed step's error type.
  error_type?: string | null;
  // The master view only: the signature check's reason code (the Signers step).
  signature_why?: string | null;
  // The tenant view, for tenant admins only (the API leaves it out for tenant users): who
  // opened the PDF, or who marked the document as reviewed.
  viewer?: string | null;
  // The tenant view: which run of the pipeline ("Process again" starts a new one).
  attempt?: number;
  // Both views, on the Text step's result: its page counts.
  text_pages?: TextPages | null;
  // Both views, on an inspection that rejected the document for its page count: the limit.
  page_limit?: number | null;
  // Steps 6 to 8 (stage 3b). The tenant view: counts, the reasons for review as codes, and
  // whether the text was reused. The master view: counts only.
  summary?: StepSummary | null;
  counts?: StepSummary | null;
}

/** The limit the document's latest rejection for its page count held it to, if it has one. */
export function rejectedAtLimit(events: StepEvent[]): number | null {
  const rejections = events.filter((e) => e.error_code === OVER_PAGE_LIMIT && e.page_limit);
  return rejections[rejections.length - 1]?.page_limit ?? null;
}

/** What the confirmation says before documents are processed again. */
export function reprocessBody(statuses: string[]): ReactNode {
  const { count, ready } = reprocessSummary(statuses);
  return (
    <SpaceBetween size="s">
      <Box>
        {count === 1 ? "This document" : `These ${count} documents`} will go through every processing step again.
        The results they have now stay in place until the new ones are complete.
      </Box>
      {ready > 0 && (
        <Alert type="warning">
          {ready === 1 ? "1 document is" : `${ready} documents are`} Ready. Processing a Ready document again runs
          the AI steps again, which costs money.
          <Box display="block" data-testid="reprocess-out-of-search">
            {ready === 1 ? "It" : "Each"} will be out of search until processing finishes.
          </Box>
        </Alert>
      )}
    </SpaceBetween>
  );
}

export interface ReprocessOutcome {
  started: number;
  refused: { name: string; reason: string }[];
}

/** Ask for each document in turn; one refusal does not stop the rest. */
export async function reprocessAll(api: Api, documents: { id: string; file_name: string }[]): Promise<ReprocessOutcome> {
  const outcome: ReprocessOutcome = { started: 0, refused: [] };
  for (const d of documents) {
    try {
      await call(api.POST("/api/documents/{document_id}/reprocess", { params: { path: { document_id: d.id } } }));
      outcome.started += 1;
    } catch (caught) {
      outcome.refused.push({ name: d.file_name, reason: messageFor(caught) });
    }
  }
  return outcome;
}

export function ReprocessResult({ outcome, onDismiss }: { outcome: ReprocessOutcome; onDismiss: () => void }) {
  return (
    <Alert type={outcome.refused.length ? "warning" : "success"} dismissible onDismiss={onDismiss}>
      {outcome.started === 1 ? "1 document was" : `${outcome.started} documents were`} queued to be processed again.
      {outcome.refused.length > 0 && (
        <ul>
          {outcome.refused.map((r) => (
            <li key={r.name}>
              <span style={WRAP_NAME}>{r.name}</span>: {r.reason}
            </li>
          ))}
        </ul>
      )}
    </Alert>
  );
}

/** What the confirmation says before several documents are marked as reviewed (owner,
 * 2026-12-03): how many will be marked, how many are skipped, each reason involved with its
 * count in the panel's words, and by name the documents that are never marked here. */
export function reviewBody(plan: ReviewPlan): ReactNode {
  return (
    <SpaceBetween size="s">
      {reviewPlanLines(plan).map((line) => (
        <Box key={line} data-testid="review-plan-line">
          {line}
        </Box>
      ))}
      {plan.reasons.length > 0 && (
        <div>
          <Box variant="awsui-key-label">Why they need review</Box>
          <ul data-testid="review-plan-reasons">
            {plan.reasons.map((reason) => (
              <li key={reason.code}>{reviewReasonLine(reason)}</li>
            ))}
          </ul>
        </div>
      )}
      {plan.refused.length > 0 && (
        <Alert type="warning">
          {REVIEW_REFUSED_TEXT}
          <ul data-testid="review-plan-refused">
            {plan.refused.map((name) => (
              <li key={name}>
                <span style={WRAP_NAME}>{name}</span>
              </li>
            ))}
          </ul>
        </Alert>
      )}
      {plan.mark.length > 0 && <Box color="text-body-secondary">{REVIEW_CHECK_TEXT}</Box>}
    </SpaceBetween>
  );
}

/** Ask the API to mark the plan's documents, each with the attempt its row showed. One
 * request and one transaction. With nothing to send, nothing is sent. */
export async function markReviewed(api: Api, plan: ReviewPlan): Promise<ReviewCounts> {
  if (plan.mark.length === 0) return reviewOutcome(NO_REVIEW_COUNTS, plan);
  const answer = await call(api.POST("/api/documents/reviewed", { body: { documents: plan.mark } }));
  return reviewOutcome(answer.counts, plan);
}

export function ReviewResult({ counts, onDismiss }: { counts: ReviewCounts; onDismiss: () => void }) {
  return (
    <Alert type={reviewOutcomeIsMixed(counts) ? "warning" : "success"} dismissible onDismiss={onDismiss}>
      {reviewOutcomeLines(counts).map((line) => (
        <Box key={line} data-testid="review-result-line">
          {line}
        </Box>
      ))}
    </Alert>
  );
}

/** A step's result in plain words, with what the step did in numbers. */
export function resultLine(e: StepEvent, forMaster = false): string {
  const words = resultText(e.status);
  const said = [e.step === "viewed" && e.viewer ? `${words} by ${e.viewer}` : words];
  // The Text step says what it did with the pages, the unread count included.
  if (e.step === "text" && e.text_pages) said.push(textPagesText(e.text_pages));
  // Steps 6 to 8 say how many forms, signers and fields; the Text step, that it reused text;
  // the Search index step, how many passages it indexed.
  const counts = stepCountsText(e.step, e.summary ?? e.counts, { forMaster });
  if (counts) said.push(counts);
  return said.join(" \u00b7 ");
}

/** The Result cell: the line above and, for the tenant, the step's reasons for review in
 * plain words (never the stored codes), then its notes. A note describes the document and is
 * nothing to check (owner, 2026-11-30): it says "Note:", and is not drawn as a warning. The
 * master view has the reasons' number in the line, and no words. */
function Result({ event, forMaster }: { event: StepEvent; forMaster: boolean }) {
  const line = resultLine(event, forMaster);
  // The Search index step's list is every reason of the attempt, each already said under the
  // step that found it (and in the panel's "Needs review" notice): it is not said again here.
  const reasons = forMaster || event.step === EMBED_STEP ? [] : reviewLines(event.summary?.review);
  const notes = forMaster ? [] : noteLines(event.summary?.notes);
  if (reasons.length === 0 && notes.length === 0) return <>{line}</>;
  return (
    <>
      {line}
      {reasons.map((reason) => (
        <Box key={reason} display="block" fontSize="body-s" color="text-status-warning">
          To check: {reason}.
        </Box>
      ))}
      {notes.map((note) => (
        <Box key={note} display="block" fontSize="body-s" color="text-body-secondary" data-testid="step-note">
          Note: {note}.
        </Box>
      ))}
    </>
  );
}

/**
 * Why a document needs review (stage 4b): every reason its latest attempt recorded, in plain
 * words, never the stored codes; and what happens next. A document that needs review is in the
 * search index but is left out of search until a tenant admin marks it as reviewed.
 */
export function NeedsReview({ events, canAct }: { events: StepEvent[]; canAct: boolean }) {
  const reasons = reviewLines(needsReviewCodes(events));
  return (
    <div data-testid="needs-review">
      <Alert type="warning" header="This document needs review">
        {reasons.length > 0 ? (
          <ul>
            {reasons.map((reason) => (
              <li key={reason}>{reason}.</li>
            ))}
          </ul>
        ) : (
          <Box>Something in this document should be checked. Its pipeline steps below say what.</Box>
        )}
        <Box>
          It is left out of search until it is marked as reviewed.{" "}
          {canAct
            ? "Check it against the PDF, then choose Mark as reviewed."
            : "A tenant admin can mark it as reviewed once it has been checked."}
        </Box>
      </Alert>
    </div>
  );
}

/** A document's pipeline steps. `showCodes` (master admins only) adds each error's code and
 * error type under its plain words; tenant users see the plain words alone. */
export function Steps({
  events,
  documentStatus,
  showCodes = false,
  pageCount = null,
}: {
  events: StepEvent[];
  documentStatus: string;
  showCodes?: boolean;
  /** The document's page count: a rejection for its page count says it beside the limit. */
  pageCount?: number | null;
}) {
  // What people did (opened the PDF, marked it as reviewed) is not a step of the pipeline: it
  // has its own table below, and nothing about the pipeline is worked out from it.
  const steps = events.filter((e) => !isActivity(e.step));
  const activity = events.filter((e) => isActivity(e.step));
  // Once a document has been processed again, each step says which attempt it belongs to,
  // and only the latest attempt's steps decide the note below.
  const latest = Math.max(1, ...steps.map((e) => e.attempt ?? 1));
  const current = steps.filter((e) => (e.attempt ?? 1) === latest);
  return (
    <SpaceBetween size="s">
      <div data-testid="pipeline-steps">
        <Table
          variant="embedded"
          items={steps}
          wrapLines
          header={<Header variant="h3">Pipeline steps</Header>}
          empty={<Box textAlign="center">No steps yet.</Box>}
          columnDefinitions={[
            ...(latest > 1 ? [{ id: "attempt", header: "Attempt", cell: (e: StepEvent) => e.attempt ?? 1 }] : []),
            { id: "step", header: "Step", cell: (e) => stepText(e.step) },
            { id: "status", header: "Result", cell: (e) => <Result event={e} forMaster={showCodes} /> },
          { id: "at", header: "Time", cell: (e) => <span style={ONE_LINE}>{new Date(e.at).toLocaleString()}</span> },
          {
            id: "error",
            header: "Error",
            cell: (e) => {
              // A rejection for the page count says both numbers: with what to do about it for
              // the tenant, and as plain facts for a master role.
              const overLimit = e.error_code === OVER_PAGE_LIMIT && e.page_limit;
              const words = overLimit
                ? (showCodes ? pageLimitFacts : pageLimitText)(pageCount, e.page_limit)
                : errorText(e.error_code) || "-";
              // A master role also sees the signature check's reason, as its code.
              const codes = showCodes
                ? [
                    errorCodeText(e.error_code, e.error_type),
                    e.signature_why ? `signature check · ${e.signature_why}` : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")
                : "";
              return codes ? (
                <>
                  {words}
                  <Box variant="code" display="block" fontSize="body-s">
                    {codes}
                  </Box>
                </>
              ) : (
                words
              );
            },
          },
        ]}
        />
      </div>
      {laterStepsPending(documentStatus, current) && (
        <Alert type="info" data-testid="resting-at-processing">
          This document was last processed before the search index was added, so it never got a final status and
          still shows as Processing. A tenant admin can choose Process again to finish it.
        </Alert>
      )}
      {activity.length > 0 && (
        <div data-testid="activity">
          <Table
            variant="embedded"
            items={activity}
            wrapLines
            header={<Header variant="h3">Activity</Header>}
            columnDefinitions={[
              { id: "what", header: "What happened", cell: (e) => <span style={WRAP_NAME}>{activityText(e)}</span> },
              { id: "at", header: "Time", cell: (e) => <span style={ONE_LINE}>{new Date(e.at).toLocaleString()}</span> },
            ]}
          />
        </div>
      )}
    </SpaceBetween>
  );
}

interface Filters {
  range: DateRangePickerProps.Value | null;
  statuses: string[];
  batchId: string;
  // Documents that need review for this reason (a code); empty for any.
  reason: string;
  // Documents of this envelope type (its ID), or "none" for those with none; empty for any.
  envelopeType: string;
}

/** The envelope type filter's value for documents that have no type. */
export const NO_ENVELOPE_TYPE = "none";

// Size and Duration are hidden by default on narrower windows, and Companion file at every
// width (each is in the row's panel, and Preferences shows any of them). Companion file
// joined them on 2026-11-25: with the selection checkboxes, the File name column had no room
// left, at 1280 px or at 1800.
export const TENANT_COLUMNS: ColumnChoice[] = [
  { id: "received", label: "Received" },
  { id: "batch", label: "Batch" },
  { id: "file_name", label: "File name", alwaysVisible: true },
  { id: "pages", label: "Pages" },
  { id: "size", label: "Size", hiddenWhenNarrow: true },
  { id: "companion", label: "Companion file", hiddenByDefault: true },
  { id: "status", label: "Status" },
  { id: "forms", label: "Forms found" },
  // Hidden unless Preferences shows it (owner, 2026-12-22): it is in the row's pane.
  { id: "envelope_type", label: "Envelope type", hiddenByDefault: true },
  { id: "duration", label: "Duration", hiddenWhenNarrow: true },
  { id: "uploaded_by", label: "Uploaded by" },
];

/** The columns the table keeps while a document's pane is open beside it. */
export const BESIDE_THE_PANE: readonly string[] = ["file_name", "status"];

/** The label of the pane's close button. */
export const PANE_CLOSE_LABEL = "Close document";

type Sort = NonNullable<NonNullable<paths["/api/documents"]["get"]["parameters"]["query"]>["sort"]>;

function query(filters: Filters, sort: Sort, page: number) {
  const { from, to } = receivedRangeOf(filters.range);
  return {
    from,
    to,
    status: filters.statuses.length ? (filters.statuses as DocumentStatus[]) : undefined,
    batch_id: filters.batchId || undefined,
    reason: filters.reason || undefined,
    envelope_type: filters.envelopeType || undefined,
    sort,
    page,
    page_size: PAGE_SIZE,
  };
}

/** The companion file's values (step 9), as the tenant's own data. */
export function CompanionValues({ companion }: { companion: NonNullable<DocumentDetail["companion"]> }) {
  const text = (value: string | number | null | undefined) => (value === null || value === undefined || value === "" ? "-" : value);
  return (
    <SpaceBetween size="s">
      <Header variant="h3" description="From the companion file, kept beside what is read from the PDF.">
        Companion file values
      </Header>
      <KeyValuePairs
        columns={3}
        items={[
          { label: "Application ID", value: <span style={WRAP_NAME}>{text(companion.application_ref)}</span> },
          { label: "Loan number", value: <span style={WRAP_NAME}>{text(companion.loan_number)}</span> },
          { label: "Cosigner", value: <span style={WRAP_WORDS}>{text(companion.cosigner_name)}</span> },
          { label: "Package created", value: text(companion.package_created_on) },
          { label: "Package completed", value: text(companion.package_completed_on) },
          { label: "Loan term (months)", value: text(companion.loan_term_months) },
          { label: "Maturity date", value: text(companion.loan_maturity_date) },
          { label: "Interest rate (%)", value: text(companion.loan_interest_rate) },
        ]}
      />
      {companion.signers.length > 0 && (
        <Table
          variant="embedded"
          items={companion.signers}
          wrapLines
          header={<Header variant="h3">Signers</Header>}
          columnDefinitions={[
            { id: "name", header: "Name", cell: (s) => <span style={WRAP_WORDS}>{text(s.name)}</span> },
            { id: "email", header: "Email", cell: (s) => <span style={WRAP_NAME}>{text(s.email)}</span> },
            { id: "phone", header: "Phone", cell: (s) => text(s.phone) },
            { id: "location", header: "Location", cell: (s) => <span style={WRAP_WORDS}>{text(s.location)}</span> },
          ]}
        />
      )}
      {companion.labels.length > 0 && (
        <Table
          variant="embedded"
          items={companion.labels}
          wrapLines
          header={<Header variant="h3">Other values</Header>}
          columnDefinitions={[
            { id: "key", header: "Key", cell: (l) => <span style={WRAP_NAME}>{l.key}</span> },
            { id: "value", header: "Value", cell: (l) => <span style={WRAP_NAME}>{String(l.value)}</span> },
          ]}
        />
      )}
    </SpaceBetween>
  );
}

type DetailPart = DocumentDetail["parts"][number];
type DetailField = NonNullable<DocumentDetail["fields"]>[number];
type DetailSigner = NonNullable<DocumentDetail["signers"]>[number];
type DetailSigningEvent = NonNullable<DocumentDetail["signing_events"]>[number];
type DetailStamp = NonNullable<DocumentDetail["stamps"]>[number];

// What the panel reads of a document's stage 3b content. The API always sends these; an
// answer without them (an older API, for the minutes a deploy takes) shows as none found.
interface FormsContent {
  parts: DetailPart[];
  fields?: DetailField[];
  low_confidence_below?: number | null;
}
interface SigningContent {
  // The document's forms: whether one of them is an e-signature audit trail.
  parts?: DetailPart[];
  signers?: DetailSigner[];
  signing_events?: DetailSigningEvent[];
  signature?: DocumentDetail["signature"];
  // The signature stamps on the pages, and which sources were found (an answer without
  // them, from an older API, says nothing about either).
  stamps?: DetailStamp[];
  signing_sources?: DocumentDetail["signing_sources"];
}

/** One form's fields: what was read, where, how surely, and what to check about it. */
function FormFields({ part, fields, threshold }: { part: DetailPart; fields: DetailField[]; threshold: number | null }) {
  return (
    <Table
      variant="embedded"
      items={fields}
      wrapLines
      header={
        <Header
          variant="h3"
          counter={fields.length ? `(${fields.length})` : undefined}
          description={`${formPagesText(part)} \u00b7 ${foundByText(part)}`}
        >
          {formText(part.form_type)}
        </Header>
      }
      empty={<Box textAlign="center">No values were read from this form.</Box>}
      footer={
        fields.some((f) => f.masked) ? (
          <Box fontSize="body-s" color="text-body-secondary">
            {MASKED_NOTE}
          </Box>
        ) : undefined
      }
      columnDefinitions={[
        {
          id: "field",
          header: "Field",
          cell: (f) => {
            const { label, kind } = fieldLabel(f.field);
            return (
              <span style={WRAP_WORDS}>
                <span>{label}</span>
                {kind && (
                  <Box display="block" fontSize="body-s" color="text-body-secondary">
                    {kind}
                  </Box>
                )}
              </span>
            );
          },
        },
        {
          id: "value",
          header: "Value",
          // A value may be one long token: it breaks anywhere, and never widens the table.
          cell: (f) => <span style={WRAP_NAME}>{f.masked ? maskedText(f.value) : (f.value ?? "-")}</span>,
        },
        { id: "page", header: "Page", cell: (f) => f.page ?? "-" },
        { id: "confidence", header: "Confidence", cell: (f) => confidenceText(f.confidence) },
        {
          id: "check",
          header: "To check / Notes",
          // Two kinds, kept apart (owner, 2026-11-30). What a person should look at is only
          // a value that was not found on its page: a warning, first. Notes describe the
          // value and are nothing to check: a group of their own under it, drawn as
          // information and never as a warning. (A column each was tried: six columns do not
          // fit the panel.) Wide enough for the longest mark on one line: a mark must not
          // break inside a word.
          minWidth: CHECK_MIN_WIDTH,
          cell: (f) => {
            const checks = fieldChecks(f);
            const notes = fieldNotes(f, threshold);
            if (checks.length === 0 && notes.length === 0) return "-";
            return (
              <>
                {checks.length > 0 && (
                  <div data-testid="field-checks">
                    {checks.map((check) => (
                      <div key={check} style={ONE_LINE}>
                        <StatusIndicator type="warning">{check}</StatusIndicator>
                      </div>
                    ))}
                  </div>
                )}
                {notes.length > 0 && (
                  <div data-testid="field-notes">
                    {notes.map((note) => (
                      <div key={note} style={ONE_LINE}>
                        <StatusIndicator type="info">{note}</StatusIndicator>
                      </div>
                    ))}
                  </div>
                )}
              </>
            );
          },
        },
      ]}
    />
  );
}

/** The forms the document was split into, each with its fields (the tenant's own data). */
export function FormsFound({ detail }: { detail: FormsContent }) {
  const fields = detail.fields ?? [];
  return (
    <SpaceBetween size="s">
      <Header variant="h3" description="Read from the PDF. Check a value against the PDF before relying on it.">
        Forms found
      </Header>
      {detail.parts.length === 0 ? (
        <Box textAlign="center">No forms found yet.</Box>
      ) : (
        detail.parts.map((part, index) => (
          <FormFields
            key={`${part.start_page}-${part.end_page}-${index}`}
            part={part}
            fields={fields.filter((f) => f.part === index)}
            threshold={detail.low_confidence_below ?? null}
          />
        ))
      )}
    </SpaceBetween>
  );
}

function signerName(signers: DetailSigner[], index: number | null | undefined): string {
  if (index === null || index === undefined) return "-";
  const signer = signers[index];
  return signer?.name ?? signer?.email ?? `Signer ${index + 1}`;
}

/** A row's marks, as the fields' table draws them: what to check as a warning, first, then
 * its notes as information. A mark wraps between words, never inside one
 * (`WRAP_BETWEEN_WORDS`), and its column has room for a few words a line
 * (`STAMP_MARK_MIN_WIDTH`). */
function Marks({ checks, notes }: { checks: string[]; notes: string[] }) {
  if (checks.length === 0 && notes.length === 0) return <>-</>;
  return (
    <>
      {checks.map((mark) => (
        <div key={mark} data-testid="row-mark">
          <StatusIndicator type="warning">
            <span style={WRAP_BETWEEN_WORDS}>{mark}</span>
          </StatusIndicator>
        </div>
      ))}
      {notes.map((mark) => (
        <div key={mark} data-testid="row-mark">
          <StatusIndicator type="info">
            <span style={WRAP_BETWEEN_WORDS}>{mark}</span>
          </StatusIndicator>
        </div>
      ))}
    </>
  );
}

/**
 * What the PDF itself says about its signing: which sources were found (its e-signature audit
 * trail, the signature stamps on its pages), the tables of each, and the signature line. Kept
 * apart from the companion file's signers, which the tenant supplied. Nothing shows for a
 * document that has none of it.
 *
 * The sources are always said, each as found, not found, or not read when the document was
 * processed (owner, 2026-12-01): "0 signers" must not read as "nobody signed". A stamp is what
 * the page shows, never a signer.
 */
export function Signing({ detail }: { detail: SigningContent }) {
  const signers = detail.signers ?? [];
  const events = detail.signing_events ?? [];
  const stamps = detail.stamps ?? [];
  const line = signatureText(detail.signature);
  // Why it could not be checked, in words (owner, 2026-12-03).
  const why = line ? signatureWhyText(detail.signature) : null;
  const sources = signingSourceLines(detail.signing_sources, stamps);
  if (signers.length === 0 && events.length === 0 && stamps.length === 0 && !line && sources.length === 0) return null;
  const text = (value: string | null | undefined) => (value ? value : "-");
  const time = (value: string | null | undefined) => (value ? new Date(value).toLocaleString() : "-");
  const signerMarked = signers.some((s) => s.stamp || s.stamp_time_differs);
  return (
    <SpaceBetween size="s">
      <Header
        variant="h3"
        description="Read from the PDF itself: its e-signature audit trail and the signature stamps on its pages. Not from the companion file."
      >
        Signing
      </Header>
      {sources.length > 0 && (
        <div data-testid="signing-sources">
          {sources.map((said) => (
            <Box key={said}>{said}</Box>
          ))}
        </div>
      )}
      {line && <Box data-testid="signature-line">{line}</Box>}
      {why && (
        <Box data-testid="signature-why" color="text-body-secondary">
          {why}
        </Box>
      )}
      {signers.length > 0 && (
        <Table
          variant="embedded"
          items={signers}
          wrapLines
          header={<Header variant="h3">Signers in the audit trail</Header>}
          columnDefinitions={[
            { id: "name", header: "Name", cell: (s) => <span style={WRAP_WORDS}>{text(s.name)}</span> },
            { id: "email", header: "Email", cell: (s) => <span style={WRAP_NAME}>{text(s.email)}</span> },
            { id: "signed", header: "Signed", cell: (s) => time(s.signed_at) },
            // Only when the pages' stamps were held to the audit trail.
            ...(signerMarked
              ? [
                  {
                    id: "stamps",
                    header: "To check / Notes",
                    minWidth: STAMP_MARK_MIN_WIDTH,
                    cell: (s: DetailSigner) => <Marks {...signerStampMarks(s)} />,
                  },
                ]
              : []),
          ]}
        />
      )}
      {events.length > 0 && (
        <Table
          variant="embedded"
          items={events}
          wrapLines
          header={<Header variant="h3">Signing events</Header>}
          columnDefinitions={[
            { id: "time", header: "Time", cell: (e: DetailSigningEvent) => time(e.occurred_at) },
            { id: "signer", header: "Signer", cell: (e) => <span style={WRAP_WORDS}>{signerName(signers, e.signer)}</span> },
            { id: "event", header: "Event", cell: (e) => <span style={WRAP_WORDS}>{e.event}</span> },
            { id: "ip", header: "IP address", cell: (e) => <span style={WRAP_NAME}>{text(e.ip_address)}</span> },
            { id: "auth", header: "Authentication", cell: (e) => <span style={WRAP_WORDS}>{text(e.auth_method)}</span> },
          ]}
        />
      )}
      {stamps.length > 0 && (
        <Table
          variant="embedded"
          items={stamps}
          wrapLines
          header={
            <Header
              variant="h3"
              description="What the pages show. A stamp is text on a page: it does not show who signed."
            >
              Signature stamps on the pages
            </Header>
          }
          columnDefinitions={[
            { id: "name", header: "Name", cell: (s: DetailStamp) => <span style={WRAP_WORDS}>{s.name}</span> },
            {
              id: "time",
              header: "Time, as the page writes it",
              cell: (s) => <span style={WRAP_WORDS}>{s.time_written}</span>,
            },
            { id: "pages", header: "Pages", cell: (s) => pageRuns(s.pages) },
            { id: "platform", header: "Platform", cell: (s) => <span style={WRAP_WORDS}>{platformText(s.platform)}</span> },
            {
              id: "marks",
              header: "To check / Notes",
              minWidth: STAMP_MARK_MIN_WIDTH,
              cell: (s) => <Marks checks={stampChecks(s)} notes={stampNotes(s, detail.signing_sources)} />,
            },
          ]}
        />
      )}
    </SpaceBetween>
  );
}

function DocumentPanel({
  id,
  canAct,
  onDismiss,
  onChanged,
  onLearned,
}: {
  id: string | null;
  // A tenant admin: process again, mark as reviewed, attach or replace the companion file.
  canAct: boolean;
  onDismiss: () => void;
  onChanged: () => void;
  // Called with every detail the panel loads, so the table behind it can catch up.
  onLearned?: (detail: DocumentDetail) => void;
}) {
  const { api } = useSession();
  const navigate = useNavigate();
  // What was loaded, and for which document: a panel opened on another document shows nothing
  // until its own detail arrives.
  const [loaded, setLoaded] = useState<{ id: string; detail?: DocumentDetail; error?: string } | null>(null);
  // A confirmation, or an action's error, belongs to the document it was raised for (owner,
  // 2026-12-03): the panel stays mounted from one document to the next, and "Queued to be
  // processed again" for one document showed on the next one opened. Each is kept with its
  // document's ID and shown on that document only. The setters below take the ID from the
  // render the action started in, so an answer that arrives after the panel has moved on
  // is still filed under the document it is about.
  const [raisedError, setRaisedError] = useState<{ id: string; text: string } | null>(null);
  const [raisedNotice, setRaisedNotice] = useState<{ id: string; text: string } | null>(null);
  const linkError = raisedError && raisedError.id === id ? raisedError.text : null;
  const notice = raisedNotice && raisedNotice.id === id ? raisedNotice.text : null;
  const setLinkError = (text: string | null) => setRaisedError(text === null || !id ? null : { id, text });
  const setNotice = (text: string | null) => setRaisedNotice(text === null || !id ? null : { id, text });
  // Closing the pane closes the document: what was raised for it goes (the dialog's dismiss
  // did this). Set during render when the document goes, as React advises for state that
  // follows a prop.
  const [shownFor, setShownFor] = useState(id);
  if (shownFor !== id) {
    setShownFor(id);
    if (id === null) {
      setRaisedError(null);
      setRaisedNotice(null);
    }
  }
  const [opening, setOpening] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const fetchDetail = useCallback(
    (documentId: string) =>
      call(api.GET("/api/documents/{document_id}", { params: { path: { document_id: documentId } } })).then(
        (detail) => ({ id: documentId, detail }),
        (caught: unknown) => ({ id: documentId, error: messageFor(caught) }),
      ),
    [api],
  );
  // The latest `onLearned`, without making the loads below depend on it: the table's data
  // changes when it catches up, and that must not load the detail again.
  const learned = useRef(onLearned);
  useEffect(() => {
    learned.current = onLearned;
  }, [onLearned]);
  const keep = useCallback((next: { id: string; detail?: DocumentDetail; error?: string }) => {
    setLoaded(next);
    if (next.detail) learned.current?.(next.detail);
  }, []);
  useEffect(() => {
    if (!id) return;
    void fetchDetail(id).then(keep);
  }, [fetchDetail, id, keep]);
  const load = useCallback(async () => {
    if (id) keep(await fetchDetail(id));
  }, [fetchDetail, id, keep]);
  const current = loaded?.id === id ? loaded : null;
  const detail = current?.detail ?? null;
  const error = current?.error ?? linkError;
  const setError = setLinkError;
  // A companion file on its way: look again until its scan has decided.
  const waiting = detail?.companion_files.some((f) => f.status === "registered") ?? false;
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => void load(), COMPANION_POLL_MS);
    return () => window.clearInterval(timer);
  }, [waiting, load]);

  /** Run one of the admin's actions, then show what the document looks like now. */
  const act = async (run: () => Promise<string>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(await run());
      await load();
      onChanged();
    } catch (caught) {
      setError(caught instanceof Error && !("code" in caught) ? caught.message : messageFor(caught));
    } finally {
      setBusy(false);
    }
  };

  const processAgain = () => {
    if (!detail) return;
    setConfirm({
      title: "Process this document again?",
      body: reprocessBody([detail.status]),
      action: "Process again",
      run: () =>
        act(async () => {
          const started = await call(api.POST("/api/documents/{document_id}/reprocess", { params: { path: { document_id: detail.id } } }));
          return `Queued to be processed again (attempt ${started.attempt}).`;
        }),
    });
  };

  const markReviewed = () =>
    act(async () => {
      if (!detail) return "";
      await call(api.POST("/api/documents/{document_id}/reviewed", { params: { path: { document_id: detail.id } } }));
      return "Marked as reviewed. The document is Ready.";
    });

  const attachCompanion = (file: File) =>
    act(async () => {
      if (!detail) return "";
      const registered = await call(
        api.POST("/api/documents/{document_id}/companion", {
          params: { path: { document_id: detail.id } },
          body: { name: file.name, size_bytes: file.size, sha256: await sha256Hex(file) },
        }),
      );
      try {
        await putFile(registered.upload, file, () => undefined);
      } catch {
        throw new Error("The file could not be uploaded. Try again in a few minutes.");
      }
      return "Uploaded. It is scanned and checked first; its values replace the current ones once it is accepted.";
    });

  const openPdf = async () => {
    if (!id) return;
    setOpening(true);
    try {
      const link = await call(api.GET("/api/documents/{document_id}/pdf-url", { params: { path: { document_id: id } } }));
      window.open(link.url, "_blank", "noopener,noreferrer");
    } catch (caught) {
      setError(messageFor(caught));
    } finally {
      setOpening(false);
    }
  };

  // Everything this panel shows, as one JSON file (owner, 2026-12-03): for checking how a
  // document was processed. Tenant admins only, for now. The API builds it and audits the
  // download.
  const downloadDiagnostic = async () => {
    if (!id) return;
    setDownloading(true);
    try {
      await downloadText(
        () => api.GET("/api/documents/{document_id}/diagnostic", { params: { path: { document_id: id } }, parseAs: "text" }),
        `assay-diagnostic-${id}.json`,
        "application/json",
      );
    } catch (caught) {
      setError(messageFor(caught));
    } finally {
      setDownloading(false);
    }
  };

  return (
    <SidePane open={id !== null} onClose={onDismiss}>
      <SplitPanel
        {...SIDE_PANE_PANEL}
        data-testid="document-pane"
        header={detail?.file_name ?? "Document"}
        i18nStrings={{ closeButtonAriaLabel: PANE_CLOSE_LABEL, resizeHandleAriaLabel: "Pane width" }}
      >
        <SidePaneContent>
          <SpaceBetween size="l">
            {error && <Alert type="error">{error}</Alert>}
            {notice && (
              <Alert type="success" dismissible onDismiss={() => setNotice(null)}>
                {notice}
              </Alert>
            )}
            {!detail && !error && <StatusIndicator type="loading">Loading</StatusIndicator>}
            {detail && (
              <>
                <KeyValuePairs
                  columns={3}
                  items={[
                    { label: "Status", value: <StatusCell status={detail.status} /> },
                    {
                      label: "Problem",
                      value:
                        detail.error_code === OVER_PAGE_LIMIT
                          ? pageLimitText(detail.page_count, rejectedAtLimit(detail.events))
                          : errorText(detail.error_code) || "-",
                    },
                    { label: "Received", value: new Date(detail.received_at).toLocaleString() },
                    { label: "Batch", value: detail.batch_name ?? detail.batch_id },
                    { label: "Uploaded by", value: detail.uploaded_by },
                    { label: "Pages", value: detail.page_count ?? "-" },
                    { label: "Size", value: formatBytes(detail.size_bytes) },
                    { label: "Companion file", value: detail.has_companion ? "Yes" : "No" },
                    // The current attempt's: a document processed again is timed from then.
                    { label: detail.attempt > 1 ? `Duration (attempt ${detail.attempt})` : "Duration", value: formatDuration(detail.duration_seconds) },
                  ]}
                />
                {detail.status === "needs_review" && <NeedsReview events={detail.events} canAct={canAct} />}
                <SpaceBetween direction="horizontal" size="xs">
                  {detail.pdf_available && (
                    <Button iconName="external" iconAlign="right" loading={opening} onClick={() => void openPdf()}>
                      Open PDF
                    </Button>
                  )}
                  {canAct && (
                    <Button iconName="download" loading={downloading} onClick={() => void downloadDiagnostic()}>
                      Download diagnostic file
                    </Button>
                  )}
                  {canAct && canReprocess(detail.status) && (
                    <Button disabled={busy} onClick={processAgain}>
                      Process again
                    </Button>
                  )}
                  {/* Contract Analysis (owner, 2026-12-25): for tenant admins and tenant users, for a
                      ready document only. It opens the page with this document chosen. */}
                  {detail.status === "ready" && (
                    <Button onClick={() => void navigate(`/analysis?document=${detail.id}`)}>{ANALYSIS_TEXT.paneButton}</Button>
                  )}
                  {canAct && detail.status === "needs_review" && (
                    <Button disabled={busy} onClick={() => void markReviewed()}>
                      Mark as reviewed
                    </Button>
                  )}
                  {canAct && COMPANION_REPLACEABLE.includes(detail.status) && (
                    <>
                      <input
                        ref={fileInput}
                        type="file"
                        accept=".json,application/json"
                        hidden
                        aria-label="Companion file"
                        onChange={(event) => {
                          const file = event.target.files?.[0];
                          event.target.value = "";
                          if (file) void attachCompanion(file);
                        }}
                      />
                      <Button disabled={busy || waiting} loading={busy} iconName="upload" onClick={() => fileInput.current?.click()}>
                        {detail.has_companion ? "Replace companion file" : "Attach companion file"}
                      </Button>
                    </>
                  )}
                </SpaceBetween>
                <EnvelopeTypeSection
                  documentId={detail.id}
                  status={detail.status}
                  canAct={canAct}
                  onProcessAgain={processAgain}
                  onDocumentChanged={() => {
                    void load();
                    onChanged();
                  }}
                />
                <Steps events={detail.events} documentStatus={detail.status} pageCount={detail.page_count} />
                {detail.companion && <CompanionValues companion={detail.companion} />}
                {detail.companion_files.length > 0 && (
                  <Table
                    variant="embedded"
                    items={detail.companion_files}
                    wrapLines
                    header={<Header variant="h3">Companion file uploads</Header>}
                    columnDefinitions={[
                      { id: "name", header: "File", cell: (f) => <span style={WRAP_NAME}>{f.name}</span> },
                      { id: "status", header: "Status", cell: (f) => companionFileText(f) },
                      {
                        id: "problems",
                        header: "Problems",
                        // Plain words, as on the Upload screen; never the stored codes.
                        cell: (f) => <CompanionProblems errors={f.errors} />,
                      },
                      {
                        id: "uploaded",
                        header: "Uploaded",
                        cell: (f) => <span style={ONE_LINE}>{formatShortTime(f.registered_at)}</span>,
                      },
                    ]}
                  />
                )}
                <FormsFound detail={detail} />
                <Signing detail={detail} />
              </>
            )}
          </SpaceBetween>
          <Confirm
            request={confirm}
            busy={busy}
            onCancel={() => setConfirm(null)}
            onConfirm={() => {
              const request = confirm;
              setConfirm(null);
              void request?.run();
            }}
          />
        </SidePaneContent>
      </SplitPanel>
    </SidePane>
  );
}

export function FilterBar({ children, onApply }: { children: ReactNode; onApply: () => void }) {
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        onApply();
      }}
    >
      <SpaceBetween direction="horizontal" size="s" alignItems="end">
        {children}
        <span data-testid="filter-apply">
          <Button variant="primary" formAction="submit">Apply</Button>
        </span>
      </SpaceBetween>
    </form>
  );
}

export function RangeField({
  value,
  onChange,
  errorText,
  label = "Received",
  options = RELATIVE_OPTIONS,
}: {
  value: DateRangePickerProps.Value | null;
  onChange: (v: DateRangePickerProps.Value | null) => void;
  errorText?: string;
  label?: string;
  options?: DateRangePickerProps.RelativeOption[];
}) {
  return (
    <FormField label={label} errorText={errorText}>
      <DateRangePicker
        value={value}
        relativeOptions={options}
        i18nStrings={i18n}
        isValidRange={(range) =>
          range?.type === "absolute" && (!range.startDate || !range.endDate)
            ? { valid: false, errorMessage: "Choose a start and an end." }
            : { valid: true }
        }
        rangeSelectorMode="default"
        onChange={({ detail }) => onChange(detail.value)}
        placeholder="Choose a time range"
      />
    </FormField>
  );
}

export function StatusField({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const selected: MultiselectProps.Options = STATUS_OPTIONS.filter((o) => value.includes(o.value));
  return (
    <FormField label="Status">
      <Multiselect
        selectedOptions={selected}
        options={STATUS_OPTIONS}
        placeholder="All but discarded"
        onChange={({ detail }) => onChange(detail.selectedOptions.map((o) => o.value ?? ""))}
        hideTokens
      />
    </FormField>
  );
}

export function Ingestion() {
  const { api, me } = useSession();
  const isAdmin = me.role === "tenant-admin";
  const [selected, setSelected] = useState<DocumentRow[]>([]);
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null);
  const [reprocessing, setReprocessing] = useState(false);
  const [outcome, setOutcome] = useState<ReprocessOutcome | null>(null);
  const [marking, setMarking] = useState(false);
  const [reviewed, setReviewed] = useState<ReviewCounts | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const [params] = useSearchParams();
  const initial: Filters = { range: LAST_24_HOURS, statuses: [], batchId: params.get("batch") ?? "", reason: "", envelopeType: "" };
  const [draft, setDraft] = useState<Filters>(initial);
  // Nothing applied yet: nothing is asked for (owner, 2026-12-07).
  const [filters, setFilters] = useState<Filters | null>(null);
  const [rangeError, setRangeError] = useState(false);
  const [sort, setSort] = useState<Sort>("-received");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const { columnDisplay, preferences } = useColumnDisplay("assay.ingestion.columns", TENANT_COLUMNS);

  const fetchBatches = useCallback(async () => (await call(api.GET("/api/batches", { params: { query: { limit: 200 } } }))).batches, [api]);
  const { data: batches } = useLoad(fetchBatches);
  const fetchTypes = useCallback(async () => (await call(api.GET("/api/envelope-types"))).envelope_types, [api]);
  const { data: envelopeTypes } = useLoad(fetchTypes);
  const fetchPage = useCallback(async () => {
    if (!filters) return null;
    const result = await call(api.GET("/api/documents", { params: { query: query(filters, sort, page) } }));
    if (typeof result === "string") throw new Error("expected JSON");
    return result;
  }, [api, filters, sort, page]);
  const { data, error, reload } = useLoad(fetchPage);
  useRefreshWhile(anyInProgress(data?.documents ?? []), reload);

  const batchOptions = useMemo<SelectProps.Option[]>(
    () => [
      { value: "", label: "All batches" },
      ...(batches ?? []).map((b) => ({
        value: b.id,
        label: b.name ?? `Batch of ${new Date(b.opened_at).toLocaleDateString()}`,
        description: `${b.status}, ${b.pdf_count} PDFs, opened by ${b.opened_by}`,
      })),
    ],
    [batches],
  );

  const typeOptions = useMemo<SelectProps.Option[]>(
    () => [
      { value: "", label: "Any" },
      { value: NO_ENVELOPE_TYPE, label: "None assigned" },
      ...(envelopeTypes ?? []).map((t) => ({
        value: t.id,
        label: `${t.code} · ${t.title}`,
        description: t.status === "active" ? undefined : "Retired",
      })),
    ],
    [envelopeTypes],
  );

  const processAgain = () => {
    const documents = selected.filter((d) => canReprocess(d.status));
    if (!documents.length) return;
    setConfirm({
      title: documents.length === 1 ? "Process this document again?" : `Process ${documents.length} documents again?`,
      body: reprocessBody(documents.map((d) => d.status)),
      action: "Process again",
      run: async () => {
        setReprocessing(true);
        try {
          setOutcome(await reprocessAll(api, documents));
          setSelected([]);
          await reload();
        } finally {
          setReprocessing(false);
        }
      },
    });
  };

  // "Mark reviewed" (owner, 2026-12-03): of the selected documents, those that need review
  // are marked, each with the attempt its row shows; the rest are skipped, and said.
  const markSelected = () => {
    const plan = reviewPlan(selected);
    if (!selected.some((d) => d.status === NEEDS_REVIEW)) return;
    setConfirm({
      title: reviewTitle(plan),
      body: reviewBody(plan),
      action: plan.mark.length > 0 ? "Mark reviewed" : "Close",
      run: async () => {
        if (plan.mark.length === 0) return;
        setMarking(true);
        setReviewError(null);
        try {
          setReviewed(await markReviewed(api, plan));
          setSelected([]);
        } catch (caught) {
          setReviewError(messageFor(caught));
        } finally {
          setMarking(false);
          await reload();
        }
      },
    });
  };

  const exportCsv = async () => {
    if (!filters) return;
    setExporting(true);
    setExportError(null);
    try {
      await downloadCsv(
        () => api.GET("/api/documents", { params: { query: { ...query(filters, sort, 1), format: "csv" } }, parseAs: "text" }),
        "ingestion.csv",
      );
    } catch (caught) {
      setExportError(messageFor(caught));
    } finally {
      setExporting(false);
    }
  };

  const columns: TableProps.ColumnDefinition<DocumentRow>[] = [
    {
      id: "received",
      header: "Received",
      sortingField: "received",
      cell: (d) => (
        <span style={ONE_LINE} title={new Date(d.received_at).toLocaleString()}>
          {formatShortTime(d.received_at)}
        </span>
      ),
    },
    { id: "batch", header: "Batch", sortingField: "batch", cell: (d) => <span style={WRAP_WORDS}>{d.batch_name ?? "-"}</span> },
    {
      id: "file_name",
      header: "File name",
      sortingField: "file_name",
      isRowHeader: true,
      minWidth: FILE_NAME_MIN_WIDTH,
      cell: (d) => (
        <Link
          href="#"
          onFollow={(event) => {
            event.preventDefault();
            setOpen(d.id);
          }}
        >
          <span style={FILE_NAME} title={d.file_name}>
            {d.file_name}
          </span>
        </Link>
      ),
    },
    { id: "pages", header: "Pages", sortingField: "pages", cell: (d) => d.page_count ?? "-" },
    { id: "size", header: "Size", sortingField: "size", cell: (d) => <span style={ONE_LINE}>{formatBytes(d.size_bytes)}</span> },
    { id: "companion", header: "Companion", sortingField: "companion", cell: (d) => (d.has_companion ? "Yes" : "No") },
    { id: "status", header: "Status", sortingField: "status", cell: (d) => <StatusCell status={d.status} error={d.error_code} /> },
    { id: "forms", header: "Forms found", sortingField: "forms", cell: (d) => d.forms_found },
    {
      id: "envelope_type",
      header: "Envelope type",
      cell: (d) => (d.envelope_type ? <span title={d.envelope_type.title}>{d.envelope_type.code}</span> : "-"),
    },
    { id: "duration", header: "Duration", sortingField: "duration", cell: (d) => <span style={ONE_LINE}>{formatDuration(d.duration_seconds)}</span> },
    { id: "uploaded_by", header: "Uploaded by", sortingField: "uploaded_by", cell: (d) => <span style={WRAP_WORDS}>{d.uploaded_by}</span> },
  ];

  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  return (
    <ContentLayout
      header={
        <Header
          variant="h1"
          description="Every PDF your organization uploaded, and where it is in processing."
          actions={
            <SpaceBetween direction="horizontal" size="xs">
              {isAdmin && (
                <Button disabled={!selected.some((d) => canReprocess(d.status))} loading={reprocessing} onClick={processAgain}>
                  Process again
                </Button>
              )}
              {isAdmin && (
                <Button disabled={!selected.some((d) => d.status === NEEDS_REVIEW)} loading={marking} onClick={markSelected}>
                  Mark reviewed
                </Button>
              )}
              <Button iconName="download" loading={exporting} disabled={!filters || !data} onClick={() => void exportCsv()}>
                Export CSV
              </Button>
            </SpaceBetween>
          }
        >
          Ingestion history
        </Header>
      }
    >
      <SpaceBetween size="m">
        {exportError && (
          <Alert type="error" dismissible onDismiss={() => setExportError(null)}>
            {exportError}
          </Alert>
        )}
        {error && (
          <Alert type="error" action={<Button onClick={() => void reload()}>Retry</Button>}>
            {error}
          </Alert>
        )}
        {outcome && <ReprocessResult outcome={outcome} onDismiss={() => setOutcome(null)} />}
        {reviewError && (
          <Alert type="error" dismissible onDismiss={() => setReviewError(null)}>
            {reviewError}
          </Alert>
        )}
        {reviewed && <ReviewResult counts={reviewed} onDismiss={() => setReviewed(null)} />}
        <Table
          // Tenant admins select documents to process again; one that cannot be is not
          // selectable.
          selectionType={isAdmin ? "multi" : undefined}
          selectedItems={selected}
          onSelectionChange={({ detail }) => setSelected(detail.selectedItems)}
          isItemDisabled={(d) => !canReprocess(d.status)}
          ariaLabels={{
            selectionGroupLabel: "Documents to process again or mark as reviewed",
            allItemsSelectionLabel: () => "Select every document on this page",
            itemSelectionLabel: (_, d) => `Select ${d.file_name}`,
          }}
          // A page that is one table: Cloudscape's full-page variant, which also leaves the
          // ten columns the width they need at 1280 px.
          variant="full-page"
          loading={filters !== null && data === null && !error}
          loadingText="Loading ingestion history"
          items={filters ? (data?.documents ?? []) : []}
          trackBy="id"
          wrapLines
          columnDefinitions={columns}
          // Beside an open document the table keeps its key columns, and the viewer's choice
          // waits until the pane closes.
          columnDisplay={open ? columnDisplay.map((c) => ({ ...c, visible: BESIDE_THE_PANE.includes(c.id) })) : columnDisplay}
          preferences={open ? undefined : preferences}
          sortingColumn={{ sortingField: sort.replace(/^-/, "") }}
          sortingDescending={sort.startsWith("-")}
          onSortingChange={({ detail }) => {
            setSort(((detail.isDescending ? "-" : "") + (detail.sortingColumn.sortingField ?? "received")) as Sort);
            setPage(1);
          }}
          onRowClick={({ detail }) => setOpen(detail.item.id)}
          empty={<Box textAlign="center">{filters ? "No documents match these filters." : CHOOSE_RANGE}</Box>}
          header={<Header counter={filters && data ? `(${data.total})` : undefined}>Documents</Header>}
          filter={
            <FilterBar
              onApply={() => {
                setRangeError(draft.range === null);
                if (draft.range === null) return;
                setFilters(draft);
                setPage(1);
              }}
            >
              <RangeField
                value={draft.range}
                errorText={rangeError ? RANGE_NEEDED : undefined}
                onChange={(range) => {
                  setDraft({ ...draft, range });
                  if (range) setRangeError(false);
                }}
              />
              <StatusField value={draft.statuses} onChange={(statuses) => setDraft({ ...draft, statuses })} />
              <FormField label="Batch">
                <Select
                  selectedOption={batchOptions.find((o) => o.value === draft.batchId) ?? batchOptions[0] ?? null}
                  options={batchOptions}
                  onChange={({ detail }) => setDraft({ ...draft, batchId: detail.selectedOption.value ?? "" })}
                />
              </FormField>
              <FormField label="Reason for review">
                <Select
                  selectedOption={REASON_OPTIONS.find((o) => o.value === draft.reason) ?? ANY_REASON}
                  options={REASON_OPTIONS}
                  onChange={({ detail }) => setDraft({ ...draft, reason: detail.selectedOption.value ?? "" })}
                />
              </FormField>
              <FormField label="Envelope type">
                <Select
                  selectedOption={typeOptions.find((o) => o.value === draft.envelopeType) ?? typeOptions[0] ?? null}
                  options={typeOptions}
                  onChange={({ detail }) => setDraft({ ...draft, envelopeType: detail.selectedOption.value ?? "" })}
                />
              </FormField>
            </FilterBar>
          }
          pagination={<Pagination currentPageIndex={page} pagesCount={pages} onChange={({ detail }) => setPage(detail.currentPageIndex)} />}
        />
      </SpaceBetween>
      <DocumentPanel
        id={open}
        canAct={isAdmin}
        onDismiss={() => {
          setOpen(null);
          // Whatever happened while the panel was open, the table shows it once it closes.
          void reload();
        }}
        onChanged={() => void reload()}
        onLearned={(detail) => {
          // The panel knows something newer about this document than its row shows.
          if (rowIsStale(data?.documents.find((d) => d.id === detail.id), detail)) void reload();
        }}
      />
      <Confirm
        request={confirm}
        busy={reprocessing || marking}
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          const request = confirm;
          setConfirm(null);
          void request?.run();
        }}
      />
    </ContentLayout>
  );
}
