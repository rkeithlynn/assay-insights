/**
 * Fields, forms and envelope types on Settings (tenant admin; owner, 2026-12-22, slice 1 of
 * envelope types; the demo's "Document types" before).
 *
 * - **Fields**: the tenant's own field definitions (a name and a kind, shared by every form
 *   that uses them), and the platform's own, shown as such and not editable.
 * - **Forms**: a code, a title, title hints and the fields a form uses, each optional
 *   unless marked required. Saving a form that envelope types hold says first which ones
 *   the change reaches: a new version of the form is a new version of each.
 * - **Envelope types**: a code, a title, the forms in order (one of the tenant's or a
 *   built-in one) and the reasons for review the type ignores.
 *
 * A type is given to a document in its pane, or chosen for a batch on Upload.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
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
import { type CSSProperties, type ReactNode, useCallback, useState } from "react";

import {
  ApiError,
  call,
  type DefinitionList,
  type EnvelopeList,
  type EnvelopeType,
  type FieldDefinition,
  type FormList,
  type FormType,
} from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import { CODE_RULE, dismissDecision, LIMITS, parseHints } from "./doctypes";
import {
  BUILT_IN_PREFIX,
  CODE_TAKEN,
  codeProblem,
  ENVELOPE_FORMS_MAX,
  FIELD_KINDS,
  fieldChoices,
  fieldNameText,
  fieldsSummary,
  fieldUseOf,
  firstRepeat,
  FIX_FIELDS,
  formsSummary,
  formUseOf,
  hintsProblem,
  kindText,
  NAME_IS_THE_PLATFORMS,
  NAME_TAKEN,
  nameProblem,
  pagesOf,
  pagesProblem,
  pagesText,
  PLATFORM_PREFIX,
  reachText,
  REQUIRED_EVERYWHERE,
  SENSITIVE_STAYS,
  textProblem,
} from "./envelopes";
import { formText, reviewText } from "./ingestionFormat";

interface Lists {
  definitions: DefinitionList;
  forms: FormList;
  types: EnvelopeList;
}

// A row of a dialog's list: the choice takes the room there is, what follows keeps its own.
const FIELD_ROW: CSSProperties = { display: "grid", gridTemplateColumns: "minmax(0, 1fr) auto auto", gap: "8px", alignItems: "center" };
const HELD_ROW: CSSProperties = { display: "grid", gridTemplateColumns: "minmax(0, 1fr) auto 8rem 8rem auto", gap: "8px", alignItems: "center" };
const PAGES_ROW: CSSProperties = { display: "grid", gridTemplateColumns: "8rem 8rem", gap: "8px" };

const statusText = (status: string) => (status === "active" ? "Active" : "Retired");

/** A dialog that never loses typed work to a click outside, and asks before discarding it. */
function EditDialog({
  visible,
  header,
  what,
  dirty,
  busy,
  problem,
  confirm,
  onClose,
  onSave,
  children,
}: {
  visible: boolean;
  header: string;
  what: string;
  dirty: boolean;
  busy: boolean;
  problem: string | null;
  // Said in the footer before the save goes ahead, with its own two buttons.
  confirm?: { text: string; onKeep: () => void; onGo: () => void } | null;
  onClose: () => void;
  onSave: () => void;
  children: ReactNode;
}) {
  const [asking, setAsking] = useState(false);
  const close = () => {
    setAsking(false);
    onClose();
  };
  const requestClose = (reason?: string) => {
    const decision = dismissDecision(reason, dirty);
    if (decision === "close") close();
    else if (decision === "ask") setAsking(true);
  };
  // Not in the page at all while it is closed: three panels would otherwise keep three
  // hidden dialogs there.
  if (!visible) return null;
  return (
    <Modal
      visible
      size="large"
      header={header}
      onDismiss={({ detail }) => requestClose(detail.reason)}
      footer={
        asking ? (
          <SpaceBetween direction="horizontal" size="xs" alignItems="center">
            <Box variant="span" data-testid="discard-question">
              Discard your changes to this {what}?
            </Box>
            <Button onClick={() => setAsking(false)}>Keep editing</Button>
            <Button variant="primary" onClick={close}>
              Discard
            </Button>
          </SpaceBetween>
        ) : confirm ? (
          <SpaceBetween direction="horizontal" size="xs" alignItems="center">
            <Box variant="span" data-testid="reach-question">
              {confirm.text}
            </Box>
            <Button onClick={confirm.onKeep}>Keep editing</Button>
            <Button variant="primary" loading={busy} onClick={confirm.onGo}>
              Save
            </Button>
          </SpaceBetween>
        ) : (
          <Box float="right">
            <SpaceBetween direction="horizontal" size="xs">
              <Button variant="link" onClick={() => requestClose("cancel")}>
                Cancel
              </Button>
              <Button variant="primary" loading={busy} onClick={onSave}>
                Save
              </Button>
            </SpaceBetween>
          </Box>
        )
      }
    >
      <Form errorText={problem ?? undefined}>{children}</Form>
    </Modal>
  );
}

// --- Fields ---------------------------------------------------------------------------------

interface FieldDraft {
  id: string | null;
  name: string;
  kind: string;
  sensitive: boolean;
  wasSensitive: boolean;
  status: string;
}

function FieldsPanel({ lists, reload, say }: { lists: Lists | null; reload: () => Promise<void>; say: (text: string) => void }) {
  const { api } = useSession();
  const [draft, setDraft] = useState<FieldDraft | null>(null);
  const [opened, setOpened] = useState<FieldDraft | null>(null);
  const [tried, setTried] = useState(false);
  const [refused, setRefused] = useState<{ name: string; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const open = (d: FieldDraft) => {
    setDraft(d);
    setOpened(d);
    setTried(false);
    setRefused(null);
    setProblem(null);
  };
  const all = lists?.definitions.definitions ?? [];
  const platform = lists?.definitions.platform ?? [];
  const taken = all.filter((d) => d.status === "active" && d.id !== draft?.id).map((d) => d.name);
  let wrong = draft && draft.status === "active" ? nameProblem(draft.name, taken, platform.map((p) => p.name)) : undefined;
  if (draft && !wrong && refused?.name === draft.name.trim()) wrong = refused.text;

  const save = async () => {
    if (!draft) return;
    setTried(true);
    if (wrong) {
      setProblem(FIX_FIELDS);
      return;
    }
    setBusy(true);
    setProblem(null);
    const name = draft.name.trim();
    try {
      if (draft.id)
        await call(
          api.PUT("/api/field-definitions/{definition_id}", {
            params: { path: { definition_id: draft.id } },
            body: { name, sensitive: draft.sensitive, status: draft.status },
          }),
        );
      else await call(api.POST("/api/field-definitions", { body: { name, kind: draft.kind, sensitive: draft.sensitive } }));
      setDraft(null);
      say(`Field ${name} saved.`);
      await reload();
    } catch (caught) {
      const code = caught instanceof ApiError ? caught.code : "";
      if (code === "field_name_taken" || code === "field_name_is_the_platforms") {
        setRefused({ name, text: code === "field_name_taken" ? NAME_TAKEN : NAME_IS_THE_PLATFORMS });
        setProblem(FIX_FIELDS);
      } else setProblem(messageFor(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Table
        variant="container"
        data-testid="field-definitions"
        loading={lists === null}
        loadingText="Loading"
        items={all}
        wrapLines
        header={
          <Header
            variant="h2"
            description="The fields your organization's forms use. A field is defined once and shared by every form that uses it."
            actions={
              <Button onClick={() => open({ id: null, name: "", kind: "text", sensitive: false, wasSensitive: false, status: "active" })}>
                New field
              </Button>
            }
          >
            Fields
          </Header>
        }
        empty={<Box textAlign="center">No fields yet.</Box>}
        columnDefinitions={[
          { id: "name", header: "Name", cell: (d: FieldDefinition) => d.name },
          { id: "kind", header: "Kind", cell: (d) => kindText(d.kind) },
          { id: "sensitive", header: "Sensitive", cell: (d) => (d.sensitive ? "Yes" : "No") },
          { id: "used", header: "Used by", cell: (d) => (d.used_by === 1 ? "1 form" : `${d.used_by} forms`) },
          { id: "status", header: "Status", cell: (d) => statusText(d.status) },
          {
            id: "edit",
            header: "",
            // Wide enough for the word: a narrower column breaks it letter by letter.
            minWidth: 72,
            cell: (d) => (
              <Button
                variant="inline-link"
                ariaLabel={`Edit field ${d.name}`}
                onClick={() => open({ id: d.id, name: d.name, kind: d.kind, sensitive: d.sensitive, wasSensitive: d.sensitive, status: d.status })}
              >
                Edit
              </Button>
            ),
          },
        ]}
        footer={
          <ExpandableSection headerText={`The platform's own fields (${platform.length})`} variant="footer">
            <Box color="text-body-secondary" margin={{ bottom: "xs" }}>
              A form may use any of these. They cannot be changed.
            </Box>
            <Table
              variant="embedded"
              data-testid="platform-fields"
              items={platform}
              wrapLines
              columnDefinitions={[
                { id: "name", header: "Name", cell: (p) => fieldNameText(p.name, true) },
                { id: "kind", header: "Kind", cell: (p) => kindText(p.kind) },
                { id: "sensitive", header: "Sensitive", cell: (p) => (p.sensitive ? "Yes" : "No") },
              ]}
            />
          </ExpandableSection>
        }
      />
      <EditDialog
        visible={draft !== null}
        header={draft?.id ? "Edit field" : "New field"}
        what="field"
        dirty={draft !== null && JSON.stringify(draft) !== JSON.stringify(opened)}
        busy={busy}
        problem={problem && (problem !== FIX_FIELDS || (tried && wrong !== undefined)) ? problem : null}
        onClose={() => setDraft(null)}
        onSave={() => void save()}
      >
        {draft && (
          <SpaceBetween size="m">
            <FormField label="Name" description="What the field is called on your forms." errorText={tried ? wrong : undefined}>
              <Input value={draft.name} ariaLabel="Field name" onChange={({ detail }) => setDraft({ ...draft, name: detail.value })} />
            </FormField>
            <FormField label="Kind" description={draft.id ? "A field's kind cannot be changed. Retire it and make a new field instead." : "It cannot be changed later."}>
              <Select
                selectedOption={FIELD_KINDS.find((k) => k.value === draft.kind) ?? null}
                options={FIELD_KINDS}
                disabled={draft.id !== null}
                ariaLabel="Field kind"
                onChange={({ detail }) => setDraft({ ...draft, kind: detail.selectedOption.value ?? "text" })}
              />
            </FormField>
            <Checkbox
              checked={draft.sensitive}
              disabled={draft.wasSensitive}
              description={SENSITIVE_STAYS}
              onChange={({ detail }) => setDraft({ ...draft, sensitive: detail.checked })}
            >
              Sensitive
            </Checkbox>
            {draft.id && (
              <Checkbox
                checked={draft.status === "retired"}
                description="A field a form uses now cannot be retired: take it out of the form first."
                onChange={({ detail }) => setDraft({ ...draft, status: detail.checked ? "retired" : "active" })}
              >
                Retired: no longer offered for forms
              </Checkbox>
            )}
          </SpaceBetween>
        )}
      </EditDialog>
    </>
  );
}

// --- Forms ----------------------------------------------------------------------------------

interface UseDraft {
  field: string;
  required: boolean;
}

interface FormDraft {
  id: string | null;
  code: string;
  title: string;
  hints: string;
  fields: UseDraft[];
  status: string;
}

function formDraftOf(form: FormType): FormDraft {
  return {
    id: form.id,
    code: form.code,
    title: form.title,
    hints: form.title_hints.join(", "),
    fields: form.fields.map((f) => ({
      field: f.definition_id ?? PLATFORM_PREFIX + (f.platform_field ?? ""),
      required: f.required,
    })),
    status: form.status,
  };
}

function takenCodes(lists: Lists | null, but: string | undefined): string[] {
  return [
    ...(lists?.forms.forms ?? []).filter((f) => f.id !== but).map((f) => f.code),
    ...(lists?.types.envelope_types ?? []).filter((t) => t.id !== but).map((t) => t.code),
  ];
}

function FormsPanel({ lists, reload, say }: { lists: Lists | null; reload: () => Promise<void>; say: (text: string) => void }) {
  const { api } = useSession();
  const [draft, setDraft] = useState<FormDraft | null>(null);
  const [opened, setOpened] = useState<FormDraft | null>(null);
  const [tried, setTried] = useState(false);
  const [codeTaken, setCodeTaken] = useState<string | null>(null);
  const [reach, setReach] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const open = (d: FormDraft) => {
    setDraft(d);
    setOpened(d);
    setTried(false);
    setCodeTaken(null);
    setReach(null);
    setProblem(null);
  };
  const held = opened?.fields.map((f) => f.field) ?? [];
  const choices = fieldChoices(lists?.definitions.definitions ?? [], lists?.definitions.platform ?? [], held);
  const every = choices.flatMap((group) => group.options);
  const chosen = (draft?.fields ?? []).map((f) => f.field);
  const repeat = firstRepeat(chosen);
  const wrong = draft
    ? {
        code: draft.id
          ? undefined
          : (codeProblem(draft.code, takenCodes(lists, undefined)) ?? (codeTaken === draft.code.trim() ? CODE_TAKEN : undefined)),
        title: textProblem(draft.title, LIMITS.titleMax, "a title"),
        hints: hintsProblem(draft.hints),
        fields:
          chosen.filter(Boolean).length > LIMITS.fieldsMax
            ? `Give at most ${LIMITS.fieldsMax} fields.`
            : repeat >= 0
              ? `Field ${repeat + 1} is already in this form.`
              : undefined,
      }
    : null;
  const invalid = wrong !== null && Object.values(wrong).some((v) => v !== undefined);

  const body = (d: FormDraft) => ({
    title: d.title.trim(),
    title_hints: parseHints(d.hints),
    status: d.status,
    fields: d.fields.filter((f) => f.field).map((f) => ({ ...fieldUseOf(f.field), required: f.required })),
  });

  const write = async () => {
    if (!draft) return;
    setBusy(true);
    setProblem(null);
    try {
      const saved = draft.id
        ? await call(api.PUT("/api/forms/{form_id}", { params: { path: { form_id: draft.id } }, body: body(draft) }))
        : await call(api.POST("/api/forms", { body: { ...body(draft), code: draft.code.trim() } }));
      setDraft(null);
      say(`Form ${saved.code} saved (version ${saved.version}).`);
      await reload();
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "code_taken") {
        setCodeTaken(draft.code.trim());
        setProblem(FIX_FIELDS);
      } else setProblem(messageFor(caught));
      setReach(null);
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!draft) return;
    setTried(true);
    if (invalid) {
      setProblem(FIX_FIELDS);
      return;
    }
    // A changed form that envelope types hold: say which ones the change reaches, first.
    const changes = JSON.stringify({ ...body(draft), status: "" }) !== JSON.stringify(opened ? { ...body(opened), status: "" } : null);
    if (draft.id && changes) {
      setBusy(true);
      try {
        const used = await call(api.GET("/api/forms/{form_id}/used-by", { params: { path: { form_id: draft.id } } }));
        if (used.envelope_types.length > 0) {
          setReach(reachText(used.envelope_types.map((t) => t.code)));
          return;
        }
      } catch (caught) {
        setProblem(messageFor(caught));
        return;
      } finally {
        setBusy(false);
      }
    }
    await write();
  };

  const setUse = (index: number, change: Partial<UseDraft>) =>
    setDraft((d) => (d ? { ...d, fields: d.fields.map((f, i) => (i === index ? { ...f, ...change } : f)) } : d));

  return (
    <>
      <Table
        variant="container"
        data-testid="forms"
        loading={lists === null}
        loadingText="Loading"
        items={lists?.forms.forms ?? []}
        wrapLines
        header={
          <Header
            variant="h2"
            description="The forms your organization's envelopes hold, and the fields each uses. Every field is optional unless marked required."
            actions={<Button onClick={() => open({ id: null, code: "", title: "", hints: "", fields: [{ field: "", required: false }], status: "active" })}>New form</Button>}
          >
            Forms
          </Header>
        }
        empty={<Box textAlign="center">No forms yet.</Box>}
        columnDefinitions={[
          { id: "code", header: "Code", cell: (f: FormType) => f.code },
          { id: "title", header: "Title", cell: (f) => f.title },
          { id: "fields", header: "Fields", cell: (f) => fieldsSummary(f.fields) },
          { id: "version", header: "Version", cell: (f) => f.version },
          { id: "status", header: "Status", cell: (f) => statusText(f.status) },
          {
            id: "edit",
            header: "",
            // Wide enough for the word: a narrower column breaks it letter by letter.
            minWidth: 72,
            cell: (f) => (
              <Button variant="inline-link" ariaLabel={`Edit form ${f.code}`} onClick={() => open(formDraftOf(f))}>
                Edit
              </Button>
            ),
          },
        ]}
      />
      <EditDialog
        visible={draft !== null}
        header={draft?.id ? `Edit form ${draft.code}` : "New form"}
        what="form"
        dirty={draft !== null && JSON.stringify(draft) !== JSON.stringify(opened)}
        busy={busy}
        problem={problem && (problem !== FIX_FIELDS || (tried && invalid)) ? problem : null}
        confirm={reach ? { text: reach, onKeep: () => setReach(null), onGo: () => void write() } : null}
        onClose={() => setDraft(null)}
        onSave={() => void save()}
      >
        {draft && (
          <SpaceBetween size="m">
            <FormField label="Code" description={CODE_RULE} errorText={tried ? wrong?.code : undefined}>
              <Input
                value={draft.code}
                disabled={draft.id !== null}
                ariaLabel="Form code"
                onChange={({ detail }) => setDraft({ ...draft, code: detail.value.toUpperCase() })}
              />
            </FormField>
            <FormField label="Title" errorText={tried ? wrong?.title : undefined}>
              <Input value={draft.title} ariaLabel="Form title" onChange={({ detail }) => setDraft({ ...draft, title: detail.value })} />
            </FormField>
            {draft.id && (
              <Checkbox checked={draft.status === "retired"} onChange={({ detail }) => setDraft({ ...draft, status: detail.checked ? "retired" : "active" })}>
                Retired: no longer offered for envelope types
              </Checkbox>
            )}
            <FormField
              label="Title hints"
              description="Words a document with this form shows in its titles or file name, separated by commas. Used to suggest an envelope type. At most 5."
              errorText={tried ? wrong?.hints : undefined}
            >
              <Textarea value={draft.hints} rows={2} ariaLabel="Title hints" onChange={({ detail }) => setDraft({ ...draft, hints: detail.value })} />
            </FormField>
            <FormField
              label="Fields"
              description={`Each is optional unless marked required. A required field that is not found sends the document to review. ${REQUIRED_EVERYWHERE}`}
              errorText={tried ? wrong?.fields : undefined}
            >
              <SpaceBetween size="xs">
                {draft.fields.map((f, i) => (
                  <div key={i} style={FIELD_ROW}>
                    <Select
                      selectedOption={every.find((o) => o.value === f.field) ?? null}
                      options={choices}
                      placeholder="Choose a field"
                      filteringType="auto"
                      ariaLabel={`Field ${i + 1}`}
                      empty="Make a field under Fields first."
                      onChange={({ detail }) => setUse(i, { field: detail.selectedOption.value ?? "" })}
                    />
                    <Checkbox checked={f.required} onChange={({ detail }) => setUse(i, { required: detail.checked })}>
                      Required
                    </Checkbox>
                    <Button
                      variant="icon"
                      iconName="remove"
                      ariaLabel={`Remove field ${i + 1}`}
                      onClick={() => setDraft({ ...draft, fields: draft.fields.filter((_, j) => j !== i) })}
                    />
                  </div>
                ))}
                <Button onClick={() => setDraft({ ...draft, fields: [...draft.fields, { field: "", required: false }] })}>Add field</Button>
              </SpaceBetween>
            </FormField>
          </SpaceBetween>
        )}
      </EditDialog>
    </>
  );
}

// --- Envelope types -------------------------------------------------------------------------

interface HeldDraft {
  form: string;
  expected: boolean;
  low: string;
  high: string;
}

interface TypeDraft {
  id: string | null;
  code: string;
  title: string;
  low: string;
  high: string;
  forms: HeldDraft[];
  ignored: string[];
  status: string;
}

const pages = (value: number | null | undefined) => (value == null ? "" : String(value));

function typeDraftOf(type: EnvelopeType): TypeDraft {
  return {
    id: type.id,
    code: type.code,
    title: type.title,
    low: pages(type.pages_min),
    high: pages(type.pages_max),
    forms: type.forms.map((f) => ({
      form: f.form_type_id ?? BUILT_IN_PREFIX + (f.built_in_form ?? ""),
      expected: f.expected,
      low: pages(f.pages_min),
      high: pages(f.pages_max),
    })),
    ignored: type.ignored_reasons,
    status: type.status,
  };
}

const NEW_TYPE: TypeDraft = {
  id: null,
  code: "",
  title: "",
  low: "",
  high: "",
  forms: [{ form: "", expected: true, low: "", high: "" }],
  ignored: [],
  status: "active",
};

function TypesPanel({ lists, reload, say }: { lists: Lists | null; reload: () => Promise<void>; say: (text: string) => void }) {
  const { api } = useSession();
  const [draft, setDraft] = useState<TypeDraft | null>(null);
  const [opened, setOpened] = useState<TypeDraft | null>(null);
  const [tried, setTried] = useState(false);
  const [codeTaken, setCodeTaken] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const open = (d: TypeDraft) => {
    setDraft(d);
    setOpened(d);
    setTried(false);
    setCodeTaken(null);
    setProblem(null);
  };
  const held = opened?.forms.map((f) => f.form) ?? [];
  const choices = [
    {
      label: "Your forms",
      options: (lists?.forms.forms ?? [])
        .filter((f) => f.status === "active" || held.includes(f.id))
        .map((f) => ({ value: f.id, label: `${f.code} · ${f.title}`, description: f.status === "active" ? undefined : "Retired" })),
    },
    {
      label: "Built-in forms",
      options: (lists?.types.built_in_forms ?? []).map((b) => ({ value: BUILT_IN_PREFIX + b, label: formText(b) })),
    },
  ];
  const every = choices.flatMap((group) => group.options);
  const chosen = (draft?.forms ?? []).map((f) => f.form);
  const repeat = firstRepeat(chosen);
  const rowProblems: Record<number, string> = {};
  (draft?.forms ?? []).forEach((f, i) => {
    const wrongPages = f.form ? pagesProblem(f.low, f.high) : undefined;
    if (wrongPages) rowProblems[i] = wrongPages;
  });
  const count = chosen.filter(Boolean).length;
  const wrong = draft
    ? {
        code: draft.id
          ? undefined
          : (codeProblem(draft.code, takenCodes(lists, undefined)) ?? (codeTaken === draft.code.trim() ? CODE_TAKEN : undefined)),
        title: textProblem(draft.title, LIMITS.titleMax, "a title"),
        pages: pagesProblem(draft.low, draft.high),
        forms:
          count === 0
            ? "Choose at least one form."
            : count > ENVELOPE_FORMS_MAX
              ? `Give at most ${ENVELOPE_FORMS_MAX} forms.`
              : repeat >= 0
                ? `Form ${repeat + 1} is already in this envelope type.`
                : undefined,
      }
    : null;
  const invalid = (wrong !== null && Object.values(wrong).some((v) => v !== undefined)) || Object.keys(rowProblems).length > 0;

  const save = async () => {
    if (!draft) return;
    setTried(true);
    if (invalid) {
      setProblem(FIX_FIELDS);
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      const body = {
        title: draft.title.trim(),
        pages_min: pagesOf(draft.low) ?? null,
        pages_max: pagesOf(draft.high) ?? null,
        status: draft.status,
        forms: draft.forms
          .filter((f) => f.form)
          .map((f) => ({ ...formUseOf(f.form), expected: f.expected, pages_min: pagesOf(f.low) ?? null, pages_max: pagesOf(f.high) ?? null })),
      };
      const saved = draft.id
        ? await call(api.PUT("/api/envelope-types/{envelope_id}", { params: { path: { envelope_id: draft.id } }, body }))
        : await call(api.POST("/api/envelope-types", { body: { ...body, code: draft.code.trim() } }));
      const reasons = await call(
        api.PUT("/api/envelope-types/{envelope_id}/ignored-reasons", { params: { path: { envelope_id: saved.id } }, body: { reasons: draft.ignored } }),
      );
      setDraft(null);
      say(`Envelope type ${saved.code} saved (version ${reasons.version}).`);
      await reload();
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "code_taken") {
        setCodeTaken(draft.code.trim());
        setProblem(FIX_FIELDS);
      } else setProblem(messageFor(caught));
    } finally {
      setBusy(false);
    }
  };

  const setHeld = (index: number, change: Partial<HeldDraft>) =>
    setDraft((d) => (d ? { ...d, forms: d.forms.map((f, i) => (i === index ? { ...f, ...change } : f)) } : d));

  return (
    <>
      <Table
        variant="container"
        data-testid="envelope-types"
        loading={lists === null}
        loadingText="Loading"
        items={lists?.types.envelope_types ?? []}
        wrapLines
        header={
          <Header
            variant="h2"
            description="The kinds of envelope your organization processes: the forms each holds, in order, and the reasons for review each ignores. Give a type to a document in its pane, or choose one for a batch on Upload."
            actions={<Button onClick={() => open({ ...NEW_TYPE })}>New envelope type</Button>}
          >
            Envelope types
          </Header>
        }
        empty={<Box textAlign="center">No envelope types yet.</Box>}
        columnDefinitions={[
          { id: "code", header: "Code", cell: (t: EnvelopeType) => t.code },
          { id: "title", header: "Title", cell: (t) => t.title },
          { id: "forms", header: "Forms", cell: (t) => formsSummary(t.forms) },
          { id: "pages", header: "Pages", cell: (t) => pagesText(t.pages_min, t.pages_max) },
          { id: "ignored", header: "Reasons ignored", cell: (t) => (t.ignored_reasons.length ? t.ignored_reasons.map(reviewText).join("; ") : "None") },
          { id: "version", header: "Version", cell: (t) => t.version },
          { id: "status", header: "Status", cell: (t) => statusText(t.status) },
          {
            id: "edit",
            header: "",
            // Wide enough for the word: a narrower column breaks it letter by letter.
            minWidth: 72,
            cell: (t) => (
              <Button variant="inline-link" ariaLabel={`Edit envelope type ${t.code}`} onClick={() => open(typeDraftOf(t))}>
                Edit
              </Button>
            ),
          },
        ]}
      />
      <EditDialog
        visible={draft !== null}
        header={draft?.id ? `Edit envelope type ${draft.code}` : "New envelope type"}
        what="envelope type"
        dirty={draft !== null && JSON.stringify(draft) !== JSON.stringify(opened)}
        busy={busy}
        problem={problem && (problem !== FIX_FIELDS || (tried && invalid)) ? problem : null}
        onClose={() => setDraft(null)}
        onSave={() => void save()}
      >
        {draft && (
          <SpaceBetween size="m">
            <FormField label="Code" description={CODE_RULE} errorText={tried ? wrong?.code : undefined}>
              <Input
                value={draft.code}
                disabled={draft.id !== null}
                ariaLabel="Envelope type code"
                onChange={({ detail }) => setDraft({ ...draft, code: detail.value.toUpperCase() })}
              />
            </FormField>
            <FormField label="Title" errorText={tried ? wrong?.title : undefined}>
              <Input value={draft.title} ariaLabel="Envelope type title" onChange={({ detail }) => setDraft({ ...draft, title: detail.value })} />
            </FormField>
            {draft.id && (
              <Checkbox checked={draft.status === "retired"} onChange={({ detail }) => setDraft({ ...draft, status: detail.checked ? "retired" : "active" })}>
                Retired: no longer offered for documents
              </Checkbox>
            )}
            <FormField label="Total pages" description="Optional: the fewest and the most pages an envelope of this type has." errorText={tried ? wrong?.pages : undefined}>
              <div style={PAGES_ROW}>
                <Input value={draft.low} inputMode="numeric" ariaLabel="Fewest pages" placeholder="Fewest" onChange={({ detail }) => setDraft({ ...draft, low: detail.value })} />
                <Input value={draft.high} inputMode="numeric" ariaLabel="Most pages" placeholder="Most" onChange={({ detail }) => setDraft({ ...draft, high: detail.value })} />
              </div>
            </FormField>
            <FormField
              stretch
              label="Forms, in order"
              description="One of your forms, or a built-in form. A form stands once in an envelope type. Pages are optional."
              errorText={tried ? wrong?.forms : undefined}
            >
              <SpaceBetween size="xs">
                {draft.forms.map((f, i) => (
                  <FormField key={i} stretch errorText={tried ? rowProblems[i] : undefined}>
                    <div style={HELD_ROW}>
                      <Select
                        selectedOption={every.find((o) => o.value === f.form) ?? null}
                        options={choices}
                        placeholder="Choose a form"
                        ariaLabel={`Form ${i + 1}`}
                        onChange={({ detail }) => setHeld(i, { form: detail.selectedOption.value ?? "" })}
                      />
                      <Checkbox checked={f.expected} onChange={({ detail }) => setHeld(i, { expected: detail.checked })}>
                        Expected
                      </Checkbox>
                      <Input value={f.low} inputMode="numeric" ariaLabel={`Form ${i + 1} fewest pages`} placeholder="Fewest pages" onChange={({ detail }) => setHeld(i, { low: detail.value })} />
                      <Input value={f.high} inputMode="numeric" ariaLabel={`Form ${i + 1} most pages`} placeholder="Most pages" onChange={({ detail }) => setHeld(i, { high: detail.value })} />
                      <Button
                        variant="icon"
                        iconName="remove"
                        ariaLabel={`Remove form ${i + 1}`}
                        onClick={() => setDraft({ ...draft, forms: draft.forms.filter((_, j) => j !== i) })}
                      />
                    </div>
                  </FormField>
                ))}
                <Button onClick={() => setDraft({ ...draft, forms: [...draft.forms, { form: "", expected: true, low: "", high: "" }] })}>Add form</Button>
              </SpaceBetween>
            </FormField>
            <FormField
              label="Reasons for review to ignore"
              description="A document of this type is not sent to review for these. Each is still recorded and shown. Some reasons can never be ignored."
            >
              <Multiselect
                selectedOptions={draft.ignored.map((c) => ({ value: c, label: reviewText(c) }))}
                options={(lists?.types.ignorable ?? []).map((c) => ({ value: c, label: reviewText(c) }))}
                placeholder="None"
                ariaLabel="Reasons for review to ignore"
                onChange={({ detail }) => setDraft({ ...draft, ignored: detail.selectedOptions.map((o) => o.value ?? "").filter(Boolean) })}
              />
            </FormField>
          </SpaceBetween>
        )}
      </EditDialog>
    </>
  );
}

/** The three panels, over one reading of the tenant's definitions: a save in one is seen by
 * the others. */
export function EnvelopeSettings() {
  const { api } = useSession();
  const fetchLists = useCallback(async (): Promise<Lists> => {
    const [definitions, forms, types] = await Promise.all([
      call(api.GET("/api/field-definitions")),
      call(api.GET("/api/forms")),
      call(api.GET("/api/envelope-types")),
    ]);
    return { definitions, forms, types };
  }, [api]);
  const { data, error, reload } = useLoad(fetchLists);
  const [notice, setNotice] = useState<string | null>(null);

  if (error)
    return (
      <Alert type="error" action={<Button onClick={() => void reload()}>Retry</Button>}>
        {error}
      </Alert>
    );
  return (
    <SpaceBetween size="l">
      {notice && (
        <Alert type="success" dismissible onDismiss={() => setNotice(null)}>
          {notice}
        </Alert>
      )}
      <TypesPanel lists={data} reload={reload} say={setNotice} />
      <FormsPanel lists={data} reload={reload} say={setNotice} />
      <FieldsPanel lists={data} reload={reload} say={setNotice} />
    </SpaceBetween>
  );
}
