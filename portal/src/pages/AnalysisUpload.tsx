/**
 * Adding files on the Contract Analysis page (owner, 2026-12-26), for tenant admins.
 *
 * The files go through the ordinary upload and nothing else: the page opens a batch, registers
 * each PDF, sends it with its presigned link, waits for the scans, closes the batch, and then
 * waits for the documents. Every request is one the Upload page makes, so a file added here is
 * scanned, processed and kept as a document exactly as any upload is, and the page says so.
 * A document that ends ready is chosen for the analysis; one that ends any other way is named
 * with what became of it, and is not chosen.
 *
 * Only PDFs: a companion file is added on the Upload page. One open batch a user is the API's
 * rule, so an admin who has a batch open there is told to finish it first. If the upload stops
 * part-way, its batch stays open on the Upload page, where each file's state shows: this page
 * discards nothing by itself.
 *
 * Every sentence shown is a constant of `analysisText.ts`. A file's name is shown as text.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import FileInput from "@cloudscape-design/components/file-input";
import FormField from "@cloudscape-design/components/form-field";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import { useEffect, useRef, useState } from "react";

import { ApiError, call, type DocumentStatus } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { classify, localProblem, matchRegistered, putFile, runLimited, sha256Hex } from "../upload";
import { TEXT, tooManyText, UPLOAD_OUTCOME, UPLOAD_OUTCOME_OTHER, UPLOAD_STEP_TEXT, type UploadStep } from "./analysisText";
import { DOCUMENT_STATUS, IN_PROGRESS } from "./ingestionFormat";

const WRAP = { overflowWrap: "anywhere" } as const;
const PLAIN_LIST = { margin: 0, paddingInlineStart: "1.4em" } as const;

/** How often the page asks again, and how long it waits for the scans and for the documents. */
export interface UploadTiming {
  pollMs: number;
  scanWaitMs: number;
  processWaitMs: number;
}
export const UPLOAD_TIMING: UploadTiming = { pollMs: 4000, scanWaitMs: 10 * 60 * 1000, processWaitMs: 20 * 60 * 1000 };

/** A document that is ready: what the page's picker keeps of a chosen document. */
export interface ReadyDocument {
  id: string;
  file_name: string;
  received_at: string | null;
}

interface Line {
  key: string;
  name: string;
  text: string;
}

const EVERY_STATUS = Object.keys(DOCUMENT_STATUS) as DocumentStatus[];

/** Why a file cannot be added here, or null: the Upload page's own checks, and PDFs only. */
export function uploadProblem(file: File): string | null {
  const problem = localProblem(file);
  if (problem) return problem;
  return classify(file.name)?.kind === "pdf" ? null : TEXT.uploadOnlyPdf;
}

/** What the page says of a document that has stopped changing. */
export function outcomeText(status: string, chosen: boolean): string {
  if (status === "ready") return chosen ? (UPLOAD_OUTCOME.ready ?? "") : (UPLOAD_OUTCOME.ready_no_room ?? "");
  return UPLOAD_OUTCOME[status] ?? UPLOAD_OUTCOME_OTHER;
}

/** The upload stopped before its batch was closed: the batch is still open on the Upload page. */
class Stopped extends Error {}

const sleep = (ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms));

export function AnalysisUpload({
  room,
  onReady,
  onSettled,
  timing = UPLOAD_TIMING,
}: {
  /** How many more documents the analysis takes. */
  room: number;
  /** A file's document is ready. The answer says whether it was chosen. */
  onReady: (document: ReadyDocument) => boolean;
  /** Every file has an outcome: the picker's list may have new documents. */
  onSettled: () => void;
  timing?: UploadTiming;
}) {
  const { api } = useSession();
  const [step, setStep] = useState<UploadStep | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [refused, setRefused] = useState<Line[]>([]);
  const [error, setError] = useState<string | null>(null);
  const busy = useRef(false);
  const alive = useRef(true);
  // Asked afresh after every wait: the page may have been left in the meantime.
  const left = () => !alive.current;
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const add = async (files: File[]) => {
    if (busy.current || files.length === 0) return;
    setError(null);
    setRefused([]);
    if (room <= 0) {
      setError(TEXT.uploadNoRoom);
      return;
    }
    if (files.length > room) {
      setError(tooManyText(room));
      return;
    }
    // One file that cannot be added stops the whole addition, so that nothing is sent short.
    const problems = files.flatMap((file, i) => {
      const problem = uploadProblem(file);
      return problem === null ? [] : [{ key: `refused-${i}`, name: file.name, text: problem }];
    });
    if (problems.length > 0) {
      setRefused(problems);
      return;
    }

    busy.current = true;
    setStep("sending");
    setLines(files.map((file, i) => ({ key: `chosen-${i}`, name: file.name, text: UPLOAD_OUTCOME.sending ?? "" })));
    let opened = false;
    let closed = false;
    try {
      const batch = await call(api.POST("/api/batches", { body: { name: TEXT.uploadBatchName } }));
      opened = true;
      const path = { batch_id: batch.id };
      const hashed = await Promise.all(files.map(async (file) => ({ file, sha256: await sha256Hex(file) })));
      const registered = await call(
        api.POST("/api/batches/{batch_id}/files", {
          params: { path },
          body: { files: hashed.map(({ file, sha256 }) => ({ name: file.name, size_bytes: file.size, sha256 })) },
        }),
      );
      // By name, never by position: each file goes to the link registered for it.
      const { pairs, unregistered } = matchRegistered(files, registered.files);
      if (unregistered.length > 0 || pairs.some((pair) => !pair.file)) throw new Stopped();
      const sent = await runLimited(pairs.map(({ entry, file }) => () => putFile(entry.upload, file as File, () => undefined)));
      if (sent.some((result) => result.status === "rejected")) throw new Stopped();
      if (left()) return;

      // A PDF's document has its file's ID.
      const names = new Map(pairs.map(({ entry }) => [entry.id, entry.name]));
      const outcome = new Map<string, string>();
      const show = (waiting: string) =>
        setLines([...names].map(([id, name]) => ({ key: id, name, text: outcome.get(id) ?? waiting })));

      setStep("scanning");
      show(UPLOAD_OUTCOME.scanning ?? "");
      const scanBy = Date.now() + timing.scanWaitMs;
      for (;;) {
        const now = await call(api.GET("/api/batches/{batch_id}", { params: { path } }));
        if (now.problems.length === 0) break;
        if (now.problems.some((problem) => problem.code !== "awaiting_scan") || Date.now() >= scanBy) throw new Stopped();
        await sleep(timing.pollMs);
        if (left()) return;
      }
      await call(api.POST("/api/batches/{batch_id}/close", { params: { path, query: { via: "portal" } } }));
      closed = true;

      setStep("processing");
      show(UPLOAD_OUTCOME.processing ?? "");
      const processBy = Date.now() + timing.processWaitMs;
      while (outcome.size < names.size) {
        const page = await call(
          api.GET("/api/documents", { params: { query: { batch_id: batch.id, status: EVERY_STATUS, page: 1, page_size: 50 } } }),
        );
        if (typeof page === "string") throw new Error("expected JSON");
        for (const document of page.documents) {
          if (!names.has(document.id) || outcome.has(document.id) || IN_PROGRESS.has(document.status)) continue;
          const chosen =
            document.status === "ready" &&
            onReady({ id: document.id, file_name: document.file_name, received_at: document.received_at });
          outcome.set(document.id, outcomeText(document.status, chosen));
        }
        if (outcome.size < names.size && Date.now() >= processBy) {
          for (const id of names.keys()) if (!outcome.has(id)) outcome.set(id, UPLOAD_OUTCOME.slow ?? "");
        }
        show(UPLOAD_OUTCOME.processing ?? "");
        if (outcome.size >= names.size) break;
        await sleep(timing.pollMs);
        if (left()) return;
      }
      onSettled();
    } catch (caught) {
      if (left()) return;
      if (closed) setError(TEXT.uploadLostTrack);
      else if (opened) setError(TEXT.uploadLeftOpen);
      else if (caught instanceof ApiError && caught.code === "batch_already_open") setError(TEXT.uploadBatchOpen);
      else setError(messageFor(caught));
      if (!opened) setLines([]);
    } finally {
      busy.current = false;
      if (!left()) setStep(null);
    }
  };

  return (
    <FormField label={TEXT.addFiles} description={TEXT.addFilesHelp}>
      <div data-testid="analysis-upload">
        <SpaceBetween size="xs">
          {step !== null || room <= 0 ? (
            // The file input has no disabled state: while files are on their way it is not there.
            <Button iconName="upload" disabled>
              {TEXT.chooseFiles}
            </Button>
          ) : (
            <FileInput multiple accept=".pdf,application/pdf" value={[]} onChange={({ detail }) => void add(detail.value)}>
              {TEXT.chooseFiles}
            </FileInput>
          )}
          {step !== null && (
            <div data-testid="analysis-upload-step">
              <StatusIndicator type="in-progress">{UPLOAD_STEP_TEXT[step]}</StatusIndicator>
            </div>
          )}
          {refused.length > 0 && (
            <Alert type="warning" dismissible onDismiss={() => setRefused([])}>
              <div data-testid="analysis-upload-refused">
                <Box>{TEXT.uploadNothingSent}</Box>
                <ul style={PLAIN_LIST}>
                  {refused.map((line) => (
                    <li key={line.key} style={WRAP}>
                      {line.name}: {line.text}
                    </li>
                  ))}
                </ul>
              </div>
            </Alert>
          )}
          {error && (
            <Alert type="error" dismissible onDismiss={() => setError(null)}>
              <span data-testid="analysis-upload-error">{error}</span>
            </Alert>
          )}
          {lines.length > 0 && (
            <div data-testid="analysis-upload-files">
              <Box variant="awsui-key-label">{TEXT.uploadFiles}</Box>
              <ul style={PLAIN_LIST}>
                {lines.map((line) => (
                  <li key={line.key} style={WRAP}>
                    {line.name}: {line.text}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </SpaceBetween>
      </div>
    </FormField>
  );
}
