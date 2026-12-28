/** Settings, how long the commentary on a draft package is kept (owner, 2026-12-27): before
 * a shorter period is saved the page says what it will remove. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { type Session, SessionContext } from "../session";
import { keptEffect } from "./analysisText";
import { CommentaryPanel } from "./CommentaryPanel";

const PATH = "/api/settings/retention/commentary";
type Reply = Promise<{ data?: unknown; response: { ok: boolean; status: number } }>;
const ok = (data: unknown): Reply => Promise.resolve({ data, response: { ok: true, status: 200 } });

function renderPanel(days = 396, older = 2) {
  let stored = days;
  const get = vi.fn((path: string, options?: { params?: { query?: { days?: number } } }) => {
    if (path === PATH) return ok({ days: stored, days_least: 1, days_most: 396 });
    if (path === `${PATH}/effect`) return ok({ days: options?.params?.query?.days, records: older });
    throw new Error(`unexpected request: ${path}`);
  });
  const put = vi.fn((path: string, options: { body: { days: number } }) => {
    if (path !== PATH) throw new Error(`unexpected request: ${path}`);
    stored = options.body.days;
    return ok({ days: stored, days_least: 1, days_most: 396 });
  });
  const value = { api: { GET: get, PUT: put }, me: { role: "tenant-admin" } } as unknown as Session;
  render(
    <SessionContext.Provider value={value}>
      <CommentaryPanel />
    </SessionContext.Provider>,
  );
  return { get, put };
}
const save = () => within(screen.getByTestId("commentary-period-save")).getByRole("button", { name: "Save" });
const type = async (value: string) => {
  const input = await screen.findByRole("spinbutton");
  await userEvent.clear(input);
  await userEvent.type(input, value);
};

afterEach(() => {
  vi.clearAllMocks();
});

describe("the commentary's period on Settings", () => {
  it("shows the period and its limits", async () => {
    renderPanel();
    expect(await screen.findByRole("spinbutton")).toHaveValue(396);
    expect(screen.getByText("From 1 day to 396 days (13 months). Older commentary is removed for good.")).toBeInTheDocument();
    expect(screen.getByTestId("commentary-period-note")).toHaveTextContent("Commentary on stored documents is not removed by this period.");
    expect(save()).toBeDisabled();
  });

  it("says what a shorter period will remove, and saves only when confirmed", async () => {
    const { put } = renderPanel();
    await type("30");
    await userEvent.click(save());
    expect(await screen.findByTestId("commentary-period-effect")).toHaveTextContent(keptEffect(30, 2));
    expect(put).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Save and remove older commentary" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith(PATH, { body: { days: 30 } }));
    expect(await screen.findByText("Commentary period saved.")).toBeInTheDocument();
  });

  it("saves a longer period at once, and no number outside the limits", async () => {
    const { get, put } = renderPanel(30);
    await type("397");
    expect(save()).toBeDisabled();
    await type("0");
    expect(save()).toBeDisabled();
    await type("90");
    await userEvent.click(save());
    await waitFor(() => expect(put).toHaveBeenCalledWith(PATH, { body: { days: 90 } }));
    expect(get.mock.calls.map(([path]) => path)).not.toContain(`${PATH}/effect`);
  });
});
