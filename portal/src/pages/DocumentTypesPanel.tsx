/**
 * Document types on Settings (tenant admin; owner, 2026-12-07, the demo slice).
 *
 * A type is a code, a title, a few title hints (words a document of the type shows in its
 * titles or file name, for the suggestion), the fields a document of the type is expected to
 * have (each optional unless marked required), and the reasons for review the type ignores.
 * A type is assigned to a document in its pane. Changes apply to a document the next time it
 * is processed.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import Form from "@cloudscape-design/components/form";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Modal from "@cloudscape-design/components/modal";
import Multiselect from "@cloudscape-design/components/multiselect";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table from "@cloudscape-design/components/table";
import Textarea from "@cloudscape-design/components/textarea";
import { useCallback, useState } from "react";

import { ApiError, call, type DocType, type DocTypeList } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import {
  checkDraft,
  CODE_RULE,
  CODE_TAKEN,
  dismissDecision,
  type DraftProblems,
  FIELD_KINDS,
  fieldsSummary,
  hasProblems,
  parseHints,
} from "./doctypes";
import { reviewText } from "./ingestionFormat";

interface FieldDraft {
  name: string;
  kind: string;
  required: boolean;
}

interface Draft {
  id: string | null;
  code: string;
  title: string;
  hints: string;
  fields: FieldDraft[];
  ignored: string[];
  status: string;
}

const EMPTY: Draft = {
  id: null,
  code: "",
  title: "",
  hints: "",
  fields: [{ name: "", kind: "text", required: false }],
  ignored: [],
  status: "active",
};

const FIX_FIELDS = "Correct the fields marked below.";

function draftOf(type: DocType): Draft {
  return {
    id: type.id,
    code: type.code,
    title: type.title,
    hints: type.title_hints.join(", "),
    fields: type.fields.map((f) => ({
      name: f.name,
      kind: f.kind,
      required: f.required,
    })),
    ignored: type.ignored_reasons,
    status: type.status,
  };
}

export function DocumentTypesPanel() {
  const { api } = useSession();
  const fetchTypes = useCallback(
    async (): Promise<DocTypeList> => call(api.GET("/api/document-types")),
    [api],
  );
  const { data, error, reload } = useLoad(fetchTypes);
  const [draft, setDraft] = useState<Draft | null>(null);
  // The draft as opened, to tell unsaved work; and whether Save has been tried, after which
  // each field shows what is wrong with it as it is typed.
  const [opened, setOpened] = useState<Draft | null>(null);
  const [tried, setTried] = useState(false);
  const [asking, setAsking] = useState(false);
  const [codeTaken, setCodeTaken] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const openDraft = (d: Draft) => {
    setDraft(d);
    setOpened(d);
    setTried(false);
    setAsking(false);
    setCodeTaken(null);
    setProblem(null);
  };
  const close = () => {
    setDraft(null);
    setOpened(null);
    setAsking(false);
  };
  const dirty = draft !== null && JSON.stringify(draft) !== JSON.stringify(opened);
  const requestClose = (reason?: string) => {
    const decision = dismissDecision(reason, dirty);
    if (decision === "close") close();
    else if (decision === "ask") setAsking(true);
  };
  const takenCodes = (data?.types ?? []).filter((t) => t.id !== draft?.id).map((t) => t.code);
  const found: DraftProblems = draft ? checkDraft(draft, takenCodes) : { fields: {} };
  if (draft && codeTaken !== null && codeTaken === draft.code.trim() && !found.code) found.code = CODE_TAKEN;
  const shown: DraftProblems = tried ? found : { fields: {} };

  const save = async () => {
    if (!draft) return;
    setTried(true);
    if (hasProblems(found)) {
      setProblem(FIX_FIELDS);
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      const body = {
        title: draft.title.trim(),
        status: draft.status,
        title_hints: parseHints(draft.hints),
        fields: draft.fields
          .filter((f) => f.name.trim())
          .map((f) => ({ ...f, name: f.name.trim() })),
      };
      const saved = draft.id
        ? await call(
            api.PUT("/api/document-types/{type_id}", {
              params: { path: { type_id: draft.id } },
              body,
            }),
          )
        : await call(
            api.POST("/api/document-types", {
              body: { ...body, code: draft.code.trim() },
            }),
          );
      await call(
        api.PUT("/api/document-types/{type_id}/ignored-reasons", {
          params: { path: { type_id: saved.id } },
          body: { reasons: draft.ignored },
        }),
      );
      close();
      setNotice(`Document type ${saved.code} saved.`);
      await reload();
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "document_type_code_taken") {
        setCodeTaken(draft.code.trim());
        setProblem(FIX_FIELDS);
      } else {
        setProblem(messageFor(caught));
      }
    } finally {
      setBusy(false);
    }
  };

  const setField = (index: number, change: Partial<FieldDraft>) =>
    setDraft((d) =>
      d
        ? {
            ...d,
            fields: d.fields.map((f, i) =>
              i === index ? { ...f, ...change } : f,
            ),
          }
        : d,
    );

  return (
    <SpaceBetween size="m">
      {notice && (
        <Alert type="success" dismissible onDismiss={() => setNotice(null)}>
          {notice}
        </Alert>
      )}
      {error ? (
        <Alert
          type="error"
          action={<Button onClick={() => void reload()}>Retry</Button>}
        >
          {error}
        </Alert>
      ) : (
        <Table
          variant="container"
          data-testid="document-types"
          loading={data === null}
          loadingText="Loading"
          items={data?.types ?? []}
          wrapLines
          header={
            <Header
              variant="h2"
              description="The kinds of document your organization processes, the fields each is expected to have, and the reasons for review each ignores. Assign a type in a document's pane."
              actions={
                <Button onClick={() => openDraft({ ...EMPTY })}>
                  New document type
                </Button>
              }
            >
              Document types
            </Header>
          }
          empty={<Box textAlign="center">No document types yet.</Box>}
          columnDefinitions={[
            { id: "code", header: "Code", cell: (t) => t.code },
            { id: "title", header: "Title", cell: (t) => t.title },
            {
              id: "fields",
              header: "Expected fields",
              cell: (t) => fieldsSummary(t.fields),
            },
            {
              id: "ignored",
              header: "Reasons ignored",
              cell: (t) =>
                t.ignored_reasons.length
                  ? t.ignored_reasons.map(reviewText).join("; ")
                  : "None",
            },
            {
              id: "status",
              header: "Status",
              cell: (t) => (t.status === "active" ? "Active" : "Retired"),
            },
            {
              id: "edit",
              header: "",
              cell: (t) => (
                <Button
                  variant="inline-link"
                  ariaLabel={`Edit ${t.code}`}
                  onClick={() => openDraft(draftOf(t))}
                >
                  Edit
                </Button>
              ),
            },
          ]}
        />
      )}
      <Modal
        visible={draft !== null}
        size="large"
        header={
          draft?.id ? `Edit document type ${draft.code}` : "New document type"
        }
        // A click outside never loses typed work; the close button and Escape ask first.
        onDismiss={({ detail }) => requestClose(detail.reason)}
        footer={
          asking ? (
            <SpaceBetween direction="horizontal" size="xs" alignItems="center">
              <Box variant="span" data-testid="discard-question">
                Discard your changes to this document type?
              </Box>
              <Button onClick={() => setAsking(false)}>Keep editing</Button>
              <Button variant="primary" onClick={close}>
                Discard
              </Button>
            </SpaceBetween>
          ) : (
            <Box float="right">
              <SpaceBetween direction="horizontal" size="xs">
                <Button variant="link" onClick={() => requestClose("cancel")}>
                  Cancel
                </Button>
                <Button variant="primary" loading={busy} onClick={() => void save()}>
                  Save
                </Button>
              </SpaceBetween>
            </Box>
          )
        }
      >
        {draft && (
          <Form errorText={problem && (problem !== FIX_FIELDS || hasProblems(shown)) ? problem : undefined}>
            <SpaceBetween size="m">
              <FormField
                label="Code"
                description={CODE_RULE}
                errorText={shown.code}
              >
                <Input
                  value={draft.code}
                  disabled={draft.id !== null}
                  ariaLabel="Code"
                  onChange={({ detail }) =>
                    setDraft({ ...draft, code: detail.value.toUpperCase() })
                  }
                />
              </FormField>
              <FormField label="Title" errorText={shown.title}>
                <Input
                  value={draft.title}
                  ariaLabel="Title"
                  onChange={({ detail }) =>
                    setDraft({ ...draft, title: detail.value })
                  }
                />
              </FormField>
              {draft.id && (
                <Checkbox
                  checked={draft.status === "retired"}
                  onChange={({ detail }) =>
                    setDraft({
                      ...draft,
                      status: detail.checked ? "retired" : "active",
                    })
                  }
                >
                  Retired: no longer offered for documents
                </Checkbox>
              )}
              <FormField
                label="Title hints"
                description="Words a document of this type shows in its titles or file name, separated by commas. Used to suggest the type. At most 5."
                errorText={shown.hints}
              >
                <Textarea
                  value={draft.hints}
                  rows={2}
                  ariaLabel="Title hints"
                  onChange={({ detail }) =>
                    setDraft({ ...draft, hints: detail.value })
                  }
                />
              </FormField>
              <FormField
                label="Expected fields"
                description="Each is optional unless marked required. A required field that is not found sends the document to review."
                errorText={shown.fieldList}
              >
                <SpaceBetween size="xs">
                  {draft.fields.map((f, i) => (
                    <SpaceBetween
                      key={i}
                      direction="horizontal"
                      size="xs"
                      alignItems="center"
                    >
                      <FormField errorText={shown.fields[i]}>
                        <Input
                          value={f.name}
                          placeholder="Field name"
                          ariaLabel={`Field ${i + 1} name`}
                          invalid={shown.fields[i] !== undefined}
                          onChange={({ detail }) =>
                            setField(i, { name: detail.value })
                          }
                        />
                      </FormField>
                      <Select
                        selectedOption={
                          FIELD_KINDS.find((k) => k.value === f.kind) ??
                          FIELD_KINDS[0] ??
                          null
                        }
                        options={FIELD_KINDS}
                        ariaLabel={`Field ${i + 1} kind`}
                        onChange={({ detail }) =>
                          setField(i, {
                            kind: detail.selectedOption.value ?? "text",
                          })
                        }
                      />
                      <Checkbox
                        checked={f.required}
                        onChange={({ detail }) =>
                          setField(i, { required: detail.checked })
                        }
                      >
                        Required
                      </Checkbox>
                      <Button
                        variant="icon"
                        iconName="remove"
                        ariaLabel={`Remove field ${i + 1}`}
                        onClick={() =>
                          setDraft({
                            ...draft,
                            fields: draft.fields.filter((_, j) => j !== i),
                          })
                        }
                      />
                    </SpaceBetween>
                  ))}
                  <Button
                    onClick={() =>
                      setDraft({
                        ...draft,
                        fields: [
                          ...draft.fields,
                          { name: "", kind: "text", required: false },
                        ],
                      })
                    }
                  >
                    Add field
                  </Button>
                </SpaceBetween>
              </FormField>
              <FormField
                label="Reasons for review to ignore"
                description="A document of this type is not sent to review for these. Each is still recorded and shown. Some reasons can never be ignored."
              >
                <Multiselect
                  selectedOptions={draft.ignored.map((c) => ({
                    value: c,
                    label: reviewText(c),
                  }))}
                  options={(data?.ignorable ?? []).map((c) => ({
                    value: c,
                    label: reviewText(c),
                  }))}
                  placeholder="None"
                  ariaLabel="Reasons for review to ignore"
                  onChange={({ detail }) =>
                    setDraft({
                      ...draft,
                      ignored: detail.selectedOptions
                        .map((o) => o.value ?? "")
                        .filter(Boolean),
                    })
                  }
                />
              </FormField>
            </SpaceBetween>
          </Form>
        )}
      </Modal>
    </SpaceBetween>
  );
}
