/** Contract Analysis of a draft package, as a tenant user (owner, 2026-12-28): the package
 * block and the run are there, and nothing of a cost, of Settings or of another person is.
 * That a user reaches only their own packages is the API's, and tested there. */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import type { AnalysisOut, PackageSummary } from "../api/client";
import { type Session, SessionContext } from "../session";
import { ContractAnalysis } from "./ContractAnalysis";
import { packageLabel, UPLOAD_TEXT } from "./packageText";

const PACKAGE = "3f2d2180-2e99-4991-8cee-00000000aa01";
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
const ANALYSIS = {
  id: "3f2d2180-2e99-4991-8cee-00000000cc01",
  requested_at: "2026-12-28T15:00:00Z",
  status: "complete",
  error: null,
  package_id: PACKAGE,
  documents: 1,
  findings: 0,
  findings_code: 0,
  findings_model: 0,
  not_shown: {},
  checks_run: 13,
  check_version: 2,
  model_answered: true,
  document_list: [{ seq: 1, document_id: "3f2d2180-2e99-4991-8cee-00000000bb01", file_name: "Loan application", received_at: null }],
  finding_list: [],
  disclaimer: "",
  requested_by: null,
  model: null,
  usage: null,
} as unknown as AnalysisOut;

const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } });

function page(role: string, packages: PackageSummary[]) {
  const get = vi.fn((path: string) => {
    if (path === "/api/packages") return ok({ packages });
    if (path === "/api/analysis/models") return ok({ models: [{ id: "m1", name: "Made-up Small" }], default: "m1" });
    if (path === "/api/analyses") return ok([]);
    if (path === "/api/envelope-types") return ok({ envelope_types: [] });
    throw new Error(`unexpected request: ${path}`);
  });
  const post = vi.fn<(path: string, options?: unknown) => ReturnType<typeof ok>>(() => ok(ANALYSIS));
  render(
    <SessionContext.Provider value={{ api: { GET: get, POST: post }, me: { role } } as unknown as Session}>
      <MemoryRouter>
        <ContractAnalysis />
      </MemoryRouter>
    </SessionContext.Provider>,
  );
  return { get, post };
}

describe("a tenant user", () => {
  it("chooses a package and a model and runs the analysis, with no model or cost in the result", async () => {
    const { post } = page("tenant-user", [made()]);
    await screen.findByText("Made-up Small");
    await userEvent.click(await screen.findByRole("button", { name: /Choose a package/ }));
    await userEvent.click(await screen.findByRole("option"));
    await userEvent.click(within(screen.getByTestId("analysis-run-package")).getByRole("button"));
    const result = await screen.findByTestId("analysis-result");
    expect(post).toHaveBeenCalledWith("/api/analyses", { body: { package_id: PACKAGE, model_id: "m1" } });
    expect(within(result).getByText("Files analysed")).toBeInTheDocument();
    expect(result).not.toHaveTextContent(/\$|tokens|Made-up Small/);
  });

  it("is told the files are never kept, and is not sent to a Settings page they do not have", async () => {
    page("tenant-user", []);
    const words = await screen.findByTestId("package-never-kept");
    expect(words).toHaveTextContent(UPLOAD_TEXT.neverKeptUser);
    expect(words).toHaveTextContent("Files added here are never kept as documents");
    expect(words).not.toHaveTextContent("Settings");
  });

  it("still reads where a stored document is analysed from", async () => {
    page("tenant-user", []);
    expect(await screen.findByTestId("analysis-from-history")).toBeInTheDocument();
  });
});

describe("a tenant admin", () => {
  it("is told who made another person's package", async () => {
    page("tenant-admin", [made({ made_by: "ned@example.test" })]);
    await userEvent.click(await screen.findByRole("button", { name: /Choose a package/ }));
    expect(await screen.findByRole("option")).toHaveTextContent(/\(2 files\), by ned@example\.test$/);
    expect(packageLabel(made())).toMatch(/\(2 files\)$/);
  });

  it("is told where the period is set", async () => {
    page("tenant-admin", []);
    expect(await screen.findByTestId("package-never-kept")).toHaveTextContent("(Settings, Draft package files)");
  });
});
