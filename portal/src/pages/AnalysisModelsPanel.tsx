/**
 * Settings, "Contract Analysis" (tenant admins; owner, 2026-12-25): which catalog models a
 * Contract Analysis may use, and which of them is chosen to begin with. A block of its own
 * beside the two model designations of Settings, which it leaves as they are.
 *
 * Save is there only while something is allowed and the default is among the allowed. Until
 * an admin has saved a choice, the API allows one model alone, and the block says which.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import Container from "@cloudscape-design/components/container";
import Form from "@cloudscape-design/components/form";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { useCallback, useState } from "react";

import { type AnalysisModelSettings, call } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import { canSaveModels, notChosenText, TEXT } from "./analysisText";
import { pricePerMillion } from "./price";

interface Draft {
  allowed?: string[];
  // `undefined`: not changed. `null`: no default chosen.
  default?: string | null;
}

export function AnalysisModelsPanel() {
  const { api } = useSession();
  const fetchSettings = useCallback(async (): Promise<AnalysisModelSettings> => call(api.GET("/api/settings/analysis-models")), [api]);
  const { data, error, reload } = useLoad(fetchSettings);
  const [draft, setDraft] = useState<Draft>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const allowed = draft.allowed ?? data?.allowed ?? [];
  const chosenDefault = draft.default !== undefined ? draft.default : (data?.default ?? null);
  const toggle = (id: string, on: boolean) => {
    // Kept in the catalog's own order, whatever order the boxes were ticked in.
    const next = (data?.catalog ?? []).map((m) => m.id).filter((m) => (m === id ? on : allowed.includes(m)));
    setDraft({ ...draft, allowed: next });
  };
  const options: SelectProps.Option[] = (data?.catalog ?? [])
    .filter((m) => allowed.includes(m.id))
    .map((m) => ({ value: m.id, label: m.name, description: pricePerMillion(m) }));
  const ready = canSaveModels(allowed, chosenDefault);

  const save = async () => {
    if (!ready || chosenDefault === null) return;
    setBusy(true);
    try {
      await call(api.PUT("/api/settings/analysis-models", { body: { allowed, default: chosenDefault } }));
      setDraft({});
      setNotice({ type: "success", text: TEXT.settingsSaved });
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
        <Alert type="error" action={<Button onClick={() => void reload()}>{TEXT.retry}</Button>}>
          {error}
        </Alert>
      ) : (
        <div data-testid="analysis-models">
          <Container header={<Header variant="h2" description={TEXT.settingsDescription}>{TEXT.settingsTitle}</Header>}>
            {data === null ? (
              <Box>{TEXT.loading}</Box>
            ) : data.catalog.length === 0 ? (
              <Box>{TEXT.settingsNoCatalog}</Box>
            ) : (
              <Form
                actions={
                  <span data-testid="analysis-models-save">
                    <Button variant="primary" loading={busy} disabled={!ready} onClick={() => void save()}>
                      {TEXT.settingsSave}
                    </Button>
                  </span>
                }
              >
                <SpaceBetween size="l">
                  {!data.chosen && (
                    <Box data-testid="analysis-models-not-chosen">
                      {notChosenText(data.catalog.find((m) => m.id === data.default)?.name ?? null)}
                    </Box>
                  )}
                  <FormField label={TEXT.settingsAllowed} errorText={allowed.length === 0 ? TEXT.settingsKeepOne : undefined}>
                    <SpaceBetween size="xs">
                      {data.catalog.map((m) => (
                        <Checkbox
                          key={m.id}
                          checked={allowed.includes(m.id)}
                          description={pricePerMillion(m)}
                          onChange={({ detail }) => toggle(m.id, detail.checked)}
                        >
                          {m.name}
                        </Checkbox>
                      ))}
                    </SpaceBetween>
                  </FormField>
                  <FormField
                    label={TEXT.settingsDefault}
                    errorText={allowed.length > 0 && !ready ? TEXT.settingsDefaultNeeded : undefined}
                  >
                    <Select
                      selectedOption={options.find((o) => o.value === chosenDefault) ?? null}
                      options={options}
                      placeholder={TEXT.modelPlaceholder}
                      onChange={({ detail }) => setDraft({ ...draft, default: detail.selectedOption.value ?? null })}
                    />
                  </FormField>
                </SpaceBetween>
              </Form>
            )}
          </Container>
        </div>
      )}
    </SpaceBetween>
  );
}
