/**
 * Contract Analysis (owner, 2026-12-25), for tenant admins and tenant users: run an analysis
 * and read its findings: what the documents state, where they disagree and what raises a
 * concern, each with the page and the quoted words it rests on.
 *
 * What is analysed (owner, 2026-12-27: "Both pages take a package in place of stored
 * documents, and the table goes"): a tenant admin's draft package; or the one stored
 * document whose pane the page was opened from (`/analysis?document=<id>`). There is no list
 * of stored documents here.
 *
 * The page lists findings and nothing else. Every sentence of its own is a constant of
 * `analysisText.ts`, which a test reads. A finding's statement and a quote are a
 * document's or a model's words: React puts them in as text, never as HTML, and nothing
 * here reads markdown. What an analysis cost is sent to tenant admins only, and shown only
 * when it was sent.
 *
 * Above the findings stands an overview that code writes (owner, 2026-12-27): what the
 * documents hold and, for each thing compared across them, which gave a value and one of
 * three words: agree, differ, not compared.
 *
 * A draft package is analysed before it is signed (owner, 2026-12-27; tenant admins): its
 * files are uploaded on this page and are never kept as documents (`DraftPackage`). A
 * package's files have no name here but what the person said each one is, and none can be
 * opened: no route returns an uploaded file.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table, { type TableProps } from "@cloudscape-design/components/table";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import { type AnalysisFinding, type AnalysisOut, type AnalysisSummary, ApiError, call } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import {
  checkedFormName,
  COMPARED_TEXT,
  countsText,
  DISCLAIMER,
  documentLabels,
  EXPECTED_TEXT,
  FIELD_STATE_TEXT,
  findingsOf,
  FORM_STATE_TEXT,
  FOUND_NOWHERE,
  GAVE_NONE,
  GROUPS,
  heldText,
  isDocumentId,
  notShown,
  openLabel,
  placeLabel,
  quoted,
  receivedTime,
  removedText,
  requestedText,
  resultHeading,
  runMessage,
  SOURCE_TEXT,
  STATE_TEXT,
  statusText,
  TEXT,
  typeCounts,
  typeHeading,
  usageText,
} from "./analysisText";
import { DraftPackage } from "./DraftPackage";
import { packageRefusal, UPLOAD_TEXT } from "./packageText";

const WRAP = { overflowWrap: "anywhere" } as const;
const ONE_LINE = { whiteSpace: "nowrap" } as const;
const PLAIN_LIST = { margin: 0, paddingInlineStart: "1.4em" } as const;
const OVERVIEW_TABLE = { borderCollapse: "collapse", width: "100%", tableLayout: "fixed" } as const;
const OVERVIEW_CELL = { textAlign: "left", verticalAlign: "top", padding: "4px 12px 4px 0" } as const;

/** One finding: its statement, each place it rests on with the quoted words, and who made it. */
function Finding({
  finding,
  labels,
  documentIds,
  onOpen,
}: {
  finding: AnalysisFinding;
  labels: ReadonlyMap<number, string>;
  documentIds: ReadonlyMap<number, string>;
  onOpen: (documentId: string, page: number) => void;
}) {
  const source = SOURCE_TEXT[finding.source];
  return (
    <div data-testid="analysis-finding">
      <div style={WRAP} data-testid="analysis-statement">
        {finding.statement}
      </div>
      <ul style={PLAIN_LIST}>
        {finding.places.map((place, i) => {
          const documentId = documentIds.get(place.document);
          const where = placeLabel(labels, place);
          return (
            <li key={i} style={WRAP}>
              {documentId ? (
                <Button variant="inline-link" iconName="file" onClick={() => onOpen(documentId, place.page)}>
                  {where}
                </Button>
              ) : (
                where
              )}{" "}
              <span data-testid="analysis-quote">{quoted(place.quote)}</span>
              {place.barcode && <span data-testid="analysis-barcode"> {TEXT.fromBarcode}</span>}
            </li>
          );
        })}
      </ul>
      {source && (
        <Box variant="small" color="text-body-secondary" data-testid="analysis-source">
          {source}
        </Box>
      )}
    </div>
  );
}

/** The overview code wrote: what each document holds, and for each thing compared across the
 * documents, which gave a value and one of three words. Codes from the API, words from
 * `analysisText.ts`; a document is named as the list above names it. */
function Overview({ overview, labels }: { overview: NonNullable<AnalysisOut["overview"]>; labels: Map<number, string> }) {
  const name = (seq: number) => labels.get(seq) ?? String(seq);
  return (
    <div data-testid="analysis-overview">
      <Box variant="h3">{TEXT.overview}</Box>
      <Box variant="h4">{TEXT.overviewHolds}</Box>
      <ul style={PLAIN_LIST} data-testid="analysis-overview-holds">
        {overview.holds.map((held) => (
          <li key={held.document} style={WRAP}>
            {name(held.document)}: {heldText(held.forms)}
          </li>
        ))}
      </ul>
      <Box variant="h4">{TEXT.overviewCompared}</Box>
      <table style={OVERVIEW_TABLE} data-testid="analysis-overview-compared">
        <thead>
          <tr>
            <th style={OVERVIEW_CELL}>{TEXT.columnCompared}</th>
            <th style={OVERVIEW_CELL}>{TEXT.columnGave}</th>
            <th style={OVERVIEW_CELL}>{TEXT.columnResult}</th>
          </tr>
        </thead>
        <tbody>
          {overview.compared.map((thing) => (
            <tr key={thing.subject}>
              <td style={OVERVIEW_CELL}>{COMPARED_TEXT[thing.subject] ?? thing.subject}</td>
              <td style={{ ...OVERVIEW_CELL, ...WRAP }}>
                {thing.documents.length === 0 ? GAVE_NONE : thing.documents.map((seq) => <div key={seq}>{name(seq)}</div>)}
              </td>
              <td style={{ ...OVERVIEW_CELL, ...ONE_LINE }} data-state={thing.state}>
                {STATE_TEXT[thing.state] ?? STATE_TEXT.not_compared}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The group checked against the envelope type its person chose: each form present or not
 * found, each required field filled or not filled. Written by code; the type's titles and
 * names are the tenant's own. */
function TypeCheck({ check, labels }: { check: NonNullable<AnalysisOut["type_check"]>; labels: Map<number, string> }) {
  const name = (seq: number) => labels.get(seq) ?? String(seq);
  const formNames = new Map(check.forms.map((form) => [form.position, checkedFormName(form)]));
  return (
    <div data-testid="analysis-type-check">
      <Box variant="h3">{TEXT.typeCheck}</Box>
      <Box data-testid="analysis-type-heading">{typeHeading(check)}</Box>
      <Box data-testid="analysis-type-counts">{typeCounts(check)}</Box>
      <Box variant="h4">{TEXT.typeForms}</Box>
      <table style={OVERVIEW_TABLE} data-testid="analysis-type-forms">
        <thead>
          <tr>
            <th style={OVERVIEW_CELL}>{TEXT.columnForm}</th>
            <th style={OVERVIEW_CELL}>{TEXT.columnExpected}</th>
            <th style={OVERVIEW_CELL}>{TEXT.columnFoundIn}</th>
            <th style={OVERVIEW_CELL}>{TEXT.columnResult}</th>
          </tr>
        </thead>
        <tbody>
          {check.forms.map((form) => (
            <tr key={form.position}>
              <td style={{ ...OVERVIEW_CELL, ...WRAP }}>{checkedFormName(form)}</td>
              <td style={{ ...OVERVIEW_CELL, ...ONE_LINE }}>{form.expected ? EXPECTED_TEXT.expected : EXPECTED_TEXT.optional}</td>
              <td style={{ ...OVERVIEW_CELL, ...WRAP }}>
                {form.documents.length === 0 ? FOUND_NOWHERE : form.documents.map((seq) => <div key={seq}>{name(seq)}</div>)}
              </td>
              <td style={{ ...OVERVIEW_CELL, ...ONE_LINE }} data-state={form.state}>
                {FORM_STATE_TEXT[form.state] ?? FORM_STATE_TEXT.not_found}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <Box variant="h4">{TEXT.typeFields}</Box>
      {check.fields.length === 0 ? (
        <Box data-testid="analysis-type-no-fields">{TEXT.typeNoFields}</Box>
      ) : (
        <table style={OVERVIEW_TABLE} data-testid="analysis-type-fields">
          <thead>
            <tr>
              <th style={OVERVIEW_CELL}>{TEXT.columnField}</th>
              <th style={OVERVIEW_CELL}>{TEXT.columnOfForm}</th>
              <th style={OVERVIEW_CELL}>{TEXT.columnStoredAt}</th>
              <th style={OVERVIEW_CELL}>{TEXT.columnResult}</th>
            </tr>
          </thead>
          <tbody>
            {check.fields.map((field, i) => (
              <tr key={i}>
                <td style={{ ...OVERVIEW_CELL, ...WRAP }}>{field.name}</td>
                <td style={{ ...OVERVIEW_CELL, ...WRAP }}>{formNames.get(field.form) ?? ""}</td>
                <td style={{ ...OVERVIEW_CELL, ...WRAP }}>
                  {field.places.length === 0
                    ? FOUND_NOWHERE
                    : field.places.map((place, n) => <div key={n}>{placeLabel(labels, place)}</div>)}
                </td>
                <td style={{ ...OVERVIEW_CELL, ...ONE_LINE }} data-state={field.state}>
                  {FIELD_STATE_TEXT[field.state] ?? FIELD_STATE_TEXT.not_filled}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Box variant="small" color="text-body-secondary" data-testid="analysis-type-how">
        {TEXT.typeHow}
      </Box>
    </div>
  );
}

/** One analysis: its documents, its findings in two groups, the counts, and for a tenant
 * admin what it cost. Exported for the tests. */
export function AnalysisResult({
  result,
  onOpen,
}: {
  result: AnalysisOut;
  onOpen: (documentId: string, page?: number) => void;
}) {
  const labels = useMemo(() => documentLabels(result.document_list), [result.document_list]);
  // A draft package's files are no documents: there is nothing to open.
  const ofPackage = Boolean(result.package_id);
  const documentIds = useMemo(
    () => new Map(ofPackage ? [] : result.document_list.map((d) => [d.seq, d.document_id])),
    [ofPackage, result.document_list],
  );
  const hidden = notShown(result.not_shown);
  const failed = result.status === "failed";
  return (
    <SpaceBetween size="m">
      {failed && (
        <Alert type="error" data-testid="analysis-not-stored">
          {TEXT.notStored}
        </Alert>
      )}
      {ofPackage && (
        <Box color="text-body-secondary" data-testid="analysis-of-package">
          {result.removed_at ? removedText(result.removed_at) : TEXT.ofPackage}
        </Box>
      )}
      {!result.model_answered && !result.removed_at && (
        <Alert type="info" data-testid="analysis-model-did-not-answer">
          {TEXT.modelDidNotAnswer}
        </Alert>
      )}
      {!result.removed_at && (
      <div data-testid="analysis-documents">
        <Box variant="h3">{ofPackage ? TEXT.resultFiles : TEXT.resultDocuments}</Box>
        <ol style={PLAIN_LIST}>
          {result.document_list.map((document) => (
            <li key={document.seq} value={document.seq} style={WRAP}>
              {ofPackage ? (
                (labels.get(document.seq) ?? document.file_name)
              ) : (
                <Button variant="inline-link" iconName="file" onClick={() => onOpen(document.document_id)}>
                  {labels.get(document.seq) ?? document.file_name}
                </Button>
              )}
            </li>
          ))}
        </ol>
      </div>
      )}
      {result.overview && <Overview overview={result.overview} labels={labels} />}
      {result.type_check && <TypeCheck check={result.type_check} labels={labels} />}
      {GROUPS.map((group) => {
        const findings = findingsOf(result.finding_list, group.kind);
        if (findings.length === 0) return null;
        return (
          <div key={group.kind} data-testid={`analysis-${group.kind}s`}>
            <Box variant="h3">{group.title}</Box>
            <SpaceBetween size="s">
              {findings.map((finding) => (
                <Finding key={finding.seq} finding={finding} labels={labels} documentIds={documentIds} onOpen={onOpen} />
              ))}
            </SpaceBetween>
          </div>
        );
      })}
      {result.finding_list.length === 0 && !failed && !result.removed_at && (
        <Box data-testid="analysis-nothing-found">{result.model_answered ? TEXT.nothingFound : TEXT.nothingFoundByChecks}</Box>
      )}
      <Box data-testid="analysis-counts">{countsText(result)}</Box>
      {hidden && (
        <div data-testid="analysis-not-shown">
          <Box>{hidden.heading}</Box>
          <ul style={PLAIN_LIST}>
            {hidden.lines.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        </div>
      )}
      {result.usage && (
        <Box variant="small" color="text-body-secondary" data-testid="analysis-usage">
          {usageText(result.usage)}
        </Box>
      )}
    </SpaceBetween>
  );
}

export function ContractAnalysis() {
  const { api, me } = useSession();
  const isAdmin = me.role === "tenant-admin";
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const wanted = params.get("document");
  const documentId = isDocumentId(wanted) ? wanted : null;

  // The stored document the page was opened from, asked for by its ID.
  const fetchDocument = useCallback(
    async () =>
      documentId === null ? null : call(api.GET("/api/documents/{document_id}", { params: { path: { document_id: documentId } } })),
    [api, documentId],
  );
  const loaded = useLoad(fetchDocument);
  const stored = loaded.data?.id === documentId ? loaded.data : null;

  // The model: one of those the tenant allows, the default chosen to begin with.
  const fetchModels = useCallback(async () => call(api.GET("/api/analysis/models")), [api]);
  const models = useLoad(fetchModels);
  const [modelChoice, setModelChoice] = useState<string | null>(null);
  const modelOptions: SelectProps.Option[] = (models.data?.models ?? []).map((m) => ({ value: m.id, label: m.name }));
  const modelOption = modelOptions.find((o) => o.value === (modelChoice ?? models.data?.default)) ?? null;
  const noModel = models.data !== null && modelOptions.length === 0;

  // An envelope type to check the group against: optional, chosen by whoever runs it. A
  // list that cannot be read leaves the analysis as it is without the check.
  const fetchTypes = useCallback(async () => call(api.GET("/api/envelope-types")), [api]);
  const types = useLoad(fetchTypes);
  const [typeChoice, setTypeChoice] = useState<string | null>(null);
  const noType: SelectProps.Option = { value: "", label: TEXT.typeNone };
  const typeOptions: SelectProps.Option[] = [
    noType,
    ...(types.data?.envelope_types ?? [])
      .filter((type) => type.status === "active")
      .map((type) => ({ value: type.id, label: `${type.code} · ${type.title}` })),
  ];
  const typeOption = typeOptions.find((o) => o.value === (typeChoice ?? "")) ?? noType;

  // Earlier analyses, and the one that is shown.
  const fetchEarlier = useCallback(async () => call(api.GET("/api/analyses")), [api]);
  const earlier = useLoad(fetchEarlier);
  const [result, setResult] = useState<AnalysisOut | null>(null);
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);
  const [opening, setOpening] = useState<string | null>(null);
  const [openError, setOpenError] = useState<string | null>(null);
  const shown = useRef<HTMLDivElement>(null);
  const shownId = result?.id ?? null;
  useEffect(() => {
    // A result is shown above the list it may have been chosen from: move to it.
    if (shownId !== null) shown.current?.focus();
  }, [shownId]);

  // A draft package to analyse (tenant admins).
  const [packageId, setPackageId] = useState<string | null>(null);
  const [ranPackage, setRanPackage] = useState(false);

  const run = async (packaged: string | null) => {
    if ((packaged === null && stored === null) || !modelOption?.value) return;
    setRunning(true);
    setRanPackage(packaged !== null);
    setRunError(null);
    try {
      const out = await call(
        api.POST("/api/analyses", {
          body:
            packaged !== null
              ? {
                  package_id: packaged,
                  model_id: modelOption.value,
                  ...(typeOption.value ? { envelope_type_id: typeOption.value } : {}),
                }
              : {
                  document_ids: stored ? [stored.id] : [],
                  model_id: modelOption.value,
                  ...(typeOption.value ? { envelope_type_id: typeOption.value } : {}),
                },
        }),
      );
      setResult(out);
      await earlier.reload();
    } catch (caught) {
      setRunError((caught instanceof ApiError ? packageRefusal(caught.code) : null) ?? runMessage(caught));
    } finally {
      setRunning(false);
    }
  };

  const openEarlier = async (summary: AnalysisSummary) => {
    setOpening(summary.id);
    setOpenError(null);
    try {
      setResult(await call(api.GET("/api/analyses/{analysis_id}", { params: { path: { analysis_id: summary.id } } })));
    } catch (caught) {
      setOpenError(messageFor(caught));
    } finally {
      setOpening(null);
    }
  };

  const openPdf = async (documentId: string, pageNo?: number) => {
    setOpenError(null);
    try {
      const link = await call(api.GET("/api/documents/{document_id}/pdf-url", { params: { path: { document_id: documentId } } }));
      window.open(pageNo === undefined ? link.url : `${link.url}#page=${pageNo}`, "_blank", "noopener,noreferrer");
    } catch (caught) {
      setOpenError(messageFor(caught));
    }
  };

  const earlierColumns: TableProps.ColumnDefinition<AnalysisSummary>[] = [
    {
      id: "requested",
      header: TEXT.columnRequested,
      cell: (a) => (
        <Button
          variant="inline-link"
          ariaLabel={openLabel(a.requested_at)}
          loading={opening === a.id}
          onClick={() => void openEarlier(a)}
        >
          {requestedText(a.requested_at)}
        </Button>
      ),
    },
    { id: "documents", header: TEXT.columnDocuments, cell: (a) => a.documents },
    { id: "findings", header: TEXT.columnFindings, cell: (a) => a.findings },
    { id: "status", header: TEXT.columnStatus, cell: (a) => <span style={ONE_LINE}>{statusText(a.status)}</span> },
    // Who asked, and the model it was asked of: the API sends both to tenant admins only.
    ...(isAdmin
      ? [
          { id: "model", header: TEXT.columnModel, cell: (a: AnalysisSummary) => <span style={WRAP}>{a.model ?? "-"}</span> },
          { id: "requested_by", header: TEXT.columnRequestedBy, cell: (a: AnalysisSummary) => <span style={WRAP}>{a.requested_by ?? "-"}</span> },
        ]
      : []),
  ];

  // The model, in whichever of the two blocks is shown: only one of them is, at a time.
  const modelField = models.error ? (
    <Alert type="error" action={<Button onClick={() => void models.reload()}>{TEXT.retry}</Button>}>
      {models.error}
    </Alert>
  ) : noModel ? (
    <Alert type="warning" data-testid="analysis-no-model">
      {TEXT.noModel}
    </Alert>
  ) : (
    <FormField label={TEXT.model}>
      <Select
        selectedOption={modelOption}
        options={modelOptions}
        placeholder={TEXT.modelPlaceholder}
        loadingText={TEXT.loading}
        statusType={models.data === null ? "loading" : "finished"}
        onChange={({ detail }) => setModelChoice(detail.selectedOption.value ?? null)}
      />
    </FormField>
  );

  // The envelope type, likewise; shown once the tenant has an active one.
  const typeField = (help: string) =>
    typeOptions.length > 1 && (
      <FormField label={TEXT.typeField} description={help}>
        <Select
          data-testid="analysis-type-select"
          selectedOption={typeOption}
          options={typeOptions}
          onChange={({ detail }) => setTypeChoice(detail.selectedOption.value ?? null)}
        />
      </FormField>
    );

  return (
    <ContentLayout header={<Header variant="h1" description={TEXT.description}>{TEXT.title}</Header>}>
      <SpaceBetween size="m">
        <div data-testid="analysis-disclaimer">
          <Alert type="info">{result && result.disclaimer !== "" ? result.disclaimer : DISCLAIMER}</Alert>
        </div>
        {isAdmin && documentId === null && (
          <div data-testid="analysis-package">
          <Container header={<Header variant="h2" description={UPLOAD_TEXT.headingNote}>{UPLOAD_TEXT.heading}</Header>}>
            <SpaceBetween size="m">
              <DraftPackage chosen={packageId} onChoose={setPackageId} disabled={running} />
              {modelField}
              {typeField(TEXT.typeFieldPackageHelp)}
              <SpaceBetween direction="horizontal" size="s" alignItems="center">
                <span data-testid="analysis-run-package">
                  <Button
                    variant="primary"
                    loading={running && ranPackage}
                    disabled={packageId === null || modelOption === null || running}
                    onClick={() => void run(packageId)}
                  >
                    {TEXT.runPackage}
                  </Button>
                </span>
                {running && ranPackage && <Box>{TEXT.runningPackage}</Box>}
              </SpaceBetween>
              {runError && ranPackage && (
                <Alert type="error" dismissible onDismiss={() => setRunError(null)}>
                  <span data-testid="analysis-package-error">{runError}</span>
                </Alert>
              )}
            </SpaceBetween>
          </Container>
          </div>
        )}
        {!isAdmin && documentId === null && (
          <Container header={<Header variant="h2">{TEXT.storedDocument}</Header>}>
            <Box color="text-body-secondary" data-testid="analysis-from-history">
              {TEXT.fromHistory}
            </Box>
          </Container>
        )}
        {documentId !== null && (
        <Container
          header={
            <Header
              variant="h2"
              actions={isAdmin ? <Button onClick={() => void navigate("/analysis")}>{TEXT.packageInstead}</Button> : undefined}
            >
              {TEXT.storedDocument}
            </Header>
          }
        >
          <SpaceBetween size="m">
            {loaded.error ? (
              <Alert type="error" action={<Button onClick={() => void loaded.reload()}>{TEXT.retry}</Button>}>
                {loaded.error}
              </Alert>
            ) : (
              <div data-testid="analysis-chosen">
                {stored === null ? (
                  <Box color="text-body-secondary">{TEXT.loading}</Box>
                ) : (
                  <>
                    <div style={WRAP}>{stored.file_name}</div>
                    <Box variant="small" color="text-body-secondary">{`${TEXT.received} ${receivedTime(stored.received_at)}`}</Box>
                  </>
                )}
              </div>
            )}
            {modelField}
            {typeField(TEXT.typeFieldHelp)}
            <SpaceBetween direction="horizontal" size="s" alignItems="center">
              <Button
                variant="primary"
                loading={running && !ranPackage}
                disabled={stored === null || modelOption === null || (running && ranPackage)}
                onClick={() => void run(null)}
              >
                {TEXT.run}
              </Button>
              {running && !ranPackage && <Box data-testid="analysis-running">{TEXT.running}</Box>}
            </SpaceBetween>
            {runError && !ranPackage && (
              <Alert type="error" dismissible onDismiss={() => setRunError(null)}>
                <span data-testid="analysis-run-error">{runError}</span>
              </Alert>
            )}
          </SpaceBetween>
        </Container>
        )}
        {openError && (
          <Alert type="error" dismissible onDismiss={() => setOpenError(null)}>
            {openError}
          </Alert>
        )}
        {result && (
          <div ref={shown} tabIndex={-1} style={{ outline: "none" }} data-testid="analysis-result">
            <Container header={<Header variant="h2">{resultHeading(result.requested_at)}</Header>}>
              <AnalysisResult result={result} onOpen={(documentId, pageNo) => void openPdf(documentId, pageNo)} />
            </Container>
          </div>
        )}
        <Container header={<Header variant="h2" description={TEXT.earlierHelp}>{TEXT.earlier}</Header>}>
          {earlier.error ? (
            <Alert type="error" action={<Button onClick={() => void earlier.reload()}>{TEXT.retry}</Button>}>
              {earlier.error}
            </Alert>
          ) : (
            <div data-testid="analysis-earlier">
              <Table
                variant="embedded"
                columnDefinitions={earlierColumns}
                items={earlier.data ?? []}
                trackBy="id"
                wrapLines
                loading={earlier.data === null}
                loadingText={TEXT.loading}
                empty={TEXT.earlierNone}
              />
            </div>
          )}
        </Container>
      </SpaceBetween>
    </ContentLayout>
  );
}
