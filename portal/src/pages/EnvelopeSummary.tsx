/**
 * The Envelope summary (owner, 2026-12-27), for tenant admins: choose a draft package or a
 * stored document (owner, 2026-12-28), have the summary made, and read exactly what a signer would be given before
 * signing.
 *
 * **What an admin sees of a summary is exactly what a signer would be given, not a version
 * of it.** The signer's box (`SignerBox`) draws the API's `summary` object and nothing
 * else: each section under the heading the API gave, each statement as the API gave it, and
 * the API's disclaimer. No word of this portal's own stands inside it. Everything else on
 * the page (which statements were left out and why, where each statement comes from, the
 * counts, what it cost) stands outside the
 * box, under a line that says a signer is not given it.
 *
 * A draft package's summary (`DraftPackage`) is kept for the organization's period and can be
 * opened again here, exactly as it was made. A stored document's (`StoredDocuments`) is shown
 * once: its words are kept nowhere, and the earlier list has its counts.
 *
 * Nothing delivers a summary to a signer: no button here sends, shares or exports one.
 *
 * The Envelope summary is external and Contract Analysis is internal; the two never share
 * text. This page imports nothing of the Contract Analysis page or of `analysisText.ts`
 * (a test reads the imports), and shows no finding.
 *
 * A statement and a quote are a model's or a document's words: React puts them in as text,
 * never as HTML, and nothing here reads markdown.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table, { type TableProps } from "@cloudscape-design/components/table";
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, call, type EnvelopeSummaryOut, type EnvelopeSummaryRecord, type FoundDocument } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import { DraftPackage } from "./DraftPackage";
import { packageRefusal, UPLOAD_TEXT } from "./packageText";
import { StoredDocuments } from "./StoredDocuments";
import {
  correctedText,
  countsText,
  droppedLine,
  droppedTitle,
  failedText,
  notShownLines,
  quoted,
  removedText,
  runMessage,
  sourceLabel,
  statusText,
  TEXT,
  timeText,
  usageText,
} from "./summaryText";

const WRAP = { overflowWrap: "anywhere" } as const;
const ONE_LINE = { whiteSpace: "nowrap" } as const;
const PLAIN_LIST = { margin: 0, paddingInlineStart: "1.4em" } as const;
// The signer's box: a plain frame, so that what is inside reads as one piece of its own.
const BOX = { border: "2px solid #14213D", borderRadius: 8, padding: "16px 20px", background: "#FFFFFF" } as const;
const SECTION_HEADING = { margin: "12px 0 4px", fontSize: 16, fontWeight: 700 } as const;

type SummaryText = NonNullable<EnvelopeSummaryOut["summary"]>;

/**
 * Exactly what a signer would be given: the API's sections and its disclaimer, in the
 * API's order and words. Nothing else may be drawn inside this element.
 */
export function SignerBox({ summary }: { summary: SummaryText }) {
  return (
    <div style={BOX} data-testid="summary-signer-box">
      {summary.sections.map((section) => (
        <section key={section.topic} data-testid="summary-section">
          <h3 style={SECTION_HEADING}>{section.heading}</h3>
          <ul style={PLAIN_LIST}>
            {section.statements.map((statement, i) => (
              <li key={i} style={WRAP} data-testid="summary-statement">
                {statement}
              </li>
            ))}
          </ul>
        </section>
      ))}
      <p style={{ ...WRAP, margin: "16px 0 0" }} data-testid="summary-disclaimer">
        {summary.disclaimer}
      </p>
    </div>
  );
}

/** Where each statement comes from: outside the signer's box, for the admin's check. */
function Sources({ result, onOpen }: { result: EnvelopeSummaryOut; onOpen?: (page: number) => void }) {
  const summary = result.summary;
  if (!summary || result.sources.length === 0) return null;
  const statementOf = (topic: string, place: number): string =>
    summary.sections.find((section) => section.topic === topic)?.statements[place - 1] ?? "";
  return (
    <div data-testid="summary-sources">
      <Header variant="h3" description={TEXT.sourcesNote}>
        {TEXT.sourcesTitle}
      </Header>
      <ol style={PLAIN_LIST}>
        {result.sources.map((source, i) => (
          <li key={i} style={WRAP} data-testid="summary-source">
            <div>{statementOf(source.topic, source.statement)}</div>
            <ul style={PLAIN_LIST}>
              {source.places.map((place, j) => (
                <li key={j} style={WRAP}>
                  {onOpen ? (
                    <Button variant="inline-link" iconName="file" onClick={() => onOpen(place.page)}>
                      {sourceLabel(place.page)}
                    </Button>
                  ) : (
                    sourceLabel(place.page, place.envelope_file)
                  )}{" "}
                  <span data-testid="summary-quote">{quoted(place.quote)}</span>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ol>
    </div>
  );
}

/** Each statement that was left out, with its pages and why (owner, 2026-12-28): under the
 * signer's box and never in it. What the statement said is not shown. */
function Dropped({ result }: { result: EnvelopeSummaryOut }) {
  const dropped = result.dropped_statements ?? [];
  if (dropped.length === 0) return null;
  return (
    <div data-testid="summary-dropped">
      <Alert type="warning" header={droppedTitle(dropped.length)}>
        {TEXT.droppedNote}
        <ul style={PLAIN_LIST}>
          {dropped.map((one, i) => (
            <li key={i} style={WRAP} data-testid="summary-dropped-line">
              {droppedLine(one)}
            </li>
          ))}
        </ul>
      </Alert>
    </div>
  );
}

/** The record of one summary: counts, codes and cost. Outside the signer's box. */
function Record({ result }: { result: EnvelopeSummaryOut }) {
  // By reason and count only where the statements left out are not named one by one above.
  const lines = result.dropped_statements ? [] : notShownLines(result.not_shown);
  const corrected = correctedText(result.places_corrected);
  return (
    <div data-testid="summary-record">
      <Header variant="h3" description={TEXT.recordNote}>
        {TEXT.recordTitle}
      </Header>
      <SpaceBetween size="xxs">
        <Box>{countsText(result.statements_given, result.statements_shown)}</Box>
        {lines.length > 0 && (
          <ul style={PLAIN_LIST} data-testid="summary-not-shown">
            {lines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        )}
        {corrected && <Box>{corrected}</Box>}
        {result.usage && (
          <Box variant="small" color="text-body-secondary" data-testid="summary-usage">
            {usageText(result.usage)}
          </Box>
        )}
      </SpaceBetween>
    </div>
  );
}

export function EnvelopeSummary() {
  const { api } = useSession();

  const fetchEarlier = useCallback(async () => call(api.GET("/api/summaries")), [api]);
  const earlier = useLoad(fetchEarlier);

  const [result, setResult] = useState<EnvelopeSummaryOut | null>(null);
  // What a summary is being made of: "package", a document's ID, or nothing. One at a time.
  const [running, setRunning] = useState<string | null>(null);
  const [runError, setRunError] = useState<{ of: "package" | "document"; message: string } | null>(null);
  const [openError, setOpenError] = useState<string | null>(null);
  const shown = useRef<HTMLDivElement>(null);
  const shownId = result?.id ?? null;
  useEffect(() => {
    if (shownId !== null) shown.current?.focus();
  }, [shownId]);

  // The draft package whose envelope is summarized.
  const [packageId, setPackageId] = useState<string | null>(null);

  const make = async (body: { package_id: string } | { document_id: string }) => {
    const document = "document_id" in body ? body.document_id : null;
    setRunning(document ?? "package");
    setRunError(null);
    setOpenError(null);
    setResult(null);
    try {
      setResult(await call(api.POST("/api/summaries", { body })));
      await earlier.reload();
    } catch (caught) {
      const known = caught instanceof ApiError ? ((document === null ? packageRefusal(caught.code) : null) ?? runMessage(caught.code)) : null;
      setRunError({ of: document === null ? "package" : "document", message: known ?? messageFor(caught) });
    } finally {
      setRunning(null);
    }
  };

  // A stored document's PDF at the page a statement rests on. A package's files are no documents.
  const openPdf = async (documentId: string, pageNo: number) => {
    setOpenError(null);
    try {
      const link = await call(api.GET("/api/documents/{document_id}/pdf-url", { params: { path: { document_id: documentId } } }));
      window.open(`${link.url}#page=${pageNo}`, "_blank", "noopener,noreferrer");
    } catch (caught) {
      setOpenError(messageFor(caught));
    }
  };
  const errorOf = (of: "package" | "document") =>
    runError?.of === of && (
      <div data-testid={`summary-${of}-error`}>
        <Alert type="error" dismissible onDismiss={() => setRunError(null)}>
          {runError.message}
        </Alert>
      </div>
    );

  // A draft package's summary, opened again exactly as it was made.
  const [opening, setOpening] = useState<string | null>(null);
  const [earlierError, setEarlierError] = useState<string | null>(null);
  const openEarlier = async (record: EnvelopeSummaryRecord) => {
    setOpening(record.id);
    setEarlierError(null);
    try {
      setResult(await call(api.GET("/api/summaries/{summary_id}", { params: { path: { summary_id: record.id } } })));
    } catch (caught) {
      setEarlierError((caught instanceof ApiError ? runMessage(caught.code) : null) ?? messageFor(caught));
    } finally {
      setOpening(null);
    }
  };

  const earlierColumns: TableProps.ColumnDefinition<EnvelopeSummaryRecord>[] = [
    {
      id: "when",
      header: TEXT.when,
      cell: (s) =>
        s.package_id && s.status === "complete" ? (
          <Button
            variant="inline-link"
            ariaLabel={`${TEXT.openEarlier} ${timeText(s.requested_at)}`}
            loading={opening === s.id}
            onClick={() => void openEarlier(s)}
          >
            {timeText(s.requested_at)}
          </Button>
        ) : (
          <span style={ONE_LINE}>{timeText(s.requested_at)}</span>
        ),
    },
    {
      id: "document",
      header: TEXT.document,
      cell: (s) => <span style={WRAP}>{s.document?.file_name ?? (s.package_id ? TEXT.ofPackage : "-")}</span>,
    },
    { id: "statements", header: TEXT.statements, cell: (s) => s.statements_shown },
    { id: "status", header: TEXT.status, cell: (s) => <span style={ONE_LINE}>{statusText(s.status)}</span> },
    { id: "model", header: TEXT.model, cell: (s) => <span style={WRAP}>{s.model ?? "-"}</span> },
    { id: "by", header: TEXT.by, cell: (s) => <span style={WRAP}>{s.requested_by ?? "-"}</span> },
  ];

  const stored = result?.document ?? null;
  return (
    <ContentLayout header={<Header variant="h1" description={TEXT.description}>{TEXT.title}</Header>}>
      <SpaceBetween size="m">
        <div data-testid="summary-not-delivered">
          <Alert type="info">{TEXT.notDelivered}</Alert>
        </div>
        <Container header={<Header variant="h2" description={UPLOAD_TEXT.headingNote}>{UPLOAD_TEXT.heading}</Header>}>
          <SpaceBetween size="m">
            <DraftPackage chosen={packageId} onChoose={setPackageId} disabled={running !== null} />
            <Box color="text-body-secondary">{TEXT.envelopeOnly}</Box>
            <span data-testid="summary-make-package">
              <Button
                variant="primary"
                loading={running === "package"}
                disabled={packageId === null || running !== null}
                onClick={() => {
                  if (packageId !== null) void make({ package_id: packageId });
                }}
              >
                {TEXT.makeOfPackage}
              </Button>
            </span>
            {running === "package" && <Box color="text-body-secondary">{TEXT.makingOfPackage}</Box>}
            {errorOf("package")}
          </SpaceBetween>
        </Container>
        <Container header={<Header variant="h2" description={TEXT.documentsNote}>{TEXT.documentsTitle}</Header>}>
          <SpaceBetween size="m">
            <StoredDocuments
              busy={running !== null}
              making={running}
              onMake={(d: FoundDocument) => void make({ document_id: d.id })}
            />
            {running !== null && running !== "package" && <Box color="text-body-secondary">{TEXT.makingOfDocument}</Box>}
            {errorOf("document")}
          </SpaceBetween>
        </Container>
        {result && (
          <div ref={shown} tabIndex={-1} data-testid="summary-result">
            <Container
              header={
                <Header variant="h2" description={result.summary ? TEXT.boxNote : undefined}>
                  {result.summary ? TEXT.boxTitle : TEXT.title}
                </Header>
              }
            >
              <SpaceBetween size="m">
                {result.summary ? (
                  <SignerBox summary={result.summary} />
                ) : (
                  <div data-testid="summary-failed">
                    <Alert type={result.removed_at ? "info" : "warning"}>
                      {result.removed_at
                        ? removedText(result.removed_at)
                        : result.status === "complete"
                          ? TEXT.keptGone
                          : failedText(result.error)}
                    </Alert>
                  </div>
                )}
                {result.summary && (
                  <Box color="text-body-secondary" data-testid="summary-kept">
                    {result.package_id ? TEXT.kept : TEXT.notKept}
                  </Box>
                )}
                {openError && (
                  <Alert type="error" dismissible onDismiss={() => setOpenError(null)}>
                    {openError}
                  </Alert>
                )}
                <Dropped result={result} />
                <Sources result={result} onOpen={stored ? (pageNo) => void openPdf(stored.id, pageNo) : undefined} />
                <Record result={result} />
              </SpaceBetween>
            </Container>
          </div>
        )}
        <Container header={<Header variant="h2" description={TEXT.earlierNote}>{TEXT.earlierTitle}</Header>}>
          {earlier.error ? (
            <Alert type="error" action={<Button onClick={() => void earlier.reload()}>{TEXT.retry}</Button>}>
              {earlier.error}
            </Alert>
          ) : (
            <div data-testid="summary-earlier">
              {earlierError && (
                <Alert type="error" dismissible onDismiss={() => setEarlierError(null)}>
                  {earlierError}
                </Alert>
              )}
              <Table
                variant="embedded"
                wrapLines
                items={earlier.data ?? []}
                columnDefinitions={earlierColumns}
                loading={earlier.data === null}
                loadingText={TEXT.loading}
                empty={<Box color="text-body-secondary">{TEXT.earlierEmpty}</Box>}
              />
            </div>
          )}
        </Container>
      </SpaceBetween>
    </ContentLayout>
  );
}
