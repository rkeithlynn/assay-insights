/** Adding files on the Contract Analysis page (owner, 2026-12-26), rendered (jsdom): the files
 * go through the ordinary upload's own requests, a ready document is chosen, any other ending
 * is named and not chosen, and nothing is sent when a file cannot be added. Made-up files. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DocumentRow } from "../api/client";
import { type Session, SessionContext } from "../session";
import * as upload from "../upload";
import { AnalysisUpload, outcomeText, uploadProblem, type ReadyDocument, type UploadTiming } from "./AnalysisUpload";
import { ContractAnalysis } from "./ContractAnalysis";
import { forbiddenIn, ownWords, TEXT, tooManyText, UPLOAD_OUTCOME, UPLOAD_OUTCOME_OTHER, UPLOAD_STEP_TEXT } from "./analysisText";

const BATCH = "cfd08356-aac4-4dfe-a3f5-0000000028b1";
const FILE = (n: number) => `3f2d2180-2e99-4991-8cee-0000000028${String(n).padStart(2, "0")}`;
const FAST: UploadTiming = { pollMs: 1, scanWaitMs: 2000, processWaitMs: 2000 };

interface Options {
  params?: { path?: Record<string, string>; query?: Record<string, unknown> };
  body?: unknown;
}
type Reply = Promise<{ data?: unknown; error?: unknown; response: { ok: boolean; status: number } }>;
const ok = (data: unknown, status = 200): Reply => Promise.resolve({ data, response: { ok: true, status } });
const refused = (status: number, detail: string): Reply => Promise.resolve({ error: { detail }, response: { ok: false, status } });

const pdf = (name: string, bytes = 2048) => new File([new Uint8Array(bytes)], name, { type: "application/pdf" });

function documentRow(n: number, name: string, status: DocumentRow["status"]): DocumentRow {
  return {
    id: FILE(n),
    received_at: "2026-12-26T12:00:00Z",
    batch_id: BATCH,
    batch_name: "Contract Analysis upload",
    file_name: name,
    page_count: 3,
    size_bytes: 2048,
    has_companion: false,
    status,
    error_code: null,
    forms_found: 0,
    completed_at: null,
    duration_seconds: null,
    uploaded_by: "Ada Lovelace",
    attempt: 1,
    review: [],
  };
}

interface World {
  /** What the batch says blocks its close, one answer a question; the last one repeats. */
  problems?: { file_id: string | null; code: string }[][];
  /** The documents' statuses, one answer a question; the last one repeats. */
  statuses?: DocumentRow["status"][][];
  open?: () => Reply;
  put?: () => Promise<void>;
  documents?: () => Reply;
}

function api(world: World = {}) {
  const requests: string[] = [];
  let names: string[] = [];
  let asked = 0;
  let listed = 0;
  const get = vi.fn<(path: string, options?: Options) => Reply>((path) => {
    requests.push(`GET ${path}`);
    if (path === "/api/batches/{batch_id}") {
      const answers = world.problems ?? [[]];
      const problems = answers[Math.min(asked++, answers.length - 1)] ?? [];
      return ok({ id: BATCH, problems, files: [] });
    }
    if (path === "/api/documents") {
      if (world.documents) return world.documents();
      const answers = world.statuses ?? [names.map(() => "ready" as const)];
      const now = answers[Math.min(listed++, answers.length - 1)] ?? [];
      const documents = names.map((name, i) => documentRow(i + 1, name, now[i] ?? "processing"));
      return ok({ documents, total: documents.length, page: 1, page_size: 50, start: "", end: "" });
    }
    throw new Error(`unexpected request: ${path}`);
  });
  const post = vi.fn<(path: string, options?: Options) => Reply>((path, options) => {
    requests.push(`POST ${path}`);
    if (path === "/api/batches") return world.open ? world.open() : ok({ id: BATCH, problems: [], files: [] }, 201);
    if (path === "/api/batches/{batch_id}/files") {
      const files = (options?.body as { files: { name: string }[] }).files;
      names = files.map((file) => file.name);
      return ok(
        {
          files: files.map((file, i) => ({
            id: FILE(i + 1),
            name: file.name,
            kind: "pdf",
            upload: { url: `https://bucket.example.test/inbox/${FILE(i + 1)}`, method: "PUT", headers: {} },
          })),
        },
        201,
      );
    }
    if (path === "/api/batches/{batch_id}/close") return ok({ id: BATCH, problems: [], files: [] });
    throw new Error(`unexpected request: ${path}`);
  });
  return { get, post, requests };
}

function renderUpload(world: World = {}, { room = 12, onReady = (): boolean => true } = {}) {
  const calls = api(world);
  const ready = vi.fn<(document: ReadyDocument) => boolean>(onReady);
  const settled = vi.fn();
  const session = { api: { GET: calls.get, POST: calls.post }, me: { role: "tenant-admin" } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <AnalysisUpload room={room} onReady={ready} onSettled={settled} timing={FAST} />
    </SessionContext.Provider>,
  );
  return { ...calls, ready, settled };
}

const input = () => document.querySelector('input[type="file"]') as HTMLInputElement;
const lines = () => within(screen.getByTestId("analysis-upload-files")).getAllByRole("listitem").map((li) => li.textContent);

let put: ReturnType<typeof vi.fn<typeof upload.putFile>>;

beforeEach(() => {
  vi.spyOn(upload, "sha256Hex").mockResolvedValue("ab".repeat(32));
  put = vi.fn<typeof upload.putFile>(() => Promise.resolve());
  vi.spyOn(upload, "putFile").mockImplementation(put);
});

afterEach(() => {
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

describe("the page's words for adding files", () => {
  it("says that the files are kept as documents, word for word", () => {
    expect(TEXT.addFilesHelp).toBe(
      "PDF files only. A file added here goes through the ordinary upload: it is scanned, processed and kept as a document in Ingestion history, like any other upload. It is chosen for this analysis once it is ready.",
    );
    expect(TEXT.uploadBatchName).toBe("Contract Analysis upload");
  });

  it("uses no word the page may not use", () => {
    const words = [...Object.values(UPLOAD_STEP_TEXT), ...Object.values(UPLOAD_OUTCOME), UPLOAD_OUTCOME_OTHER, tooManyText(1), tooManyText(3)];
    for (const sentence of words) {
      expect(ownWords(), sentence).toContain(sentence);
      expect(forbiddenIn(sentence), sentence).toEqual([]);
    }
  });

  it("has an outcome for every way a document can end, and says which are not chosen", () => {
    expect(outcomeText("ready", true)).toBe("Ready, and chosen for this analysis.");
    expect(outcomeText("ready", false)).toBe("Ready, but 12 documents are already chosen. Remove one, then choose it from the list.");
    for (const status of ["needs_review", "duplicate", "failed", "on_hold", "quarantined", "discarded"]) {
      expect(outcomeText(status, false), status).toMatch(/not chosen/);
    }
    expect(outcomeText("a status this page does not know", false)).toBe("Not chosen. See Ingestion history.");
    expect(tooManyText(1)).toBe("The analysis has room for 1 more document. Choose 1 file.");
    expect(tooManyText(3)).toBe("The analysis has room for 3 more documents. Choose at most 3 files.");
  });

  it("takes a PDF and nothing else", () => {
    expect(uploadProblem(pdf("made-up-note.pdf"))).toBeNull();
    expect(uploadProblem(new File(["{}"], "made-up-note.json"))).toBe(
      "Only a PDF file can be added here. A companion file is added on the Upload page.",
    );
    expect(uploadProblem(new File(["x"], "made-up-note.docx"))).toBe("Only PDF files and their JSON companion files can be uploaded.");
    expect(uploadProblem(pdf("empty.pdf", 0))).toBe("The file is empty.");
  });
});

describe("adding files", () => {
  it("sends them through the ordinary upload's requests, in its order, and chooses each once it is ready", async () => {
    const { requests, post, get, ready, settled } = renderUpload({
      problems: [[{ file_id: FILE(1), code: "awaiting_scan" }], []],
      statuses: [
        ["processing", "processing"],
        ["ready", "processing"],
        ["ready", "ready"],
      ],
    });
    await userEvent.upload(input(), [pdf("made-up-note.pdf"), pdf("made-up-paystub.pdf")]);
    await waitFor(() => expect(settled).toHaveBeenCalledTimes(1));

    // Open a batch, register, send each file to its own link, wait for the scans, close, then
    // follow the documents: the Upload page's own requests and no other.
    expect(requests.filter((r, i) => r !== requests[i - 1])).toEqual([
      "POST /api/batches",
      "POST /api/batches/{batch_id}/files",
      "GET /api/batches/{batch_id}",
      "POST /api/batches/{batch_id}/close",
      "GET /api/documents",
    ]);
    expect(post.mock.calls[0]?.[1]?.body).toEqual({ name: "Contract Analysis upload" });
    expect(post.mock.calls[1]?.[1]).toEqual({
      params: { path: { batch_id: BATCH } },
      body: {
        files: [
          { name: "made-up-note.pdf", size_bytes: 2048, sha256: "ab".repeat(32) },
          { name: "made-up-paystub.pdf", size_bytes: 2048, sha256: "ab".repeat(32) },
        ],
      },
    });
    expect(put.mock.calls.map(([link, file]) => [link.url, (file as File).name])).toEqual([
      [`https://bucket.example.test/inbox/${FILE(1)}`, "made-up-note.pdf"],
      [`https://bucket.example.test/inbox/${FILE(2)}`, "made-up-paystub.pdf"],
    ]);
    expect(post.mock.calls[2]?.[1]).toEqual({ params: { path: { batch_id: BATCH }, query: { via: "portal" } } });
    const asked = get.mock.calls.find(([path]) => path === "/api/documents")?.[1]?.params?.query;
    expect(asked).toMatchObject({ batch_id: BATCH, page: 1 });

    expect(ready.mock.calls.map(([document]) => document)).toEqual([
      { id: FILE(1), file_name: "made-up-note.pdf", received_at: "2026-12-26T12:00:00Z" },
      { id: FILE(2), file_name: "made-up-paystub.pdf", received_at: "2026-12-26T12:00:00Z" },
    ]);
    expect(lines()).toEqual([
      "made-up-note.pdf: Ready, and chosen for this analysis.",
      "made-up-paystub.pdf: Ready, and chosen for this analysis.",
    ]);
    expect(screen.queryByTestId("analysis-upload-step")).toBeNull();
    expect(input()).not.toBeNull();
  });

  it("does not choose a document that ends any other way, and says what became of it", async () => {
    const { ready, settled } = renderUpload({ statuses: [["needs_review", "duplicate", "quarantined", "failed"]] });
    await userEvent.upload(input(), [pdf("a.pdf"), pdf("b.pdf"), pdf("c.pdf"), pdf("d.pdf")]);
    await waitFor(() => expect(settled).toHaveBeenCalledTimes(1));
    expect(ready).not.toHaveBeenCalled();
    expect(lines()).toEqual([
      "a.pdf: Needs review, so it is not chosen. Only ready documents can be analysed.",
      "b.pdf: The same file is already kept as a document, so it is not chosen. Choose that document from the list.",
      "c.pdf: Quarantined, so it is not chosen.",
      "d.pdf: Could not be processed, so it is not chosen. See Ingestion history.",
    ]);
  });

  it("says so when a ready document found no room", async () => {
    const { settled } = renderUpload({}, { onReady: () => false });
    await userEvent.upload(input(), [pdf("late.pdf")]);
    await waitFor(() => expect(settled).toHaveBeenCalledTimes(1));
    expect(lines()).toEqual(["late.pdf: Ready, but 12 documents are already chosen. Remove one, then choose it from the list."]);
  });

  it("stops waiting for a document that is still being processed at the limit, and says where to find it", async () => {
    const { ready, settled } = renderUpload({ statuses: [["processing"]] });
    await userEvent.upload(input(), [pdf("slow.pdf")]);
    await waitFor(() => expect(settled).toHaveBeenCalledTimes(1), { timeout: 6000 });
    expect(ready).not.toHaveBeenCalled();
    expect(lines()).toEqual(["slow.pdf: Still being processed. Choose it from the list when it is ready."]);
  }, 10000);

  it("sends nothing when a file cannot be added, and names each such file", async () => {
    const { post } = renderUpload();
    await userEvent.upload(input(), [pdf("good.pdf"), new File(["{}"], "good.json"), pdf("empty.pdf", 0)], { applyAccept: false });
    const told = await screen.findByTestId("analysis-upload-refused");
    expect(told).toHaveTextContent("No file was uploaded. Take these out and choose the files again:");
    expect(within(told).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "good.json: Only a PDF file can be added here. A companion file is added on the Upload page.",
      "empty.pdf: The file is empty.",
    ]);
    expect(post).not.toHaveBeenCalled();
    expect(put).not.toHaveBeenCalled();
  });

  it("sends nothing when more files are chosen than the analysis has room for", async () => {
    const { post } = renderUpload({}, { room: 2 });
    await userEvent.upload(input(), [pdf("a.pdf"), pdf("b.pdf"), pdf("c.pdf")]);
    expect(await screen.findByTestId("analysis-upload-error")).toHaveTextContent(
      "The analysis has room for 2 more documents. Choose at most 2 files.",
    );
    expect(post).not.toHaveBeenCalled();
  });

  it("offers no file input when 12 documents are chosen", () => {
    renderUpload({}, { room: 0 });
    expect(input()).toBeNull();
    expect(screen.getByRole("button", { name: "Choose files" })).toBeDisabled();
  });

  it("tells an admin who has a batch open on the Upload page to finish it there, and touches nothing", async () => {
    const { requests } = renderUpload({ open: () => refused(409, "batch_already_open") });
    await userEvent.upload(input(), [pdf("a.pdf")]);
    expect(await screen.findByTestId("analysis-upload-error")).toHaveTextContent(
      "You have an open batch on the Upload page. Close or discard it there first, then add the files here again.",
    );
    expect(requests).toEqual(["POST /api/batches"]);
    expect(put).not.toHaveBeenCalled();
    expect(screen.queryByTestId("analysis-upload-files")).toBeNull();
  });

  it("leaves the batch open, and says where, when a file could not be sent", async () => {
    put.mockRejectedValueOnce(new Error("upload refused (403)"));
    const { requests, ready } = renderUpload();
    await userEvent.upload(input(), [pdf("a.pdf")]);
    expect(await screen.findByTestId("analysis-upload-error")).toHaveTextContent(
      "The upload did not finish. Its batch is open on the Upload page: finish or discard it there.",
    );
    // Not closed, and not discarded: the page ends nothing by itself.
    expect(requests).toEqual(["POST /api/batches", "POST /api/batches/{batch_id}/files"]);
    expect(ready).not.toHaveBeenCalled();
  });

  it("does not close a batch that something other than a scan still blocks", async () => {
    const { requests } = renderUpload({ problems: [[{ file_id: FILE(1), code: "not_uploaded" }]] });
    await userEvent.upload(input(), [pdf("a.pdf")]);
    expect(await screen.findByTestId("analysis-upload-error")).toHaveTextContent(TEXT.uploadLeftOpen);
    expect(requests).not.toContain("POST /api/batches/{batch_id}/close");
  });

  it("says the files are being processed when it can no longer follow them after the close", async () => {
    const { ready, settled } = renderUpload({ documents: () => refused(503, "http_503") });
    await userEvent.upload(input(), [pdf("a.pdf")]);
    expect(await screen.findByTestId("analysis-upload-error")).toHaveTextContent(
      "The files are uploaded and are being processed, but this page could not follow them further. Choose them from the list when they are ready.",
    );
    expect(ready).not.toHaveBeenCalled();
    expect(settled).not.toHaveBeenCalled();
  });

  it("shows a file's name as text", async () => {
    const hostile = '<img src=x onerror="alert(1)">.pdf';
    const { settled } = renderUpload();
    await userEvent.upload(input(), [pdf(hostile)]);
    await waitFor(() => expect(settled).toHaveBeenCalledTimes(1));
    expect(screen.getByTestId("analysis-upload").querySelector("img, script, a[href]")).toBeNull();
    expect(lines()).toEqual([`${hostile}: Ready, and chosen for this analysis.`]);
  });
});

describe("on the Contract Analysis page", () => {
  function renderPage(role: string) {
    const calls = api();
    const get = vi.fn<(path: string, options?: Options) => Reply>((path, options) => {
      if (path === "/api/documents" && options?.params?.query?.batch_id === undefined) {
        return ok({ documents: [], total: 0, page: 1, page_size: 50, start: "", end: "" });
      }
      if (path === "/api/analysis/models") return ok({ models: [{ id: "m", name: "Made-up Small" }], default: "m" });
      if (path === "/api/analyses") return ok([]);
      return calls.get(path, options);
    });
    const session = { api: { GET: get, POST: calls.post }, me: { role } } as unknown as Session;
    render(
      <SessionContext.Provider value={session}>
        <MemoryRouter initialEntries={["/analysis"]}>
          <ContractAnalysis />
        </MemoryRouter>
      </SessionContext.Provider>,
    );
    return { get, post: calls.post };
  }

  it("a tenant admin adds a file, and it is chosen when it is ready", async () => {
    const { get } = renderPage("tenant-admin");
    expect(screen.getByTestId("analysis-upload")).toBeInTheDocument();
    expect(screen.getByText(TEXT.addFilesHelp)).toBeInTheDocument();
    expect(screen.queryByTestId("analysis-only-history")).toBeNull();
    const before = get.mock.calls.filter(([path, options]) => path === "/api/documents" && options?.params?.query?.batch_id === undefined).length;
    await userEvent.upload(input(), [pdf("made-up-note.pdf")]);
    await waitFor(() => expect(within(screen.getByTestId("analysis-chosen")).getByText("made-up-note.pdf")).toBeInTheDocument(), {
      timeout: 15000,
    });
    // The picker's list is read again: the new document is in Ingestion history.
    await waitFor(() =>
      expect(
        get.mock.calls.filter(([path, options]) => path === "/api/documents" && options?.params?.query?.batch_id === undefined).length,
      ).toBeGreaterThan(before),
    );
    await waitFor(() => expect(screen.getByRole("button", { name: "Run analysis" })).toBeEnabled());
  }, 20000);

  it("a tenant user has no way to add a file, and is told who has", () => {
    const { post } = renderPage("tenant-user");
    expect(screen.queryByTestId("analysis-upload")).toBeNull();
    expect(input()).toBeNull();
    expect(screen.getByTestId("analysis-only-history")).toHaveTextContent(
      "This page analyses ready documents from Ingestion history. A tenant admin can add files here.",
    );
    expect(post).not.toHaveBeenCalled();
  });
});
