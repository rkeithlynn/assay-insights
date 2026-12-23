/** The history's envelope type filter and column (owner, 2026-12-22; slice 1). Rendered (jsdom). */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DocumentRow } from "../api/client";
import { type Session, SessionContext } from "../session";
import { Ingestion, NO_ENVELOPE_TYPE, TENANT_COLUMNS } from "./Ingestion";
import { applyRange } from "./testRange";

const TYPE = "5e0d9a7b-1c2e-4f3a-8b4c-6d7e8f9a0b1c";

function row(n: number, typed: boolean): DocumentRow {
  return {
    id: `3f2d2180-2e99-4991-8cee-0000000000a${n}`,
    received_at: "2026-12-03T16:20:00Z",
    batch_id: "cfd08356-aac4-4dfe-a3f5-0000000003b1",
    batch_name: "Weekly upload",
    file_name: `document-${n}.pdf`,
    page_count: 3,
    size_bytes: 2048,
    has_companion: false,
    status: "ready",
    error_code: null,
    forms_found: 1,
    completed_at: "2026-12-03T16:21:00Z",
    duration_seconds: 60,
    uploaded_by: "Ada Lovelace",
    attempt: 1,
    review: [],
    // A document with no envelope type has no such key, as the API answers.
    ...(typed ? { envelope_type: { id: TYPE, code: "ELOAN", title: "Loan packet" } } : {}),
  };
}

interface Options {
  params?: { query?: Record<string, unknown> };
}

function renderPage() {
  const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });
  const get = vi.fn<(path: string, options?: Options) => Promise<unknown>>((path) => {
    if (path === "/api/batches") return ok({ batches: [] });
    if (path === "/api/envelope-types") {
      return ok({
        envelope_types: [
          { id: TYPE, code: "ELOAN", title: "Loan packet", status: "active" },
          { id: "old", code: "EOLD", title: "Earlier packet", status: "retired" },
        ],
        ignorable: [],
        never_ignored: [],
        built_in_forms: [],
      });
    }
    if (path === "/api/documents") return ok({ documents: [row(1, true), row(2, false)], total: 2, page: 1, page_size: 50, start: "", end: "" });
    throw new Error(`unexpected request: ${path}`);
  });
  const session = { api: { GET: get }, me: { role: "tenant-user" } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <MemoryRouter initialEntries={["/ingestion"]}>
        <Ingestion />
      </MemoryRouter>
    </SessionContext.Provider>,
  );
  applyRange();
  return { get };
}

const asked = (get: ReturnType<typeof renderPage>["get"]) => get.mock.calls.filter(([path]) => path === "/api/documents");

afterEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe("the history's envelope type filter", () => {
  it("asks for any type until one is chosen, then for that type by its ID", async () => {
    const { get } = renderPage();
    await screen.findByText("document-1.pdf");
    expect(asked(get).at(-1)?.[1]?.params?.query?.envelope_type).toBeUndefined();
    const before = asked(get).length;
    await userEvent.click(screen.getByRole("button", { name: /Envelope type/ }));
    await userEvent.click(await screen.findByRole("option", { name: /ELOAN · Loan packet/ }));
    await userEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(asked(get).length).toBeGreaterThan(before));
    expect(asked(get).at(-1)?.[1]?.params?.query?.envelope_type).toBe(TYPE);
  });

  it("asks for documents with no type under None assigned, and lists a retired type as retired", async () => {
    const { get } = renderPage();
    await screen.findByText("document-1.pdf");
    const before = asked(get).length;
    await userEvent.click(screen.getByRole("button", { name: /Envelope type/ }));
    expect(await screen.findByRole("option", { name: /EOLD · Earlier packet.*Retired/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("option", { name: "None assigned" }));
    await userEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(asked(get).length).toBeGreaterThan(before));
    expect(asked(get).at(-1)?.[1]?.params?.query?.envelope_type).toBe(NO_ENVELOPE_TYPE);
    expect(NO_ENVELOPE_TYPE).toBe("none");
  });
});

describe("the history's envelope type column", () => {
  it("is hidden unless Preferences shows it", async () => {
    expect(TENANT_COLUMNS.find((c) => c.id === "envelope_type")).toEqual({ id: "envelope_type", label: "Envelope type", hiddenByDefault: true });
    renderPage();
    const table = within(await screen.findByRole("table"));
    await screen.findByText("document-1.pdf");
    expect(table.queryByRole("columnheader", { name: "Envelope type" })).toBeNull();
  });

  it("shows a document's type by its code when it is shown, and a dash for none", async () => {
    window.localStorage.setItem(
      "assay.ingestion.columns",
      JSON.stringify(TENANT_COLUMNS.map((c) => ({ id: c.id, visible: c.id === "file_name" || c.id === "envelope_type" }))),
    );
    renderPage();
    const table = within(await screen.findByRole("table"));
    expect(await table.findByRole("columnheader", { name: "Envelope type" })).toBeInTheDocument();
    const typed = (await table.findByText("document-1.pdf")).closest("tr");
    const untyped = table.getByText("document-2.pdf").closest("tr");
    if (!typed || !untyped) throw new Error("no rows");
    expect(within(typed).getByText("ELOAN")).toHaveAttribute("title", "Loan packet");
    expect(within(untyped).getByText("-")).toBeInTheDocument();
  });
});
