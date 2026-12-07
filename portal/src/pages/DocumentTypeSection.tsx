/**
 * A document's type, in its pane (owner, 2026-12-07, the demo slice).
 *
 * Everyone sees the type, its expected fields (found or not found in the document) and the
 * reasons for review its type ignored. A tenant admin assigns a type (a suggestion by title
 * match is offered, made in code), and on a document that needs review can choose reasons to
 * ignore for its type. A change applies when the document is processed again.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import Header from "@cloudscape-design/components/header";
import Modal from "@cloudscape-design/components/modal";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import { useCallback, useEffect, useState } from "react";

import { call, type DocTypeList, type DocumentTypeView } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import {
  CANNOT_BE_IGNORED,
  NOT_YET_APPLIED,
  nextIgnored,
  reasonChoices,
} from "./doctypes";
import { reviewText } from "./ingestionFormat";

const NONE = { value: "", label: "No type" };

export function DocumentTypeSection({
  documentId,
  status,
  canAct,
  onProcessAgain,
  onDocumentChanged,
}: {
  documentId: string;
  status: string;
  canAct: boolean;
  onProcessAgain: () => void;
  // The document's own status may have changed: the pane loads it again.
  onDocumentChanged: () => void;
}) {
  const { api } = useSession();
  const [view, setView] = useState<{
    id: string;
    data?: DocumentTypeView;
    error?: string;
  } | null>(null);
  const [types, setTypes] = useState<DocTypeList | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [ticked, setTicked] = useState<string[]>([]);
  const [applied, setApplied] = useState<string | null>(null);

  const fetchView = useCallback(
    () =>
      // A promise from the start: a request that throws at once is a failure like any other.
      Promise.resolve()
        .then(() =>
          Promise.all([
            call(
              api.GET("/api/documents/{document_id}/type", {
                params: { path: { document_id: documentId } },
              }),
            ),
            call(api.GET("/api/document-types")),
          ]),
        )
        .then(
          ([data, list]) => ({ id: documentId, data, list }),
          (caught: unknown) => ({ id: documentId, error: messageFor(caught) }),
        ),
    [api, documentId],
  );
  const keep = useCallback(
    (next: {
      id: string;
      data?: DocumentTypeView;
      list?: DocTypeList;
      error?: string;
    }) => {
      setView({ id: next.id, data: next.data, error: next.error });
      if (next.list) setTypes(next.list);
    },
    [],
  );
  useEffect(() => {
    void fetchView().then(keep);
  }, [fetchView, keep]);
  const load = async () => keep(await fetchView());

  const current = view?.id === documentId ? view : null;
  if (!current)
    return (
      <StatusIndicator type="loading">Loading document type</StatusIndicator>
    );
  if (current.error || !current.data) {
    return (
      <StatusIndicator type="warning">
        The document type could not be loaded.
      </StatusIndicator>
    );
  }
  const data = current.data;
  const active = (types?.types ?? []).filter((t) => t.status === "active");
  const suggested = data.type ? null : data.suggestions[0];
  const options = [
    NONE,
    ...active.map((t) => ({
      value: t.id,
      label: `${t.code} · ${t.title}`,
      tags: suggested?.type_id === t.id ? ["Suggested"] : undefined,
    })),
  ];
  const selected = data.type
    ? (options.find((o) => o.value === data.type?.id) ?? NONE)
    : NONE;

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setProblem(null);
    try {
      await work();
      await load();
    } catch (caught) {
      setProblem(messageFor(caught));
    } finally {
      setBusy(false);
    }
  };
  const assign = (typeId: string | null) =>
    run(() =>
      call(
        api.PUT("/api/documents/{document_id}/type", {
          params: { path: { document_id: documentId } },
          body: { type_id: typeId },
        }),
      ),
    );
  const choices = reasonChoices(data.review, data.ignorable);
  const saveIgnored = () =>
    run(async () => {
      if (!data.type) return;
      await call(
        api.PUT("/api/document-types/{type_id}/ignored-reasons", {
          params: { path: { type_id: data.type.id } },
          body: { reasons: nextIgnored(data.type.ignored_reasons, ticked, data.ignorable) },
        }),
      );
      // Applied to this document at once, with no model call (owner, 2026-12-07).
      const result = await call(api.POST("/api/documents/{document_id}/type/apply", { params: { path: { document_id: documentId } } }));
      setApplied(
        result.status === "ready"
          ? "The reasons are ignored for this type. The document is Ready, and questions now include it."
          : `Still needs review for: ${result.remaining.map(reviewText).join("; ")}.`,
      );
      setChoosing(false);
      onDocumentChanged();
    });

  return (
    <SpaceBetween size="s">
      <Header
        variant="h3"
        description="What kind of document this is, and the fields it is expected to have."
      >
        Document type
      </Header>
      {problem && <Alert type="error">{problem}</Alert>}
      {applied && (
        <Alert type="success" dismissible onDismiss={() => setApplied(null)}>
          {applied}
        </Alert>
      )}
      {canAct ? (
        <SpaceBetween direction="horizontal" size="xs" alignItems="center">
          <Select
            selectedOption={selected}
            options={options}
            ariaLabel="Document type"
            disabled={busy}
            onChange={({ detail }) =>
              void assign(detail.selectedOption.value || null)
            }
          />
          {suggested && (
            <Button
              disabled={busy}
              onClick={() => void assign(suggested.type_id)}
            >
              Use suggestion: {suggested.code}
            </Button>
          )}
        </SpaceBetween>
      ) : (
        <Box>
          {data.type ? `${data.type.code} · ${data.type.title}` : "No type"}
        </Box>
      )}
      {!canAct && suggested && (
        <Box color="text-body-secondary">
          Suggested: {suggested.code} · {suggested.title}
        </Box>
      )}
      {data.type && !data.applied && (
        <Alert
          type="info"
          action={
            canAct ? (
              <Button onClick={onProcessAgain}>Process again</Button>
            ) : undefined
          }
        >
          {NOT_YET_APPLIED}
        </Alert>
      )}
      {data.type && data.expected.length > 0 && (
        <Table
          variant="embedded"
          items={data.expected}
          wrapLines
          columnDefinitions={[
            { id: "name", header: "Expected field", cell: (f) => f.name },
            {
              id: "required",
              header: "Required",
              cell: (f) => (f.required ? "Yes" : "No"),
            },
            {
              id: "found",
              header: "In this document",
              cell: (f) =>
                f.present ? (
                  <StatusIndicator type="success">Found</StatusIndicator>
                ) : (
                  <StatusIndicator type={f.required ? "warning" : "stopped"}>
                    Not found
                  </StatusIndicator>
                ),
            },
          ]}
        />
      )}
      {data.ignored.length > 0 && (
        <Box>
          <strong>Ignored for this type:</strong>{" "}
          {data.ignored.map(reviewText).join("; ")}
        </Box>
      )}
      {canAct &&
        status === "needs_review" &&
        data.type &&
        choices.length > 0 && (
          <Box>
            <Button
              onClick={() => {
                setTicked([]);
                setChoosing(true);
              }}
            >
              Ignore review reasons for this type
            </Button>
          </Box>
        )}
      <Modal
        visible={choosing}
        header={`Ignore review reasons for ${data.type?.code ?? "this type"}`}
        onDismiss={() => setChoosing(false)}
        footer={
          <Box float="right">
            <SpaceBetween direction="horizontal" size="xs">
              <Button variant="link" onClick={() => setChoosing(false)}>
                Cancel
              </Button>
              <Button
                variant="primary"
                loading={busy}
                disabled={ticked.length === 0}
                onClick={() => void saveIgnored()}
              >
                Save
              </Button>
            </SpaceBetween>
          </Box>
        }
      >
        <SpaceBetween size="s">
          <Box>
            Every document of this type will no longer be sent to review for the
            reasons ticked. Each is still recorded and shown. Choose Process
            again to apply it to this document.
          </Box>
          {choices.map((c) => (
            <Checkbox
              key={c.code}
              checked={ticked.includes(c.code)}
              disabled={!c.ignorable}
              description={c.ignorable ? undefined : CANNOT_BE_IGNORED}
              onChange={({ detail }) =>
                setTicked((t) =>
                  detail.checked
                    ? [...t, c.code]
                    : t.filter((x) => x !== c.code),
                )
              }
            >
              {c.text}
            </Checkbox>
          ))}
        </SpaceBetween>
      </Modal>
    </SpaceBetween>
  );
}
