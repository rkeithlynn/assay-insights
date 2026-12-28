/**
 * Settings, "Draft package files" (tenant admins; owner, 2026-12-27): how long the files
 * uploaded for a draft package are kept. 1 day unless the admin chooses otherwise; 0 means
 * removed once read, while the text read from them stays until the package is a day old;
 * 30 days at most. The limits are the database's
 * own; the field says them.
 *
 * **Before a shorter period is saved, the page says what it will remove**: the API counts
 * the files of live packages older than the new period, and the admin confirms. Unlike a
 * summary's record, these files really are removed, at the sweeper's next run. A longer
 * period removes nothing and is saved at once. Every change writes an audit row (the API's).
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Form from "@cloudscape-design/components/form";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { useCallback, useState } from "react";

import { call, type PackageFileRetention } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import { fileEffect, fileLimits, fileProblem, fileRules, TEXT } from "./packageText";

const PATH = "/api/settings/retention/package-files";

export function PackageFilesPanel() {
  const { api } = useSession();
  const fetchPeriod = useCallback(async (): Promise<PackageFileRetention> => call(api.GET(PATH)), [api]);
  const { data, error, reload } = useLoad(fetchPeriod);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ type: "success" | "error"; text: string } | null>(null);
  // What a shorter period would remove, once the API has counted it: shown before it is saved.
  const [asking, setAsking] = useState<{ days: number; files: number } | null>(null);

  const text = draft ?? (data ? String(data.days) : "");
  const problem = data ? fileProblem(text, data.days_least, data.days_most) : null;
  const wanted = problem === null && text.trim() !== "" ? Number(text.trim()) : null;
  const changed = data !== null && wanted !== null && wanted !== data.days;

  const put = async (days: number) => {
    setBusy(true);
    try {
      await call(api.PUT(PATH, { body: { days } }));
      setDraft(null);
      setAsking(null);
      setNotice({ type: "success", text: TEXT.saved });
      await reload();
    } catch (caught) {
      setAsking(null);
      setNotice({ type: "error", text: messageFor(caught) });
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!data || wanted === null) return;
    if (wanted > data.days) {
      // A longer period removes nothing.
      await put(wanted);
      return;
    }
    setBusy(true);
    try {
      const effect = await call(api.GET(`${PATH}/effect`, { params: { query: { days: wanted } } }));
      setAsking({ days: effect.days, files: effect.files });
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
        <div data-testid="package-files">
          <Container header={<Header variant="h2" description={TEXT.description}>{TEXT.title}</Header>}>
            {data === null ? (
              <Box>{TEXT.loading}</Box>
            ) : (
              <Form
                actions={
                  <span data-testid="package-files-save">
                    <Button variant="primary" loading={busy} disabled={!changed} onClick={() => void save()}>
                      {TEXT.save}
                    </Button>
                  </span>
                }
              >
                <SpaceBetween size="s">
                  <FormField
                    label={TEXT.label}
                    description={fileLimits(data.days_least, data.days_most)}
                    errorText={draft !== null ? (problem ?? undefined) : undefined}
                  >
                    <Input
                      type="number"
                      inputMode="numeric"
                      value={text}
                      ariaLabel={TEXT.label}
                      onChange={({ detail }) => setDraft(detail.value)}
                    />
                  </FormField>
                  <Box color="text-body-secondary">
                    <ul data-testid="package-files-rules" style={{ margin: 0, paddingInlineStart: "1.4em" }}>
                      {fileRules(data.days_least).map((rule) => (
                        <li key={rule}>{rule}</li>
                      ))}
                    </ul>
                  </Box>
                  <Box color="text-body-secondary" data-testid="package-files-longer">
                    {TEXT.longerNote}
                  </Box>
                </SpaceBetween>
              </Form>
            )}
          </Container>
        </div>
      )}
      {asking && (
        <Modal
          visible
          header={TEXT.confirmTitle}
          onDismiss={() => setAsking(null)}
          footer={
            <Box float="right">
              <SpaceBetween direction="horizontal" size="xs">
                <Button variant="link" onClick={() => setAsking(null)}>
                  {TEXT.cancel}
                </Button>
                <Button variant="primary" loading={busy} onClick={() => void put(asking.days)}>
                  {TEXT.confirm}
                </Button>
              </SpaceBetween>
            </Box>
          }
        >
          <div data-testid="package-files-effect">{fileEffect(asking.days, asking.files)}</div>
        </Modal>
      )}
    </SpaceBetween>
  );
}
