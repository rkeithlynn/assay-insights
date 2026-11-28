/**
 * The Limits panel on a tenant's page (the tenant page limit; owner, 2026-11-28).
 *
 * A document with more pages than its tenant's limit is rejected at the inspection, before
 * anything of it is read or sent to an AI service. The tenant's admin chooses the limit, up
 * to a ceiling. This panel shows both: the master admin sets the ceiling, up to the
 * platform's own; the master user sees them read-only. Lowering the ceiling below the
 * tenant's limit lowers that limit with it (the API does both in one change, and says so
 * here before it is saved).
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { useCallback, useState } from "react";

import { call, type TenantLimitsForAdmins, type TenantOut } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import { parsePages } from "./limits";

export function LimitsPanel({ tenant, canEdit }: { tenant: TenantOut; canEdit: boolean }) {
  const { api } = useSession();
  const fetchLimits = useCallback(
    async (): Promise<TenantLimitsForAdmins> =>
      call(api.GET("/api/admin/tenants/{tenant_id}/limits", { params: { path: { tenant_id: tenant.id } } })),
    [api, tenant.id],
  );
  const { data, error, reload } = useLoad(fetchLimits);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ type: "success" | "error"; text: string } | null>(null);

  const text = draft ?? (data ? String(data.max_pages_ceiling) : "");
  const wanted = data ? parsePages(text, data.platform_ceiling) : null;
  const changed = data !== null && wanted !== null && wanted.value !== null && wanted.value !== data.max_pages_ceiling;
  const lowers = data !== null && wanted?.value != null && wanted.value < data.max_pages;

  const save = async () => {
    if (!wanted || wanted.value === null) return;
    setBusy(true);
    try {
      await call(
        api.PUT("/api/admin/tenants/{tenant_id}/limits", {
          params: { path: { tenant_id: tenant.id } },
          body: { max_pages_ceiling: wanted.value },
        }),
      );
      setDraft(null);
      setNotice({ type: "success", text: "Page ceiling saved." });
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
          description={canEdit ? "How many pages a document of this tenant may have." : "Read-only."}
          actions={
            canEdit ? (
              <Button variant="primary" loading={busy} disabled={!changed} onClick={() => void save()}>
                Save
              </Button>
            ) : undefined
          }
        >
          Limits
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
            <SpaceBetween size="m">
              <ColumnLayout columns={2}>
                <FormField
                  label="Page ceiling"
                  description={`The most pages the tenant's admin may allow. At most ${data.platform_ceiling}, the platform's own ceiling.`}
                  errorText={draft !== null ? (wanted?.problem ?? undefined) : undefined}
                >
                  <Input
                    type="number"
                    inputMode="numeric"
                    value={text}
                    disabled={!canEdit}
                    ariaLabel="Page ceiling"
                    onChange={({ detail }) => setDraft(detail.value)}
                  />
                </FormField>
                <FormField label="The tenant's page limit" description="Chosen by the tenant's admin, on its Settings screen.">
                  <Box variant="span" fontSize="heading-m">
                    {data.max_pages}
                  </Box>{" "}
                  pages
                </FormField>
              </ColumnLayout>
              {canEdit && lowers && (
                <Alert type="warning">
                  This is below the tenant's limit of {data.max_pages} pages. Saving it lowers the tenant's limit to{" "}
                  {wanted.value} as well.
                </Alert>
              )}
            </SpaceBetween>
          )
        )}
      </SpaceBetween>
    </Container>
  );
}
