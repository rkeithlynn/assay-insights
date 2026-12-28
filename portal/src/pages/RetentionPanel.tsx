/**
 * Settings, "Retention" (tenant admins; owner, 2026-12-27): how long the organization keeps
 * what is made from draft documents. One rule so far, the Envelope summary's: 396 days (13
 * months) unless the admin chooses fewer, never under 1 day. The limits are the database's
 * own; the field says them.
 *
 * **Before a shorter period is saved, the page says what it will remove**: the API counts
 * the summaries older than the new period, and the admin confirms. A longer period removes
 * nothing and is saved at once. Every change writes an audit row (the API's).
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

import { call, type TenantRetention } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import { retentionEffect, retentionLimits, retentionProblem, TEXT } from "./summaryText";

export function RetentionPanel() {
  const { api } = useSession();
  const fetchRetention = useCallback(async (): Promise<TenantRetention> => call(api.GET("/api/settings/retention")), [api]);
  const { data, error, reload } = useLoad(fetchRetention);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ type: "success" | "error"; text: string } | null>(null);
  // What a shorter period would remove, once the API has counted it: shown before it is saved.
  const [asking, setAsking] = useState<{ days: number; summaries: number } | null>(null);

  const text = draft ?? (data ? String(data.summary_days) : "");
  const problem = data ? retentionProblem(text, data.summary_days_least, data.summary_days_most) : null;
  const wanted = problem === null && text.trim() !== "" ? Number(text.trim()) : null;
  const changed = data !== null && wanted !== null && wanted !== data.summary_days;

  const put = async (days: number) => {
    setBusy(true);
    try {
      await call(api.PUT("/api/settings/retention", { body: { summary_days: days } }));
      setDraft(null);
      setAsking(null);
      setNotice({ type: "success", text: TEXT.retentionSaved });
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
    if (wanted > data.summary_days) {
      // A longer period removes nothing.
      await put(wanted);
      return;
    }
    setBusy(true);
    try {
      const effect = await call(api.GET("/api/settings/retention/effect", { params: { query: { summary_days: wanted } } }));
      setAsking({ days: effect.summary_days, summaries: effect.summaries });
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
        <div data-testid="retention">
          <Container header={<Header variant="h2" description={TEXT.retentionDescription}>{TEXT.retentionTitle}</Header>}>
            {data === null ? (
              <Box>{TEXT.loading}</Box>
            ) : (
              <Form
                actions={
                  <span data-testid="retention-save">
                    <Button variant="primary" loading={busy} disabled={!changed} onClick={() => void save()}>
                      {TEXT.retentionSave}
                    </Button>
                  </span>
                }
              >
                <SpaceBetween size="s">
                  <FormField
                    label={TEXT.retentionLabel}
                    description={retentionLimits(data.summary_days_least, data.summary_days_most)}
                    errorText={draft !== null ? (problem ?? undefined) : undefined}
                  >
                    <Input
                      type="number"
                      inputMode="numeric"
                      value={text}
                      ariaLabel={TEXT.retentionLabel}
                      onChange={({ detail }) => setDraft(detail.value)}
                    />
                  </FormField>
                  <Box color="text-body-secondary" data-testid="retention-not-yet">
                    {TEXT.retentionNothingRemovedYet}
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
          header={TEXT.retentionConfirmTitle}
          onDismiss={() => setAsking(null)}
          footer={
            <Box float="right">
              <SpaceBetween direction="horizontal" size="xs">
                <Button variant="link" onClick={() => setAsking(null)}>
                  {TEXT.retentionCancel}
                </Button>
                <Button variant="primary" loading={busy} onClick={() => void put(asking.days)}>
                  {TEXT.retentionConfirm}
                </Button>
              </SpaceBetween>
            </Box>
          }
        >
          <SpaceBetween size="s">
            <div data-testid="retention-effect">{retentionEffect(asking.days, asking.summaries)}</div>
            <Box color="text-body-secondary">{TEXT.retentionNothingRemovedYet}</Box>
          </SpaceBetween>
        </Modal>
      )}
    </SpaceBetween>
  );
}
