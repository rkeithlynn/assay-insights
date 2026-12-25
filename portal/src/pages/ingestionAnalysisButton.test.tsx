/** The document pane's "Contract analysis" button (owner, 2026-12-25): for tenant admins and
 * tenant users, for a ready document only. It opens the Contract Analysis page with that
 * document chosen, and changes nothing else in the pane. Rendered (jsdom). */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DocumentDetail, DocumentRow, Me } from "../api/client";
import { type Session, SessionContext } from "../session";
import { Shell } from "../Shell";
import { Ingestion } from "./Ingestion";
import { applyRange } from "./testRange";

const READY = "3f2d2180-2e99-4991-8cee-0000000000d1";
const WAITING = "3f2d2180-2e99-4991-8cee-0000000000d2";
const RUNNING = "3f2d2180-2e99-4991-8cee-0000000000d3";

function row(id: string, name: string, status: DocumentRow["status"]): DocumentRow {
  return {
    id,
    received_at: "2026-12-06T09:15:00Z",
    batch_id: "cfd08356-aac4-4dfe-a3f5-0000000004c1",
    batch_name: "Made-up batch",
    file_name: name,
    page_count: 3,
    size_bytes: 4096,
    has_companion: false,
    status,
    error_code: null,
    forms_found: 0,
    completed_at: "2026-12-06T09:16:00Z",
    duration_seconds: 60,
    uploaded_by: "Ada Lovelace",
    attempt: 1,
    review: status === "needs_review" ? ["ungrounded_value"] : [],
  };
}

const ROWS: Record<string, DocumentRow> = {
  [READY]: row(READY, "ready-made-up.pdf", "ready"),
  [WAITING]: row(WAITING, "waiting-made-up.pdf", "needs_review"),
  [RUNNING]: row(RUNNING, "running-made-up.pdf", "processing"),
};

function detail(base: DocumentRow): DocumentDetail {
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
  };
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

/** Where the portal went: the path and the query of the page that is shown. */
function Probe() {
  const location = useLocation();
  return <div data-testid="went-to">{`${location.pathname}${location.search}`}</div>;
}

function renderPage(role: string) {
  const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });
  const get = vi.fn((path: string, options?: { params?: { path?: { document_id?: string } } }) => {
    if (path === "/api/batches") return ok({ batches: [] });
    if (path === "/api/documents") {
      const documents = Object.values(ROWS);
      return ok({ documents, total: documents.length, page: 1, page_size: 50, start: "", end: "" });
    }
    if (path === "/api/documents/{document_id}") {
      const base = ROWS[options?.params?.path?.document_id ?? ""];
      if (!base) throw new Error("unknown document");
      return ok(detail(base));
    }
    throw new Error(`unexpected request: ${path}`);
  });
  const post = vi.fn();
  const session = { api: { GET: get, POST: post }, me: me(role), signOut: () => Promise.resolve() } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <MemoryRouter initialEntries={["/ingestion"]}>
        <Shell>
          <Routes>
            <Route path="/ingestion" element={<Ingestion />} />
            <Route path="/analysis" element={<Probe />} />
          </Routes>
        </Shell>
      </MemoryRouter>
    </SessionContext.Provider>,
  );
  applyRange();
  return { get, post };
}

async function openPane(name: string): Promise<HTMLElement> {
  const header = await screen.findByRole("columnheader", { name: /File name/ });
  const table = header.closest<HTMLElement>("table");
  if (!table) throw new Error("no history table");
  await userEvent.click(within(table).getByRole("link", { name }));
  const heading = await screen.findByRole("heading", { name });
  const pane = heading.closest<HTMLElement>('[data-testid="document-pane"]');
  if (!pane) throw new Error("the document is not in the pane");
  await within(pane).findByText("Pipeline steps");
  return pane;
}

afterEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe("the pane's Contract analysis button", () => {
  it.each(["tenant-admin", "tenant-user"])("is there for a ready document, for a %s", async (role) => {
    renderPage(role);
    const pane = await openPane("ready-made-up.pdf");
    expect(within(pane).getByRole("button", { name: "Contract analysis" })).toBeEnabled();
    // The pane's other buttons are as they were: an admin's are an admin's alone.
    expect(within(pane).getByRole("button", { name: "Open PDF" })).toBeInTheDocument();
    expect(within(pane).queryAllByRole("button", { name: "Process again" })).toHaveLength(role === "tenant-admin" ? 1 : 0);
  });

  it.each([
    ["tenant-admin", "waiting-made-up.pdf"],
    ["tenant-user", "waiting-made-up.pdf"],
    ["tenant-admin", "running-made-up.pdf"],
    ["tenant-user", "running-made-up.pdf"],
  ])("is not there for a %s when the document is not ready: %s", async (role, name) => {
    renderPage(role);
    const pane = await openPane(name);
    expect(within(pane).queryByRole("button", { name: "Contract analysis" })).toBeNull();
    expect(within(pane).getByRole("button", { name: "Open PDF" })).toBeInTheDocument();
  });

  it.each(["tenant-admin", "tenant-user"])("opens the page with the document chosen, and changes nothing (%s)", async (role) => {
    const { post } = renderPage(role);
    const pane = await openPane("ready-made-up.pdf");
    await userEvent.click(within(pane).getByRole("button", { name: "Contract analysis" }));
    expect(await screen.findByTestId("went-to")).toHaveTextContent(`/analysis?document=${READY}`);
    expect(post).not.toHaveBeenCalled();
  });
});
