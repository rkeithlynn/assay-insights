/** The document panel's "Download diagnostic file" (owner, 2026-12-03): everything the panel
 * shows, as one JSON file the API builds and audits. Tenant admins only. Rendered (jsdom). */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DocumentDetail, DocumentRow } from "../api/client";
import { type Session, SessionContext } from "../session";
import { Ingestion } from "./Ingestion";
import { applyRange } from "./testRange";

const ID = "3f2d2180-2e99-4991-8cee-000000000d1a";
const FILE = '{"kind":"assay-document-diagnostic","version":1}';
const NAME = `assay-diagnostic-${ID}-attempt-2.json`;

const shownRow: DocumentRow = {
  id: ID,
  received_at: "2026-12-03T16:20:00Z",
  batch_id: "cfd08356-aac4-4dfe-a3f5-0000000003b1",
  batch_name: "Weekly upload",
  file_name: "01-normal.pdf",
  page_count: 3,
  size_bytes: 2048,
  has_companion: false,
  status: "ready",
  error_code: null,
  forms_found: 0,
  completed_at: "2026-12-03T16:21:00Z",
  duration_seconds: 60,
  uploaded_by: "Ada Lovelace",
  attempt: 2,
  review: [],
};

const shown: DocumentDetail = {
  ...shownRow,
  duplicate_of: null,
    models: [],
  pdf_available: false,
  attempt: 2,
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

interface Asked {
  path: string;
  options: { params?: { path?: { document_id?: string } }; parseAs?: string } | undefined;
}

/** The page with a stand-in API. `diagnostic` is what the file's route answers. */
function renderPage(role: string, diagnostic: () => Promise<unknown>) {
  const asked: Asked[] = [];
  const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });
  const get = vi.fn((path: string, options?: Asked["options"]) => {
    asked.push({ path, options });
    if (path === "/api/batches") return ok({ batches: [] });
    if (path === "/api/documents") {
      return ok({ documents: [shownRow], total: 1, page: 1, page_size: 50, start: "", end: "" });
    }
    if (path === "/api/documents/{document_id}") return ok(shown);
    if (path === "/api/documents/{document_id}/diagnostic") return diagnostic();
    throw new Error(`unexpected request: ${path}`);
  });
  const session = { api: { GET: get }, me: { role } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <MemoryRouter initialEntries={["/ingestion"]}>
        <Ingestion />
      </MemoryRouter>
    </SessionContext.Provider>,
  );
  applyRange();
  return asked;
}

async function openPanel(): Promise<HTMLElement> {
  const table = await screen.findByRole("table");
  await userEvent.click(within(table).getByRole("link", { name: "01-normal.pdf" }));
  const steps = await screen.findByText("Pipeline steps");
  const dialog = steps.closest<HTMLElement>('[data-testid="document-pane"]');
  if (!dialog) throw new Error("the steps are not in the document pane");
  return dialog;
}

const answer = (headers: Record<string, string>) =>
  Promise.resolve({ data: FILE, response: { ok: true, status: 200, headers: new Headers(headers) } });

describe("Download diagnostic file", () => {
  const saved: { name: string; blob: Blob }[] = [];
  let made: Blob | null = null;
  const revoke = vi.fn();

  beforeEach(() => {
    saved.length = 0;
    made = null;
    URL.createObjectURL = vi.fn((blob: Blob) => {
      made = blob;
      return "blob:made-up";
    });
    URL.revokeObjectURL = revoke;
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      if (made) saved.push({ name: this.download, blob: made });
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
    window.localStorage.clear();
  });

  it("is in the panel for a tenant admin, and saves the API's file under the API's name", async () => {
    const asked = renderPage("tenant-admin", () => answer({ "content-disposition": `attachment; filename="${NAME}"` }));
    const panel = await openPanel();
    await userEvent.click(within(panel).getByRole("button", { name: "Download diagnostic file" }));

    await waitFor(() => expect(saved).toHaveLength(1));
    // One request, for this document, read as text: the file is saved as the API sent it.
    const requests = asked.filter(({ path }) => path === "/api/documents/{document_id}/diagnostic");
    expect(requests).toHaveLength(1);
    expect(requests[0]?.options?.params?.path?.document_id).toBe(ID);
    expect(requests[0]?.options?.parseAs).toBe("text");
    expect(saved[0]?.name).toBe(NAME);
    expect(saved[0]?.blob.type).toBe("application/json");
    expect(await saved[0]?.blob.text()).toBe(FILE);
    expect(revoke).toHaveBeenCalledWith("blob:made-up");
  });

  it("is not in the panel for a tenant user (owner, 2026-12-03: tenant admins only, for now)", async () => {
    const asked = renderPage("tenant-user", () => answer({}));
    const panel = await openPanel();
    expect(within(panel).queryByRole("button", { name: "Download diagnostic file" })).toBeNull();
    expect(asked.some(({ path }) => path.endsWith("/diagnostic"))).toBe(false);
  });

  it("names the file after the document when the API sent no name", async () => {
    renderPage("tenant-admin", () => answer({}));
    const panel = await openPanel();
    await userEvent.click(within(panel).getByRole("button", { name: "Download diagnostic file" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]?.name).toBe(`assay-diagnostic-${ID}.json`);
  });

  it("saves nothing and says so when the API refuses", async () => {
    renderPage("tenant-admin", () =>
      Promise.resolve({ error: { detail: "not_found" }, response: { ok: false, status: 404, headers: new Headers() } }),
    );
    const panel = await openPanel();
    await userEvent.click(within(panel).getByRole("button", { name: "Download diagnostic file" }));
    expect(await within(panel).findByText(/^The request failed/)).toBeInTheDocument();
    expect(saved).toHaveLength(0);
    // The button is back: the download can be tried again.
    expect(within(panel).getByRole("button", { name: "Download diagnostic file" })).toBeEnabled();
  });
});
