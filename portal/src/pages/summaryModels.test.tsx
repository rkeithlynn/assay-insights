/** The Envelope summary's model (owner, 2026-12-27): a tenant's third designation. The
 * tenant admin's dropdown on Settings and the master admin's third checklist. Rendered
 * (jsdom), with made-up models. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TenantOut } from "../api/client";
import { type Session, SessionContext } from "../session";
import { ModelsPanel } from "./ModelsPanel";
import { Settings } from "./Settings";

const SMALL = "00000000-0000-4000-8000-00000000c001";
const LARGE = "00000000-0000-4000-8000-00000000c002";
const model = (id: string, name: string) => ({ id, name, price_in: "1.100000", price_out: "5.500000" });

type Reply = Promise<{ data?: unknown; error?: unknown; response: { ok: boolean; status: number } }>;
const ok = (data: unknown): Reply => Promise.resolve({ data, response: { ok: true, status: 200 } });
const failing = (): Reply => Promise.resolve({ error: { detail: "not_in_this_test" }, response: { ok: false, status: 500 } });

function renderSettings(summary: { available: unknown[]; selected: string | null } | null) {
  const models = {
    available: { ingest: [model(SMALL, "Made-up Small")], query: [model(SMALL, "Made-up Small")], ...(summary ? { summary: summary.available } : {}) },
    selected: { ingest: SMALL, query: SMALL, ...(summary ? { summary: summary.selected } : {}) },
  };
  // Settings holds other blocks too; each asks for its own data, and none is this test's.
  const get = vi.fn((path: string) => (path === "/api/settings/models" ? ok(models) : failing()));
  const put = vi.fn<(path: string, options: { body: Record<string, string> }) => Reply>(() => ok(models));
  const session = { api: { GET: get, PUT: put }, me: { role: "tenant-admin", tenant: { name: "Made-up Lender" } } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <Settings />
    </SessionContext.Provider>,
  );
  return { put };
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("Settings, the summary model", () => {
  it("offers the models available for the Envelope summary and sends the one chosen", async () => {
    const { put } = renderSettings({ available: [model(SMALL, "Made-up Small"), model(LARGE, "Made-up Large")], selected: SMALL });
    const dropdown = await screen.findByRole("button", { name: /Summary model/ });
    expect(dropdown).toHaveTextContent("Made-up Small");
    expect(screen.getByText("Writes the Envelope summary: what a signer would be given before signing.")).toBeInTheDocument();
    await userEvent.click(dropdown);
    await userEvent.click(await screen.findByRole("option", { name: /^Made-up Large/ }));
    await userEvent.click(within(screen.getByTestId("settings-models-save")).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith("/api/settings/models", { body: { ingest_model: SMALL, query_model: SMALL, summary_model: LARGE } }),
    );
  });

  it("names no summary model in the request when the organization has none", async () => {
    renderSettings({ available: [], selected: null });
    const dropdown = await screen.findByRole("button", { name: /Summary model/ });
    await userEvent.click(dropdown);
    expect(await screen.findByText("No summary model is available to your organization. Contact Assay Insights.")).toBeInTheDocument();
  });
});

describe("the admin portal's Models panel, the Envelope summary's checklist", () => {
  const TENANT = { id: "00000000-0000-4000-8000-0000000000a1", name: "Made-up Lender" } as unknown as TenantOut;
  const catalog = [
    { ...model(SMALL, "Made-up Small"), jobs: ["ingest", "query", "summary"], strict_tools: false, long_prompt_tokens: null },
    { ...model(LARGE, "Made-up Large"), jobs: ["ingest", "query"], strict_tools: true, long_prompt_tokens: null },
  ];

  function renderPanel(summary: string[], selected: string | null = null) {
    const data = {
      catalog,
      available: { ingest: [SMALL], query: [SMALL, LARGE], summary },
      selected: { ingest: SMALL, query: SMALL, summary: selected },
    };
    const get = vi.fn(() => ok(data));
    const put = vi.fn<(path: string, options: { body: Record<string, string[]> }) => Reply>(() => ok(data));
    const session = { api: { GET: get, PUT: put }, me: { role: "master-admin" } } as unknown as Session;
    render(
      <SessionContext.Provider value={session}>
        <ModelsPanel tenant={TENANT} canEdit />
      </SessionContext.Provider>,
    );
    return { put };
  }

  it("lists only catalog models that have the summary job", async () => {
    renderPanel([]);
    const group = (await screen.findByText("Envelope summary")).closest("[class*='awsui_root']") as HTMLElement;
    expect(within(group).getByRole("checkbox", { name: /^Made-up Small/ })).not.toBeChecked();
    expect(within(group).queryByRole("checkbox", { name: /^Made-up Large/ })).toBeNull();
    // A tenant that never had one may stay without one.
    expect(within(group).queryByText("Keep at least one model.")).toBeNull();
  });

  it("sends the summary models once one is ticked, and leaves them out when none is", async () => {
    const { put } = renderPanel([]);
    const group = (await screen.findByText("Envelope summary")).closest("[class*='awsui_root']") as HTMLElement;
    await userEvent.click(within(group).getByRole("checkbox", { name: /^Made-up Small/ }));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0]?.[1].body).toEqual({ ingest: [SMALL], query: [SMALL, LARGE], summary: [SMALL] });
  });

  it("does not let the last summary model be taken away once there is one", async () => {
    const { put } = renderPanel([SMALL], SMALL);
    const group = (await screen.findByText("Envelope summary")).closest("[class*='awsui_root']") as HTMLElement;
    await userEvent.click(within(group).getByRole("checkbox", { name: /^Made-up Small/ }));
    expect(within(group).getByText("Keep at least one model.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    expect(put).not.toHaveBeenCalled();
  });
});
