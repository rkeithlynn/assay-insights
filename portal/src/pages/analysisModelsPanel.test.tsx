/** Settings, "Contract Analysis" (owner, 2026-12-25): the models an analysis may use and the
 * default among them. Save is there only while something is allowed and the default is among
 * the allowed. Rendered (jsdom), with made-up models. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AnalysisModelSettings } from "../api/client";
import { type Session, SessionContext } from "../session";
import { AnalysisModelsPanel } from "./AnalysisModelsPanel";

const SMALL = "00000000-0000-4000-8000-00000000c001";
const LARGE = "00000000-0000-4000-8000-00000000c002";
const LARGEST = "00000000-0000-4000-8000-00000000c003";
const CATALOG = [
  { id: SMALL, name: "Made-up Small", price_in: "1.100000", price_out: "5.500000" },
  { id: LARGE, name: "Made-up Large", price_in: "3.000000", price_out: "15.000000" },
  { id: LARGEST, name: "Made-up Largest", price_in: "16.500000", price_out: "82.500000" },
];

type Reply = Promise<{ data?: unknown; error?: unknown; response: { ok: boolean; status: number } }>;
const ok = (data: unknown): Reply => Promise.resolve({ data, response: { ok: true, status: 200 } });

function renderPanel(settings: AnalysisModelSettings, put: (body: unknown) => Reply = (body) => ok({ ...settings, ...(body as object), chosen: true })) {
  let stored = settings;
  const get = vi.fn((path: string) => {
    if (path === "/api/settings/analysis-models") return ok(stored);
    throw new Error(`unexpected request: ${path}`);
  });
  const putted = vi.fn(async (path: string, options: { body: { allowed: string[]; default: string } }) => {
    if (path !== "/api/settings/analysis-models") throw new Error(`unexpected request: ${path}`);
    const reply = await put(options.body);
    if (reply.response.ok) stored = reply.data as AnalysisModelSettings;
    return reply;
  });
  const session = { api: { GET: get, PUT: putted }, me: { role: "tenant-admin" } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <AnalysisModelsPanel />
    </SessionContext.Provider>,
  );
  return { get, putted };
}

const box = (name: string) => screen.findByRole("checkbox", { name: new RegExp(`^${name}(?!\\w)`) });
const save = () => within(screen.getByTestId("analysis-models-save")).getByRole("button", { name: "Save" });
const chooseDefault = async (name: string) => {
  await userEvent.click(screen.getByRole("button", { name: /Default model/ }));
  await userEvent.click(await screen.findByRole("option", { name: new RegExp(`^${name}`) }));
};

afterEach(() => {
  vi.clearAllMocks();
});

describe("the Contract Analysis block of Settings", () => {
  it("lists every catalog model with its prices, the allowed ones ticked, and the default", async () => {
    renderPanel({ catalog: CATALOG, allowed: [SMALL, LARGE], default: SMALL, chosen: true });
    expect(await screen.findByRole("heading", { name: "Contract Analysis" })).toBeInTheDocument();
    expect(
      screen.getByText("Whoever runs a Contract Analysis picks one of the allowed models; the default is chosen for them to begin with."),
    ).toBeInTheDocument();
    expect(await box("Made-up Small")).toBeChecked();
    expect(await box("Made-up Large")).toBeChecked();
    expect(await box("Made-up Largest")).not.toBeChecked();
    // Prices as the other model lists show them: two places, or as many as the price needs.
    const block = within(screen.getByTestId("analysis-models"));
    expect(block.getByText("$1.10 in / $5.50 out per million tokens")).toBeInTheDocument();
    expect(block.getByText("$16.50 in / $82.50 out per million tokens")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Default model/ })).toHaveTextContent("Made-up Small");
    expect(screen.queryByTestId("analysis-models-not-chosen")).toBeNull();
    expect(save()).toBeEnabled();
  });

  it("says which model alone is allowed until a choice has been saved", async () => {
    renderPanel({ catalog: CATALOG, allowed: [SMALL], default: SMALL, chosen: false });
    expect(await screen.findByTestId("analysis-models-not-chosen")).toHaveTextContent(
      "No choice has been made yet: Made-up Small alone is allowed until you save one.",
    );
    expect(await box("Made-up Small")).toBeChecked();
    expect(save()).toBeEnabled();
  });

  it("cannot be saved while nothing is ticked", async () => {
    const { putted } = renderPanel({ catalog: CATALOG, allowed: [SMALL], default: SMALL, chosen: true });
    await userEvent.click(await box("Made-up Small"));
    expect(save()).toBeDisabled();
    expect(screen.getByText("Allow at least one model.")).toBeInTheDocument();
    await userEvent.click(save()).catch(() => undefined);
    expect(putted).not.toHaveBeenCalled();
  });

  it("cannot be saved while the default is not among the ticked, and can once it is", async () => {
    const { putted } = renderPanel({ catalog: CATALOG, allowed: [SMALL, LARGE], default: SMALL, chosen: true });
    await userEvent.click(await box("Made-up Small"));
    expect(save()).toBeDisabled();
    expect(screen.getByText("Choose the default among the allowed models.")).toBeInTheDocument();
    // Only ticked models can be the default.
    await userEvent.click(screen.getByRole("button", { name: /Default model/ }));
    expect((await screen.findAllByRole("option")).map((o) => o.textContent)).toEqual([
      expect.stringMatching(/^Made-up Large/),
    ]);
    await userEvent.click(screen.getByRole("option", { name: /^Made-up Large/ }));
    expect(save()).toBeEnabled();
    await userEvent.click(save());
    await waitFor(() =>
      expect(putted).toHaveBeenCalledWith("/api/settings/analysis-models", { body: { allowed: [LARGE], default: LARGE } }),
    );
    expect(await screen.findByText("Contract Analysis models saved.")).toBeInTheDocument();
  });

  it("saves the ticked models in the catalog's order, whatever order they were ticked in", async () => {
    const { putted } = renderPanel({ catalog: CATALOG, allowed: [LARGE], default: LARGE, chosen: false });
    await userEvent.click(await box("Made-up Largest"));
    await userEvent.click(await box("Made-up Small"));
    await chooseDefault("Made-up Largest");
    await userEvent.click(save());
    await waitFor(() =>
      expect(putted).toHaveBeenCalledWith("/api/settings/analysis-models", {
        body: { allowed: [SMALL, LARGE, LARGEST], default: LARGEST },
      }),
    );
    // Saved: the note that no choice has been made is gone.
    await waitFor(() => expect(screen.queryByTestId("analysis-models-not-chosen")).toBeNull());
  });

  it("says a refusal in words, and keeps what was ticked", async () => {
    renderPanel({ catalog: CATALOG, allowed: [SMALL], default: SMALL, chosen: true }, () =>
      Promise.resolve({ error: { detail: "model_not_available" }, response: { ok: false, status: 409 } }),
    );
    await userEvent.click(await box("Made-up Large"));
    await userEvent.click(save());
    expect(await screen.findByText("That model is not available to your organization.")).toBeInTheDocument();
    expect(screen.queryByText(/model_not_available/)).toBeNull();
    expect(await box("Made-up Large")).toBeChecked();
  });

  it("says so when no model can be allowed", async () => {
    renderPanel({ catalog: [], allowed: [], default: null, chosen: false });
    expect(await screen.findByText("No model can be allowed for Contract Analysis yet. Contact Assay Insights.")).toBeInTheDocument();
    expect(screen.queryByTestId("analysis-models-save")).toBeNull();
  });
});
