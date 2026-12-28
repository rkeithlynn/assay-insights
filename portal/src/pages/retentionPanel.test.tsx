/** Settings, "Retention" (owner, 2026-12-27): before a shorter period is saved, the page says
 * what it will remove. Rendered (jsdom). */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { type Session, SessionContext } from "../session";
import { RetentionPanel } from "./RetentionPanel";

type Reply = Promise<{ data?: unknown; error?: unknown; response: { ok: boolean; status: number } }>;
const ok = (data: unknown): Reply => Promise.resolve({ data, response: { ok: true, status: 200 } });

function renderPanel(days = 396, older = 3) {
  let stored = days;
  const get = vi.fn((path: string, options?: { params?: { query?: { days?: number } } }) => {
    if (path === "/api/settings/retention") return ok({ summary_days: stored, summary_days_least: 1, summary_days_most: 396 });
    if (path === "/api/settings/retention/kept-summaries/effect") return ok({ days: options?.params?.query?.days, records: older });
    throw new Error(`unexpected request: ${path}`);
  });
  const put = vi.fn((path: string, options: { body: { summary_days: number } }) => {
    if (path !== "/api/settings/retention") throw new Error(`unexpected request: ${path}`);
    stored = options.body.summary_days;
    return ok({ summary_days: stored, summary_days_least: 1, summary_days_most: 396 });
  });
  const session = { api: { GET: get, PUT: put }, me: { role: "tenant-admin" } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <RetentionPanel />
    </SessionContext.Provider>,
  );
  return { get, put };
}

const field = () => screen.findByRole("spinbutton", { name: "Envelope summaries, in days" });
const save = () => within(screen.getByTestId("retention-save")).getByRole("button", { name: "Save" });
const type = async (value: string) => {
  const input = await field();
  await userEvent.clear(input);
  await userEvent.type(input, value);
};

afterEach(() => {
  vi.clearAllMocks();
});

describe("the Retention block of Settings", () => {
  it("shows the period, its limits, and which summaries it is for", async () => {
    renderPanel();
    expect(await field()).toHaveValue(396);
    expect(screen.getByRole("heading", { name: "Retention" })).toBeInTheDocument();
    expect(screen.getByText("From 1 day to 396 days (13 months). A summary older than this is removed.")).toBeInTheDocument();
    expect(screen.getByTestId("retention-note")).toHaveTextContent(
      "This is for summaries of draft packages, which are kept and then removed for good. The words of a stored document's summary are never kept.",
    );
    expect(save()).toBeDisabled();
  });

  it("says what a shorter period will remove before it saves, and saves only when confirmed", async () => {
    const { get, put } = renderPanel(396, 3);
    await type("30");
    await userEvent.click(save());
    expect(await screen.findByTestId("retention-effect")).toHaveTextContent(
      "3 summaries are older than 30 days. Under the shorter period they are to be removed.",
    );
    expect(get).toHaveBeenCalledWith("/api/settings/retention/kept-summaries/effect", { params: { query: { days: 30 } } });
    expect(put).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Save the shorter period" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith("/api/settings/retention", { body: { summary_days: 30 } }));
    expect(await screen.findByText("Retention saved.")).toBeInTheDocument();
  });

  it("saves nothing when the question is cancelled", async () => {
    const { put } = renderPanel(396, 1);
    await type("7");
    await userEvent.click(save());
    expect(await screen.findByTestId("retention-effect")).toHaveTextContent("1 summary is older than 7 days.");
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByTestId("retention-effect")).toBeNull());
    expect(put).not.toHaveBeenCalled();
  });

  it("saves a longer period at once: it removes nothing", async () => {
    const { get, put } = renderPanel(30);
    await type("90");
    await userEvent.click(save());
    await waitFor(() => expect(put).toHaveBeenCalledWith("/api/settings/retention", { body: { summary_days: 90 } }));
    expect(get).not.toHaveBeenCalledWith("/api/settings/retention/kept-summaries/effect", expect.anything());
  });

  it("cannot save a number outside the limits", async () => {
    const { put } = renderPanel();
    await type("0");
    expect(screen.getByText("Enter a number from 1 to 396.")).toBeInTheDocument();
    expect(save()).toBeDisabled();
    await type("400");
    expect(screen.getByText("Enter a number from 1 to 396.")).toBeInTheDocument();
    expect(save()).toBeDisabled();
    expect(put).not.toHaveBeenCalled();
  });
});
