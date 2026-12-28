/**
 * Settings, "Contract Analysis of draft packages" (tenant admins; owner, 2026-12-27): how
 * long the commentary made from a draft package is kept: 396 days (13 months) unless the
 * admin chooses fewer, never under 1. The limits are the database's own; the field says them.
 *
 * **Before a shorter period is saved, the page says what it will remove**: the API counts
 * the kept commentary older than the new period, and the admin confirms. It is then removed
 * for good, within a few minutes. A longer period removes nothing and is saved at once.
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

import { call, type RecordRetention } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import { keptEffect, keptLimits, keptProblem, TEXT } from "./analysisText";

const PATH = "/api/settings/retention/commentary";

export function CommentaryPanel() {
  const { api } = useSession();
  const fetchRetention = useCallback(async (): Promise<RecordRetention> => call(api.GET(PATH)), [api]);
  const { data, error, reload } = useLoad(fetchRetention);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ type: "success" | "error"; text: string } | null>(null);
  // What a shorter period would remove, once the API has counted it: shown before it is saved.
  const [asking, setAsking] = useState<{ days: number; records: number } | null>(null);

  const text = draft ?? (data ? String(data.days) : "");
  const problem = data ? keptProblem(text, data.days_least, data.days_most) : null;
  const wanted = problem === null && text.trim() !== "" ? Number(text.trim()) : null;
  const changed = data !== null && wanted !== null && wanted !== data.days;

  const put = async (days: number) => {
    setBusy(true);
    try {
      await call(api.PUT(PATH, { body: { days } }));
      setDraft(null);
      setAsking(null);
      setNotice({ type: "success", text: TEXT.keptSaved });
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
      setAsking({ days: effect.days, records: effect.records });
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
        <div data-testid="commentary-period">
          <Container header={<Header variant="h2" description={TEXT.keptDescription}>{TEXT.keptTitle}</Header>}>
            {data === null ? (
              <Box>{TEXT.loading}</Box>
            ) : (
              <Form
                actions={
                  <span data-testid="commentary-period-save">
                    <Button variant="primary" loading={busy} disabled={!changed} onClick={() => void save()}>
                      {TEXT.keptSave}
                    </Button>
                  </span>
                }
              >
                <SpaceBetween size="s">
                  <FormField
                    label={TEXT.keptLabel}
                    description={keptLimits(data.days_least, data.days_most)}
                    errorText={draft !== null ? (problem ?? undefined) : undefined}
                  >
                    <Input
                      type="number"
                      inputMode="numeric"
                      value={text}
                      ariaLabel={TEXT.keptLabel}
                      onChange={({ detail }) => setDraft(detail.value)}
                    />
                  </FormField>
                  <Box color="text-body-secondary" data-testid="commentary-period-note">
                    {TEXT.keptNote}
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
          header={TEXT.keptConfirmTitle}
          onDismiss={() => setAsking(null)}
          footer={
            <Box float="right">
              <SpaceBetween direction="horizontal" size="xs">
                <Button variant="link" onClick={() => setAsking(null)}>
                  {TEXT.keptCancel}
                </Button>
                <Button variant="primary" loading={busy} onClick={() => void put(asking.days)}>
                  {TEXT.keptConfirm}
                </Button>
              </SpaceBetween>
            </Box>
          }
        >
            <div data-testid="commentary-period-effect">{keptEffect(asking.days, asking.records)}</div>
        </Modal>
      )}
    </SpaceBetween>
  );
}
