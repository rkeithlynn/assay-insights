/**
 * A document's envelope type, in its pane (owner, 2026-12-22, slice 1 of envelope types; the
 * demo's "Document type" before).
 *
 * Everyone sees the type, how the document came to have it, its expected fields (found or
 * not found in the document) and the reasons for review its type ignored. A tenant admin
 * gives a type or takes it away (a suggestion by title match is offered, made in code), on
 * a document that needs review can choose reasons to ignore for its type, and can save the
 * document as a new envelope type: a proposal built from what the document stores, which
 * the admin edits before anything is saved.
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
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import { useCallback, useEffect, useState } from "react";

import { type Api, call, type DocumentEnvelopeView, type EnvelopeList, type EnvelopeProposal } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { CODE_RULE, LIMITS, nextIgnored, reasonChoices } from "./doctypes";
import { codeProblem, fieldNameText, firstRepeat, FIX_FIELDS, kindText, NOT_YET_APPLIED, originText, textProblem } from "./envelopes";
import { formText, reviewText } from "./ingestionFormat";

const NONE = { value: "", label: "No type" };
export const CANNOT_BE_IGNORED = "Cannot be ignored";

// --- Save as a new envelope type --------------------------------------------------------------

interface ProposedFieldDraft {
  name: string;
  kind: string;
  sensitive: boolean;
  definitionId: string | null;
  include: boolean;
  required: boolean;
}

interface ProposedFormDraft {
  builtIn: string | null;
  code: string;
  title: string;
  pages: number;
  fields: ProposedFieldDraft[];
}

interface ProposalDraft {
  code: string;
  title: string;
  pagesMin: number | null;
  pagesMax: number | null;
  forms: ProposedFormDraft[];
}

export function proposalDraft(proposal: EnvelopeProposal): ProposalDraft {
  return {
    code: "",
    title: proposal.title ?? "",
    pagesMin: proposal.pages_min ?? null,
    pagesMax: proposal.pages_max ?? null,
    forms: proposal.forms.map((f) => ({
      builtIn: f.built_in_form ?? null,
      code: "",
      title: f.title ?? "",
      pages: f.pages_max,
      fields: f.fields.map((x) => ({
        name: x.name,
        kind: x.kind,
        sensitive: x.sensitive,
        definitionId: x.definition_id ?? null,
        include: true,
        required: false,
      })),
    })),
  };
}

/** What is wrong with a proposal as edited: the envelope type's code and title, and each
 * new form's. `taken`: every code the tenant has. */
export function proposalProblems(draft: ProposalDraft, taken: string[]): { code?: string; title?: string; forms: Record<number, { code?: string; title?: string }> } {
  const forms: Record<number, { code?: string; title?: string }> = {};
  const codes = [draft.code.trim(), ...draft.forms.map((f) => (f.builtIn ? "" : f.code.trim()))];
  const repeat = firstRepeat(codes);
  draft.forms.forEach((f, i) => {
    if (f.builtIn) return;
    const code = codeProblem(f.code, taken) ?? (repeat === i + 1 ? "Each code is used once." : undefined);
    const title = textProblem(f.title, LIMITS.titleMax, "a title");
    if (code ?? title) forms[i] = { ...(code ? { code } : {}), ...(title ? { title } : {}) };
  });
  const code = codeProblem(draft.code, taken);
  const title = textProblem(draft.title, LIMITS.titleMax, "a title");
  return { ...(code ? { code } : {}), ...(title ? { title } : {}), forms };
}

/** Save an edited proposal: the fields that are new, each new form, the envelope type, and
 * then the document's own type. One step after another; the first that fails stops it. */
export async function saveProposal(api: Api, documentId: string, draft: ProposalDraft): Promise<string> {
  const uses = [];
  for (const form of draft.forms) {
    if (form.builtIn) {
      uses.push({ built_in_form: form.builtIn, form_type_id: null, expected: true, pages_min: form.pages, pages_max: form.pages });
      continue;
    }
    const fields = [];
    for (const field of form.fields.filter((f) => f.include)) {
      const definition =
        field.definitionId ??
        (await call(api.POST("/api/field-definitions", { body: { name: field.name, kind: field.kind, sensitive: field.sensitive } }))).id;
      fields.push({ definition_id: definition, platform_field: null, required: field.required });
    }
    const made = await call(api.POST("/api/forms", { body: { code: form.code.trim(), title: form.title.trim(), title_hints: [], fields, status: "active" } }));
    uses.push({ form_type_id: made.id, built_in_form: null, expected: true, pages_min: form.pages, pages_max: form.pages });
  }
  const type = await call(
    api.POST("/api/envelope-types", {
      body: { code: draft.code.trim(), title: draft.title.trim(), pages_min: draft.pagesMin, pages_max: draft.pagesMax, forms: uses, status: "active" },
    }),
  );
  await call(api.PUT("/api/documents/{document_id}/envelope", { params: { path: { document_id: documentId } }, body: { envelope_type_id: type.id } }));
  return type.code;
}

function ProposalDialog({
  documentId,
  proposal,
  taken,
  onClose,
  onSaved,
}: {
  documentId: string;
  proposal: EnvelopeProposal;
  taken: string[];
  onClose: () => void;
  onSaved: (code: string) => void;
}) {
  const { api } = useSession();
  const [draft, setDraft] = useState<ProposalDraft>(() => proposalDraft(proposal));
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const wrong = proposalProblems(draft, taken);
  const invalid = Boolean(wrong.code ?? wrong.title) || Object.keys(wrong.forms).length > 0;

  const setForm = (index: number, change: Partial<ProposedFormDraft>) =>
    setDraft((d) => ({ ...d, forms: d.forms.map((f, i) => (i === index ? { ...f, ...change } : f)) }));
  const setField = (form: number, index: number, change: Partial<ProposedFieldDraft>) =>
    setDraft((d) => ({
      ...d,
      forms: d.forms.map((f, i) => (i === form ? { ...f, fields: f.fields.map((x, j) => (j === index ? { ...x, ...change } : x)) } : f)),
    }));

  const save = async () => {
    setTried(true);
    if (invalid) {
      setProblem(FIX_FIELDS);
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      onSaved(await saveProposal(api, documentId, draft));
    } catch (caught) {
      // What was saved before the failure stays, and is on Settings.
      setProblem(`${messageFor(caught)} Anything saved before this is on Settings.`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      visible
      size="large"
      header="Save as a new envelope type"
      // A click outside never loses typed work.
      onDismiss={({ detail }) => {
        if (detail.reason !== "overlay") onClose();
      }}
      footer={
        <Box float="right">
          <SpaceBetween direction="horizontal" size="xs">
            <Button variant="link" onClick={onClose}>
              Cancel
            </Button>
            <Button variant="primary" loading={busy} onClick={() => void save()}>
              Save
            </Button>
          </SpaceBetween>
        </Box>
      }
    >
      <Form errorText={problem && (problem !== FIX_FIELDS || invalid) ? problem : undefined}>
        <SpaceBetween size="m">
          <Box>
            Proposed from what this document stores: its forms in order, and each form's fields. Nothing is saved until you choose Save. Check each name
            before you do.
          </Box>
          <FormField label="Envelope type code" description={CODE_RULE} errorText={tried ? wrong.code : undefined}>
            <Input value={draft.code} ariaLabel="Envelope type code" onChange={({ detail }) => setDraft({ ...draft, code: detail.value.toUpperCase() })} />
          </FormField>
          <FormField label="Envelope type title" errorText={tried ? wrong.title : undefined}>
            <Input value={draft.title} ariaLabel="Envelope type title" onChange={({ detail }) => setDraft({ ...draft, title: detail.value })} />
          </FormField>
          {draft.forms.map((form, i) =>
            form.builtIn ? (
              <Box key={i}>
                <strong>Form {i + 1}:</strong> {formText(form.builtIn)} (built in)
              </Box>
            ) : (
              <SpaceBetween key={i} size="xs">
                <Box>
                  <strong>Form {i + 1}:</strong> a new form of yours
                </Box>
                <SpaceBetween direction="horizontal" size="xs">
                  <FormField label="Code" errorText={tried ? wrong.forms[i]?.code : undefined}>
                    <Input value={form.code} ariaLabel={`Form ${i + 1} code`} onChange={({ detail }) => setForm(i, { code: detail.value.toUpperCase() })} />
                  </FormField>
                  <FormField label="Title" errorText={tried ? wrong.forms[i]?.title : undefined}>
                    <Input value={form.title} ariaLabel={`Form ${i + 1} title`} onChange={({ detail }) => setForm(i, { title: detail.value })} />
                  </FormField>
                </SpaceBetween>
                {form.fields.length > 0 && (
                  <Table
                    variant="embedded"
                    items={form.fields.map((field, j) => ({ field, j }))}
                    wrapLines
                    columnDefinitions={[
                      {
                        id: "include",
                        header: "Field",
                        cell: ({ field, j }) => (
                          <Checkbox checked={field.include} onChange={({ detail }) => setField(i, j, { include: detail.checked })}>
                            {field.name}
                          </Checkbox>
                        ),
                      },
                      { id: "kind", header: "Kind", cell: ({ field }) => (field.sensitive ? `${kindText(field.kind)}, sensitive` : kindText(field.kind)) },
                      { id: "known", header: "", cell: ({ field }) => (field.definitionId ? "One of your fields" : "New field") },
                      {
                        id: "required",
                        header: "Required",
                        cell: ({ field, j }) => (
                          <Checkbox
                            checked={field.required}
                            disabled={!field.include}
                            ariaLabel={`${field.name} is required`}
                            onChange={({ detail }) => setField(i, j, { required: detail.checked })}
                          />
                        ),
                      },
                    ]}
                  />
                )}
              </SpaceBetween>
            ),
          )}
        </SpaceBetween>
      </Form>
    </Modal>
  );
}

// --- The section ------------------------------------------------------------------------------

export function EnvelopeTypeSection({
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
  const [view, setView] = useState<{ id: string; data?: DocumentEnvelopeView; error?: string } | null>(null);
  const [types, setTypes] = useState<EnvelopeList | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [ticked, setTicked] = useState<string[]>([]);
  const [said, setSaid] = useState<string | null>(null);
  const [proposal, setProposal] = useState<{ data: EnvelopeProposal; taken: string[] } | null>(null);

  const fetchView = useCallback(
    () =>
      // A promise from the start: a request that throws at once is a failure like any other.
      Promise.resolve()
        .then(() =>
          Promise.all([
            call(api.GET("/api/documents/{document_id}/envelope", { params: { path: { document_id: documentId } } })),
            call(api.GET("/api/envelope-types")),
          ]),
        )
        .then(
          ([data, list]) => ({ id: documentId, data, list }),
          (caught: unknown) => ({ id: documentId, error: messageFor(caught) }),
        ),
    [api, documentId],
  );
  const keep = useCallback((next: { id: string; data?: DocumentEnvelopeView; list?: EnvelopeList; error?: string }) => {
    setView({ id: next.id, data: next.data, error: next.error });
    if (next.list) setTypes(next.list);
  }, []);
  useEffect(() => {
    void fetchView().then(keep);
  }, [fetchView, keep]);
  const load = async () => keep(await fetchView());

  const current = view?.id === documentId ? view : null;
  if (!current) return <StatusIndicator type="loading">Loading envelope type</StatusIndicator>;
  if (current.error || !current.data) return <StatusIndicator type="warning">The envelope type could not be loaded.</StatusIndicator>;
  const data = current.data;
  const type = data.envelope_type ?? null;
  const active = (types?.envelope_types ?? []).filter((t) => t.status === "active");
  const suggested = type ? null : data.suggestions[0];
  const options = [
    NONE,
    ...active.map((t) => ({
      value: t.id,
      label: `${t.code} · ${t.title}`,
      tags: suggested?.envelope_type_id === t.id ? ["Suggested"] : undefined,
    })),
  ];
  const selected = type ? (options.find((o) => o.value === type.id) ?? { value: type.id, label: `${type.code} · ${type.title}` }) : NONE;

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
    run(() => call(api.PUT("/api/documents/{document_id}/envelope", { params: { path: { document_id: documentId } }, body: { envelope_type_id: typeId } })));
  const choices = reasonChoices(data.review, data.ignorable);
  const saveIgnored = () =>
    run(async () => {
      if (!type) return;
      await call(
        api.PUT("/api/envelope-types/{envelope_id}/ignored-reasons", {
          params: { path: { envelope_id: type.id } },
          body: { reasons: nextIgnored(type.ignored_reasons, ticked, data.ignorable) },
        }),
      );
      // Applied to this document at once, with no model call (owner, 2026-12-07).
      const result = await call(api.POST("/api/documents/{document_id}/envelope/apply", { params: { path: { document_id: documentId } } }));
      setSaid(
        result.status === "ready"
          ? "The reasons are ignored for this type. The document is Ready, and questions now include it."
          : `Still needs review for: ${result.remaining.map(reviewText).join("; ")}.`,
      );
      setChoosing(false);
      onDocumentChanged();
    });
  const propose = () =>
    run(async () => {
      const [made, forms] = await Promise.all([
        call(api.POST("/api/envelope-types/proposal", { body: { document_id: documentId } })),
        call(api.GET("/api/forms")),
      ]);
      setProposal({ data: made, taken: [...forms.forms.map((f) => f.code), ...(types?.envelope_types ?? []).map((t) => t.code)] });
    });
  const origin = originText(data.origin, data.assigned_by, typeof data.assigned_at === "string" ? data.assigned_at : null);

  return (
    <SpaceBetween size="s">
      <Header variant="h3" description="What kind of envelope this document is, and the fields its forms are expected to have.">
        Envelope type
      </Header>
      {problem && <Alert type="error">{problem}</Alert>}
      {said && (
        <Alert type="success" dismissible onDismiss={() => setSaid(null)}>
          {said}
        </Alert>
      )}
      {canAct ? (
        <SpaceBetween direction="horizontal" size="xs" alignItems="center">
          <Select
            selectedOption={selected}
            options={options}
            ariaLabel="Envelope type"
            disabled={busy}
            onChange={({ detail }) => void assign(detail.selectedOption.value || null)}
          />
          {suggested && (
            <Button disabled={busy} onClick={() => void assign(suggested.envelope_type_id)}>
              Use suggestion: {suggested.code}
            </Button>
          )}
          {!type && (
            <Button disabled={busy} onClick={() => void propose()}>
              Save as a new envelope type
            </Button>
          )}
        </SpaceBetween>
      ) : (
        <Box>{type ? `${type.code} · ${type.title}` : "No type"}</Box>
      )}
      {origin && (
        <Box color="text-body-secondary" data-testid="envelope-origin">
          {origin}
        </Box>
      )}
      {!canAct && suggested && (
        <Box color="text-body-secondary">
          Suggested: {suggested.code} · {suggested.title}
        </Box>
      )}
      {type && !data.applied && (
        <Alert type="info" action={canAct ? <Button onClick={onProcessAgain}>Process again</Button> : undefined}>
          {NOT_YET_APPLIED}
        </Alert>
      )}
      {type && data.applied && data.applied_version != null && data.applied_version !== type.version && (
        <Box color="text-body-secondary">
          This document was last processed with version {data.applied_version} of the type; the type is now at version {type.version}.
        </Box>
      )}
      {type && data.expected.length > 0 && (
        <Table
          variant="embedded"
          items={data.expected}
          wrapLines
          columnDefinitions={[
            { id: "name", header: "Expected field", cell: (f) => fieldNameText(f.name, f.platform) },
            { id: "required", header: "Required", cell: (f) => (f.required ? "Yes" : "No") },
            {
              id: "found",
              header: "In this document",
              cell: (f) =>
                f.present ? <StatusIndicator type="success">Found</StatusIndicator> : <StatusIndicator type={f.required ? "warning" : "stopped"}>Not found</StatusIndicator>,
            },
          ]}
        />
      )}
      {data.ignored.length > 0 && (
        <Box>
          <strong>Ignored for this type:</strong> {data.ignored.map(reviewText).join("; ")}
        </Box>
      )}
      {canAct && status === "needs_review" && type && choices.length > 0 && (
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
        header={`Ignore review reasons for ${type?.code ?? "this type"}`}
        onDismiss={() => setChoosing(false)}
        footer={
          <Box float="right">
            <SpaceBetween direction="horizontal" size="xs">
              <Button variant="link" onClick={() => setChoosing(false)}>
                Cancel
              </Button>
              <Button variant="primary" loading={busy} disabled={ticked.length === 0} onClick={() => void saveIgnored()}>
                Save
              </Button>
            </SpaceBetween>
          </Box>
        }
      >
        <SpaceBetween size="s">
          <Box>
            Every document of this type will no longer be sent to review for the reasons ticked. Each is still recorded and shown. Choose Process again to
            apply it to this document.
          </Box>
          {choices.map((c) => (
            <Checkbox
              key={c.code}
              checked={ticked.includes(c.code)}
              disabled={!c.ignorable}
              description={c.ignorable ? undefined : CANNOT_BE_IGNORED}
              onChange={({ detail }) => setTicked((t) => (detail.checked ? [...t, c.code] : t.filter((x) => x !== c.code)))}
            >
              {c.text}
            </Checkbox>
          ))}
        </SpaceBetween>
      </Modal>
      {proposal && (
        <ProposalDialog
          documentId={documentId}
          proposal={proposal.data}
          taken={proposal.taken}
          onClose={() => setProposal(null)}
          onSaved={(code) => {
            setProposal(null);
            setSaid(`Envelope type ${code} saved, and given to this document.`);
            void load();
            onDocumentChanged();
          }}
        />
      )}
    </SpaceBetween>
  );
}
