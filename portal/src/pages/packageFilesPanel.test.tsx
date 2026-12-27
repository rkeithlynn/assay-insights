/** Settings, "Draft package files" (owner, 2026-12-27): how long a package's uploaded files
 * are kept, and that the page says what a shorter period removes before it is saved.
 * Rendered (jsdom). */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { type Session, SessionContext } from "../session";
import { PackageFilesPanel } from "./PackageFilesPanel";
import { fileEffect, fileLimits, fileProblem } from "./packageText";

type Reply = Promise<{ data?: unknown; error?: unknown; response: { ok: boolean; status: number } }>;
const ok = (data: unknown): Reply => Promise.resolve({ data, response: { ok: true, status: 200 } });
const PATH = "/api/settings/retention/package-files";

function renderPanel(days = 7, older = 4) {
  let stored = days;
  const get = vi.fn((path: string, options?: { params?: { query?: { days?: number } } }) => {
    if (path === PATH) return ok({ days: stored, days_least: 0, days_most: 30 });
    if (path === `${PATH}/effect`) return ok({ days: options?.params?.query?.days, files: older });
    throw new Error(`unexpected request: ${path}`);
  });
  const put = vi.fn((path: string, options: { body: { days: number } }) => {
    if (path !== PATH) throw new Error(`unexpected request: ${path}`);
    stored = options.body.days;
    return ok({ days: stored, days_least: 0, days_most: 30 });
  });
  const session = { api: { GET: get, PUT: put }, me: { role: "tenant-admin" } } as unknown as Session;
  render(
    <SessionContext.Provider value={session}>
      <PackageFilesPanel />
    </SessionContext.Provider>,
  );
  return { get, put };
}

const field = () => screen.findByRole("spinbutton", { name: "Uploaded files, in days" });
const save = () => within(screen.getByTestId("package-files-save")).getByRole("button", { name: "Save" });
const type = async (value: string) => {
  const input = await field();
  await userEvent.clear(input);
  await userEvent.type(input, value);
};

afterEach(() => {
  vi.clearAllMocks();
});

describe("the Draft package files block of Settings", () => {
  it("shows the period, its limits and that the files are never documents", async () => {
    renderPanel();
    expect(await field()).toHaveValue(7);
    expect(screen.getByRole("heading", { name: "Draft package files" })).toBeInTheDocument();
    expect(screen.getByText(/They are never kept as documents, and they are removed for good/)).toBeInTheDocument();
    expect(
      screen.getByText("0 removes a package's files once they have been read, and within a day at the latest. At most 30 days."),
    ).toBeInTheDocument();
    expect(screen.getByTestId("package-files-longer")).toHaveTextContent("It never extends a package uploaded under a shorter one.");
    expect(save()).toBeDisabled();
  });

  it("says what a shorter period will remove before it saves, and saves only when confirmed", async () => {
    const { get, put } = renderPanel(7, 4);
    await type("1");
    await userEvent.click(save());
    expect(await screen.findByTestId("package-files-effect")).toHaveTextContent(
      "4 uploaded files are older than 1 day. They are removed for good within a few minutes of saving, and the packages they belong to can no longer be used.",
    );
    expect(get).toHaveBeenCalledWith(`${PATH}/effect`, { params: { query: { days: 1 } } });
    expect(put).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Save the shorter period" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith(PATH, { body: { days: 1 } }));
    expect(await screen.findByText("File period saved.")).toBeInTheDocument();
  });

  it("saves nothing when the question is cancelled", async () => {
    const { put } = renderPanel(7, 0);
    await type("0");
    await userEvent.click(save());
    expect(await screen.findByTestId("package-files-effect")).toHaveTextContent(
      "No uploaded file is older than 1 day today, so the shorter period removes nothing now.",
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByTestId("package-files-effect")).toBeNull());
    expect(put).not.toHaveBeenCalled();
  });

  it("saves a longer period at once: it removes nothing", async () => {
    const { get, put } = renderPanel(1);
    await type("30");
    await userEvent.click(save());
    await waitFor(() => expect(put).toHaveBeenCalledWith(PATH, { body: { days: 30 } }));
    expect(get).not.toHaveBeenCalledWith(`${PATH}/effect`, expect.anything());
  });

  it("cannot save a number outside the limits", async () => {
    const { put } = renderPanel();
    await type("31");
    expect(screen.getByText("Enter a number from 0 to 30.")).toBeInTheDocument();
    expect(save()).toBeDisabled();
    await type("1.5");
    expect(save()).toBeDisabled();
    expect(put).not.toHaveBeenCalled();
  });
});

describe("the words", () => {
  it("are these", () => {
    expect(fileLimits(0, 30)).toBe("0 removes a package's files once they have been read, and within a day at the latest. At most 30 days.");
    expect(fileLimits(1, 30)).toBe("At most 30 days.");
    expect(fileProblem("5", 0, 30)).toBeNull();
    expect(fileProblem("", 0, 30)).toBe("Enter a whole number of days.");
    expect(fileProblem("-1", 0, 30)).toBe("Enter a whole number of days.");
    expect(fileProblem("31", 0, 30)).toBe("Enter a number from 0 to 30.");
    expect(fileEffect(2, 1)).toBe(
      "1 uploaded file is older than 2 days. It is removed for good within a few minutes of saving, and the package it belongs to can no longer be used.",
    );
  });
});
