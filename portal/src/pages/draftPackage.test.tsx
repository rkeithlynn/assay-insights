/** A draft package on the two pages that take one (owner, 2026-12-27), rendered (jsdom) with
 * made-up files: what each file is, what is sent and what is not, a package chosen once its
 * files are read, and what each page then does with it. */

import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AnalysisOut, EnvelopeSummaryOut, PackageSummary } from "../api/client";
import { type Session, SessionContext } from "../session";
import { forbiddenIn } from "./analysisText";
import { AnalysisResult, ContractAnalysis } from "./ContractAnalysis";
import { DraftPackage, POLL_MS } from "./DraftPackage";
import draftSource from "./DraftPackage.tsx?raw";
import { EnvelopeSummary } from "./EnvelopeSummary";
import {
  fileProblemText,
  inProgress,
  KINDS,
  packageLabel,
  packageStateText,
  setProblem,
  UPLOAD_TEXT,
  usable,
} from "./packageText";
import textSource from "./packageText.ts?raw";
import * as upload from "../upload";

const PACKAGE = "3f2d2180-2e99-4991-8cee-00000000aa01";
const FILE = (n: number) => `3f2d2180-2e99-4991-8cee-00000000bb0${n}`;
const made = (over: Partial<PackageSummary> = {}): PackageSummary => ({
  id: PACKAGE,
  status: "ready",
  reason: null,
  read: "read",
  created_at: "2026-12-28T14:05:00Z",
  ended_at: null,
  emptied_at: null,
  files: 2,
  ...over,
});

interface Options {
  params?: { path?: Record<string, string>; query?: Record<string, unknown> };
  body?: Record<string, unknown>;
}
type Reply = Promise<{ data?: unknown; error?: unknown; response: { ok: boolean; status: number } }>;
const ok = (data: unknown): Reply => Promise.resolve({ data, response: { ok: true, status: 200 } });
const refused = (status: number, detail: string): Reply => Promise.resolve({ error: { detail }, response: { ok: false, status } });

const LINK = (n: number) => ({ url: `https://files.example.test/${n}`, headers: { "x-n": String(n) }, expires_at: "2026-12-28T14:20:00Z" });

function session(state: { packages: PackageSummary[] }, more: { get?: (path: string, o?: Options) => Reply | null; post?: (path: string, o?: Options) => Reply | null } = {}) {
  const get = vi.fn<(path: string, options?: Options) => Reply>((path, options) => {
    if (path === "/api/packages") return ok({ packages: state.packages });
    const other = more.get?.(path, options);
    if (other) return other;
    throw new Error(`unexpected request: ${path}`);
  });
  const post = vi.fn<(path: string, options?: Options) => Reply>((path, options) => {
    const other = more.post?.(path, options);
    if (other) return other;
    if (path === "/api/packages") {
      const files = (options?.body?.files ?? []) as { kind: string; sha256: string }[];
      state.packages = [made({ status: "uploading", read: null, files: files.length })];
      // Answered in another order than asked: a file finds its link by its SHA-256.
      return ok({
        id: PACKAGE,
        status: "uploading",
        file_days: 1,
        links_expire_at: "2026-12-28T14:20:00Z",
        files: files.map((f, n) => ({ id: FILE(n), kind: f.kind, sha256: f.sha256, upload: LINK(n) })).reverse(),
      });
    }
    if (path === "/api/packages/{package_id}/withdraw") {
      state.packages = state.packages.map((p) => ({ ...p, status: "withdrawn" as const, reason: "withdrawn" }));
      return ok({});
    }
    throw new Error(`unexpected request: ${path}`);
  });
  return { get, post, value: { api: { GET: get, POST: post }, me: { role: "tenant-admin" } } as unknown as Session };
}

const file = (name: string, content = name, type = "application/pdf") => new File([content], name, { type });
const input = () => document.querySelector('input[type="file"]') as HTMLInputElement;
const addFiles = (...files: File[]) => fireEvent.change(input(), { target: { files } });
const uploadButton = () => within(screen.getByTestId("package-upload")).getByRole("button");
async function say(name: string, kind: string) {
  await userEvent.click(screen.getByRole("button", { name: new RegExp(`What ${name.replace(".", "\\.")} is`) }));
  await userEvent.click(await screen.findByRole("option", { name: kind }));
}

beforeEach(() => {
  vi.spyOn(upload, "sha256Hex").mockImplementation((blob) => Promise.resolve(`sha-of-${(blob as File).name}`));
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("the block", () => {
  function block(state: { packages: PackageSummary[] }) {
    const made = session(state);
    const onChoose = vi.fn();
    const view = (chosen: string | null) => (
      <SessionContext.Provider value={made.value}>
        <DraftPackage chosen={chosen} onChoose={onChoose} />
      </SessionContext.Provider>
    );
    const { rerender } = render(view(null));
    return { ...made, onChoose, choose: (id: string | null) => rerender(view(id)) };
  }

  it("says that nothing added is kept as a document, and sends each file's kind and no name", async () => {
    const put = vi.spyOn(upload, "putFile").mockResolvedValue(undefined);
    const state = { packages: [] as PackageSummary[] };
    const { post, onChoose } = block(state);
    expect(screen.getByTestId("package-never-kept")).toHaveTextContent("Files added here are never kept as documents");
    const note = file("jane-testperson-note.pdf");
    const front = file("licence.jpg", "picture", "image/jpeg");
    addFiles(note, front);
    expect(uploadButton()).toBeDisabled();
    expect(screen.getByTestId("package-problem")).toHaveTextContent("Say what each file is.");
    await say("jane-testperson-note.pdf", "The envelope to be signed");
    await say("licence.jpg", "Photo ID, front");
    await userEvent.click(uploadButton());
    await waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    const [, sent] = post.mock.calls[0] ?? [];
    expect(sent?.body).toEqual({
      files: [
        { kind: "envelope", media_type: "application/pdf", size_bytes: note.size, sha256: "sha-of-jane-testperson-note.pdf" },
        { kind: "id_front", media_type: "image/jpeg", size_bytes: front.size, sha256: "sha-of-licence.jpg" },
      ],
    });
    // The key under which each hash is told is all that would say a name, and it is a test's.
    expect(Object.keys((sent?.body?.files as object[])[0] ?? {})).toEqual(["kind", "media_type", "size_bytes", "sha256"]);
    // Each file went to the link made for its own content, whatever the answer's order.
    const went = new Map(put.mock.calls.map(([link, blob]) => [(blob as File).name, link.url]));
    expect(went).toEqual(new Map([["jane-testperson-note.pdf", "https://files.example.test/0"], ["licence.jpg", "https://files.example.test/1"]]));
    expect(await screen.findByText(/its files are being scanned\./)).toBeInTheDocument();
    expect(onChoose).not.toHaveBeenCalled();
  });

  it("chooses the package once its files are read, and asks again until then", async () => {
    vi.spyOn(upload, "putFile").mockResolvedValue(undefined);
    const state = { packages: [] as PackageSummary[] };
    const { onChoose } = block(state);
    addFiles(file("a.pdf"));
    await say("a.pdf", "The envelope to be signed");
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fireEvent.click(uploadButton());
    await screen.findByText(/its files are being scanned\./);
    state.packages = [made({ read: null })];
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS + 100));
    expect(screen.getByText(/its files are being read\. This can take several minutes\./)).toBeInTheDocument();
    expect(onChoose).not.toHaveBeenCalled();
    state.packages = [made()];
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS + 100));
    expect(onChoose).toHaveBeenCalledTimes(1);
    expect(onChoose).toHaveBeenCalledWith(PACKAGE);
  });

  it("takes a package back when a file did not arrive", async () => {
    vi.spyOn(upload, "putFile").mockRejectedValue(new Error("upload refused (403)"));
    const { post, onChoose } = block({ packages: [] });
    addFiles(file("a.pdf"));
    await say("a.pdf", "The envelope to be signed");
    await userEvent.click(uploadButton());
    expect(await screen.findByTestId("package-error")).toHaveTextContent("A file did not arrive, so the package was taken back.");
    expect(post.mock.calls.map(([path]) => path)).toEqual(["/api/packages", "/api/packages/{package_id}/withdraw"]);
    expect(onChoose).not.toHaveBeenCalledWith(PACKAGE);
  });

  it("removes a chosen package's files only when confirmed, and lets it go", async () => {
    const { post, onChoose, choose } = block({ packages: [made()] });
    choose(PACKAGE);
    await userEvent.click(await screen.findByRole("button", { name: "Remove its files now" }));
    expect(await screen.findByText(/removed for good within a few minutes/)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
    const all = screen.getAllByRole("button", { name: "Remove its files now" });
    await userEvent.click(all[all.length - 1] as HTMLElement);
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/packages/{package_id}/withdraw", { params: { path: { package_id: PACKAGE } } }));
    await waitFor(() => expect(onChoose).toHaveBeenLastCalledWith(null));
  });

  it("offers only packages whose files were read", async () => {
    const other = "3f2d2180-2e99-4991-8cee-00000000aa02";
    block({ packages: [made({ files: 3 }), made({ id: other, read: "failed", files: 4 }), made({ id: `${other}x`, status: "expired", reason: "period_over", files: 5 })] });
    await userEvent.click(await screen.findByRole("button", { name: /Choose a package/ }));
    const options = await screen.findAllByRole("option");
    expect(options).toHaveLength(1);
    expect(options[0]).toHaveTextContent("(3 files)");
  });
});

describe("the words and rules", () => {
  it("says why a file or a set cannot be sent", () => {
    const pdf = { name: "a.pdf", size: 10 };
    expect(fileProblemText(pdf, "envelope")).toBeNull();
    expect(fileProblemText({ name: "a.docx", size: 10 }, null)).toBe("Only PDF, JPEG and PNG files can be added.");
    expect(fileProblemText({ name: "a.png", size: 10 }, "envelope")).toBe("The envelope to be signed must be a PDF.");
    expect(fileProblemText({ name: "a.png", size: 11 * 1024 * 1024 }, "id_front")).toBe("A picture may be at most 10 MB.");
    expect(fileProblemText({ name: "a.pdf", size: 0 }, null)).toBe("The file is empty.");
    expect(setProblem([])).toBe("No file is added yet.");
    expect(setProblem([{ file: pdf, kind: null }])).toBe("Say what each file is.");
    expect(setProblem([{ file: pdf, kind: "envelope" }, { file: pdf, kind: "envelope" }])).toBe("A package has one envelope to be signed at most.");
    expect(setProblem(Array.from({ length: 13 }, () => ({ file: pdf, kind: "other" as const })))).toBe("A package takes at most 12 files.");
  });

  it("tells every state in words, and never a code", () => {
    for (const reason of ["threat_found", "not_scanned", "no_verdict", "withdrawn", "period_over", "another_code"]) {
      const text = packageStateText(made({ status: "expired", reason }));
      expect(text).not.toContain("_");
      expect(text).toMatch(/removed\.$/);
    }
    expect(packageStateText(made({ read: "failed" }))).toBe("its files could not be read. Upload the package again.");
    expect([usable(made()), usable(made({ read: null })), usable(made({ status: "expired" }))]).toEqual([true, false, false]);
    expect([inProgress(made()), inProgress(made({ read: null })), inProgress(made({ read: "failed" }))]).toEqual([false, true, false]);
    expect(packageLabel(made({ files: 1 }))).toMatch(/^Package of .*2026.*\(1 file\)$/);
  });

  it("belongs to neither page: it names neither, and neither page's words are in it", () => {
    const words = [...Object.values(UPLOAD_TEXT), ...KINDS.map((k) => k.label)];
    for (const sentence of words) {
      expect(sentence).not.toMatch(/summar|analys|finding|conflict|concern/i);
      expect(forbiddenIn(sentence)).toEqual([]);
    }
    for (const source of [draftSource, textSource]) {
      expect([...source.matchAll(/from "([^"]+)"/g)].map((m) => m[1]).filter((path) => /analysisText|summaryText|ContractAnalysis|EnvelopeSummary/.test(path ?? ""))).toEqual([]);
    }
  });
});

const ANALYSIS: AnalysisOut = {
  id: "7c1f0a52-3b9d-4e6a-8f21-0000000000b1",
  requested_at: "2026-12-28T15:00:00Z",
  requested_by: null,
  status: "complete",
  error: null,
  documents: 2,
  findings: 1,
  package_id: PACKAGE,
  document_list: [
    { seq: 1, document_id: FILE(1), file_name: "Loan application", received_at: null },
    { seq: 2, document_id: FILE(2), file_name: "Photo ID, back", received_at: null },
  ],
  finding_list: [
    {
      seq: 1,
      code: "applicant_name_differs",
      subject: "applicant_name",
      kind: "conflict",
      source: "code",
      statement: "One name is Mia Testperson and another is Ned Otherperson.",
      places: [
        { document: 1, page: 1, quote: "Applicant: Mia Testperson" },
        { document: 2, page: 1, quote: "NED OTHERPERSON", barcode: true },
      ],
    },
  ],
  findings_code: 1,
  findings_model: 0,
  not_shown: {},
  checks_run: 13,
  check_version: 2,
  model_answered: true,
  disclaimer: "",
  usage: null,
};

describe("Contract Analysis of a package", () => {
  function page(answer: () => Reply, packages = [made()], role = "tenant-admin", types: unknown[] = []) {
    const made = session({ packages }, {
      get: (path) => {
        if (path === "/api/analysis/models") return ok({ models: [{ id: "m1", name: "Made-up Small" }], default: "m1" });
        if (path === "/api/analyses") return ok([]);
        if (path === "/api/envelope-types") return ok({ envelope_types: types });
        return null;
      },
      post: (path) => (path === "/api/analyses" ? answer() : null),
    });
    const value = { ...made.value, me: { role } } as unknown as Session;
    render(
      <SessionContext.Provider value={value}>
        <MemoryRouter>
          <ContractAnalysis />
        </MemoryRouter>
      </SessionContext.Provider>,
    );
    return made;
  }
  const pick = async () => {
    await userEvent.click(await screen.findByRole("button", { name: /Choose a package/ }));
    await userEvent.click(await screen.findByRole("option"));
  };
  const runPackage = () => within(screen.getByTestId("analysis-run-package")).getByRole("button");

  it("asks for the package alone, and shows its files with nothing to open", async () => {
    const { post } = page(() => ok(ANALYSIS));
    await screen.findByText("Made-up Small");
    expect(runPackage()).toBeDisabled();
    await pick();
    await userEvent.click(runPackage());
    const result = await screen.findByTestId("analysis-result");
    expect(post).toHaveBeenCalledWith("/api/analyses", { body: { package_id: PACKAGE, model_id: "m1" } });
    expect(within(result).getByText("Files analysed")).toBeInTheDocument();
    expect(within(within(result).getByTestId("analysis-documents")).queryByRole("button")).toBeNull();
    expect(within(within(result).getByTestId("analysis-finding")).queryByRole("button")).toBeNull();
    expect(within(result).getByTestId("analysis-barcode")).toHaveTextContent("(read from the barcode)");
    expect(within(result).getByTestId("analysis-of-package")).toHaveTextContent("This is of a draft package.");
  });

  it("offers an active envelope type for the package's envelope, and sends the one chosen", async () => {
    const type = (id: string, code: string, status: string) => ({ id, code, title: "Closing set", status });
    const { post } = page(() => ok(ANALYSIS), [made()], "tenant-admin", [
      type("t1", "ECLOSE", "active"),
      type("t2", "EOLD", "retired"),
    ]);
    await pick();
    expect(screen.getByText(/A file added beside the envelope does not count/)).toBeInTheDocument();
    await userEvent.click(within(screen.getByTestId("analysis-type-select")).getByRole("button"));
    expect(screen.queryByRole("option", { name: /EOLD/ })).toBeNull();
    await userEvent.click(await screen.findByRole("option", { name: "ECLOSE · Closing set" }));
    await userEvent.click(runPackage());
    await screen.findByTestId("analysis-result");
    expect(post).toHaveBeenCalledWith("/api/analyses", {
      body: { package_id: PACKAGE, model_id: "m1", envelope_type_id: "t1" },
    });
  });

  it("says that an envelope's forms could not be told apart", async () => {
    page(() => refused(409, "package_forms_not_told_apart"));
    await pick();
    await userEvent.click(runPackage());
    expect(await screen.findByTestId("analysis-package-error")).toHaveTextContent("could not be told apart");
  });

  it("says why a package could not be used, beside the package", async () => {
    page(() => refused(409, "package_not_read"));
    await pick();
    await userEvent.click(runPackage());
    expect(await screen.findByTestId("analysis-package-error")).toHaveTextContent("have not been read yet");
    expect(screen.queryByTestId("analysis-run-error")).toBeNull();
  });

  it("is not offered to a tenant user, who is asked for no package either", async () => {
    const { get } = page(() => ok(ANALYSIS), [made()], "tenant-user");
    await screen.findByTestId("analysis-from-history");
    expect(screen.queryByTestId("analysis-package")).toBeNull();
    expect(document.querySelector('input[type="file"]')).toBeNull();
    expect(get.mock.calls.map(([path]) => path)).not.toContain("/api/packages");
  });

  it("says that a commentary was removed, and claims nothing of what it found", () => {
    render(
      <AnalysisResult
        result={{ ...ANALYSIS, removed_at: "2027-01-20T12:00:00Z", document_list: [], finding_list: [] }}
        onOpen={() => undefined}
      />,
    );
    expect(screen.getByTestId("analysis-of-package")).toHaveTextContent(/^This commentary was removed on .*2027, when its period was over\. Its counts are kept\.$/);
    expect(screen.queryByTestId("analysis-nothing-found")).toBeNull();
    expect(screen.queryByTestId("analysis-documents")).toBeNull();
    expect(screen.getByTestId("analysis-counts")).toHaveTextContent("1 finding");
  });
});

const SUMMARY = {
  id: "00000000-0000-4000-8000-0000000000f1",
  requested_at: "2026-12-28T15:00:00Z",
  status: "complete",
  error: null,
  document: null,
  package_id: PACKAGE,
  pages: 3,
  statements_given: 1,
  statements_shown: 1,
  not_shown: {},
  by_topic: { parties: 1 },
  places_corrected: 0,
  wording_version: 1,
  model: "Made-up Small",
  requested_by: "ada@example.test",
  usage: null,
  summary: {
    sections: [{ topic: "parties", heading: "Who the documents name", statements: ["The borrower is Mia Testperson."] }],
    disclaimer: "A made-up disclaimer the API sent.",
  },
  sources: [{ topic: "parties", statement: 1, places: [{ page: 2, quote: "Borrower: Mia Testperson", envelope_file: 2 }] }],
} as EnvelopeSummaryOut;

describe("the Envelope summary of a package", () => {
  function page(stored: () => Reply, earlier: unknown[] = []) {
    const made_ = session({ packages: [made()] }, {
      get: (path) => {
        if (path === "/api/summaries") return ok(earlier);
        if (path === "/api/summaries/{summary_id}") return stored();
        return null;
      },
      post: (path) => (path === "/api/summaries" ? ok(SUMMARY) : null),
    });
    render(
      <SessionContext.Provider value={made_.value}>
        <EnvelopeSummary />
      </SessionContext.Provider>,
    );
    return made_;
  }
  // As the list gives it: its counts, and no word.
  const record = Object.fromEntries(Object.entries(SUMMARY).filter(([key]) => key !== "summary" && key !== "sources"));

  it("asks for the package alone, and shows the signer's box as for a document", async () => {
    const { post } = page(() => ok(SUMMARY));
    await userEvent.click(await screen.findByRole("button", { name: /Choose a package/ }));
    await userEvent.click(await screen.findByRole("option"));
    await userEvent.click(within(screen.getByTestId("summary-make-package")).getByRole("button"));
    const box = await screen.findByTestId("summary-signer-box");
    expect(post).toHaveBeenCalledWith("/api/summaries", { body: { package_id: PACKAGE } });
    expect(box.textContent).toBe("Who the documents nameThe borrower is Mia Testperson.A made-up disclaimer the API sent.");
    expect(screen.getByTestId("summary-kept")).toHaveTextContent("This summary is kept for your organization's period");
    const source = screen.getByTestId("summary-source");
    expect(source).toHaveTextContent("Envelope file 2, page 2");
    expect(within(source).queryByRole("button")).toBeNull();
  });

  it("opens an earlier one again, exactly as it was made", async () => {
    const { get } = page(() => ok(SUMMARY), [record]);
    await userEvent.click(await screen.findByRole("button", { name: /^Open the summary of / }));
    expect((await screen.findByTestId("summary-signer-box")).textContent).toContain("The borrower is Mia Testperson.");
    expect(get).toHaveBeenCalledWith("/api/summaries/{summary_id}", { params: { path: { summary_id: SUMMARY.id } } });
    expect(within(screen.getByTestId("summary-earlier")).getByText("Draft package")).toBeInTheDocument();
  });

  it("says that one was removed, or that its words could not be opened, and shows no box", async () => {
    const answers = [
      { ...SUMMARY, removed_at: "2027-01-20T12:00:00Z", summary: null, sources: [] },
      { ...SUMMARY, summary: null, sources: [] },
    ];
    page(() => ok(answers.shift()), [record]);
    const open = await screen.findByRole("button", { name: /^Open the summary of / });
    await userEvent.click(open);
    expect(await screen.findByTestId("summary-failed")).toHaveTextContent(/This summary was removed on .*2027/);
    await userEvent.click(open);
    await waitFor(() => expect(screen.getByTestId("summary-failed")).toHaveTextContent("The words of this summary could not be opened."));
    expect(screen.queryByTestId("summary-signer-box")).toBeNull();
  });
});
