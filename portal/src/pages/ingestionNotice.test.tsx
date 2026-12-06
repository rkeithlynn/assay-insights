/** A confirmation shows only on the document it was raised for (owner, 2026-12-03).
 *
 * "Queued to be processed again (attempt 2)" showed on one document's panel after another
 * document had been reprocessed: the panel stays mounted from one document to the next and
 * kept its notice. Rendered (jsdom). */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DocumentDetail, DocumentRow } from "../api/client";
import { type Session, SessionContext } from "../session";
import { Ingestion } from "./Ingestion";

const FIRST = "3f2d2180-2e99-4991-8cee-0000000000a1";
const SECOND = "3f2d2180-2e99-4991-8cee-0000000000b2";
const QUEUED = "Queued to be processed again (attempt 2).";

function row(id: string, name: string): DocumentRow {
  return {
    id,
    received_at: "2026-12-03T16:20:00Z",
    batch_id: "cfd08356-aac4-4dfe-a3f5-0000000003b1",
    batch_name: "Weekly upload",
    file_name: name,
    page_count: 3,
    size_bytes: 2048,
    has_companion: false,
    status: "ready",
    error_code: null,
    forms_found: 0,
    completed_at: "2026-12-03T16:21:00Z",
    duration_seconds: 60,
    uploaded_by: "Ada Lovelace",
    attempt: 1,
    review: [],
  };
}

function detail(id: string, name: string): DocumentDetail {
  return {
    ...row(id, name),
    duplicate_of: null,
    models: [],
    pdf_available: false,
    attempt: 1,
    events: [],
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
  };
}

const NAMES: Record<string, string> = { [FIRST]: "first.pdf", [SECOND]: "second.pdf" };

interface Options {
  params?: { path?: { document_id?: string } };
}

/** The page for a tenant admin, with two documents. `reprocess` answers "Process again". */
function renderPage(reprocess: (id: string) => Promise<unknown>) {
  const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });
  const get = vi.fn((path: string, options?: Options) => {
    if (path === "/api/batches") return ok({ batches: [] });
    if (path === "/api/documents") {
      const documents = [row(FIRST, "first.pdf"), row(SECOND, "second.pdf")];
      return ok({ documents, total: 2, page: 1, page_size: 50, start: "", end: "" });
    }
    if (path === "/api/documents/{document_id}") {
      const id = options?.params?.path?.document_id ?? "";
      return ok(detail(id, NAMES[id] ?? "unknown.pdf"));
    }
    throw new Error(`unexpected request: ${path}`);
  });
  const post = vi.fn((path: string, options?: Options) => {
    if (path === "/api/documents/{document_id}/reprocess") return reprocess(options?.params?.path?.document_id ?? "");
    throw new Error(`unexpected request: ${path}`);
  });
  const session = { api: { GET: get, POST: post }, me: { role: "tenant-admin" } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <MemoryRouter initialEntries={["/ingestion"]}>
        <Ingestion />
      </MemoryRouter>
    </SessionContext.Provider>,
  );
}

/** The panel of the document with this file name, once its own detail has arrived. */
async function openPanel(name: string): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  await userEvent.click(within(table).getByRole("link", { name }));
  const heading = await screen.findByRole("heading", { name });
  const dialog = heading.closest<HTMLElement>('[role="dialog"]');
  if (!dialog) throw new Error("the document is not in a dialog");
  await within(dialog).findByText("Pipeline steps");
  return dialog;
}

async function processAgain(panel: HTMLElement): Promise<void> {
  await userEvent.click(within(panel).getByRole("button", { name: "Process again" }));
  const confirm = (await screen.findByText("Process this document again?")).closest<HTMLElement>('[role="dialog"]');
  if (!confirm) throw new Error("no confirmation dialog");
  await userEvent.click(within(confirm).getByRole("button", { name: "Process again" }));
}

async function close(panel: HTMLElement): Promise<void> {
  // The dialog's own close control (it has no accessible name in this build).
  const control = panel.querySelector<HTMLElement>('button[class*="dismiss-control"]');
  if (!control) throw new Error("the panel has no close control");
  await userEvent.click(control);
}

afterEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe("a confirmation belongs to the document it was raised for", () => {
  const started = () => Promise.resolve({ data: { attempt: 2 }, response: { ok: true, status: 202 } });

  it("shows on that document, and not on the next document opened", async () => {
    renderPage(started);
    const first = await openPanel("first.pdf");
    await processAgain(first);
    expect(await within(first).findByText(QUEUED)).toBeInTheDocument();

    await close(first);
    const second = await openPanel("second.pdf");
    expect(within(second).queryByText(QUEUED)).toBeNull();
    expect(screen.queryByText(QUEUED)).toBeNull();
  });

  it("is gone when its own document is opened again later", async () => {
    renderPage(started);
    const first = await openPanel("first.pdf");
    await processAgain(first);
    expect(await within(first).findByText(QUEUED)).toBeInTheDocument();
    await close(first);
    const again = await openPanel("first.pdf");
    expect(within(again).queryByText(QUEUED)).toBeNull();
  });

  it("an action's error stays with its document too", async () => {
    renderPage(() =>
      Promise.resolve({ error: { detail: "attempt_running" }, response: { ok: false, status: 409 } }),
    );
    const refused = "This document is being processed, or was a few minutes ago. Try again shortly.";
    const first = await openPanel("first.pdf");
    await processAgain(first);
    expect(await within(first).findByText(refused)).toBeInTheDocument();
    await close(first);
    const second = await openPanel("second.pdf");
    await waitFor(() => expect(within(second).queryByText(refused)).toBeNull());
  });
});
