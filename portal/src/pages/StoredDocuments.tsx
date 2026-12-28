/**
 * The organization's ready stored documents, for the Envelope summary page only (owner,
 * 2026-12-28), each with a "Make the summary" action.
 *
 * **The list is empty until a filter is applied**: a part of the file name (case ignored)
 * and a range for when the document was received. The words travel in the request's body
 * and never in an address: every request's address is logged at the edge, and a file name is
 * tenant content. Nothing typed here is stored in the browser.
 *
 * While a summary is being made, of a document or of a draft package, every other action is
 * disabled (`busy`).
 */

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import type { DateRangePickerProps } from "@cloudscape-design/components/date-range-picker";
import FormField from "@cloudscape-design/components/form-field";
import Input from "@cloudscape-design/components/input";
import Pagination from "@cloudscape-design/components/pagination";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table, { type TableProps } from "@cloudscape-design/components/table";
import { useRef, useState } from "react";

import { call, type FoundDocument, type FoundDocuments } from "../api/client";
import { messageFor } from "../errors";
import { useSession } from "../session";
import { FilterBar, LAST_12_MONTHS, RANGE_NEEDED, RangeField, receivedRangeOf, RELATIVE_OPTIONS } from "./Ingestion";
import { TEXT, timeText } from "./summaryText";

const WRAP = { overflowWrap: "anywhere" } as const;
const ONE_LINE = { whiteSpace: "nowrap" } as const;
const RANGE_OPTIONS: DateRangePickerProps.RelativeOption[] = [...RELATIVE_OPTIONS, LAST_12_MONTHS];

/** What was applied: the range as two times, so that every page is of the same list. */
interface Applied {
  file_name: string;
  from?: string;
  to?: string;
}

export function StoredDocuments({
  busy,
  making,
  onMake,
}: {
  busy: boolean;
  making: string | null;
  onMake: (document: FoundDocument) => void;
}) {
  const { api } = useSession();
  const [name, setName] = useState("");
  const [range, setRange] = useState<DateRangePickerProps.Value | null>(LAST_12_MONTHS);
  const [rangeError, setRangeError] = useState(false);
  const [applied, setApplied] = useState<Applied | null>(null);
  const [found, setFound] = useState<FoundDocuments | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Only the answer to the latest request is shown.
  const latest = useRef(0);

  const ask = async (filter: Applied, page: number) => {
    const mine = ++latest.current;
    setLoading(true);
    setError(null);
    try {
      const answer = await call(api.POST("/api/documents/search", { body: { ...filter, page } }));
      if (mine === latest.current) setFound(answer);
    } catch (caught) {
      if (mine !== latest.current) return;
      setFound(null);
      setError(messageFor(caught));
    } finally {
      if (mine === latest.current) setLoading(false);
    }
  };

  const apply = () => {
    setRangeError(range === null);
    if (range === null) return;
    const filter = { file_name: name.trim(), ...receivedRangeOf(range) };
    setApplied(filter);
    setFound(null);
    void ask(filter, 1);
  };

  const columns: TableProps.ColumnDefinition<FoundDocument>[] = [
    { id: "file_name", header: TEXT.fileName, cell: (d) => <span style={WRAP}>{d.file_name}</span> },
    { id: "received", header: TEXT.received, cell: (d) => <span style={ONE_LINE}>{timeText(d.received_at)}</span> },
    { id: "pages", header: TEXT.pages, cell: (d) => d.page_count ?? "-" },
    {
      id: "make",
      header: TEXT.action,
      cell: (d) => (
        <span style={ONE_LINE}>
          <Button
            loading={making === d.id}
            disabled={busy}
            ariaLabel={`${TEXT.makeOfDocument}: ${d.file_name}, ${timeText(d.received_at)}`}
            onClick={() => onMake(d)}
          >
            {TEXT.makeOfDocument}
          </Button>
        </span>
      ),
    },
  ];
  const pages = found ? Math.max(1, Math.ceil(found.total / found.page_size)) : 1;

  return (
    <SpaceBetween size="m">
      <FilterBar onApply={apply}>
        <FormField label={TEXT.nameContains}>
          <Input value={name} onChange={({ detail }) => setName(detail.value)} placeholder={TEXT.anyName} />
        </FormField>
        <RangeField value={range} onChange={setRange} errorText={rangeError ? RANGE_NEEDED : undefined} options={RANGE_OPTIONS} />
      </FilterBar>
      {error && (
        <Alert type="error" action={applied ? <Button onClick={() => void ask(applied, 1)}>{TEXT.retry}</Button> : undefined}>
          {error}
        </Alert>
      )}
      <div data-testid="summary-documents">
        <Table
          variant="embedded"
          wrapLines
          trackBy="id"
          items={found?.documents ?? []}
          columnDefinitions={columns}
          loading={loading}
          loadingText={TEXT.loading}
          empty={<Box color="text-body-secondary">{applied ? TEXT.noDocument : TEXT.applyFirst}</Box>}
          pagination={
            applied && found && pages > 1 ? (
              <Pagination
                currentPageIndex={found.page}
                pagesCount={pages}
                disabled={loading}
                onChange={({ detail }) => void ask(applied, detail.currentPageIndex)}
              />
            ) : undefined
          }
        />
      </div>
    </SpaceBetween>
  );
}
