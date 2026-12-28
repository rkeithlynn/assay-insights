/**
 * The Models panel on a tenant's page (BUILD_SPEC.md sections 7b and 11): three checklists,
 * Ingest, AI query and (since 2026-12-27) Envelope summary, of catalog models. The master admin changes them; the master user
 * sees them read-only. Each job keeps at least one model (the API enforces it too).
 *
 * Each model also shows its two request settings (owner, 2026-12-04): whether its tool is
 * marked strict, and its long-prompt threshold where it has one. Settings of the catalog,
 * from stack config: nothing here changes them.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { useCallback, useState } from "react";

import { call, type TenantModels, type TenantOut } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import { modelSettings } from "./modelSettings";
import { price } from "./Settings";
import { TEXT as SUMMARY_TEXT } from "./summaryText";

type Job = "ingest" | "query" | "summary";
// The third job (owner, 2026-12-27): the Envelope summary. A tenant may have no model for it;
// once it has one it keeps at least one, as for the other two.
const JOBS: { job: Job; label: string }[] = [
  { job: "ingest", label: "Ingest" },
  { job: "query", label: "AI query" },
  { job: "summary", label: SUMMARY_TEXT.adminLabel },
];

export function ModelsPanel({ tenant, canEdit }: { tenant: TenantOut; canEdit: boolean }) {
  const { api } = useSession();
  const fetchModels = useCallback(
    async (): Promise<TenantModels> =>
      call(api.GET("/api/admin/tenants/{tenant_id}/models", { params: { path: { tenant_id: tenant.id } } })),
    [api, tenant.id],
  );
  const { data, error, reload } = useLoad(fetchModels);
  const [draft, setDraft] = useState<Partial<Record<Job, string[]>>>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const chosen = (job: Job): string[] => draft[job] ?? data?.available[job] ?? [];
  const toggle = (job: Job, id: string, on: boolean) => {
    const current = chosen(job);
    setDraft({ ...draft, [job]: on ? [...current, id] : current.filter((m) => m !== id) });
  };
  const changed = data !== null && JOBS.some(({ job }) => draft[job] !== undefined);
  // A job may not be left with no model once it has one. The summary job may still have none.
  const emptied = (job: Job): boolean => chosen(job).length === 0 && (job !== "summary" || (data?.available.summary ?? []).length > 0);
  const complete = JOBS.every(({ job }) => !emptied(job));

  const save = async () => {
    setBusy(true);
    try {
      await call(
        api.PUT("/api/admin/tenants/{tenant_id}/models", {
          params: { path: { tenant_id: tenant.id } },
          body: {
            ingest: chosen("ingest"),
            query: chosen("query"),
            // Sent only when it holds a model: left out, the tenant's summary models stay as they are.
            ...(chosen("summary").length > 0 ? { summary: chosen("summary") } : {}),
          },
        }),
      );
      setDraft({});
      setNotice({ type: "success", text: "Available models saved." });
      await reload();
    } catch (caught) {
      setNotice({ type: "error", text: messageFor(caught) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Container
      header={
        <Header
          variant="h2"
          description={canEdit ? "The models this tenant's admin can choose from." : "Read-only."}
          actions={
            canEdit ? (
              <Button variant="primary" loading={busy} disabled={!changed || !complete} onClick={() => void save()}>
                Save
              </Button>
            ) : undefined
          }
        >
          Models
        </Header>
      }
    >
      <SpaceBetween size="m">
        {notice && (
          <Alert type={notice.type} dismissible onDismiss={() => setNotice(null)}>
            {notice.text}
          </Alert>
        )}
        {error && <Alert type="error">{error}</Alert>}
        {data === null && !error ? (
          <Box>Loading…</Box>
        ) : (
          data && (
            <ColumnLayout columns={3}>
              {JOBS.map(({ job, label }) => (
                <FormField
                  key={job}
                  label={label}
                  errorText={emptied(job) ? "Keep at least one model." : undefined}
                >
                  <SpaceBetween size="xs">
                    {data.catalog
                      .filter((m) => m.jobs.includes(job))
                      .map((m) => (
                        <Checkbox
                          key={m.id}
                          checked={chosen(job).includes(m.id)}
                          disabled={!canEdit}
                          description={
                            <>
                              {`${price(m)}${data.selected[job] === m.id ? " · selected by the tenant" : ""}`}
                              <br />
                              {modelSettings(m)}
                            </>
                          }
                          onChange={({ detail }) => toggle(job, m.id, detail.checked)}
                        >
                          {m.name}
                        </Checkbox>
                      ))}
                  </SpaceBetween>
                </FormField>
              ))}
            </ColumnLayout>
          )
        )}
      </SpaceBetween>
    </Container>
  );
}
