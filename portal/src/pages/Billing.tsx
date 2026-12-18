/**
 * Billing (both master roles; owner, 2026-12-07): AI usage and its cost per tenant, model and
 * job, with totals. The filters work as the histories' do: the time range opens with "Last 24
 * hours" chosen, and nothing is asked for until Apply. Totals are kept by day (UTC), so a range covers every
 * day it touches. A row's cost is the cost recorded with each call, at the catalog's prices
 * of that day. The export is audited by the API.
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ContentLayout from "@cloudscape-design/components/content-layout";
import type { DateRangePickerProps } from "@cloudscape-design/components/date-range-picker";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table, { type TableProps } from "@cloudscape-design/components/table";
import { useCallback, useMemo, useState } from "react";

import { type BillingPage, type BillingRow, call } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { useLoad } from "../useLoad";
import { downloadCsv, FilterBar, LAST_24_HOURS, RANGE_NEEDED, RangeField, receivedRangeOf } from "./Ingestion";

interface Filters {
  range: DateRangePickerProps.Value | null;
  tenantId: string;
}

export const CHOOSE_PERIOD = "Confirm or change the time range, then select Apply.";
export const BY_DAY_NOTE = "Totals are kept by day (UTC): a range covers every day it touches.";
export const PRICES_NOTE =
  "Each cost is the one recorded with the call, at the catalog's prices that day: a model's prices per million tokens in and out, and Amazon Textract's price per page.";

const ONE_LINE = { whiteSpace: "nowrap" } as const;

/** A count with thousands separators. */
export function countText(value: number): string {
  return value.toLocaleString("en-US");
}

/** Dollars to a fixed number of decimal places, with separators. */
function dollars(value: string | number, places: number): string {
  return `$${Number(value).toLocaleString("en-US", { minimumFractionDigits: places, maximumFractionDigits: places })}`;
}

/** A row's cost: always four decimal places (owner, 2026-12-13). */
export function rowCost(value: string | number): string {
  return dollars(value, 4);
}

/** The total's cost: always two decimal places (owner, 2026-12-13). */
export function totalCost(value: string | number): string {
  return dollars(value, 2);
}

function query(filters: Filters) {
  const { from, to } = receivedRangeOf(filters.range);
  return { from, to, tenant_id: filters.tenantId || undefined };
}

export function Billing() {
  const { api } = useSession();
  const [draft, setDraft] = useState<Filters>({ range: LAST_24_HOURS, tenantId: "" });
  // Nothing applied yet: nothing is asked for (owner, 2026-12-07).
  const [filters, setFilters] = useState<Filters | null>(null);
  const [rangeError, setRangeError] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const fetchTenants = useCallback(async () => (await call(api.GET("/api/admin/tenants"))).tenants, [api]);
  const { data: tenants } = useLoad(fetchTenants);
  const fetchBilling = useCallback(async (): Promise<BillingPage | null> => {
    if (!filters) return null;
    const result = await call(api.GET("/api/admin/billing", { params: { query: query(filters) } }));
    if (typeof result === "string") throw new Error("expected JSON");
    return result;
  }, [api, filters]);
  const { data, error, reload } = useLoad(fetchBilling);

  const tenantOptions = useMemo<SelectProps.Option[]>(
    () => [
      { value: "", label: "All tenants" },
      ...(tenants ?? []).filter((t) => t.kind === "business").map((t) => ({ value: t.id, label: t.name })),
    ],
    [tenants],
  );

  const exportCsv = async () => {
    if (!filters) return;
    setExporting(true);
    setExportError(null);
    try {
      await downloadCsv(() => api.GET("/api/admin/billing", { params: { query: { ...query(filters), format: "csv" } }, parseAs: "text" }), "billing.csv");
    } catch (caught) {
      setExportError(messageFor(caught));
    } finally {
      setExporting(false);
    }
  };

  const columns: TableProps.ColumnDefinition<BillingRow>[] = [
    { id: "tenant", header: "Tenant", cell: (r) => r.tenant_name, isRowHeader: true },
    { id: "model", header: "Model", cell: (r) => r.model },
    { id: "job", header: "Job", cell: (r) => <span style={ONE_LINE}>{r.job}</span> },
    { id: "calls", header: "Calls", cell: (r) => countText(r.calls) },
    { id: "tokens_in", header: "Tokens in", cell: (r) => countText(r.tokens_in) },
    { id: "tokens_out", header: "Tokens out", cell: (r) => countText(r.tokens_out) },
    { id: "cost", header: "Cost", cell: (r) => <span style={ONE_LINE}>{rowCost(r.cost)}</span> },
  ];

  return (
    <ContentLayout
      header={
        <Header
          variant="h1"
          description="AI usage and its cost, per tenant, model and job. Counts and costs only: no documents, questions or answers."
          actions={
            <Button iconName="download" loading={exporting} disabled={!filters || !data} onClick={() => void exportCsv()}>
              Export CSV
            </Button>
          }
        >
          Billing
        </Header>
      }
    >
      <SpaceBetween size="m">
        {exportError && (
          <Alert type="error" dismissible onDismiss={() => setExportError(null)}>
            {exportError}
          </Alert>
        )}
        {error && (
          <Alert type="error" action={<Button onClick={() => void reload()}>Retry</Button>}>
            {error}
          </Alert>
        )}
        <Table
          variant="full-page"
          loading={filters !== null && data === null && !error}
          loadingText="Loading billing"
          items={filters ? (data?.rows ?? []) : []}
          trackBy={(r) => `${r.tenant_id}:${r.model}:${r.job}`}
          wrapLines
          columnDefinitions={columns}
          empty={<Box textAlign="center">{filters ? "No AI usage in this range." : CHOOSE_PERIOD}</Box>}
          header={
            <Header
              description={
                <>
                  {BY_DAY_NOTE} {PRICES_NOTE}
                </>
              }
            >
              Usage
            </Header>
          }
          filter={
            <FilterBar
              onApply={() => {
                setRangeError(draft.range === null);
                if (draft.range === null) return;
                setFilters(draft);
              }}
            >
              <RangeField
                label="Time range"
                value={draft.range}
                errorText={rangeError ? RANGE_NEEDED : undefined}
                onChange={(range) => {
                  setDraft({ ...draft, range });
                  if (range) setRangeError(false);
                }}
              />
              <FormField label="Tenant">
                <Select
                  selectedOption={tenantOptions.find((o) => o.value === draft.tenantId) ?? tenantOptions[0] ?? null}
                  options={tenantOptions}
                  onChange={({ detail }) => setDraft({ ...draft, tenantId: detail.selectedOption.value ?? "" })}
                />
              </FormField>
            </FilterBar>
          }
          footer={
            filters && data && data.rows.length > 0 ? (
              <Box data-testid="billing-totals">
                <SpaceBetween direction="horizontal" size="l">
                  <Box variant="strong">Total</Box>
                  <span>{countText(data.totals.calls)} calls</span>
                  <span>{countText(data.totals.tokens_in)} tokens in</span>
                  <span>{countText(data.totals.tokens_out)} tokens out</span>
                  <Box variant="strong">{totalCost(data.totals.cost)}</Box>
                </SpaceBetween>
              </Box>
            ) : undefined
          }
        />
      </SpaceBetween>
    </ContentLayout>
  );
}
