/** Contract Analysis's document picker opens on the last 12 months (owner, 2026-12-27: seven
 * days showed none of the documents a person came to analyse), and the page's sentence for an
 * analysis with no finding says what that does not mean. Made-up documents. */

import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { type Session, SessionContext } from "../session";
import { ContractAnalysis, PICKER_OPTIONS, PICKER_RANGE } from "./ContractAnalysis";
import { i18n, LAST_12_MONTHS, RELATIVE_OPTIONS, receivedRangeOf } from "./Ingestion";
import { TEXT } from "./analysisText";

const DAY = 86_400_000;
// What the API accepts in one range (`ingestion_read.MAX_RANGE`).
const API_MAX_DAYS = 400;

interface Options {
  params?: { query?: Record<string, unknown> };
}
type Reply = Promise<{ data?: unknown; error?: unknown; response: Response }>;
const ok = (data: unknown): Reply => Promise.resolve({ data, response: new Response(null, { status: 200 }) });

function renderPage(role = "tenant-admin") {
  const get = vi.fn<(path: string, options?: Options) => Reply>((path) => {
    if (path === "/api/documents") return ok({ documents: [], total: 0, page: 1, page_size: 50, start: "", end: "" });
    if (path === "/api/analysis/models") return ok({ models: [{ id: "00000000-0000-4000-8000-00000000c001", name: "Made-up Small" }], default: "00000000-0000-4000-8000-00000000c001" });
    if (path === "/api/analyses") return ok([]);
    if (path === "/api/packages") return ok({ packages: [] });
    throw new Error(`unexpected request: ${path}`);
  });
  const session = { api: { GET: get, POST: vi.fn() }, me: { role } } as unknown as Session;
  const { unmount } = render(
    <SessionContext.Provider value={session}>
      <MemoryRouter initialEntries={["/analysis"]}>
        <ContractAnalysis />
      </MemoryRouter>
    </SessionContext.Provider>,
  );
  return { get, unmount };
}

describe("the picker's range", () => {
  it("opens on the last 12 months, for an admin and for a user", async () => {
    for (const role of ["tenant-admin", "tenant-user"]) {
      const before = Date.now();
      const { get, unmount } = renderPage(role);
      await screen.findByText(TEXT.noneInRange);
      const asked = get.mock.calls.find(([path]) => path === "/api/documents")?.[1]?.params?.query;
      expect(asked).toMatchObject({ status: ["ready"], sort: "-received", page: 1, page_size: 50 });
      const from = new Date(String(asked?.from)).getTime();
      const to = new Date(String(asked?.to)).getTime();
      // The same day and time a year earlier, by the calendar.
      const yearEarlier = new Date(to);
      yearEarlier.setFullYear(yearEarlier.getFullYear() - 1);
      expect(from).toBe(yearEarlier.getTime());
      expect(to).toBeGreaterThanOrEqual(before);
      expect(to).toBeLessThanOrEqual(Date.now());
      expect(screen.getByText("Last 12 months")).toBeInTheDocument();
      expect(screen.queryByText("Last 7 days")).toBeNull();
      unmount();
    }
  });

  it("is a year by the calendar, and never more than the API takes in one range", () => {
    for (const now of [new Date(2026, 11, 27, 9, 30), new Date(2028, 1, 29, 23, 59), new Date(2029, 1, 28, 0, 0), new Date(2028, 11, 31, 12)]) {
      const { from, to } = receivedRangeOf(PICKER_RANGE, now);
      expect(to).toBe(now.toISOString());
      const days = (now.getTime() - new Date(String(from)).getTime()) / DAY;
      // 365 or 366 days, but for an hour of daylight saving either way.
      expect(days).toBeGreaterThan(364.9);
      expect(days).toBeLessThan(366.1);
      expect(days).toBeLessThan(API_MAX_DAYS);
    }
    const start = new Date(String(receivedRangeOf(PICKER_RANGE, new Date(2026, 11, 27, 9, 30)).from));
    expect([start.getFullYear(), start.getMonth(), start.getDate(), start.getHours(), start.getMinutes()]).toEqual([2025, 11, 27, 9, 30]);
  });

  it("offers the histories' ranges and the last 12 months, and the histories do not offer it", () => {
    expect(PICKER_RANGE).toBe(LAST_12_MONTHS);
    expect(PICKER_OPTIONS.map((o) => i18n.formatRelativeRange?.(o))).toEqual([
      "Last 30 minutes",
      "Last hour",
      "Last 24 hours",
      "Last 7 days",
      "This month",
      "Year to date",
      "Last 12 months",
    ]);
    expect(RELATIVE_OPTIONS).not.toContain(LAST_12_MONTHS);
    expect(RELATIVE_OPTIONS.some((o) => o.key === LAST_12_MONTHS.key)).toBe(false);
  });
});

describe("the sentence for an analysis with no finding", () => {
  it("says that this is what was found, and not everything that could be", () => {
    expect(TEXT.nothingFound).toBe(
      "No conflict or concern was found among these documents. That is what this analysis found, not everything that could be found.",
    );
    // The same when the model's part could not be produced and only code's checks ran.
    expect(TEXT.nothingFoundByChecks).toBe(
      "The checks in code found no conflict or concern among these documents. That is what these checks found, not everything that could be found.",
    );
    // Neither makes a determination: no word of the kind a finding may not use.
    for (const sentence of [TEXT.nothingFound, TEXT.nothingFoundByChecks]) {
      expect(sentence).not.toMatch(/approve|decline|fraud|forg|genuine|valid|clean|in order|safe|recommend/i);
    }
  });
});
