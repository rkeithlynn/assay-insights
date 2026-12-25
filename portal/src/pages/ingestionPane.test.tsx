/** The document opens in a pane that slides out from the right (envelope types, slice 1;
 * owner, 2026-12-06): Cloudscape's split panel on the side of the shell's app layout,
 * showing what the dialog showed, in the same order, with the same buttons. Closing the
 * pane closes the document. Rendered (jsdom: no layout, so where the pane is drawn is the
 * rendered check's, `e2e/layout.e2e.ts`). */

import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AppLayoutProps } from "@cloudscape-design/components/app-layout";
import { type ReactNode, useState } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DocumentDetail, DocumentRow, Me } from "../api/client";
import {
  CLOSED_NAVIGATION_WIDTH,
  defaultPaneWidth,
  navigationClosesBelow,
  SIDE_PANE_PANEL,
  SIDE_PANE_PREFERENCES,
  SidePane,
  useSidePaneHost,
} from "../components/SidePane";
import { type Session, SessionContext } from "../session";
import { Shell } from "../Shell";
import { BESIDE_THE_PANE, Ingestion, PANE_CLOSE_LABEL, TENANT_COLUMNS } from "./Ingestion";
import { applyRange } from "./testRange";

const FIRST = "3f2d2180-2e99-4991-8cee-0000000000c1";
const SECOND = "3f2d2180-2e99-4991-8cee-0000000000c2";
const QUEUED = "Queued to be processed again (attempt 2).";

function row(id: string, name: string, overrides: Partial<DocumentRow> = {}): DocumentRow {
  return {
    id,
    received_at: "2026-12-06T09:15:00Z",
    batch_id: "cfd08356-aac4-4dfe-a3f5-0000000004c1",
    batch_name: "Made-up batch",
    file_name: name,
    page_count: 3,
    size_bytes: 4096,
    has_companion: false,
    status: "ready",
    error_code: null,
    forms_found: 0,
    completed_at: "2026-12-06T09:16:00Z",
    duration_seconds: 60,
    uploaded_by: "Ada Lovelace",
    attempt: 1,
    review: [],
    ...overrides,
  };
}

function detail(base: DocumentRow, overrides: Partial<DocumentDetail> = {}): DocumentDetail {
  return {
    ...base,
    duplicate_of: null,
    pdf_available: true,
    attempt: 1,
    events: [{ step: "fingerprint", status: "continue", at: "2026-12-06T09:15:30Z", attempt: 1, error_code: null, viewer: null }],
    parts: [],
    companion: null,
    companion_files: [],
    fields: [],
    signers: [],
    signing_events: [],
    signature: null,
    stamps: [],
    signing_sources: null,
    low_confidence_below: null,
    models: [],
    ...overrides,
  };
}

const ROWS: Record<string, DocumentRow> = {
  [FIRST]: row(FIRST, "first-made-up.pdf"),
  [SECOND]: row(SECOND, "second-made-up.pdf", { status: "needs_review", review: ["ungrounded_value"] }),
};

interface Options {
  params?: { path?: { document_id?: string } };
}

function me(role: string): Me {
  return {
    mfa_required: false,
    pool: "tenant",
    role,
    tenant: { id: "00000000-0000-4000-8000-0000000000c9", name: "Made-up Tenant" },
    user: { id: "00000000-0000-4000-8000-0000000000ca", name: "Ada Lovelace", email: "ada@example.test" },
  };
}

/** The ingestion history, in the shell (as the portal renders it) or alone. */
function renderPage({ role = "tenant-admin", inShell = true }: { role?: string; inShell?: boolean } = {}) {
  const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });
  const get = vi.fn((path: string, options?: Options) => {
    if (path === "/api/batches") return ok({ batches: [] });
    if (path === "/api/documents") {
      const documents = Object.values(ROWS);
      return ok({ documents, total: documents.length, page: 1, page_size: 50, start: "", end: "" });
    }
    if (path === "/api/documents/{document_id}") {
      const id = options?.params?.path?.document_id ?? "";
      const base = ROWS[id];
      if (!base) throw new Error(`unknown document ${id}`);
      return ok(detail(base));
    }
    throw new Error(`unexpected request: ${path}`);
  });
  const post = vi.fn((path: string) => {
    if (path === "/api/documents/{document_id}/reprocess") return Promise.resolve({ data: { attempt: 2 }, response: { ok: true, status: 202 } });
    throw new Error(`unexpected request: ${path}`);
  });
  const session = { api: { GET: get, POST: post }, me: me(role), signOut: () => Promise.resolve() } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <MemoryRouter initialEntries={["/ingestion"]}>{inShell ? <Shell><Ingestion /></Shell> : <Ingestion />}</MemoryRouter>
    </SessionContext.Provider>,
  );
  applyRange();
  const historyCalls = () => get.mock.calls.filter(([path]) => path === "/api/documents").length;
  return { historyCalls };
}

/** The history's own table (the pane has tables of its own). */
async function historyTable(): Promise<HTMLElement> {
  const header = await screen.findByRole("columnheader", { name: /File name/ });
  const table = header.closest<HTMLElement>("table");
  if (!table) throw new Error("no history table");
  return table;
}

/** The pane, once the document's own detail has arrived in it. */
async function openPane(name: string): Promise<HTMLElement> {
  const table = await historyTable();
  await userEvent.click(within(table).getByRole("link", { name }));
  const heading = await screen.findByRole("heading", { name });
  const pane = heading.closest<HTMLElement>('[data-testid="document-pane"]');
  if (!pane) throw new Error("the document is not in the pane");
  await within(pane).findByText("Pipeline steps");
  return pane;
}

function headers(table: HTMLElement): string[] {
  return within(table)
    .getAllByRole("columnheader")
    .map((th) => th.textContent.trim())
    .filter((text) => text !== "");
}

afterEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe("the document pane", () => {
  it("is Cloudscape's split panel, on the side, hidden when closed and with no way to move it", () => {
    expect(SIDE_PANE_PREFERENCES).toEqual({ position: "side" });
    expect(SIDE_PANE_PANEL).toEqual({ closeBehavior: "hide", hidePreferencesButton: true });
  });

  it("opens beside the table, not as a dialog over it", async () => {
    renderPage();
    const pane = await openPane("first-made-up.pdf");
    // A region of the page, named by the document's file name: no dialog and no backdrop.
    expect(pane.querySelector('[role="region"]') ?? pane.closest('[role="region"]')).not.toBeNull();
    expect(pane.closest('[role="dialog"]')).toBeNull();
    // The table is still there, and still usable: its selection checkboxes can be clicked.
    const table = await historyTable();
    const select = within(table).getByRole("checkbox", { name: "Select first-made-up.pdf" });
    await userEvent.click(select);
    expect(select).toBeChecked();
    // The page's own Process again (the pane has one for its document) now has a selection.
    const pageButton = screen.getAllByRole("button", { name: "Process again" }).find((b) => !pane.contains(b));
    expect(pageButton).toBeEnabled();
  });

  it("shows what the dialog showed, in the same order, with the same buttons", async () => {
    renderPage();
    const pane = await openPane("first-made-up.pdf");
    const text = pane.textContent;
    const order = ["Status", "Problem", "Received", "Batch", "Uploaded by", "Pages", "Size", "Companion file", "Duration", "Open PDF", "Pipeline steps"];
    const at = order.map((label) => text.indexOf(label));
    expect(at.every((i) => i >= 0), `every part is shown: ${order.join(", ")}`).toBe(true);
    expect([...at].sort((a, b) => a - b)).toEqual(at);
    const buttons = within(pane)
      .getAllByRole("button")
      .map((b) => b.textContent.trim())
      .filter((t) => t !== "");
    // "Contract analysis" joined them for a ready document (owner, 2026-12-25).
    expect(buttons).toEqual(["Open PDF", "Download diagnostic file", "Process again", "Contract analysis", "Attach companion file"]);
  });

  it("shows a tenant user the same, with no admin's buttons", async () => {
    renderPage({ role: "tenant-user" });
    const pane = await openPane("first-made-up.pdf");
    const buttons = within(pane)
      .getAllByRole("button")
      .map((b) => b.textContent.trim())
      .filter((t) => t !== "");
    // "Contract analysis" is for tenant users too (owner, 2026-12-25): it is no admin's button.
    expect(buttons).toEqual(["Open PDF", "Contract analysis"]);
  });

  it("offers Mark as reviewed for a document that needs review", async () => {
    renderPage();
    const pane = await openPane("second-made-up.pdf");
    expect(within(pane).getByRole("button", { name: "Mark as reviewed" })).toBeInTheDocument();
    expect(within(pane).getByTestId("needs-review")).toBeInTheDocument();
  });

  it("closes the document with its close button, and the table is read again", async () => {
    const { historyCalls } = renderPage();
    const pane = await openPane("first-made-up.pdf");
    expect(historyCalls()).toBe(1);
    await userEvent.click(within(pane).getByRole("button", { name: PANE_CLOSE_LABEL }));
    await waitFor(() => expect(screen.queryByText("Pipeline steps")).toBeNull());
    expect(screen.queryByTestId("document-pane")).toBeNull();
    await waitFor(() => expect(historyCalls()).toBe(2));
  });

  it("moves to another document when another row is chosen", async () => {
    renderPage();
    await openPane("first-made-up.pdf");
    const second = await openPane("second-made-up.pdf");
    expect(within(second).getByRole("heading", { name: "second-made-up.pdf" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "first-made-up.pdf" })).toBeNull();
  });

  it("keeps the table to its key columns while it is open, and gives back the rest when it closes", async () => {
    renderPage();
    const table = await historyTable();
    const before = headers(table);
    expect(before.length).toBeGreaterThan(BESIDE_THE_PANE.length);
    expect(BESIDE_THE_PANE.every((id) => TENANT_COLUMNS.some((c) => c.id === id))).toBe(true);

    const pane = await openPane("first-made-up.pdf");
    expect(headers(await historyTable())).toEqual(["File name", "Status"]);
    // The viewer's column choice waits until the pane closes.
    expect(screen.queryByRole("button", { name: "Preferences" })).toBeNull();

    await userEvent.click(within(pane).getByRole("button", { name: PANE_CLOSE_LABEL }));
    await waitFor(() => expect(headers(table)).toEqual(before));
  });

  it("forgets a confirmation once the document is closed", async () => {
    renderPage();
    const pane = await openPane("first-made-up.pdf");
    await userEvent.click(within(pane).getByRole("button", { name: "Process again" }));
    const confirm = (await screen.findByText("Process this document again?")).closest<HTMLElement>('[role="dialog"]');
    if (!confirm) throw new Error("no confirmation dialog");
    await userEvent.click(within(confirm).getByRole("button", { name: "Process again" }));
    expect(await within(pane).findByText(QUEUED)).toBeInTheDocument();

    await userEvent.click(within(pane).getByRole("button", { name: PANE_CLOSE_LABEL }));
    await waitFor(() => expect(screen.queryByTestId("document-pane")).toBeNull());
    const again = await openPane("first-made-up.pdf");
    expect(within(again).queryByText(QUEUED)).toBeNull();
  });

  it("works on a page rendered outside the shell, with an app layout of its own", async () => {
    renderPage({ inShell: false });
    const pane = await openPane("first-made-up.pdf");
    expect(within(pane).getByRole("button", { name: "Open PDF" })).toBeInTheDocument();
    await userEvent.click(within(pane).getByRole("button", { name: PANE_CLOSE_LABEL }));
    await waitFor(() => expect(screen.queryByTestId("document-pane")).toBeNull());
  });
});

describe("the pane's width when it first opens", () => {
  it("is the dialog's 820 px where the window has room, and what is left beside the table where not", () => {
    // Beside the open navigation (218 px).
    expect(defaultPaneWidth(1800, 218)).toBe(820);
    expect(defaultPaneWidth(1488, 218)).toBe(820);
    expect(defaultPaneWidth(1280, 218)).toBe(612);
    // Beside the navigation closed to its 60 px rail.
    expect(defaultPaneWidth(1280, CLOSED_NAVIGATION_WIDTH)).toBe(770);
    expect(defaultPaneWidth(800, CLOSED_NAVIGATION_WIDTH)).toBe(320);
    // The navigation closes for the pane below 1488 px, where the pane would be under 820 px.
    expect(navigationClosesBelow(218)).toBe(1488);
  });
});

// --- The navigation beside the pane (owner, 2026-12-06) ------------------------------------------

type NavigationChange = Parameters<NonNullable<AppLayoutProps["onNavigationChange"]>>[0];

function navigationChange(open: boolean): NavigationChange {
  return new CustomEvent("change", { detail: { open } });
}

/** The shell's side of the pane, alone: what it would hand its app layout. Like the shell, it
 * renders the page it is given, so the page is not rendered again with it. */
function Host({ children }: { children: ReactNode }) {
  const host = useSidePaneHost(218);
  return (
    <>
      <output data-testid="navigation">{host.layout.navigationOpen ? "open" : "closed"}</output>
      <output data-testid="size">{host.layout.splitPanelSize}</output>
      <button type="button" onClick={() => host.layout.onNavigationChange?.(navigationChange(true))}>Open the navigation</button>
      <button type="button" onClick={() => host.layout.onNavigationChange?.(navigationChange(false))}>Close the navigation</button>
      {host.provide(children)}
    </>
  );
}

/** A page with a pane, opened and closed by two buttons. */
function Page() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>Open the pane</button>
      <button type="button" onClick={() => setOpen(false)}>Close the pane</button>
      <SidePane open={open} onClose={() => setOpen(false)}>
        <span>made-up pane</span>
      </SidePane>
    </>
  );
}

const JSDOM_WIDTH = window.innerWidth;

function windowOf(width: number) {
  Object.defineProperty(window, "innerWidth", { value: width, configurable: true, writable: true });
}

describe("the navigation beside the pane", () => {
  afterEach(() => windowOf(JSDOM_WIDTH));

  const navigation = () => screen.getByTestId("navigation").textContent;
  const size = () => Number(screen.getByTestId("size").textContent);
  const click = (name: string) => userEvent.click(screen.getByRole("button", { name }));

  it("closes while the pane is open on a window under 1488 px, and comes back when it closes", async () => {
    windowOf(1280);
    render(<Host><Page /></Host>);
    expect(navigation()).toBe("open");
    await click("Open the pane");
    expect(navigation()).toBe("closed");
    expect(size()).toBe(770);
    await click("Close the pane");
    expect(navigation()).toBe("open");
  });

  it("stays open beside the pane on a window of 1488 px or more", async () => {
    windowOf(1800);
    render(<Host><Page /></Host>);
    await click("Open the pane");
    expect(navigation()).toBe("open");
    expect(size()).toBe(820);
    windowOf(1488);
    await act(async () => {
      window.dispatchEvent(new Event("resize"));
      await Promise.resolve();
    });
    expect(navigation()).toBe("open");
  });

  it("closes when the window narrows under 1488 px while the pane is open", async () => {
    windowOf(1800);
    render(<Host><Page /></Host>);
    await click("Open the pane");
    windowOf(1487);
    await act(async () => {
      window.dispatchEvent(new Event("resize"));
      await Promise.resolve();
    });
    expect(navigation()).toBe("closed");
  });

  it("opens if the viewer opens it beside the pane, until the pane closes", async () => {
    windowOf(1280);
    render(<Host><Page /></Host>);
    await click("Open the pane");
    await click("Open the navigation");
    expect(navigation()).toBe("open");
    await click("Close the pane");
    expect(navigation()).toBe("open");
    // The next document starts with the navigation closed again.
    await click("Open the pane");
    expect(navigation()).toBe("closed");
  });

  it("keeps the viewer's own choice when the pane is not open, or does not crowd it", async () => {
    windowOf(1800);
    render(<Host><Page /></Host>);
    await click("Close the navigation");
    await click("Open the pane");
    expect(navigation()).toBe("closed");
    await click("Close the pane");
    expect(navigation()).toBe("closed");
  });

  it("starts closed on a window Cloudscape counts as a phone's", () => {
    windowOf(600);
    render(<Host><Page /></Host>);
    expect(navigation()).toBe("closed");
  });
});
