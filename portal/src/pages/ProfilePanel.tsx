/**
 * A tenant's profile (owner, 2026-12-13), in both portals.
 *
 * - `OrganizationProfile`, on the tenant's Settings (tenant admins): the display name, the
 *   EIN, a United States address, a phone number and three contact email addresses. The
 *   legal name is shown and cannot be changed here: only Assay Insights changes it. The EIN
 *   is shown in full: this screen is the tenant's own admins'.
 * - `TenantProfilePanel`, on a tenant's page in the admin portal (both master roles): the
 *   same profile, read-only, with the EIN as its last four digits. A master admin changes
 *   the legal name there.
 *
 * The three email addresses are stored only. Nothing is sent to them, and both screens say
 * so.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import Form from "@cloudscape-design/components/form";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import Modal from "@cloudscape-design/components/modal";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { useCallback, useState } from "react";

import { call, type TenantOut, type TenantProfile, type TenantProfileForAdmins } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import {
  addressLines,
  bodyOf,
  differs,
  draftOf,
  einMasked,
  NOTHING_IS_SENT,
  phoneShown,
  problems,
  type ProfileDraft,
  type ProfileField,
  STATES,
} from "./profile";

type Notice = { type: "success" | "error"; text: string } | null;

const LABELS: Record<ProfileField, string> = {
  display_name: "Display name",
  ein: "EIN",
  address_line1: "Address line 1",
  address_line2: "Address line 2",
  city: "City",
  state: "State",
  zip: "ZIP code",
  phone: "Phone",
  primary_email: "Primary contact email",
  billing_email: "Billing email",
  alerts_email: "Alerts email",
};

/** The tenant's own profile, on Settings. */
export function OrganizationProfile() {
  const { api, reloadMe } = useSession();
  const fetchProfile = useCallback(async (): Promise<TenantProfile> => call(api.GET("/api/settings/profile")), [api]);
  const { data, error, reload } = useLoad(fetchProfile);
  const [draft, setDraft] = useState<ProfileDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);

  const values = draft ?? (data ? { ...draftOf(data), phone: phoneShown(data.phone) } : null);
  const wrong = values ? problems(values) : {};
  const changed = data !== null && values !== null && differs(values, data);
  const set = (field: ProfileField, value: string) => {
    if (values) setDraft({ ...values, [field]: value });
  };
  // A problem shows only once the admin has typed something: a profile as loaded is never
  // marked.
  const problem = (field: ProfileField) => (draft !== null ? wrong[field] : undefined);

  const save = async () => {
    if (!values || !data) return;
    const nameChanged = bodyOf(values).display_name !== data.display_name;
    setBusy(true);
    try {
      await call(api.PUT("/api/settings/profile", { body: bodyOf(values) }));
      setDraft(null);
      setNotice({ type: "success", text: "Organization profile saved." });
      await reload();
      // The banner shows the display name.
      if (nameChanged) await reloadMe();
    } catch (caught) {
      setNotice({ type: "error", text: messageFor(caught) });
    } finally {
      setBusy(false);
    }
  };

  const field = (name: ProfileField, description?: string, placeholder?: string) => (
    <FormField label={LABELS[name]} description={description} errorText={problem(name)}>
      <Input
        value={values?.[name] ?? ""}
        placeholder={placeholder}
        ariaLabel={LABELS[name]}
        onChange={({ detail }) => set(name, detail.value)}
      />
    </FormField>
  );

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
        <Container
          header={
            <Header variant="h2" description="Who your organization is, and how to reach it.">
              Organization profile
            </Header>
          }
        >
          {data === null || values === null ? (
            <Box>Loading…</Box>
          ) : (
            <Form
              actions={
                <Button
                  variant="primary"
                  loading={busy}
                  disabled={!changed || Object.keys(wrong).length > 0}
                  onClick={() => void save()}
                >
                  Save profile
                </Button>
              }
            >
              <SpaceBetween size="l">
                <ColumnLayout columns={2}>
                  <FormField label="Legal name" description="Only Assay Insights can change the legal name.">
                    <Box variant="span" fontSize="heading-s" data-testid="legal-name">
                      {data.legal_name}
                    </Box>
                  </FormField>
                  {field("display_name", "The name the portal shows to your organization's users.")}
                  {field(
                    "ein",
                    "Employer identification number. Shown in full only to your organization's admins.",
                    "12-3456789",
                  )}
                  {field("phone", "A United States number with its area code.", "(404) 555-0100")}
                </ColumnLayout>
                <ColumnLayout columns={2}>
                  {field("address_line1")}
                  {field("address_line2")}
                  {field("city")}
                  <FormField label={LABELS.state} errorText={problem("state")}>
                    <Select
                      selectedOption={STATES.find((s) => s.value === values.state.toUpperCase()) ?? null}
                      options={[{ value: "", label: "None" }, ...STATES]}
                      placeholder="Choose a state"
                      filteringType="auto"
                      ariaLabel={LABELS.state}
                      expandToViewport
                      onChange={({ detail }) => set("state", detail.selectedOption.value ?? "")}
                    />
                  </FormField>
                  {field("zip", undefined, "12345")}
                  <FormField label="Country">
                    <Box variant="span">United States</Box>
                  </FormField>
                </ColumnLayout>
                <SpaceBetween size="m">
                  <Alert type="info" data-testid="nothing-is-sent">
                    {NOTHING_IS_SENT}
                  </Alert>
                  {/* Two to a row: an address of ordinary length shows whole at 1280 px. */}
                  <ColumnLayout columns={2}>
                    {field("primary_email")}
                    {field("billing_email")}
                    {field("alerts_email")}
                  </ColumnLayout>
                </SpaceBetween>
              </SpaceBetween>
            </Form>
          )}
        </Container>
      )}
    </SpaceBetween>
  );
}

const NOT_SET = "Not set";

/** A tenant's profile as master roles see it, on the tenant's page in the admin portal. */
export function TenantProfilePanel({
  tenant,
  canEdit,
  onRenamed,
}: {
  tenant: TenantOut;
  canEdit: boolean;
  onRenamed: () => void;
}) {
  const { api } = useSession();
  const fetchProfile = useCallback(
    async (): Promise<TenantProfileForAdmins> =>
      call(api.GET("/api/admin/tenants/{tenant_id}/profile", { params: { path: { tenant_id: tenant.id } } })),
    [api, tenant.id],
  );
  const { data, error, reload } = useLoad(fetchProfile);
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [renameError, setRenameError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice>(null);

  const typed = name.trim().split(/\s+/).join(" ");
  const usable = typed !== "" && typed.length <= 200 && typed !== data?.legal_name;

  const rename = async () => {
    setBusy(true);
    setRenameError(null);
    try {
      await call(
        api.PUT("/api/admin/tenants/{tenant_id}/name", {
          params: { path: { tenant_id: tenant.id } },
          body: { name: typed },
        }),
      );
      setRenaming(false);
      setNotice({ type: "success", text: "Legal name changed." });
      await reload();
      onRenamed();
    } catch (caught) {
      setRenameError(messageFor(caught));
    } finally {
      setBusy(false);
    }
  };

  const address = data ? addressLines(data) : [];
  return (
    <Container
      header={
        <Header
          variant="h2"
          description="As the tenant's admin entered it. The EIN shows as its last four digits."
          actions={
            canEdit && data ? (
              <Button
                onClick={() => {
                  setName(data.legal_name);
                  setRenameError(null);
                  setRenaming(true);
                }}
              >
                Change legal name
              </Button>
            ) : undefined
          }
        >
          Profile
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
              <KeyValuePairs
                columns={3}
                items={[
                  { label: "Legal name", value: data.legal_name },
                  { label: "Display name", value: data.display_name },
                  { label: "EIN", value: einMasked(data.ein_last4) },
                  {
                    label: "Address",
                    value:
                      address.length === 0 ? (
                        NOT_SET
                      ) : (
                        <>
                          {address.map((line) => (
                            <div key={line}>{line}</div>
                          ))}
                          <div>United States</div>
                        </>
                      ),
                  },
                  { label: "Phone", value: phoneShown(data.phone) || NOT_SET },
                  { label: "Primary contact email", value: data.primary_email ?? NOT_SET },
                  { label: "Billing email", value: data.billing_email ?? NOT_SET },
                  { label: "Alerts email", value: data.alerts_email ?? NOT_SET },
                  {
                    label: "Last changed by the tenant",
                    value: data.updated_at ? new Date(data.updated_at).toLocaleString() : "Never",
                  },
                ]}
              />
              <Box color="text-body-secondary" data-testid="nothing-is-sent">
                {NOTHING_IS_SENT}
              </Box>
            </SpaceBetween>
          )
        )}
      </SpaceBetween>
      {/* Only while it is open: a closed dialog leaves nothing to type into on the page. */}
      {renaming && (
      <Modal
        visible
        onDismiss={() => setRenaming(false)}
        header="Change legal name"
        footer={
          <Box float="right">
            <SpaceBetween direction="horizontal" size="xs">
              <Button variant="link" onClick={() => setRenaming(false)}>
                Cancel
              </Button>
              <Button variant="primary" loading={busy} disabled={!usable} onClick={() => void rename()}>
                Change legal name
              </Button>
            </SpaceBetween>
          </Box>
        }
      >
        <Form errorText={renameError ?? undefined}>
          <FormField
            label="Legal name"
            description="The change is recorded in Audit history. The tenant's display name is its own, and does not change."
          >
            <Input value={name} ariaLabel="Legal name" onChange={({ detail }) => setName(detail.value)} />
          </FormField>
        </Form>
      </Modal>
      )}
    </Container>
  );
}
