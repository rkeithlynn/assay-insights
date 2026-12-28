/**
 * Settings (tenant admin; BUILD_SPEC.md sections 7b and 11): two dropdowns, the ingest model
 * and the AI query model, listing only the models available to the tenant, each with its
 * price per million tokens. The API rejects any other model. Above them, the organization's
 * profile (`OrganizationProfile`; owner, 2026-12-13); below them, the models a Contract
 * Analysis may use (`AnalysisModelsPanel`; owner, 2026-12-25), how long what is made from
 * drafts is kept (`RetentionPanel`; owner, 2026-12-27), how long a draft package's uploaded
 * files are kept (`PackageFilesPanel`) and its page limit (`PageLimit`).
 * Since 2026-12-27 a third dropdown: the Envelope summary's model, where the organization
 * has one available.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Form from "@cloudscape-design/components/form";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { useCallback, useState } from "react";

import { call, type CatalogModel, type SettingsModels, type TenantLimits } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import { AnalysisModelsPanel } from "./AnalysisModelsPanel";
import { EnvelopeSettings } from "./EnvelopeSettings";
import { parsePages } from "./limits";
import { pricePerMillion } from "./price";
import { PackageFilesPanel } from "./PackageFilesPanel";
import { OrganizationProfile } from "./ProfilePanel";
import { CommentaryPanel } from "./CommentaryPanel";
import { RetentionPanel } from "./RetentionPanel";
import { TEXT as SUMMARY_TEXT } from "./summaryText";

type Job = "ingest" | "query" | "summary";
// The third designation (owner, 2026-12-27): the Envelope summary's model. A tenant may have
// none available; it then has none selected, and the other two are saved as before.
const JOBS = ["ingest", "query", "summary"] as const;
const LABELS: Record<Job, { label: string; description: string; empty: string }> = {
  ingest: {
    label: "Ingest model",
    description: "Reads and extracts each new document. Applies to documents ingested after the change.",
    empty: "No models are available. Contact Assay Insights.",
  },
  query: { label: "AI query model", description: "Writes the answers to questions.", empty: "No models are available. Contact Assay Insights." },
  summary: { label: SUMMARY_TEXT.settingsLabel, description: SUMMARY_TEXT.settingsDescription, empty: SUMMARY_TEXT.settingsNone },
};

/** Two decimal places, or as many as the price needs (`price.ts`): never "$1.100000". */
export function price(model: Pick<CatalogModel, "price_in" | "price_out">): string {
  return pricePerMillion(model);
}

function options(models: CatalogModel[]): SelectProps.Option[] {
  return models.map((m) => ({ value: m.id, label: m.name, description: price(m) }));
}

export function Settings() {
  const { api } = useSession();
  const fetchModels = useCallback(async (): Promise<SettingsModels> => call(api.GET("/api/settings/models")), [api]);
  const { data, error, reload } = useLoad(fetchModels);
  const [choice, setChoice] = useState<Partial<Record<Job, string>>>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const selected = (job: Job): string | null => choice[job] ?? data?.selected[job] ?? null;
  const changed = data !== null && JOBS.some((job) => selected(job) !== (data.selected[job] ?? null));

  const save = async () => {
    const ingest = selected("ingest");
    const query = selected("query");
    if (!ingest || !query) return;
    // The summary model is sent only when one is selected: left out, it stays as it is.
    const summary = selected("summary");
    setBusy(true);
    try {
      await call(
        api.PUT("/api/settings/models", {
          body: { ingest_model: ingest, query_model: query, ...(summary ? { summary_model: summary } : {}) },
        }),
      );
      setChoice({});
      setNotice({ type: "success", text: "Model selection saved." });
      await reload();
    } catch (caught) {
      setNotice({ type: "error", text: messageFor(caught) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <ContentLayout
      header={
        <Header
          variant="h1"
          description="Your organization's profile, the models it uses, and how large a document may be."
        >
          Settings
        </Header>
      }
    >
      <SpaceBetween size="m">
        <OrganizationProfile />
        {notice && (
          <Alert type={notice.type} dismissible onDismiss={() => setNotice(null)}>
            {notice.text}
          </Alert>
        )}
        {error ? (
          <Alert type="error" action={<Button onClick={() => void reload()}>Retry</Button>}>
            {error}
          </Alert>
        ) : (
          <Container header={<Header variant="h2">Models</Header>}>
            {data === null ? (
              <Box>Loading…</Box>
            ) : (
              <Form
                actions={
                  <span data-testid="settings-models-save">
                    <Button variant="primary" loading={busy} disabled={!changed} onClick={() => void save()}>
                      Save
                    </Button>
                  </span>
                }
              >
                <SpaceBetween size="l">
                  {JOBS.map((job) => {
                    const opts = options(data.available[job] ?? []);
                    return (
                      <FormField key={job} label={LABELS[job].label} description={LABELS[job].description}>
                        <Select
                          selectedOption={opts.find((o) => o.value === selected(job)) ?? null}
                          options={opts}
                          placeholder="Choose a model"
                          empty={LABELS[job].empty}
                          ariaLabel={LABELS[job].label}
                          onChange={({ detail }) => setChoice({ ...choice, [job]: detail.selectedOption.value })}
                        />
                      </FormField>
                    );
                  })}
                </SpaceBetween>
              </Form>
            )}
          </Container>
        )}
        <AnalysisModelsPanel />
        <RetentionPanel />
        <CommentaryPanel />
        <PackageFilesPanel />
        <PageLimit />
        <EnvelopeSettings />
      </SpaceBetween>
    </ContentLayout>
  );
}

/**
 * The tenant's page limit (owner, 2026-11-28): the largest number of pages a document may
 * have. A document over it is not processed, and nothing of it is read. The tenant's admin
 * chooses it, up to the ceiling Assay Insights set for the organization.
 */
export function PageLimit() {
  const { api } = useSession();
  const fetchLimits = useCallback(async (): Promise<TenantLimits> => call(api.GET("/api/settings/limits")), [api]);
  const { data, error, reload } = useLoad(fetchLimits);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const text = draft ?? (data ? String(data.max_pages) : "");
  const wanted = data ? parsePages(text, data.max_pages_ceiling) : null;
  const changed = data !== null && wanted !== null && wanted.value !== null && wanted.value !== data.max_pages;

  const save = async () => {
    if (!wanted || wanted.value === null) return;
    setBusy(true);
    try {
      await call(api.PUT("/api/settings/limits", { body: { max_pages: wanted.value } }));
      setDraft(null);
      setNotice({ type: "success", text: "Page limit saved." });
      await reload();
    } catch (caught) {
      setNotice({ type: "error", text: messageFor(caught) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <SpaceBetween size="m">
      {notice && (
        <Alert type={notice.type} dismissible onDismiss={() => setNotice(null)}>
          {notice.text}
        </Alert>
      )}
      {error ? (
        <Alert type="error" action={<Button onClick={() => void reload()}>Retry</Button>}>
          {error}
        </Alert>
      ) : (
        <Container header={<Header variant="h2">Limits</Header>}>
          {data === null ? (
            <Box>Loading…</Box>
          ) : (
            <Form
              actions={
                <Button variant="primary" loading={busy} disabled={!changed} onClick={() => void save()}>
                  Save
                </Button>
              }
            >
              <FormField
                label="Largest document, in pages"
                description={`A document with more pages is not processed. Raise the limit and choose Process again to process one that was turned away. At most ${data.max_pages_ceiling} pages; contact Assay Insights to allow more.`}
                errorText={draft !== null ? (wanted?.problem ?? undefined) : undefined}
              >
                <Input
                  type="number"
                  inputMode="numeric"
                  value={text}
                  ariaLabel="Largest document, in pages"
                  onChange={({ detail }) => setDraft(detail.value)}
                />
              </FormField>
            </Form>
          )}
        </Container>
      )}
    </SpaceBetween>
  );
}
